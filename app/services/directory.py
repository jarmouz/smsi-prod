"""Annuaire d'entreprise (3.30) : Active Directory local ou annuaire LDAP.

- Connexion : l'utilisateur saisit son UPN ou son e-mail (prenom.nom@entreprise.tn) et son mot de passe de
  l'annuaire. Integra retrouve son entrée avec le compte de service, puis vérifie le mot de passe par une
  liaison (bind) à son nom. Le mot de passe n'est jamais conservé.
- Rôles : déduits des groupes de l'annuaire associés aux rôles Integra (groupes imbriqués compris). Le rôle le
  plus élevé l'emporte : RSSI, Direction, Contributeur, Auditeur, Lecteur. Sans groupe associé, pas d'accès.
- Synchronisation (bouton ou `flask sync-directory` la nuit) : crée les comptes des membres des groupes,
  met à jour nom, fonction, e-mail et rôle, désactive les comptes sortis des groupes ou désactivés dans
  l'annuaire. Elle ne réactive que les comptes qu'elle a elle-même désactivés.
- Comptes locaux : inchangés. Un compte local RSSI n'est jamais rattaché à l'annuaire (accès de secours si
  l'annuaire est injoignable).
- Réseau : TLS obligatoire (ldaps:// ou StartTLS), certificat vérifié (autorité interne en PEM possible).
  Adresses privées refusées sauf installation qui l'autorise (CONNECTORS_ALLOW_PRIVATE=1 : installation sur
  site ou reliée au réseau de l'entreprise).
"""
import ipaddress
import secrets as _secrets
import socket
import ssl
import uuid
from datetime import datetime
from urllib.parse import urlparse

from flask import current_app

from app.extensions import db
from app.models import Directory, Organization, Role, User

ROLE_ORDER = [Role.RSSI, Role.DIRECTION, Role.CONTRIBUTEUR, Role.AUDITEUR, Role.LECTEUR]
DEFAULT_FILTER = "(&(objectCategory=person)(objectClass=user))"
ATTRS = ["objectGUID", "sAMAccountName", "uid", "userPrincipalName", "mail", "displayName", "cn", "givenName", "sn",
         "title", "userAccountControl", "memberOf", "entryUUID"]
GROUP_FILTER = "(|(objectClass=group)(objectClass=groupOfNames)(objectClass=groupOfUniqueNames))"
TIMEOUT = 10
MAX_USERS = 20000

# Tests : fonction (directory, user_dn, password) -> connexion ldap3 liée, à la place du réseau
FACTORY = None


class DirectoryError(Exception):
    """Erreur présentable à l'utilisateur ; ne contient jamais de secret."""


def get():
    return Directory.query.first()


def secret(d):
    from app.services import connectors
    return connectors.unseal(d.secret_enc).get("password", "") if d and d.secret_enc else ""


def set_secret(d, password):
    from app.services import connectors
    d.secret_enc = connectors.seal({"password": password})


def mapping(d):
    out = []
    for m in (d.group_map or []):
        try:
            out.append((m["dn"].strip(), Role(m["role"])))
        except (KeyError, ValueError, AttributeError):
            continue
    return [(dn, r) for dn, r in out if dn]


# --- Connexion -----------------------------------------------------------------------------
def _check_host(host, port):
    allow_private = current_app.config.get("CONNECTORS_ALLOW_PRIVATE")
    try:
        addrs = {i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except OSError:
        raise DirectoryError(f"Nom d'hôte introuvable : {host}.")
    for raw in addrs:
        ip = ipaddress.ip_address(raw)
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or (not ip.is_global and not allow_private):
            raise DirectoryError(f"Adresse interne refusée : {host}. Sur une installation reliée au réseau de "
                                 "l'entreprise, l'administrateur de la plateforme doit l'autoriser "
                                 "(CONNECTORS_ALLOW_PRIVATE=1).")


def _server(d):
    import ldap3
    p = urlparse((d.url or "").strip())
    if p.scheme not in ("ldaps", "ldap") or not p.hostname:
        raise DirectoryError("Adresse de l'annuaire invalide : ldaps://serveur:636 (ou ldap://serveur:389 avec StartTLS).")
    if p.scheme == "ldap" and not d.starttls and not current_app.config.get("DIRECTORY_ALLOW_PLAIN"):
        raise DirectoryError("Connexion chiffrée obligatoire : utilisez ldaps:// ou cochez StartTLS.")
    port = p.port or (636 if p.scheme == "ldaps" else 389)
    _check_host(p.hostname, port)
    tls = ldap3.Tls(validate=ssl.CERT_REQUIRED, version=ssl.PROTOCOL_TLS_CLIENT,
                    ca_certs_data=(d.ca_cert or "").strip() or None)
    return ldap3.Server(p.hostname, port=port, use_ssl=p.scheme == "ldaps", tls=tls, get_info=ldap3.NONE,
                        connect_timeout=TIMEOUT)


def connect(d, user_dn=None, password=None):
    """Connexion liée : compte de service par défaut, ou utilisateur (vérification du mot de passe).
    Retourne la connexion, ou None si l'annuaire refuse les identifiants."""
    import ldap3
    from ldap3.core.exceptions import LDAPException
    service = user_dn is None
    user_dn = d.bind_dn if service else user_dn
    password = secret(d) if service else password
    if not password:                     # jamais de liaison anonyme ou « non authentifiée »
        if service:
            raise DirectoryError("Mot de passe du compte de service manquant.")
        return None
    if FACTORY is not None:
        return FACTORY(d, user_dn, password)
    server = _server(d)
    try:
        conn = ldap3.Connection(server, user=user_dn, password=password, auto_bind=ldap3.AUTO_BIND_NONE,
                                raise_exceptions=False, receive_timeout=TIMEOUT, auto_range=True,
                                authentication=ldap3.SIMPLE, read_only=True)
        conn.open()                      # renvoie None : l'état se lit sur la connexion
        if conn.closed:
            raise DirectoryError("Annuaire injoignable.")
        if d.starttls and not (urlparse(d.url).scheme == "ldaps") and not conn.start_tls():
            raise DirectoryError("StartTLS refusé par l'annuaire.")
        if not conn.bind():
            if service:
                raise DirectoryError("Compte de service refusé par l'annuaire : vérifiez son DN et son mot de passe.")
            return None
        return conn
    except ssl.SSLError:
        raise DirectoryError("Certificat de l'annuaire non reconnu : collez l'autorité de certification interne (PEM).")
    except LDAPException as e:
        msg = str(e)
        if "expired" in msg.lower():
            raise DirectoryError("Certificat de l'annuaire expiré : renouvelez le certificat du contrôleur de domaine.")
        if "hostname" in msg.lower() or "doesn't match" in msg.lower():
            raise DirectoryError("Le certificat de l'annuaire ne correspond pas à l'adresse saisie : utilisez le nom "
                                 "complet du contrôleur de domaine.")
        if "certificate" in msg.lower() or "ssl" in msg.lower():
            raise DirectoryError("Certificat de l'annuaire non reconnu : collez l'autorité de certification interne (PEM).")
        raise DirectoryError(f"Annuaire injoignable ({e.__class__.__name__}).")


def _close(conn):
    try:
        conn.unbind()
    except Exception:  # noqa: BLE001
        pass


# --- Lecture -------------------------------------------------------------------------------
def _val(attrs, key):
    v = attrs.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    if v in (None, "", b""):
        return None
    return v


def _guid(attrs, dn):
    raw = attrs.get("objectGUID")
    if isinstance(raw, list):
        raw = raw[0] if raw else None
    if isinstance(raw, (bytes, bytearray)) and len(raw) == 16:
        return str(uuid.UUID(bytes_le=bytes(raw)))
    if raw:
        return str(raw).strip("{}").lower()[:64]
    e = _val(attrs, "entryUUID")
    return str(e).lower()[:64] if e else "dn:" + dn.lower()[:60]


def _search(conn, base, flt, attrs, scope=None):
    import ldap3
    out = []
    for e in conn.extend.standard.paged_search(base, flt, search_scope=scope or ldap3.SUBTREE, attributes=attrs,
                                               paged_size=500, generator=True):
        if e.get("type") != "searchResEntry":
            continue
        attrs = dict(e.get("attributes") or {})
        raw = (e.get("raw_attributes") or {}).get("objectGUID")
        if raw:
            attrs["objectGUID"] = raw          # binaire : jamais la version décodée
        out.append((e["dn"], attrs))
        if len(out) > MAX_USERS:
            raise DirectoryError(f"Plus de {MAX_USERS} entrées : restreignez la base de recherche ou le filtre.")
    return out


def _parents(conn, d):
    """Entrée (groupe ou personne) -> groupes qui la contiennent. Combine memberOf (Active Directory) et les
    membres déclarés par les groupes (member / uniqueMember : OpenLDAP, autres annuaires)."""
    parents = {}
    for dn, attrs in _search(conn, d.base_dn, GROUP_FILTER, ["memberOf", "member", "uniqueMember"]):
        g = dn.lower()
        parents.setdefault(g, set()).update(str(x).lower() for x in (attrs.get("memberOf") or []))
        for m in list(attrs.get("member") or []) + list(attrs.get("uniqueMember") or []):
            parents.setdefault(str(m).lower(), set()).add(g)
    return parents


def _closure(groups, parents):
    seen, todo = set(), [g.lower() for g in groups]
    while todo:
        g = todo.pop()
        if g in seen:
            continue
        seen.add(g)
        todo.extend(parents.get(g, ()))
    return seen


def role_for(groups, d, parents):
    eff = _closure(groups, parents)
    roles = {r for dn, r in mapping(d) if dn.lower() in eff}
    return next((r for r in ROLE_ORDER if r in roles), None)


def person(dn, attrs, d, parents):
    upn = _val(attrs, "userPrincipalName")
    mail = _val(attrs, "mail")
    login = _val(attrs, "sAMAccountName") or _val(attrs, "uid")
    name = _val(attrs, "displayName") or " ".join(x for x in (_val(attrs, "givenName"), _val(attrs, "sn")) if x) \
        or _val(attrs, "cn") or login or dn
    uac = _val(attrs, "userAccountControl")
    try:
        disabled = bool(int(uac) & 2) if uac is not None else False
    except (TypeError, ValueError):
        disabled = False
    email = str(mail or upn or "").strip().lower() or None
    return {"dn": dn, "guid": _guid(attrs, dn), "login": str(login)[:255] if login else None, "upn": upn,
            "email": email, "name": str(name)[:255], "title": (str(_val(attrs, "title"))[:255] if _val(attrs, "title") else None),
            "disabled": disabled,
            "role": role_for([str(x) for x in (attrs.get("memberOf") or [])] + list(parents.get(dn.lower(), ())), d, parents)}


def _flt(d):
    f = (d.user_filter or "").strip() or DEFAULT_FILTER
    return f if f.startswith("(") else f"({f})"


def read_people(d):
    conn = connect(d)
    try:
        parents = _parents(conn, d)
        people = [person(dn, a, d, parents) for dn, a in _search(conn, d.base_dn, _flt(d), ATTRS)]
    finally:
        _close(conn)
    return people


def test(d):
    """Liaison du compte de service et décompte : (utilisateurs lus, utilisateurs dans un groupe associé)."""
    if not mapping(d):
        raise DirectoryError("Associez au moins un groupe de l'annuaire à un rôle.")
    people = read_people(d)
    return len(people), sum(1 for p in people if p["role"] and not p["disabled"])


# --- Synchronisation -----------------------------------------------------------------------
def _local_rssi_left(excluding_id=None):
    return User.query.filter(User.auth_source == "local", User.role == Role.RSSI, User.is_active_flag.is_(True),
                             User.is_readonly.is_(False), User.id != (excluding_id or 0)).count()


def _apply(u, p, d):
    changes = {}
    for attr, val in (("name", p["name"]), ("job_title", p["title"]), ("role", p["role"]),
                      ("directory_login", p["login"]), ("directory_dn", p["dn"][:500]), ("directory_guid", p["guid"])):
        if val is not None and getattr(u, attr) != val:
            changes[attr] = val
    if p["email"] and p["email"] != u.email and not User.query.execution_options(all_tenants=True) \
            .filter(User.email == p["email"], User.id != u.id).first():
        changes["email"] = p["email"]
    return changes


LABELS = {"role": "rôle", "name": "nom", "job_title": "fonction", "email": "e-mail"}


def plan_and_apply(d, people, apply, complete=True):
    res = {"create": [], "update": [], "adopt": [], "same": 0, "deactivate": [], "reactivate": [], "conflict": [],
           "ignored": 0}
    now = datetime.utcnow()
    mine = {u.directory_guid: u for u in User.query.filter_by(auth_source="ldap").all() if u.directory_guid}
    by_email = {u.email: u for u in User.query.all()}
    seen = set()
    for p in people:
        if not p["role"] or p["disabled"]:
            res["ignored"] += 1
            continue
        if not p["email"]:
            res["conflict"].append(f"{p['name']} : ni e-mail ni UPN dans l'annuaire")
            continue
        seen.add(p["guid"])
        u = mine.get(p["guid"])
        adopted = False
        if u is None:
            u = by_email.get(p["email"])
            if u is not None:
                if u.auth_source == "ldap":
                    pass                                    # même personne, identifiant changé (rare)
                elif u.role == Role.RSSI:
                    res["conflict"].append(f"{u.email} : compte local RSSI conservé (accès de secours)")
                    continue
                else:
                    adopted = True
            elif User.query.execution_options(all_tenants=True).filter_by(email=p["email"]).first():
                res["conflict"].append(f"{p['email']} : adresse déjà utilisée dans une autre organisation")
                continue
        if u is None:
            res["create"].append(f"{p['name']} ({p['role'].label})")
            if apply:
                u = User(email=p["email"], name=p["name"], role=p["role"], job_title=p["title"], auth_source="ldap",
                         directory_guid=p["guid"], directory_login=p["login"], directory_dn=p["dn"][:500])
                u.set_password(_secrets.token_urlsafe(32))     # inutilisable : la connexion passe par l'annuaire
                u.must_change_password = False
                db.session.add(u)
            continue
        changes = _apply(u, p, d)
        if not u.is_active_flag and u.directory_disabled_at:
            res["reactivate"].append(u.name)
            if apply:
                u.is_active_flag, u.directory_disabled_at = True, None
        if adopted:
            res["adopt"].append(f"{u.name} ({p['role'].label})")
        elif any(k in changes for k in LABELS):
            res["update"].append(f"{u.name} : " + ", ".join(LABELS[k] for k in changes if k in LABELS))
        else:
            res["same"] += 1
        if apply:
            for k, v in changes.items():
                setattr(u, k, v)
            if adopted:
                u.auth_source, u.must_change_password = "ldap", False
                u.set_password(_secrets.token_urlsafe(32))
    if complete and d.deactivate_missing:
        for guid, u in mine.items():
            if guid not in seen and u.is_active_flag:
                res["deactivate"].append(u.name)
                if apply:
                    u.is_active_flag, u.directory_disabled_at = False, now
    return res


def summary(res):
    parts = [f"{len(res['create'])} créé(s)", f"{len(res['update'])} mis à jour", f"{len(res['adopt'])} rattaché(s)",
             f"{res['same']} inchangé(s)", f"{len(res['deactivate'])} désactivé(s)"]
    if res["reactivate"]:
        parts.append(f"{len(res['reactivate'])} réactivé(s)")
    if res["conflict"]:
        parts.append(f"{len(res['conflict'])} non traité(s)")
    return ", ".join(parts)


def _record(d, status, text_):
    d.last_sync_at, d.last_status, d.last_summary = datetime.utcnow(), status, text_[:500]


def sync(d, apply):
    from app.services.audit_trail import log_event
    did = d.id
    try:
        if not mapping(d):
            raise DirectoryError("Associez au moins un groupe de l'annuaire à un rôle.")
        people = read_people(d)
        if not any(p["role"] and not p["disabled"] for p in people):
            raise DirectoryError("Aucun membre actif dans les groupes associés : rien n'a été modifié "
                                 "(vérifiez la base de recherche, le filtre et les groupes).")
        res = plan_and_apply(d, people, apply)
    except DirectoryError as e:
        db.session.rollback()
        if apply:
            _record(db.session.get(Directory, did), "erreur", str(e))
            db.session.commit()
        raise
    if apply:
        text_ = summary(res)
        _record(d, "ok", text_)
        log_event("settings", f"Synchronisation de l'annuaire : {text_}")
        db.session.commit()
    else:
        db.session.rollback()
    return res


def run_scheduled(log=print, org_slug=None):
    """Annuaires en synchronisation automatique de toutes les organisations (flask sync-directory)."""
    from app.services.tenancy import tenant_scope
    q = Organization.query.filter_by(is_active=True)
    if org_slug:
        q = q.filter_by(slug=org_slug)
    stats = {"ok": 0, "erreur": 0}
    from app.services import kaizen
    for org in q.all():
        if not kaizen.org_entitled("integra.directory", org):
            log(f"{org.slug} : annuaire non inclus dans l'abonnement Kaizen, ignoré")
            continue
        with tenant_scope(org.id):
            d = Directory.query.filter_by(auto=True).first()
            if d is None:
                continue
            try:
                log(f"{org.slug} : {summary(sync(d, apply=True))}")
                stats["ok"] += 1
            except DirectoryError as e:
                stats["erreur"] += 1
                log(f"{org.slug} : ERREUR {e}")
    return stats


# --- Authentification ----------------------------------------------------------------------
def verify(user, password):
    """Mot de passe de l'annuaire d'un compte déjà connecté (confirmation d'une action sensible)."""
    from app.services.tenancy import tenant_scope
    if not password or not user.directory_dn:
        return False
    with tenant_scope(user.organization_id):
        d = Directory.query.filter_by(enabled=True).first()
        if d is None:
            return False
        try:
            conn = connect(d, user.directory_dn, password)
        except DirectoryError:
            return False
        if conn is None:
            return False
        _close(conn)
        return True


def _org_for(identifier):
    """Organisation dont l'annuaire couvre cet identifiant (compte existant, sinon suffixe de domaine)."""
    u = User.query.execution_options(all_tenants=True).filter_by(email=identifier).first()
    if u is not None and u.auth_source == "ldap":
        return u.organization_id
    if "@" not in identifier:
        return None
    suffix = identifier.rsplit("@", 1)[1]
    for d in Directory.query.execution_options(all_tenants=True).filter_by(enabled=True).all():
        if suffix in d.domain_list():
            return d.organization_id
    return None


def authenticate(identifier, password):
    """(utilisateur, message). Utilisateur None : refus (message éventuel à afficher) ; ne lève pas."""
    from ldap3.utils.conv import escape_filter_chars
    from app.services.tenancy import tenant_scope
    identifier = (identifier or "").strip().lower()
    if not identifier or not password:
        return None, None
    org_id = _org_for(identifier)
    if org_id is None:
        return None, None
    with tenant_scope(org_id):
        d = Directory.query.filter_by(enabled=True).first()
        if d is None:
            return None, None
        try:
            conn = connect(d)
            try:
                x = escape_filter_chars(identifier)
                local = escape_filter_chars(identifier.split("@")[0])
                flt = f"(&{_flt(d)}(|(userPrincipalName={x})(mail={x})(sAMAccountName={local})(uid={local})))"
                found = _search(conn, d.base_dn, flt, ATTRS)
                if len(found) != 1:
                    return None, None
                dn, attrs = found[0]
                p = person(dn, attrs, d, _parents(conn, d))
            finally:
                _close(conn)
            user_conn = connect(d, dn, password)
            if user_conn is None:
                return None, None
            _close(user_conn)
        except DirectoryError as e:
            current_app.logger.warning("Annuaire (org %s) : %s", org_id, e)
            return None, "Annuaire de l'entreprise injoignable : réessayez plus tard ou utilisez un compte local."
        if p["disabled"]:
            return None, "Compte désactivé dans l'annuaire de l'entreprise."
        if not p["role"]:
            return None, "Votre compte n'appartient à aucun groupe autorisé à utiliser Integra."
        p["email"] = p["email"] or identifier
        u = User.query.filter_by(auth_source="ldap", directory_guid=p["guid"]).first() or \
            User.query.filter_by(email=p["email"]).first()
        if u is not None and u.auth_source != "ldap":
            if u.role == Role.RSSI:
                return None, None                 # compte local RSSI : mot de passe local seulement
            u.auth_source = "ldap"                # rattachement d'un compte local existant
        if u is None:
            if not d.auto_create:
                return None, "Compte inconnu d'Integra : demandez au RSSI de lancer la synchronisation de l'annuaire."
            if User.query.execution_options(all_tenants=True).filter_by(email=p["email"]).first():
                return None, None
            u = User(email=p["email"], name=p["name"], role=p["role"], job_title=p["title"], auth_source="ldap")
            u.set_password(_secrets.token_urlsafe(32))
            u.must_change_password = False
            db.session.add(u)
        for k, v in _apply(u, p, d).items():
            setattr(u, k, v)
        u.must_change_password = False
        if u.directory_disabled_at:
            u.is_active_flag, u.directory_disabled_at = True, None
        db.session.commit()
        return u, None
