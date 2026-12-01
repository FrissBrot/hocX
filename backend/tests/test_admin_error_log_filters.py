"""Admin-Redesign Phase D: Fehlerprotokoll mit Zeitraumfilter (from/to) und Gruppenansicht."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.routes import admin as admin_routes
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.db import get_db
from app.models.entities import PlatformAdmin


def _admin(db, role: str) -> CurrentAdmin:
    admin = PlatformAdmin(email=f"el-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name=f"Admin {role}", role=role)
    db.add(admin)
    db.flush()
    return CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role)


def _client(db, actor: CurrentAdmin) -> TestClient:
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    return TestClient(app)


def _error(db, error_type: str, at: datetime) -> None:
    db.execute(
        text(
            "INSERT INTO system_error_log (source, error_type, error_message, traceback, created_at) "
            "VALUES ('backend', :t, 'geheime Meldung', 'Traceback geheim', :at)"
        ),
        {"t": error_type, "at": at},
    )


def test_error_log_date_filter_and_groups(db):
    db.execute(text("DELETE FROM system_error_log"))
    base = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
    _error(db, "KeyError", base)
    _error(db, "KeyError", base + timedelta(days=1))
    _error(db, "ValueErrorX", base + timedelta(days=1))
    _error(db, "OldError", base - timedelta(days=10))
    owner = _client(db, _admin(db, "owner"))

    page = owner.get("/api/admin/error-logs?from=2026-11-10&to=2026-11-11").json()
    assert page["total"] == 3
    page = owner.get("/api/admin/error-logs?from=2026-11-11").json()
    assert page["total"] == 2

    groups = owner.get("/api/admin/error-logs/groups?from=2026-11-01").json()
    assert [(group["error_type"], group["count"]) for group in groups] == [("KeyError", 2), ("ValueErrorX", 1)]
    assert "geheim" not in str(groups)
    assert {"error_type", "route", "count", "tenants", "first_at", "last_at"} <= set(groups[0])
    assert groups[0]["route"] is None and groups[0]["status"] is None
    assert owner.get("/api/admin/error-logs/groups?from=kein-datum").status_code == 422


def test_error_log_groups_owner_only(db):
    support = _client(db, _admin(db, "support"))
    assert support.get("/api/admin/error-logs/groups").status_code == 403
    assert support.get("/api/admin/error-logs/groups?group_by=route").status_code == 403
    assert support.get("/api/admin/error-logs/summary").status_code == 403


def _request_error(db, error_type: str, method: str, path: str, message: str, at: datetime) -> None:
    db.execute(
        text(
            "INSERT INTO system_error_log (source, error_type, error_message, traceback, request_method, request_path, created_at) "
            "VALUES ('backend', :t, :m, 'Traceback geheim', :method, :path, :at)"
        ),
        {"t": error_type, "m": message, "method": method, "path": path, "at": at},
    )


def test_error_log_groups_by_route_and_search(db):
    db.execute(text("DELETE FROM system_error_log"))
    base = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
    _request_error(db, "TimeoutError", "GET", "/api/photos/albums/12", "upstream timeout", base)
    _request_error(db, "TimeoutError", "GET", f"/api/photos/albums/{uuid.uuid4()}", "upstream timeout", base + timedelta(hours=1))
    _request_error(db, "TimeoutError", "POST", "/api/protocols/7/export", "typst timeout", base)
    _request_error(db, "KeyError", "GET", "/api/lists/3", "missing key", base)
    owner = _client(db, _admin(db, "owner"))

    groups = owner.get("/api/admin/error-logs/groups?group_by=route").json()
    assert [(group["error_type"], group["route"], group["count"]) for group in groups][0] == ("TimeoutError", "GET /api/photos/albums/{id}", 2)
    assert {group["route"] for group in groups} == {"GET /api/photos/albums/{id}", "POST /api/protocols/{id}/export", "GET /api/lists/{id}"}
    assert "geheim" not in str(groups)

    # Suche in Typ, Meldung und Pfad - in beiden Ansichten und in der Liste.
    assert [group["error_type"] for group in owner.get("/api/admin/error-logs/groups?q=typst").json()] == ["TimeoutError"]
    assert [group["route"] for group in owner.get("/api/admin/error-logs/groups?group_by=route&q=protocols").json()] == ["POST /api/protocols/{id}/export"]
    assert owner.get("/api/admin/error-logs?q=keyerror").json()["total"] == 1
    # Der Traceback ist kein Suchfeld; «%» und «_» sind Text.
    assert owner.get("/api/admin/error-logs?q=geheim").json()["total"] == 0
    assert owner.get("/api/admin/error-logs?q=%25").json()["total"] == 0
    assert owner.get("/api/admin/error-logs/groups?group_by=stack").status_code == 422
    # Der Suchbegriff selbst steht nicht im Audit-Log.
    details = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'admin.error_logs_viewed' ORDER BY id DESC LIMIT 1")).scalar()
    assert details["search"] is True and "%" not in str(details)


def test_error_log_summary_compares_the_last_two_days(db):
    from app.services.admin_error_log_service import AdminErrorLogService

    db.execute(text("DELETE FROM system_error_log"))
    now = datetime(2026, 11, 28, 16, 0, tzinfo=timezone.utc)
    for hours, error_type in ((1, "TimeoutError"), (5, "TimeoutError"), (23, "KeyError"), (30, "KeyError"), (47, "OldError"), (60, "TooOld")):
        _error(db, error_type, now - timedelta(hours=hours))
    summary = AdminErrorLogService().summary(db, now=now)
    assert (summary.last_24h, summary.previous_24h, summary.tenants_24h) == (3, 2, 0)
    assert (summary.top_error_type, summary.top_error_count) == ("TimeoutError", 2)
    owner = _client(db, _admin(db, "owner"))
    assert set(owner.get("/api/admin/error-logs/summary").json()) == {"last_24h", "previous_24h", "tenants_24h", "top_error_type", "top_error_count", "open_groups"}
