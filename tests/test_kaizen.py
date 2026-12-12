"""Plateforme Kaizen (3.31) : connexion Kaizen ID, contrôle par requête, rôles, modules, jetons d'API, modes."""
import html
import time
from datetime import datetime, timedelta

import pytest
from conftest import (ORG2_UUID, ORG_UUID, SUB, Platform, decision, kaizen_session, local_session, make_org,
                      make_user, snapshot)
from kaizen_auth import LoginDenied

DASH = "/tableau-de-bord"


def page(r):
    return html.unescape(r.get_data(as_text=True))


def claims(sub=SUB, email="alice@acme.tn", verified=True, **kw):
    c = {"sub": sub, "email": email, "email_verified": verified, "name": "Alice Martin"}
    c.update(kw)
    return c


def resolve(app, c, d):
    from app.services import kaizen
    with app.test_request_context("/auth/oidc/callback"):
        u = kaizen._resolve_user(c, d)
        return u.id, u.email, u.role.value, u.idp_subject, u.auth_source


def user(app, uid):
    from app.extensions import db
    from app.models import User
    with app.app_context():
        u = db.session.get(User, uid)
        return u.role.value, u.idp_subject, u.is_superadmin


def activity(app, needle):
    from app.models import ActivityLog
    with app.app_context():
        return [a.summary for a in ActivityLog.query.execution_options(all_tenants=True).all() if needle in (a.summary or "")]


# ------------------------------------------------------------------ correspondance des comptes
def test_existing_user_linked_by_verified_email(app):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="CONTRIBUTEUR")
    got = resolve(app, claims(), decision(tenant=org))
    assert got == (uid, "alice@acme.tn", "CONTRIBUTEUR", SUB, "local")
    assert activity(app, "relié à Kaizen ID")
    assert resolve(app, claims(email="changed@acme.tn"), decision(tenant=org))[0] == uid   # ensuite : par sub


def test_email_in_another_org_refused(app):
    make_org(app, "other", platform_org_id=ORG2_UUID)
    other_id = 1
    make_user(app, other_id, "alice@acme.tn")
    org = make_org(app)
    with pytest.raises(LoginDenied) as e:
        resolve(app, claims(), decision(tenant=org))
    assert e.value.code == "user.email_conflict"


def test_unverified_email_refused(app):
    org = make_org(app)
    make_user(app, org, "alice@acme.tn")
    with pytest.raises(LoginDenied) as e:
        resolve(app, claims(verified=False), decision(tenant=org))
    assert e.value.code == "user.email_unverified"


def test_account_linked_to_other_identity_refused(app):
    org = make_org(app)
    make_user(app, org, "alice@acme.tn", idp_subject="someone-else")
    with pytest.raises(LoginDenied) as e:
        resolve(app, claims(), decision(tenant=org))
    assert e.value.code == "user.identity_conflict"


def test_first_login_creates_account_with_nexus_role(app):
    org = make_org(app)
    uid, email, role, sub, source = resolve(app, claims(email="NEW@acme.tn"), decision(tenant=org, role="AUDITEUR"))
    assert (email, role, sub, source) == ("new@acme.tn", "AUDITEUR", SUB, "kaizen")
    from app.extensions import db
    from app.models import User
    with app.app_context():
        assert not db.session.get(User, uid).check_password("")       # aucun mot de passe connu
    assert activity(app, "première connexion Kaizen ID")


def test_first_login_without_role_refused(app):
    org = make_org(app)
    with pytest.raises(LoginDenied) as e:
        resolve(app, claims(), decision(tenant=org, role=None))
    assert e.value.code == "product_role.none"


def test_first_login_over_user_limit_refused(app):
    org = make_org(app)
    make_user(app, org, "a@acme.tn")
    make_user(app, org, "b@acme.tn")
    with pytest.raises(LoginDenied) as e:
        resolve(app, claims(), decision(tenant=org, limits={"integra.max_users": 2}))
    assert e.value.code == "user.limit_reached"


@pytest.mark.parametrize("platform_org,tenant", [(ORG2_UUID, 1), (ORG_UUID, 999), (ORG_UUID, None)])
def test_tenant_must_be_linked_both_ways(app, platform_org, tenant):
    make_org(app, platform_org_id=platform_org)
    with pytest.raises(LoginDenied) as e:
        resolve(app, claims(), decision(tenant=tenant))
    assert e.value.code == "product_tenant.unlinked"


def test_disabled_org_and_user_refused(app):
    org = make_org(app, active=False)
    with pytest.raises(LoginDenied) as e:
        resolve(app, claims(), decision(tenant=org))
    assert e.value.code == "org.disabled"
    org2 = make_org(app, "beta", platform_org_id=ORG2_UUID)
    make_user(app, org2, "alice@beta.tn", is_active_flag=False)
    with pytest.raises(LoginDenied) as e:
        resolve(app, claims(email="alice@beta.tn"), decision(tenant=org2, org=ORG2_UUID))
    assert e.value.code == "user.disabled"


# ------------------------------------------------------------------ rôles
def test_role_from_nexus_applied_and_audited(app):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="LECTEUR", is_superadmin=False)
    resolve(app, claims(), decision(tenant=org, role="RSSI"))
    assert user(app, uid) == ("RSSI", SUB, False)
    assert ("role.changed", ORG_UUID, SUB, {"from": "LECTEUR", "to": "RSSI", "source": "nexus"}) in app.audit_sent


def test_role_sync_log_only(app, monkeypatch):
    monkeypatch.setenv("KZ_ROLE_SYNC", "log")
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="LECTEUR")
    resolve(app, claims(), decision(tenant=org, role="RSSI"))
    assert user(app, uid)[0] == "LECTEUR"


def test_directory_account_role_untouched_and_superadmin_never_from_token(app):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="LECTEUR", auth_source="ldap", is_superadmin=True)
    resolve(app, claims(), decision(tenant=org, role="RSSI"))
    assert user(app, uid) == ("LECTEUR", SUB, True)
    org2 = make_org(app, "beta", platform_org_id=ORG2_UUID)
    uid2 = make_user(app, org2, "bob@beta.tn", role="LECTEUR")
    resolve(app, claims(sub="s2", email="bob@beta.tn"), decision(tenant=org2, org=ORG2_UUID, sub="s2", role="RSSI"))
    assert user(app, uid2)[2] is False


# ------------------------------------------------------------------ contrôle à chaque requête
def test_kaizen_session_entitled(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="CONTRIBUTEUR", idp_subject=SUB, must_change_password=True)
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=org)
    c = app.test_client()
    kaizen_session(c, uid, tenant=org)
    r = c.get(DASH)
    assert r.status_code == 200 and platform.checks == 1      # pas de changement de mot de passe imposé


def test_kaizen_session_denied_when_not_entitled(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", idp_subject=SUB)
    platform.decisions[(SUB, ORG_UUID)] = decision(entitled=False, reason="subscription.expired")
    c = app.test_client()
    kaizen_session(c, uid, tenant=org)
    r = c.get(DASH)
    assert r.status_code == 403 and "expiré" in r.get_data(as_text=True)
    with c.session_transaction() as s:
        assert "_user_id" not in s and "kz_sub" not in s


def test_kaizen_session_tenant_mismatch(app, platform):
    org = make_org(app)
    make_org(app, "beta", platform_org_id=ORG2_UUID)
    uid = make_user(app, org, "alice@acme.tn", idp_subject=SUB)
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=2)
    c = app.test_client()
    kaizen_session(c, uid, tenant=2)
    assert c.get(DASH).status_code == 403


def test_org_suspension_revokes_open_sessions(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", idp_subject=SUB)
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=org)
    c = app.test_client()
    kaizen_session(c, uid, tenant=org, login_at=time.time() - 5)
    assert c.get(DASH).status_code == 200
    with app.app_context():
        app.extensions["kaizen_auth"].kill_sessions(org=ORG_UUID)     # ce que fait le webhook org.suspended
    r = c.get(DASH)
    assert r.status_code == 401
    from app.extensions import db
    from sqlalchemy import text
    with app.app_context():      # révocation partagée entre processus : en base
        assert db.session.execute(text("SELECT count(*) FROM kz_kv WHERE k LIKE 'rev:org:%'")).scalar() == 1


def test_read_only_subscription_blocks_writes(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="RSSI", idp_subject=SUB)
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=org, role="RSSI", read_only=True)
    c = app.test_client()
    kaizen_session(c, uid, tenant=org)
    assert c.get(DASH).status_code == 200
    assert c.post("/admin/utilisateurs/creer", data={"email": "x@acme.tn", "name": "X"}).status_code == 403


def test_role_change_applied_on_next_request(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="RSSI", idp_subject=SUB)
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=org, role="LECTEUR")
    c = app.test_client()
    kaizen_session(c, uid, tenant=org)
    c.get(DASH)
    assert user(app, uid)[0] == "LECTEUR"


# ------------------------------------------------------------------ sessions et connexion locales
def test_local_session_unchanged_in_hybrid(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn")
    c = app.test_client()
    local_session(c, uid)
    assert c.get(DASH).status_code == 200 and platform.checks == 0


def test_local_session_closed_for_oidc_org_except_breakglass(make_app):
    app = make_app(oidc_orgs="acme", breakglass="secours@acme.tn")
    Platform(app)
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn")
    bg = make_user(app, org, "secours@acme.tn", totp=True)
    c = app.test_client()
    local_session(c, uid)
    r = c.get(DASH)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    c2 = app.test_client()
    local_session(c2, bg)
    assert c2.get(DASH).status_code == 200


def test_local_login_rules(make_app):
    app = make_app(oidc_orgs="acme", breakglass="secours@acme.tn,nototp@acme.tn")
    org = make_org(app)
    org2 = make_org(app, "beta", platform_org_id=ORG2_UUID)
    make_user(app, org, "alice@acme.tn")
    make_user(app, org, "secours@acme.tn", totp=True)
    make_user(app, org, "nototp@acme.tn")
    make_user(app, org2, "bob@beta.tn")
    pw = "Motdepasse-tres-long-1"
    c = app.test_client()
    r = c.post("/login", data={"email": "alice@acme.tn", "password": pw})
    assert r.status_code == 200 and "Kaizen ID" in r.get_data(as_text=True)
    r = c.post("/login", data={"email": "nototp@acme.tn", "password": pw})
    assert "double authentification" in r.get_data(as_text=True)
    r = c.post("/login", data={"email": "secours@acme.tn", "password": pw})
    assert r.status_code == 302 and "/login/verification" in r.headers["Location"]
    r = app.test_client().post("/login", data={"email": "bob@beta.tn", "password": pw})   # org en hybride
    assert r.status_code == 302 and DASH in r.headers["Location"]


def test_breakglass_login_reported_to_platform(make_app):
    app = make_app(mode="oidc", breakglass="secours@acme.tn")
    org = make_org(app)
    uid = make_user(app, org, "secours@acme.tn", totp=True)
    from app.blueprints.auth import _complete_login
    from app.extensions import db
    from app.models import User
    with app.test_request_context("/login/verification"):
        _complete_login(db.session.get(User, uid), False, None, "mot de passe + code TOTP")
    assert [a[0] for a in app.audit_sent] == ["breakglass.used"]


def test_global_oidc_unknown_email_refused(make_app):
    app = make_app(mode="oidc")
    r = app.test_client().post("/login", data={"email": "nobody@x.tn", "password": "x"})
    assert "Kaizen ID" in r.get_data(as_text=True)


def test_rollback_to_local_closes_kaizen_sessions(make_app):
    app = make_app(mode="local")
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", idp_subject=SUB)
    c = app.test_client()
    kaizen_session(c, uid, tenant=org)
    r = c.get(DASH)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    local_session(c, uid)
    assert c.get(DASH).status_code == 200


def test_local_mode_routes_404_and_no_button(make_app):
    app = make_app(mode="local")
    c = app.test_client()
    assert c.get("/auth/oidc/login").status_code == 404 and c.post("/kz/webhooks").status_code == 404
    assert "Kaizen ID" not in c.get("/login").get_data(as_text=True)


def test_hybrid_login_page_and_webhook_endpoint(app):
    c = app.test_client()
    assert "Se connecter avec Kaizen ID" in c.get("/login").get_data(as_text=True)
    assert c.post("/kz/webhooks", data="x", content_type="application/jwt").status_code in (400, 401)


# ------------------------------------------------------------------ modules de l'abonnement
def test_framework_activation_follows_subscription(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="RSSI", idp_subject=SUB)
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=org, role="RSSI",
                                                  features=("integra.iso27001", "integra.iso22301"))
    c = app.test_client()
    kaizen_session(c, uid, tenant=org)
    r = c.post("/admin/referentiels", data={"code": "ISO9001", "action": "enable"}, follow_redirects=True)
    assert "pas incluse dans l'abonnement" in page(r)
    c.post("/admin/referentiels", data={"code": "ISO22301", "action": "enable"})
    from app.services import frameworks
    from app.services.tenancy import tenant_scope
    with app.app_context(), tenant_scope(org):
        assert {f.code for f in frameworks.active()} >= {"ISO27001", "ISO22301"}
        assert not frameworks.is_enabled("ISO9001")


def test_banner_for_active_framework_not_in_subscription(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="RSSI", idp_subject=SUB)
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=org, role="RSSI", features=())
    c = app.test_client()
    kaizen_session(c, uid, tenant=org)
    assert "Non inclus dans l'abonnement" in page(c.get(DASH))


def test_connectors_gate(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="RSSI", idp_subject=SUB)
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=org, role="RSSI")
    c = app.test_client()
    kaizen_session(c, uid, tenant=org)
    assert c.get("/admin/connecteurs/").status_code == 403
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=org, role="RSSI", features=("integra.connectors",))
    app.extensions["kaizen_auth"].client.access.invalidate()
    assert c.get("/admin/connecteurs/").status_code == 200
    local = make_user(app, org, "bob@acme.tn", role="RSSI")
    c2 = app.test_client()
    local_session(c2, local)
    assert c2.get("/admin/connecteurs/").status_code == 200          # session locale en hybride : inchangé


def test_user_limit_on_admin_creation(app, platform):
    org = make_org(app)
    uid = make_user(app, org, "alice@acme.tn", role="RSSI", idp_subject=SUB)
    platform.decisions[(SUB, ORG_UUID)] = decision(tenant=org, role="RSSI", limits={"integra.max_users": 1})
    c = app.test_client()
    kaizen_session(c, uid, tenant=org)
    r = c.post("/admin/utilisateurs/creer", data={"email": "x@acme.tn", "name": "X"}, follow_redirects=True)
    assert "Limite de l'abonnement atteinte (1" in page(r)


def _token(app, org):
    from app.extensions import db
    from app.models.api_token import ApiToken, hash_token, new_token
    from app.services.tenancy import tenant_scope
    raw = new_token()
    with app.app_context(), tenant_scope(org):
        db.session.add(ApiToken(name="t", token_prefix=raw[:12], token_hash=hash_token(raw), scopes="actifs:lecture",
                                expires_at=datetime.utcnow() + timedelta(days=1)))
        db.session.commit()
    return raw


def test_api_token_follows_subscription_only_for_oidc_orgs(make_app):
    app = make_app(oidc_orgs="acme")
    platform = Platform(app)
    org = make_org(app)
    org2 = make_org(app, "beta", platform_org_id=ORG2_UUID)
    raw, raw2 = _token(app, org), _token(app, org2)
    c = app.test_client()
    h = {"Authorization": "Bearer " + raw}
    r = c.get("/api/v1/actifs", headers=h)
    assert r.status_code == 403 and r.get_json()["erreur"]["code"] == "abonnement"          # aucun instantané : refus
    platform.snapshots[ORG_UUID] = snapshot(tenant=org, features=("integra.api",))
    assert c.get("/api/v1/actifs", headers=h).status_code == 200
    platform.snapshots[ORG_UUID] = snapshot(tenant=org, features=("integra.api",), org_status="suspended")
    assert c.get("/api/v1/actifs", headers=h).status_code == 403
    platform.snapshots[ORG_UUID] = snapshot(tenant=org2, features=("integra.api",))   # instantané d'un autre tenant
    assert c.get("/api/v1/actifs", headers=h).status_code == 403
    assert c.get("/api/v1/actifs", headers={"Authorization": "Bearer " + raw2}).status_code == 200   # hybride


def test_scheduled_sync_skips_oidc_org_without_feature(make_app):
    app = make_app(oidc_orgs="acme")
    platform = Platform(app)
    make_org(app)
    from app.services import connectors, directory
    out = []
    with app.app_context():
        connectors.run_scheduled(log=out.append)
        directory.run_scheduled(log=out.append)
    assert any("connecteurs non inclus" in o for o in out) and any("annuaire non inclus" in o for o in out)
    platform.snapshots[ORG_UUID] = snapshot(tenant=1, features=("integra.connectors", "integra.directory"))
    out.clear()
    with app.app_context():
        connectors.run_scheduled(log=out.append)
        directory.run_scheduled(log=out.append)
    assert not any("non inclus" in o for o in out)


# ------------------------------------------------------------------ commandes
def test_cli_link_unlink(app):
    from app.extensions import db
    from app.models import Organization
    with app.app_context():
        org = Organization(name="Gamma", slug="gamma")
        db.session.add(org)
        db.session.commit()
    run = app.test_cli_runner()
    assert run.invoke(args=["kaizen", "link-org", "gamma", "not-a-uuid"]).exit_code != 0
    r = run.invoke(args=["kaizen", "link-org", "gamma", ORG_UUID.upper()])
    assert r.exit_code == 0 and "product_tenant_id = 1" in r.output
    make_org(app, "delta", platform_org_id=None)
    r = run.invoke(args=["kaizen", "link-org", "delta", ORG_UUID])
    assert r.exit_code != 0 and "déjà reliée" in r.output
    assert ORG_UUID in run.invoke(args=["kaizen", "links"]).output
    assert run.invoke(args=["kaizen", "unlink-org", "gamma"]).exit_code == 0
    with app.app_context():
        assert Organization.query.filter_by(slug="gamma").one().platform_org_id is None


def test_upgrade_db_is_idempotent_and_additive(app):
    from app.extensions import db
    from sqlalchemy import text
    run = app.test_cli_runner()
    for _ in range(2):
        r = run.invoke(args=["upgrade-db"])
        assert r.exit_code == 0, r.output
    with app.app_context():
        cols = {(t, c) for t, c in db.session.execute(text(
            "SELECT table_name, column_name FROM information_schema.columns WHERE (table_name, column_name) IN "
            "(('users','idp_subject'), ('organizations','platform_org_id'), ('kz_kv','exp'))"))}
        assert len(cols) == 3
