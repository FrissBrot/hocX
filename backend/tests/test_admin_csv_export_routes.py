"""CSV-Exporte des Plattform-Admins (1.7): Rechte (nur owner), Inhalt ohne Personendaten, Audit."""

from __future__ import annotations

import csv
import io
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.routes import admin as admin_routes
from app.api.routes import admin_cashflow
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.db import get_db
from app.models import PlatformAdmin
from tests.factories import make_app_user, make_tenant

ROUTES = ("/api/admin/tenant-list/export", "/api/admin/cashflow/export")


def _admin(db, role: str) -> CurrentAdmin:
    admin = PlatformAdmin(email=f"csv-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name=f"Admin {role}", role=role)
    db.add(admin)
    db.flush()
    return CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role)


def _client(db, actor: CurrentAdmin | None) -> TestClient:
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/api/admin")
    app.include_router(admin_cashflow.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    if actor is not None:
        app.dependency_overrides[get_current_admin] = lambda: actor
    return TestClient(app)


def _rows(response) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))


def test_exports_need_an_owner(db, monkeypatch):
    monkeypatch.setattr(admin_cashflow, "_sync", lambda _db: None)
    anonymous, support = _client(db, None), _client(db, _admin(db, "support"))
    for route in ROUTES:
        assert anonymous.get(route).status_code in (401, 403), route
        assert support.get(route).status_code == 403, route


def test_tenant_list_export_follows_filters_and_contains_no_personal_data(db):
    tenant = make_tenant(db, "zzcsv =Formelverein")
    make_tenant(db, "zzcsv Zweiter")
    make_app_user(db, "zzcsv.person@example.com", tenant_id=tenant.id, first_name="Petra", last_name="Privat")
    tenant.billing_note = "Kontakt Petra Privat"
    db.flush()
    owner = _admin(db, "owner")
    response = _client(db, owner).get("/api/admin/tenant-list/export?q=zzcsv&sort=name")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = _rows(response)
    assert [row["name"] for row in rows] == ["zzcsv =Formelverein", "zzcsv Zweiter"]
    assert rows[0]["users"] == "1"
    body = response.content.decode("utf-8-sig")
    for personal in ("Petra", "Privat", "zzcsv.person@example.com"):
        assert personal not in body

    details = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'admin.tenant_list_exported' ORDER BY id DESC LIMIT 1")).scalar()
    # Auditiert werden Anzahl und Filter-Codes, nie der Suchbegriff selbst.
    assert details["rows"] == 2 and details["search"] is True
    assert "zzcsv" not in str(details)
    assert _client(db, owner).get("/api/admin/tenant-list/export?status=deleted").status_code == 422


def test_cashflow_export_has_twelve_months_and_a_total(db, monkeypatch):
    monkeypatch.setattr(admin_cashflow, "_sync", lambda _db: None)
    response = _client(db, _admin(db, "owner")).get("/api/admin/cashflow/export?year=2026")
    assert response.status_code == 200, response.text
    rows = _rows(response)
    assert [row["month"] for row in rows][:2] == ["2026-01", "2026-02"]
    assert rows[-1]["month"] == "2026 total" and len(rows) == 13
    assert 'filename="hocx-cashflow-2026.csv"' in response.headers["content-disposition"]
    details = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'admin.cashflow_exported' ORDER BY id DESC LIMIT 1")).scalar()
    assert details["year"] == 2026
