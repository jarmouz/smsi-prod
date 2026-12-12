"""CR-PLATFORM-2 (3.32) : création d'organisation demandée par Nexus (tenant.provision) et lien poussé par Nexus
(product_tenant.linked). Aucun appel réseau : l'appel :complete à Nexus est simulé."""
import uuid

import httpx
import pytest

from conftest import ORG2_UUID, ORG_UUID, decision, make_org

REQ = "0b7c6f3e-1111-4222-8333-444455556666"


def event(type_, org=ORG_UUID, tenant=None, **data):
    from kaizen_auth.webhooks import WebhookEvent
    return WebhookEvent(id=uuid.uuid4().hex, type=type_, org=org, product_tenant_id=tenant, data=data, issued_at=0)


def provision(org=ORG_UUID, name="Globex Industries", slug="globex", request=REQ, **extra):
    return event("tenant.provision", org=org, request=request, product="integra", name=name, slug=slug,
                 locale="fr", **extra)


class Nexus:
    """Réponses simulées de POST /v1/provisioning-requests/{id}:complete."""

    def __init__(self, app, status=200):
        self.calls, self.status = [], status
        plat = app.extensions["kaizen_auth"].client.platform

        def request(method, path, **kw):
            self.calls.append((method, path, kw.get("json")))
            if isinstance(self.status, Exception):
                raise self.status
            return httpx.Response(self.status, json={})
        plat.request = request


def dispatch(app, ev):
    from app.services import kaizen
    with app.test_request_context("/kz/webhooks", method="POST"):
        kaizen._on_event(ev)


def orgs(app):
    from app.models import Organization
    with app.app_context():
        return [(o.id, o.slug, o.name, o.platform_org_id) for o in Organization.query.order_by(Organization.id)]


def test_provision_creates_org_links_and_completes(app):
    nx = Nexus(app)
    dispatch(app, provision())
    [(oid, slug, name, pid)] = orgs(app)
    assert (slug, name, pid) == ("globex", "Globex Industries", ORG_UUID)
    assert nx.calls == [("POST", f"/v1/provisioning-requests/{REQ}:complete", {"product_tenant_id": str(oid)})]
    from app.models import Control, User
    from app.services.tenancy import tenant_scope
    with app.app_context(), tenant_scope(oid):
        assert Control.query.count() > 0                                       # ISO 27001 activée comme à l'écran
        assert User.query.execution_options(all_tenants=True).filter_by(organization_id=oid).count() == 0


def test_provision_is_idempotent(app):
    nx = Nexus(app)
    dispatch(app, provision())
    dispatch(app, provision())                                                 # nouvel envoi du même événement
    assert len(orgs(app)) == 1
    assert [c[2] for c in nx.calls] == [{"product_tenant_id": str(orgs(app)[0][0])}] * 2


def test_provision_slug_collision(app):
    Nexus(app)
    make_org(app, slug="globex", platform_org_id=None)
    dispatch(app, provision(org=ORG2_UUID))
    assert [(s, p) for _, s, _, p in orgs(app)] == [("globex", None), ("globex-2", ORG2_UUID)]


def test_provision_other_instance_ignored(app):
    nx = Nexus(app)
    dispatch(app, provision(instance="ims"))                                   # l'application de test est smsi
    assert orgs(app) == [] and nx.calls == []
    dispatch(app, provision(instance="smsi"))
    assert len(orgs(app)) == 1


def test_provision_complete_failure_raises_and_retry_reuses(app):
    nx = Nexus(app, status=503)
    with pytest.raises(RuntimeError):
        dispatch(app, provision())
    assert len(orgs(app)) == 1                                                  # créée, liée, pas encore déclarée
    nx.status = httpx.ConnectError("down")
    with pytest.raises(httpx.ConnectError):
        dispatch(app, provision())
    nx.status = 200
    dispatch(app, provision())
    assert len(orgs(app)) == 1 and len(nx.calls) == 3


def test_provision_conflict_409_not_retried(app):
    Nexus(app, status=409)
    dispatch(app, provision())                                                  # journalisé, pas d'exception
    assert len(orgs(app)) == 1


def test_provision_malformed_ignored(app):
    nx = Nexus(app)
    dispatch(app, provision(request="not-a-uuid"))
    dispatch(app, provision(org="nope"))
    dispatch(app, provision(name="", slug=""))
    assert orgs(app) == [] and nx.calls == []


def test_provision_does_nothing_in_local_mode(make_app):
    app = make_app(mode="local")
    nx = Nexus(app)
    dispatch(app, provision())
    assert orgs(app) == [] and nx.calls == []


def test_first_kaizen_login_in_provisioned_org_creates_user(app):
    Nexus(app)
    dispatch(app, provision())
    oid = orgs(app)[0][0]
    from app.services import kaizen
    claims = {"sub": "kc-new", "email": "new@globex.test", "email_verified": True, "name": "New Person"}
    with app.test_request_context("/auth/oidc/callback"):
        u = kaizen._resolve_user(claims, decision(role="RSSI", tenant=oid, sub="kc-new"))
        assert (u.email, u.role.value, u.organization_id, u.auth_source) == ("new@globex.test", "RSSI", oid, "kaizen")


@pytest.mark.parametrize("case", ["empty", "same", "other", "unknown", "nexus_taken", "other_instance"])
def test_linked_event(app, case):
    oid = make_org(app, slug="acme", platform_org_id={"empty": None, "same": ORG_UUID, "other": ORG2_UUID,
                                                      "unknown": None, "nexus_taken": None,
                                                      "other_instance": None}[case])
    if case == "nexus_taken":
        make_org(app, slug="taken", platform_org_id=ORG_UUID)
    tenant = "9999" if case == "unknown" else str(oid)
    extra = {"instance": "ims"} if case == "other_instance" else {"instance": "smsi"}
    dispatch(app, event("product_tenant.linked", org=ORG_UUID, tenant=tenant, product="integra", **extra))
    pid = {s: p for _, s, _, p in orgs(app)}["acme"]
    expected = {"empty": ORG_UUID, "same": ORG_UUID, "other": ORG2_UUID, "unknown": None, "nexus_taken": None,
                "other_instance": None}[case]
    assert pid == expected


def test_linked_event_malformed_tenant_ignored(app):
    make_org(app, slug="acme", platform_org_id=None)
    dispatch(app, event("product_tenant.linked", org=ORG_UUID, tenant="abc", product="integra"))
    dispatch(app, event("product_tenant.linked", org=ORG_UUID, tenant=None, product="integra"))
    assert orgs(app)[0][3] is None
