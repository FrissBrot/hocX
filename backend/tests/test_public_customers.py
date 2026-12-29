"""Öffentliche Kundenliste der Website (Website v2): nur im Adminportal freigegebene Vereine, nur
feste Felder, abgerundete Anzahl ab Mindestzahl, Rate-Limit und kurzer Zwischenspeicher."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from app.api.routes import public_catalog
from app.models import Tenant
from app.services import website_customer_logo_service as logos
from app.services.admin_tenant_service import PUBLIC_COUNT_MINIMUM, AdminTenantService, round_public_count
from tests.factories import make_tenant
from app.core.swiss_date import swiss_today

service = AdminTenantService()


@pytest.fixture(autouse=True)
def _fresh_cache():
    logos.clear_cache()
    yield
    logos.clear_cache()


@pytest.fixture
def limiter_calls(monkeypatch):
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(public_catalog, "enforce_rate_limit", lambda key, **kwargs: calls.append((key, kwargs)))
    return calls


def _request() -> Request:
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": [], "client": ("203.0.113.9", 1234)})


def test_round_public_count_rounds_down_and_hides_small_numbers():
    assert round_public_count(0) is None
    assert round_public_count(PUBLIC_COUNT_MINIMUM - 1) is None
    assert round_public_count(PUBLIC_COUNT_MINIMUM) == 20
    assert round_public_count(47) == 40
    assert round_public_count(99) == 90
    assert round_public_count(149) == 100
    assert round_public_count(999) == 950
    assert round_public_count(1234) == 1200


def test_only_listed_tenants_with_fixed_fields(db, limiter_calls):
    listed = make_tenant(db, name="Website Verein Freigegeben")
    hidden = make_tenant(db, name="Website Verein Nicht Freigegeben")
    service.set_tenant_website_listing(db, listed.id, True)

    result = public_catalog.list_public_customers(_request(), Response(), db)
    names = [customer.name for customer in result]
    assert listed.name in names
    assert hidden.name not in names
    for customer in result:
        payload = customer.model_dump()
        assert set(payload) == {"name", "logo"}
    dumped = "".join(customer.model_dump_json() for customer in result)
    assert str(listed.public_id) not in dumped and str(hidden.public_id) not in dumped


def test_customers_endpoint_is_rate_limited_and_cacheable(db, limiter_calls):
    response = Response()
    public_catalog.list_public_customers(_request(), response, db)
    assert response.headers["Cache-Control"] == "public, max-age=60"
    key, kwargs = limiter_calls[-1]
    assert key.startswith("public-customers:")
    assert kwargs["limit"] == public_catalog.CUSTOMERS_LIMIT_PER_MINUTE and kwargs["period_seconds"] == 60


def test_rate_limit_rejection_is_passed_through(db, monkeypatch):
    def reject(*_args, **_kwargs):
        raise HTTPException(status_code=429, detail="Too many requests")

    monkeypatch.setattr(public_catalog, "enforce_rate_limit", reject)
    for endpoint in (public_catalog.list_public_customers, public_catalog.get_public_customer_count):
        with pytest.raises(HTTPException) as exc:
            endpoint(_request(), Response(), db)
        assert exc.value.status_code == 429


def test_stale_computation_does_not_survive_invalidation():
    def compute():
        # Während der Berechnung wird entlistet: das Ergebnis darf nicht gespeichert werden
        logos.invalidate_listing()
        return "alt"

    assert logos.cached_listing("probe", compute) == "alt"
    assert logos.cached_listing("probe", lambda: "neu") == "neu"


def test_unlisting_takes_effect_immediately_despite_cache(db, limiter_calls):
    tenant = make_tenant(db, name="Website Verein Wechsel")
    service.set_tenant_website_listing(db, tenant.id, True)
    assert tenant.name in [c.name for c in public_catalog.list_public_customers(_request(), Response(), db)]
    service.set_tenant_website_listing(db, tenant.id, False)
    assert tenant.name not in [c.name for c in public_catalog.list_public_customers(_request(), Response(), db)]


def test_count_has_only_the_rounded_number(db, limiter_calls):
    from datetime import date, timedelta

    ended = make_tenant(db, name="Website Verein Vertrag beendet")
    ended.contract_ends_on = swiss_today() - timedelta(days=1)
    db.flush()
    response = Response()
    result = public_catalog.get_public_customer_count(_request(), response, db)
    assert set(result.model_dump()) == {"organizations_at_least"}
    # Beendete Verträge zählen nicht
    total = db.query(Tenant).filter((Tenant.contract_ends_on.is_(None)) | (Tenant.contract_ends_on >= swiss_today())).count()
    assert result.organizations_at_least == round_public_count(total)
    assert response.headers["Cache-Control"] == "public, max-age=60"
    assert limiter_calls and limiter_calls[-1][0].startswith("public-customer-count:")


def test_plan_comparison_reports_bookable_storage_packages(db):
    from app.models import StoragePackage

    db.add(StoragePackage(code="website_test_pack", name="Website Testpaket", bytes=1024, price_monthly_rp=100, is_bookable=False))
    db.flush()
    bookable = db.query(StoragePackage).filter(StoragePackage.is_bookable.is_(True)).count() > 0
    comparison = service.public_plan_comparison(db)
    assert comparison.storage_packages_available is bookable
    assert set(comparison.model_dump()) == {"plans", "features", "storage_packages_available"}
