"""Plateforme Kaizen Intelligence (phase 8) : connexion Kaizen ID, contrôle d'accès à chaque requête, rôles,
modules inclus dans l'abonnement, événements de la plateforme, journal et usage.

Désactivé par défaut (``KZ_AUTH_MODE=local``) : Integra se comporte alors exactement comme avant, et revenir à
``local`` annule tout sans toucher aux données (``users.idp_subject`` et ``organizations.platform_org_id`` sont
simplement ignorés).

Modes :
- ``local``  : connexion Integra seule (comportement historique) ;
- ``hybrid`` : bouton « Se connecter avec Kaizen ID » en plus ; les sessions Kaizen ID suivent l'abonnement, le
  rôle et la suspension décidés dans Nexus ; les sessions locales restent inchangées ;
- ``oidc``   : Kaizen ID seul, sauf le compte de secours (``KZ_BREAKGLASS_EMAILS``, double authentification
  obligatoire). ``KZ_OIDC_ORGS`` (slugs) passe des organisations en ``oidc`` alors que le mode global est
  ``hybrid`` (bascule organisation par organisation).

Pour une organisation en ``oidc`` (et pour toute session Kaizen ID), les accès qui ne passent pas par une session
(jetons d'API, synchronisations planifiées, création d'utilisateurs) suivent aussi l'abonnement : fail closed.
"""
from __future__ import annotations

import logging
import os
import secrets
from datetime import date, timedelta

from flask import current_app, flash, g, redirect, request, session, url_for
from flask_login import current_user, login_user, logout_user

from app.extensions import db

log = logging.getLogger("integra.kaizen")

PRODUCT = "integra"
ROLE_NAMES = ("RSSI", "DIRECTION", "CONTRIBUTEUR", "AUDITEUR", "LECTEUR")
# Points d'entrée qui ne relèvent pas d'une session navigateur (jetons, rappels serveur à serveur, sonde)
NO_SESSION_PREFIXES = ("api.", "onlyoffice.", "kaizen_auth.")
NO_SESSION_ENDPOINTS = {"static", "healthz"}


# ------------------------------------------------------------------------------------------- configuration
def _csv(name):
    return {x.strip().lower() for x in os.environ.get(name, "").split(",") if x.strip()}


def ext():
    """L'extension kaizen-auth (toujours présente ; routes en 404 en mode local)."""
    return current_app.extensions["kaizen_auth"]


def enabled():
    try:
        return ext().enabled
    except (KeyError, RuntimeError):
        return False


def mode():
    try:
        return ext().mode
    except (KeyError, RuntimeError):
        return "local"


def effective_mode(org):
    """Mode d'une organisation : global, ou ``oidc`` si elle figure dans KZ_OIDC_ORGS."""
    m = mode()
    if m == "hybrid" and org is not None and (org.slug or "").lower() in current_app.config["KZ_OIDC_ORGS"]:
        return "oidc"
    return m


def is_breakglass(user):
    return user is not None and (user.email or "").lower() in current_app.config["KZ_BREAKGLASS_EMAILS"]


def is_kaizen_session():
    return enabled() and ext().is_kaizen_session()


def role_sync_applies():
    """KZ_ROLE_SYNC=apply (défaut) : le rôle Nexus remplace le rôle Integra ; log : écart seulement journalisé."""
    return os.environ.get("KZ_ROLE_SYNC", "apply").strip().lower() != "log"


# ------------------------------------------------------------------------------------------- initialisation
def init_app(app):
    """À appeler AVANT tenancy.init_app : le contrôle Kaizen passe avant la résolution de l'organisation."""
    from kaizen_auth import KaizenSettings, SQLStore
    from kaizen_auth.flask_ext import KaizenAuth

    app.config["KZ_OIDC_ORGS"] = _csv("KZ_OIDC_ORGS")
    app.config["KZ_BREAKGLASS_EMAILS"] = _csv("KZ_BREAKGLASS_EMAILS")
    settings = KaizenSettings.from_env()
    store = None
    if settings.enabled:
        # 3 processus gunicorn : révocations, jetons à usage unique et anti-rejeu partagés en base (table kz_kv)
        with app.app_context():
            store = SQLStore(db.engine, table="kz_kv")
    kz = KaizenAuth(settings=settings, resolve_user=_resolve_user, establish_session=_establish_session,
                    on_event=_on_event, on_logout=_on_logout, store=store,
                    **(app.config.get("KZ_CLIENT_KW") or {}))     # tests : transport HTTP simulé
    kz.init_app(app)
    app.before_request(_guard)
    _register_cli(app)

    @app.context_processor
    def _kz_ctx():
        return {"kz_mode": mode(), "kz_login_enabled": enabled(), "kz_session": is_kaizen_session(),
                "kz_unentitled_frameworks": unentitled_frameworks}


# ------------------------------------------------------------------------------------------- connexion Kaizen ID
def _deny(code):
    from kaizen_auth import LoginDenied
    return LoginDenied(code)


def _org_for(decision):
    from app.models import Organization
    try:
        org = db.session.get(Organization, int(decision.product_tenant_id))
    except (TypeError, ValueError):
        org = None
    # Lien à double sens : le tenant annoncé par la plateforme doit être relié à cette même organisation Nexus
    if org is None or (str(org.platform_org_id or "").lower() != (decision.org or "").lower()):
        raise _deny("product_tenant.unlinked")
    if not org.is_active:
        raise _deny("org.disabled")
    return org


def _role_of(decision):
    from app.models import Role
    r = (decision.product_role or "").upper()
    return Role(r) if r in ROLE_NAMES else None


def _resolve_user(claims, decision):
    """Compte Integra de la personne : par identité Kaizen (sub), sinon par e-mail vérifié dans la même
    organisation (liaison unique, journalisée), sinon création si un rôle Integra est attribué dans Nexus."""
    from app.models import User
    from app.services.audit_trail import log_event

    org = _org_for(decision)
    sub = claims["sub"]
    q = User.query.execution_options(all_tenants=True)
    u = q.filter_by(idp_subject=sub).first()
    if u is not None:
        if u.organization_id != org.id:
            raise _deny("user.email_conflict")
    else:
        email = (claims.get("email") or "").strip().lower()
        if not email or claims.get("email_verified") is not True:
            raise _deny("user.email_unverified")
        u = q.filter_by(email=email).first()
        if u is not None:
            if u.organization_id != org.id:          # une adresse = une organisation par instance (CR-INT-3)
                raise _deny("user.email_conflict")
            if u.idp_subject and u.idp_subject != sub:
                raise _deny("user.identity_conflict")
            u.idp_subject = sub
            db.session.flush()
            log_event("compte", f"Compte relié à Kaizen ID ({email})", org_id=org.id, user=u)
        else:
            role = _role_of(decision)
            if role is None:
                raise _deny("product_role.none")
            if _limit_reached(org, decision.limit("integra.max_users")):
                raise _deny("user.limit_reached")
            name = (claims.get("name") or " ".join(x for x in (claims.get("given_name"), claims.get("family_name"))
                                                   if x) or email).strip()[:255]
            u = User(email=email, name=name, role=role, organization_id=org.id, auth_source="kaizen",
                     idp_subject=sub)
            u.set_password(secrets.token_urlsafe(32))   # aucune connexion locale possible avec ce compte
            db.session.add(u)
            db.session.flush()
            log_event("compte", f"Compte créé à la première connexion Kaizen ID ({email}, {role.value})",
                      org_id=org.id, user=u)
    if not u.is_active_flag:
        raise _deny("user.disabled")
    _sync_role(u, decision)
    db.session.commit()
    return u


def _establish_session(user, claims, decision):
    from app.services import session_idle
    from app.services.audit_trail import log_event
    user.reset_failures()
    db.session.commit()
    login_user(user, remember=False)
    session_idle.mark_login()
    log_event("login", "Connexion réussie (Kaizen ID)", user=user)


def _on_logout(sub):
    if current_user.is_authenticated:
        from app.services.audit_trail import log_event
        log_event("logout", "Déconnexion (Kaizen ID)")
    logout_user()


def _on_event(event):
    """Les invalidations (cache des décisions, fermeture des sessions en cas de suspension, de retrait d'un membre
    ou de suppression d'un compte) sont faites par kaizen-auth ; un changement d'abonnement ou de rôle est
    simplement revérifié à la requête suivante, sans déconnecter personne.
    3.32 (CR-PLATFORM-2) : création d'organisation demandée par Nexus et lien poussé par Nexus."""
    log.info("événement plateforme %s (org %s)", event.type, event.org)
    if not enabled():
        return
    if event.type == "tenant.provision":
        provision_tenant(event)
    elif event.type == "product_tenant.linked":
        link_tenant(event)


# ------------------------------------------------------------------------------------------- organisations (CR-PLATFORM-2)
def _instance():
    return (ext().client.settings.product_instance or "").lower() or None


def _for_this_instance(event):
    """Événement destiné à cette instance (smsi ou ims) ? Sans instance dans l'événement : oui (le webhook est
    enregistré par instance dans Nexus)."""
    inst = (event.data.get("instance") or "").lower() or None
    if inst is not None and inst != _instance():
        log.info("événement %s pour l'instance %s ignoré (instance locale : %s)", event.type, inst, _instance())
        return False
    return True


def _uuid(value):
    import uuid
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError, AttributeError):
        return None


def provision_tenant(event):
    """tenant.provision : crée (ou retrouve) l'organisation de l'organisation Nexus event.org, puis déclare le lien
    à Nexus. Idempotent : l'événement peut arriver plusieurs fois. Une erreur technique remonte (le webhook répond
    500 et Nexus renvoie l'événement) ; un événement mal formé est seulement journalisé."""
    from app.models import Organization
    from app.services.audit_trail import log_event
    from app.services.organizations import create_organization

    if not _for_this_instance(event):
        return
    pid, request_id = _uuid(event.org), _uuid(event.data.get("request"))
    name = (event.data.get("name") or "").strip()[:255]
    slug = (event.data.get("slug") or "").strip().lower()
    if pid is None or request_id is None or not (name or slug):
        log.error("tenant.provision mal formé (org %r, request %r) : ignoré", event.org, event.data.get("request"))
        return
    org = Organization.query.filter_by(platform_org_id=pid).first()
    if org is None:
        org, _ = create_organization(name or slug, slug=slug or None, platform_org_id=pid)   # commit inclus
        log_event("parametres", f"Organisation créée à la demande de Nexus ({pid})", org_id=org.id)
        log.info("organisation %s (id %s) créée pour l'organisation Nexus %s", org.slug, org.id, pid)
    else:
        log.info("organisation %s (id %s) déjà reliée à %s : réutilisée", org.slug, org.id, pid)
    r = ext().client.platform.request("POST", f"/v1/provisioning-requests/{request_id}:complete",
                                      json={"product_tenant_id": str(org.id)})
    if r.status_code in (200, 201):
        return
    if r.status_code == 409:
        # Nexus a refusé le lien (déjà relié autrement) et a marqué la demande en échec : pas de nouvel envoi
        log.error("Nexus refuse le lien %s -> %s (409) : demande %s en échec", pid, org.id, request_id)
        return
    raise RuntimeError(f"provisioning-requests/{request_id}:complete -> {r.status_code}")


def link_tenant(event):
    """product_tenant.linked : Nexus a relié event.org à l'organisation locale event.product_tenant_id. Mêmes
    règles que « flask kaizen link-org » sans --force ; ne lève jamais pour un cas métier (pas de renvoi en
    boucle), le refus est journalisé."""
    from app.models import Organization
    from app.services.audit_trail import log_event

    if not _for_this_instance(event):
        return
    pid = _uuid(event.org)
    try:
        org = db.session.get(Organization, int(event.product_tenant_id))
    except (TypeError, ValueError):
        org = None
    if pid is None or org is None:
        log.warning("product_tenant.linked : organisation locale %r inconnue (org %s), ignoré",
                    event.product_tenant_id, event.org)
        return
    current = str(org.platform_org_id).lower() if org.platform_org_id else None
    if current == pid:
        return
    if current is not None:
        log.error("product_tenant.linked refusé : %s est déjà reliée à l'organisation Nexus %s (pas %s)",
                  org.slug, current, pid)
        return
    other = Organization.query.filter(Organization.platform_org_id == pid, Organization.id != org.id).first()
    if other is not None:
        log.error("product_tenant.linked refusé : l'organisation Nexus %s est déjà reliée à %s", pid, other.slug)
        return
    org.platform_org_id = pid
    db.session.commit()
    log_event("parametres", f"Organisation reliée à Kaizen par Nexus (aucune -> {pid})", org_id=org.id)
    log.info("organisation %s (id %s) reliée à l'organisation Nexus %s", org.slug, org.id, pid)


def _sync_role(user, decision):
    """Rôle Integra = rôle Nexus. Jamais is_superadmin depuis un jeton ; comptes de l'annuaire : rôle géré par
    l'annuaire, écart seulement journalisé."""
    from app.services.audit_trail import log_event
    role = _role_of(decision)
    if role is None or user.role == role:
        return False
    if user.auth_source == "ldap" or not role_sync_applies():
        log.warning("rôle Nexus %s différent du rôle Integra %s pour l'utilisateur %s (non appliqué)",
                    role.value, user.role.value if user.role else None, user.id)
        return False
    old = user.role.value if user.role else "-"
    user.role = role
    log_event("compte", f"Rôle mis à jour depuis Nexus : {old} -> {role.value}", org_id=user.organization_id,
              user=user)
    ext().audit.emit("role.changed", decision.org, decision.sub,
                     data={"from": old, "to": role.value, "source": "nexus"})
    return True


# ------------------------------------------------------------------------------------------- à chaque requête
def _end_session(reason, status=403):
    logout_user()
    session.clear()
    return ext().error_response(reason, status, login_link=True)


def _guard():
    """before_request (avant la résolution de l'organisation) :
    - session Kaizen ID : révocation, décision d'accès (cache 60 s), organisation et rôle cohérents ;
    - session locale d'une organisation en oidc : refusée, sauf compte de secours."""
    ep = request.endpoint or ""
    if ep in NO_SESSION_ENDPOINTS or ep.startswith(NO_SESSION_PREFIXES):
        return None
    if not enabled():
        # retour en mode local : une session ouverte par Kaizen ID (cookie signé) ne survit pas au retour arrière
        if session.get("kz_sub"):
            logout_user()
            session.clear()
        return None
    kz = ext()
    if kz.is_kaizen_session():
        resp = kz.enforce()
        if resp is not None:
            logout_user()
            return resp
        if not current_user.is_authenticated:      # compte désactivé ou supprimé localement
            session.clear()
            return None
        d = kz.current_decision()
        if str(current_user.organization_id) != str(d.product_tenant_id or ""):
            return _end_session("product_tenant.unlinked")
        if _sync_role(current_user, d):
            db.session.commit()
        return None
    if current_user.is_authenticated and current_user.organization is not None \
            and effective_mode(current_user.organization) == "oidc" and not is_breakglass(current_user):
        from app.services.audit_trail import log_event
        log_event("logout", "Session locale fermée : connexion par Kaizen ID obligatoire")
        logout_user()
        session.clear()
        flash("Votre organisation se connecte désormais avec Kaizen ID.", "warning")
        return redirect(url_for("auth.login"))
    return None


# ------------------------------------------------------------------------------------------- connexion locale
def local_login_blocked(user):
    """Message si la connexion locale (mot de passe, annuaire) est fermée pour ce compte, sinon None."""
    if not enabled():
        return None
    if user is None:
        return "Connexion par Kaizen ID uniquement." if mode() == "oidc" else None
    if effective_mode(user.organization) != "oidc":
        return None
    if not is_breakglass(user):
        return "Votre organisation se connecte avec Kaizen ID : utilisez le bouton « Se connecter avec Kaizen ID »."
    if not user.mfa_enabled:
        return "Le compte de secours doit avoir la double authentification activée."
    return None


def after_local_login(user, how):
    """Connexion locale réussie : en mode oidc, c'est un usage du compte de secours (journalisé dans Nexus)."""
    if enabled() and effective_mode(user.organization) == "oidc" and is_breakglass(user):
        org = user.organization
        ext().audit.emit("breakglass.used", str(org.platform_org_id) if org.platform_org_id else None, None,
                         ip=request.remote_addr, user_agent=request.headers.get("User-Agent"),
                         data={"email": user.email, "how": how, "org_slug": org.slug})


# ------------------------------------------------------------------------------------------- abonnement
def _org_governed(org):
    return enabled() and org is not None and effective_mode(org) == "oidc"


def org_entitled(feature, org):
    """Accès sans session (jetons d'API, tâches planifiées) : True si l'organisation n'est pas gouvernée par Kaizen
    (mode local ou hybride) ; sinon l'instantané signé de l'abonnement doit inclure le module (fail closed)."""
    if not _org_governed(org):
        return True
    ent = org_entitlement(org)
    return bool(ent is not None and ent.has(feature))


def org_entitlement(org):
    """Instantané signé et vérifié de l'abonnement de l'organisation (≤ 5 min), ou None."""
    if not enabled() or org is None or org.platform_org_id is None:
        return None
    ent = ext().access.org_entitlement(str(org.platform_org_id))
    if ent is None or str(ent.product_tenant or "") != str(org.id) \
            or ent.raw.get("org_status", "active") != "active":
        return None
    return ent


def feature(name, org=None):
    """Module utilisable dans l'organisation courante : session Kaizen ID -> décision de la plateforme ;
    organisation en oidc -> instantané de l'abonnement ; sinon (local, hybride en session locale) -> oui."""
    if not enabled():
        return True
    from app.services.tenancy import current_org
    org = org or current_org()
    kz = ext()
    if kz.is_kaizen_session() and org is not None and str(session.get("kz_tenant")) == str(org.id):
        d = kz.current_decision()
        return bool(d and d.has(name))
    return org_entitled(name, org)


def framework_feature(code):
    return f"integra.{(code or '').lower()}"


def unentitled_frameworks():
    """Référentiels activés mais absents de l'abonnement (bandeau ; leurs données ne sont jamais supprimées)."""
    if not enabled():
        return []
    if "_kz_unentitled" not in g:
        from app.services import frameworks as fw_svc
        try:
            g._kz_unentitled = [f for f in fw_svc.active()
                                if f.kind != "common" and not feature(framework_feature(f.code))]
        except Exception:  # noqa: BLE001
            log.exception("contrôle des référentiels")
            g._kz_unentitled = []
    return g._kz_unentitled


def _limit_reached(org, limit):
    if limit is None:
        return False
    from app.models import User
    n = User.query.execution_options(all_tenants=True).filter_by(organization_id=org.id, is_active_flag=True).count()
    return n >= float(limit)


def user_limit_message(org=None):
    """Création d'un utilisateur (admin, import, annuaire) : message si la limite de l'abonnement est atteinte."""
    if not enabled():
        return None
    from app.services.tenancy import current_org
    org = org or current_org()
    if org is None:
        return None
    kz = ext()
    if kz.is_kaizen_session() and str(session.get("kz_tenant")) == str(org.id):
        limit = kz.current_decision().limit("integra.max_users")
    elif _org_governed(org):
        ent = org_entitlement(org)
        if ent is None:
            return "Abonnement Kaizen indisponible : création d'utilisateur impossible pour le moment."
        limit = ent.limit("integra.max_users")
    else:
        return None
    if _limit_reached(org, limit):
        return f"Limite de l'abonnement atteinte ({int(float(limit))} utilisateurs actifs)."
    return None


def deny_feature():
    return ext().error_response("feature.not_entitled", 403)


# ------------------------------------------------------------------------------------------- usage quotidien
def usage_metrics(org):
    from app.models import User
    users = User.query.execution_options(all_tenants=True).filter_by(organization_id=org.id,
                                                                      is_active_flag=True).count()
    return {"users": users}


def report_usage(period=None, log_fn=print):
    """Usage de la veille de chaque organisation reliée (flask kaizen usage-report)."""
    from app.models import Organization
    period = period or (date.today() - timedelta(days=1))
    results = []
    for org in Organization.query.filter(Organization.platform_org_id.isnot(None)).order_by(Organization.id):
        r = ext().client.usage.report(str(org.platform_org_id), usage_metrics(org), period)
        results.append(r)
        log_fn(f"{org.slug}\t{org.platform_org_id}\t{period}\t{'ok' if r.ok else 'ÉCHEC ' + str(r.error)}")
    return results


# ------------------------------------------------------------------------------------------- commandes
def _register_cli(app):
    import uuid

    import click
    from flask.cli import AppGroup

    grp = AppGroup("kaizen", help="Plateforme Kaizen Intelligence : liens d'organisations et usage.")

    def _org(slug):
        from app.models import Organization
        org = Organization.query.filter_by(slug=slug).first()
        if org is None:
            raise click.ClickException(f"Organisation introuvable : {slug}")
        return org

    @grp.command("link-org")
    @click.argument("slug")
    @click.argument("platform_org_id")
    def link_org(slug, platform_org_id):
        """Relie l'organisation SLUG à l'organisation Nexus PLATFORM_ORG_ID (UUID)."""
        from app.models import Organization
        from app.services.audit_trail import log_event
        try:
            pid = str(uuid.UUID(platform_org_id))
        except ValueError:
            raise click.ClickException("PLATFORM_ORG_ID doit être un UUID.")
        org = _org(slug)
        other = Organization.query.filter(Organization.platform_org_id == pid, Organization.id != org.id).first()
        if other is not None:
            raise click.ClickException(f"Cette organisation Nexus est déjà reliée à « {other.slug} ».")
        old = org.platform_org_id
        org.platform_org_id = pid
        db.session.commit()
        log_event("parametres", f"Organisation reliée à Kaizen ({old or 'aucune'} -> {pid})", org_id=org.id)
        click.echo(f"{org.slug} (id {org.id}) : organisation Nexus {pid} (avant : {old or 'aucune'}). "
                   f"Dans Nexus, le lien produit doit indiquer product_tenant_id = {org.id}.")

    @grp.command("unlink-org")
    @click.argument("slug")
    def unlink_org(slug):
        """Retire le lien Kaizen de l'organisation SLUG."""
        from app.services.audit_trail import log_event
        org = _org(slug)
        old, org.platform_org_id = org.platform_org_id, None
        db.session.commit()
        log_event("parametres", f"Lien Kaizen retiré (était {old or 'aucun'})", org_id=org.id)
        click.echo(f"{org.slug} : lien retiré (était {old or 'aucun'}).")

    @grp.command("links")
    def links():
        """Organisations et leur lien Kaizen."""
        from app.models import Organization
        for org in Organization.query.order_by(Organization.id):
            click.echo(f"{org.id}\t{org.slug}\t{org.platform_org_id or '-'}\t"
                       f"{'active' if org.is_active else 'désactivée'}\t{effective_mode(org)}")

    @grp.command("usage-report")
    @click.option("--date", "day", default=None, help="Jour à déclarer (AAAA-MM-JJ, défaut : hier).")
    def usage_report(day):
        """Déclare l'usage quotidien (utilisateurs actifs) de chaque organisation reliée."""
        if not enabled():
            raise click.ClickException("KZ_AUTH_MODE=local : rien à déclarer.")
        period = date.fromisoformat(day) if day else None
        res = report_usage(period, log_fn=click.echo)
        if any(not r.ok for r in res):
            raise SystemExit(1)

    app.cli.add_command(grp)
