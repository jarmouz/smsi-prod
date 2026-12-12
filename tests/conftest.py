"""Tests de l'intégration à la plateforme Kaizen (3.31). Base PostgreSQL réelle (DATABASE_URL), aucun appel réseau :
les décisions d'accès et les instantanés d'abonnement sont fournis par les tests."""
import os
import time
import uuid

import pytest
from sqlalchemy import text

ORG_UUID = "6f1c2a8e-0000-4000-8000-00000000a001"
ORG2_UUID = "6f1c2a8e-0000-4000-8000-00000000a002"
SUB = "kc-sub-0001"


def _secret(tmp, name):
    p = tmp / name
    p.write_text("s3cret-" + name)
    p.chmod(0o600)
    return str(p)


@pytest.fixture(scope="session")
def secrets_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("kz")


@pytest.fixture
def make_app(monkeypatch, secrets_dir):
    """make_app(mode="hybrid", oidc_orgs="", breakglass="") -> application de test, base vidée."""
    from app import create_app
    from app.config import Config

    def factory(mode="hybrid", oidc_orgs="", breakglass=""):
        env = {"KZ_AUTH_MODE": mode, "KZ_ISSUER": "https://id.test/realms/kaizen", "KZ_CLIENT_ID": "integra",
               "KZ_CLIENT_SECRET_FILE": _secret(secrets_dir, "rp"),
               "KZ_PLATFORM_API_URL": "https://platform.test", "KZ_PLATFORM_CLIENT_ID": "svc-integra",
               "KZ_PLATFORM_CLIENT_SECRET_FILE": _secret(secrets_dir, "svc"), "KZ_PRODUCT_ID": "integra",
               "KZ_PRODUCT_INSTANCE": "smsi", "KZ_OIDC_ORGS": oidc_orgs, "KZ_BREAKGLASS_EMAILS": breakglass}
        for k, v in env.items():
            monkeypatch.setenv(k, v)

        class TestConfig(Config):
            TESTING = True
            WTF_CSRF_ENABLED = False
            SECRET_KEY = "test"
            KZ_CLIENT_KW = {"audit_background": False}

        app = create_app(TestConfig)
        with app.app_context():
            from app.extensions import db
            db.create_all()
            db.session.execute(text("TRUNCATE organizations, kz_kv, settings RESTART IDENTITY CASCADE"))
            db.session.commit()
            from app.services import frameworks
            frameworks.sync_catalogues()
            db.session.commit()
        app.audit_sent = []
        kz = app.extensions["kaizen_auth"]
        kz.client.audit.emit = lambda action, org, sub=None, **kw: app.audit_sent.append((action, org, sub,
                                                                                            kw.get("data")))
        return app

    return factory


@pytest.fixture
def app(make_app):
    return make_app()


def decision(entitled=True, role="CONTRIBUTEUR", tenant=1, org=ORG_UUID, sub=SUB, features=("integra.iso27001",),
             limits=None, reason=None, read_only=False):
    from kaizen_auth import AccessDecision
    return AccessDecision(entitled=entitled, reason=None if entitled else (reason or "membership.none"), sub=sub,
                          org=org, product="integra", instance="smsi", product_role=role if entitled else None,
                          features=tuple(features) if entitled else (), limits=dict(limits or {}),
                          product_tenant_id=str(tenant) if tenant is not None else None, read_only=read_only,
                          fetched_at=time.time())


class Platform:
    """Réponses de la plateforme pour l'application de test (décisions par (sub, org), instantanés par org)."""

    def __init__(self, app):
        self.decisions, self.snapshots, self.checks = {}, {}, 0
        acc = app.extensions["kaizen_auth"].client.access

        def check(sub, org, fresh=False):
            self.checks += 1
            return self.decisions.get((sub, org)) or decision(entitled=False, sub=sub, org=org)
        acc.check = check
        acc.org_entitlement = lambda org, max_age=300.0: self.snapshots.get(org)


@pytest.fixture
def platform(app):
    return Platform(app)


def snapshot(org=ORG_UUID, tenant=1, features=("integra.iso27001",), limits=None, status="active",
             org_status="active"):
    from kaizen_entitlements import Entitlement
    return Entitlement(org=org, product="integra", instance="smsi", product_tenant=str(tenant), status=status,
                       read_only=False, features=list(features), limits=dict(limits or {}), members=None, version=1,
                       expires_at=int(time.time()) + 86400, raw={"org_status": org_status})


def make_org(app, slug="acme", platform_org_id=ORG_UUID, active=True):
    from app.extensions import db
    from app.services.organizations import create_organization
    with app.app_context():
        org, _ = create_organization(slug.capitalize(), slug=slug)
        org.platform_org_id = platform_org_id
        org.is_active = active
        db.session.commit()
        return org.id


def make_user(app, org_id, email, role="RSSI", idp_subject=None, password="Motdepasse-tres-long-1", totp=False,
              **kw):
    from app.extensions import db
    from app.models import Role, User
    from app.services.tenancy import tenant_scope
    with app.app_context(), tenant_scope(org_id):
        u = User(email=email, name=email.split("@")[0], role=Role(role), idp_subject=idp_subject, **kw)
        u.set_password(password)
        if totp:
            u.totp_secret = "JBSWY3DPEHPK3PXP"
        db.session.add(u)
        db.session.commit()
        return u.id


def kaizen_session(client, user_id, sub=SUB, org=ORG_UUID, tenant=1, login_at=None):
    with client.session_transaction() as s:
        s.update({"_user_id": str(user_id), "_fresh": True, "kz_sub": sub, "kz_org": org, "kz_tenant": str(tenant),
                  "kz_login_at": login_at or time.time(), "kz_sid": "sid-" + uuid.uuid4().hex[:8],
                  "last_seen": int(time.time())})


def local_session(client, user_id):
    with client.session_transaction() as s:
        s.update({"_user_id": str(user_id), "_fresh": True, "last_seen": int(time.time())})
