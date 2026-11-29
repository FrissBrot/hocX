"""Mandanten-Detailseite und -Liste im Plattform-Admin (Admin-Redesign Phase C, Plan §5.1/§5.2):
Sortierung, abgeleitete Status-Filter, Speicher-Filter, Domains und Rechnungen pro Mandant."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import admin as admin_routes
from app.api.routes import admin_cashflow
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.db import get_db
from app.models import TenantFeature
from app.models.cashflow_entities import TenantCharge
from app.services.admin_tenant_service import AdminTenantService
from tests.factories import make_tenant, make_tenant_domain

MARK = "zzdetail"


def _names(page) -> list[str]:
    return [item.name for item in page.items if item.name.startswith(MARK)]


def _client(db) -> TestClient:
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/api/admin")
    app.include_router(admin_cashflow.router, prefix="/api/admin")
    current = CurrentAdmin(admin_id=1, admin_public_id=uuid.uuid4(), email="support@example.com", display_name="S", role="support")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: current
    return TestClient(app)


def test_sort_by_created_desc_and_name(db):
    first = make_tenant(db, f"{MARK} b")
    second = make_tenant(db, f"{MARK} a")
    first.created_at = datetime(2025, 1, 1, tzinfo=UTC)
    second.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    db.flush()
    service = AdminTenantService()

    assert _names(service.list_tenants(db, q=MARK)) == [f"{MARK} a", f"{MARK} b"]
    assert _names(service.list_tenants(db, q=MARK, sort="name", descending=True)) == [f"{MARK} b", f"{MARK} a"]
    assert _names(service.list_tenants(db, q=MARK, sort="created", descending=True)) == [f"{MARK} a", f"{MARK} b"]
    assert _names(service.list_tenants(db, q=MARK, sort="created")) == [f"{MARK} b", f"{MARK} a"]


def test_status_filters_are_derived(db):
    read_only = make_tenant(db, f"{MARK} ro")
    ending = make_tenant(db, f"{MARK} ending")
    verified = make_tenant(db, f"{MARK} verified")
    db.add(TenantFeature(tenant_id=read_only.id, feature_code="finance", access="read_only"))
    ending.contract_ends_on = date(2026, 12, 1)
    for tenant in (read_only, ending):
        tenant.identity_verified_at = datetime(2026, 1, 1, tzinfo=UTC)
    verified.identity_verified_at = datetime(2026, 1, 1, tzinfo=UTC)
    verified.contract_ends_on = date(2027, 6, 1)
    db.flush()
    service = AdminTenantService()
    today = date(2026, 11, 21)

    assert _names(service.list_tenants(db, q=MARK, status="read_only")) == [f"{MARK} ro"]
    assert _names(service.list_tenants(db, q=MARK, status="contract_ending", today=today)) == [f"{MARK} ending"]
    assert _names(service.list_tenants(db, q=MARK, status="unverified")) == []
    verified.identity_verified_at = None
    db.flush()
    assert _names(service.list_tenants(db, q=MARK, status="unverified")) == [f"{MARK} verified"]


def test_storage_ratio_filter_and_sort(db, monkeypatch):
    small = make_tenant(db, f"{MARK} small")
    full = make_tenant(db, f"{MARK} full")
    unlimited = make_tenant(db, f"{MARK} unlimited")
    small.storage_quota_bytes = 1000
    full.storage_quota_bytes = 1000
    db.flush()
    service = AdminTenantService()
    totals = {small.id: 100, full.id: 900, unlimited.id: 5000}
    monkeypatch.setattr(service.storage_service, "total_bytes_by_tenant", lambda _db: totals)

    page = service.list_tenants(db, q=MARK, storage_min_ratio=0.85)
    assert _names(page) == [f"{MARK} full"]
    assert page.total == 1
    assert _names(service.list_tenants(db, q=MARK, sort="storage", descending=True)) == [
        f"{MARK} unlimited", f"{MARK} full", f"{MARK} small",
    ]
    # Paginierung nach dem Sortieren
    assert _names(service.list_tenants(db, q=MARK, sort="storage", limit=1, offset=1)) == [f"{MARK} full"]


def test_status_counts_cover_all_tenants_independent_of_filters(db):
    service = AdminTenantService()
    today = date(2026, 11, 21)
    before = service.list_tenants(db, q=MARK, today=today).status_counts
    read_only = make_tenant(db, f"{MARK} cnt ro")
    ending = make_tenant(db, f"{MARK} cnt ending")
    make_tenant(db, f"{MARK} cnt plain")
    db.add(TenantFeature(tenant_id=read_only.id, feature_code="finance", access="read_only"))
    ending.contract_ends_on = date(2026, 12, 1)
    read_only.identity_verified_at = datetime(2026, 1, 1, tzinfo=UTC)
    db.flush()

    # Filter und Suche ändern die Zähler nicht.
    for kwargs in ({"q": MARK}, {"q": "gibt es nicht"}, {"status": "read_only"}):
        counts = service.list_tenants(db, today=today, limit=1, **kwargs).status_counts
        assert counts.all == before.all + 3
        assert counts.read_only == before.read_only + 1
        assert counts.contract_ending == before.contract_ending + 1
        assert counts.unverified == before.unverified + 2
        assert counts.storage_full == before.storage_full


def test_features_report_number_of_tenants(db):
    service = AdminTenantService()
    before = {item.code: item.tenant_count for item in service.list_features(db)}
    # Ohne Bestandsschutz-Features anlegen: make_tenant bucht sonst mehrere Module, die mitzählen würden.
    first = make_tenant(db, f"{MARK} feat a", features=())
    second = make_tenant(db, f"{MARK} feat b", features=())
    db.add(TenantFeature(tenant_id=first.id, feature_code="finance", access="full"))
    db.add(TenantFeature(tenant_id=second.id, feature_code="finance", access="read_only"))
    db.flush()
    after = {item.code: item.tenant_count for item in service.list_features(db)}
    assert after["finance"] == before["finance"] + 2
    assert all(after[code] == before[code] for code in before if code != "finance")


def test_list_route_validates_sort_and_status(db):
    client = _client(db)
    assert client.get("/api/admin/tenants?sort=evil").status_code == 422
    assert client.get("/api/admin/tenants?status=deleted").status_code == 422
    assert client.get("/api/admin/tenants?sort=users&dir=desc&limit=5").status_code == 200


def test_domains_filtered_by_tenant(db):
    tenant = make_tenant(db, f"{MARK} dom")
    other = make_tenant(db, f"{MARK} other")
    make_tenant_domain(db, tenant.id, domain="detail-a.example.org")
    make_tenant_domain(db, other.id, domain="detail-b.example.org")
    client = _client(db)

    body = client.get(f"/api/admin/domains?tenant_id={tenant.public_id}").json()
    assert [item["domain"] for item in body["items"]] == ["detail-a.example.org"]
    assert client.get(f"/api/admin/domains?tenant_id={uuid.uuid4()}").status_code == 404


def test_domains_filtered_by_purpose_and_state_with_counts(db):
    tenant = make_tenant(db, f"{MARK} domstate")
    healthy = make_tenant_domain(db, tenant.id, domain="state-ok.example.org")
    broken = make_tenant_domain(db, tenant.id, domain="state-down.example.org", purpose="abgabebox")
    waiting = make_tenant_domain(db, tenant.id, domain="state-wait.example.org", purpose="verify")
    healthy.status, healthy.is_healthy = "active", True
    broken.status, broken.is_healthy = "active", False
    waiting.status, waiting.is_healthy = "pending", False
    db.flush()
    client = _client(db)
    base = f"/api/admin/domains?tenant_id={tenant.public_id}"

    def domains(extra: str) -> list[str]:
        return sorted(item["domain"] for item in client.get(base + extra).json()["items"])

    assert domains("&state=active") == ["state-ok.example.org"]
    assert domains("&state=unreachable") == ["state-down.example.org"]
    assert domains("&state=pending") == ["state-wait.example.org"]
    assert domains("&purpose=abgabebox") == ["state-down.example.org"]
    # Kennzahlen zählen alle Domains des Mandanten, unabhängig vom Filter.
    body = client.get(base + "&state=pending").json()
    assert body["total"] == 1
    assert body["counts"] == {"total": 3, "active": 1, "pending": 1, "unreachable": 1}
    assert client.get("/api/admin/domains?state=broken").status_code == 422
    assert client.get("/api/admin/domains?purpose=evil").status_code == 422


def test_charges_filtered_by_tenant(db, monkeypatch):
    monkeypatch.setattr(admin_cashflow, "_sync", lambda _db: None)
    tenant = make_tenant(db, f"{MARK} pay")
    other = make_tenant(db, f"{MARK} nopay")
    for owner in (tenant, other):
        db.add(TenantCharge(
            tenant_id=owner.id, tenant_name=owner.name, period_start=date(2026, 1, 1), period_end=date(2026, 1, 31),
            amount_rp=1000, status="open", billing_cycle="monthly",
        ))
    db.flush()
    client = _client(db)

    body = client.get(f"/api/admin/cashflow/charges?tenant_id={tenant.public_id}").json()
    assert [item["tenant_name"] for item in body["items"]] == [tenant.name]
    assert client.get(f"/api/admin/cashflow/charges?tenant_id={uuid.uuid4()}").status_code == 404


@pytest.mark.parametrize("field", ["identity_verified_at"])
def test_read_model_exposes_verification(db, field):
    tenant = make_tenant(db, f"{MARK} rm")
    tenant.identity_verified_at = datetime.now(UTC) - timedelta(days=1)
    db.flush()
    read = AdminTenantService().get_tenant(db, tenant.id)
    assert getattr(read, field) is not None
