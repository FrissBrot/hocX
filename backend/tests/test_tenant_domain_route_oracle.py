"""Nachtlauf 2026-11-29, Verdacht 1 (hocX 1.9.1): Domain-Routen ohne Existenz-Orakel.

`/tenants/{tenant_id}/domains/{domain_id}[/verify]` löste `domain_id` ohne Mandant auf:
unbekannte ID → 404 «Tenant or domain not found», fremde → 404 mit Code `domain_not_found`.
`/tenants/{tenant_id}/…` unterschied unbekannte (404) von fremden Mandanten (403).
Jetzt ergeben fremde und unbekannte IDs jeweils dieselbe Antwort (SECURITY-RULES 1.6).
"""
import uuid

import pytest
from fastapi import HTTPException

from app.api.routes import tenants as tenant_routes
from app.core.redis_client import get_redis_sync
from app.models import TenantDomain
from tests.factories import make_current_user, make_tenant, make_tenant_domain


def _reset_limits(*tenant_ids: int) -> None:
    redis = get_redis_sync()
    for tenant_id in tenant_ids:
        for kind in ("create", "verify", "delete"):
            redis.delete(f"ratelimit:tenant-domain-{kind}:{tenant_id}")


def _error(call) -> tuple[int, object]:
    with pytest.raises(HTTPException) as exc:
        call()
    return exc.value.status_code, exc.value.detail


@pytest.fixture
def two_tenants(db):
    own = make_tenant(db, "Eigener Verein")
    foreign = make_tenant(db, "Fremder Verein")
    foreign_domain = make_tenant_domain(db, foreign.id, domain="fremd.example.org", status="pending")
    _reset_limits(own.id, foreign.id)
    return own, foreign, foreign_domain


@pytest.mark.parametrize("route", ["verify", "delete"])
def test_foreign_domain_id_answers_like_unknown(db, two_tenants, route):
    own, _foreign, foreign_domain = two_tenants
    admin = make_current_user(own.id, role="admin")
    fn = tenant_routes.verify_tenant_domain if route == "verify" else tenant_routes.delete_tenant_domain

    foreign_answer = _error(lambda: fn(own.public_id, foreign_domain.public_id, db=db, user=admin))
    unknown_answer = _error(lambda: fn(own.public_id, uuid.uuid4(), db=db, user=admin))

    assert foreign_answer == unknown_answer
    assert foreign_answer[0] == 404
    # Die fremde Domain bleibt unverändert
    db.expire_all()
    row = db.get(TenantDomain, foreign_domain.id)
    assert row is not None and row.status == "pending"


@pytest.mark.parametrize("route", ["verify", "delete"])
def test_foreign_tenant_answers_like_unknown_tenant_for_domain_routes(db, two_tenants, route):
    own, foreign, foreign_domain = two_tenants
    admin = make_current_user(own.id, role="admin")
    fn = tenant_routes.verify_tenant_domain if route == "verify" else tenant_routes.delete_tenant_domain

    foreign_answer = _error(lambda: fn(foreign.public_id, foreign_domain.public_id, db=db, user=admin))
    unknown_answer = _error(lambda: fn(uuid.uuid4(), foreign_domain.public_id, db=db, user=admin))
    assert foreign_answer == unknown_answer == (404, "Tenant not found")
    db.expire_all()
    assert db.get(TenantDomain, foreign_domain.id) is not None


def test_foreign_tenant_answers_like_unknown_tenant_for_tenant_routes(db, two_tenants):
    own, foreign, _foreign_domain = two_tenants
    admin = make_current_user(own.id, role="admin")
    for call in (
        lambda tid: tenant_routes.list_tenant_domains(tid, db=db, user=admin),
        lambda tid: tenant_routes.get_tenant_subscription(tid, db=db, user=admin),
        lambda tid: tenant_routes.get_tenant_charges(tid, db=db, user=admin),
    ):
        assert _error(lambda: call(foreign.public_id)) == _error(lambda: call(uuid.uuid4())) == (404, "Tenant not found")


def test_own_tenant_without_settings_manage_still_403(db, two_tenants):
    own, _foreign, _foreign_domain = two_tenants
    writer = make_current_user(own.id, role="writer")
    status, _detail = _error(lambda: tenant_routes.delete_tenant_domain(own.public_id, uuid.uuid4(), db=db, user=writer))
    assert status == 403


def test_own_domain_is_still_removable(db, two_tenants):
    own, _foreign, _foreign_domain = two_tenants
    own_domain = make_tenant_domain(db, own.id, domain="eigen.example.org", status="pending")
    admin = make_current_user(own.id, role="admin")
    assert tenant_routes.delete_tenant_domain(own.public_id, own_domain.public_id, db=db, user=admin) == {"message": "Domain removed"}
    assert db.get(TenantDomain, own_domain.id) is None
