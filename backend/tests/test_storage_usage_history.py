"""Tägliche Speichermessung, Verlauf und Prognose (1.11, Migration 0530).

Rechenteil (Prognose, Monatsraster, Hinweise) ohne DB; Job, RLS, Mandanten-Route und
Admin-Routen gegen die Test-DB."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.routes import admin_storage
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.db import get_db
from app.core.security import get_current_user
from app.core.tenant_scope import bind_tenant_scope
from app.main import app
from app.models import StoredFile
from app.models.entities import PlatformAdmin
from app.services import storage_usage_history_service as history
from app.core.swiss_date import swiss_today

TODAY = date(2026, 12, 1)
GB = 1024**3
CONFIG = {"price_rp_per_tb_month": None, "oversell_factor": 1.5, "runway_warn_days": 90}


# --- Rechnen (ohne DB) ------------------------------------------------------------------------


def test_forecast_rate_and_months_left():
    points = [(TODAY - timedelta(days=90), 40 * GB), (TODAY, 46 * GB)]
    result = history.forecast(points, 100 * GB)
    assert result.rate_bytes_per_month == 2 * GB
    assert result.months_left == pytest.approx(27.0)


def test_forecast_needs_enough_days_and_growth():
    assert history.forecast([(TODAY, 1)], 10).months_left is None
    assert history.forecast([(TODAY - timedelta(days=3), 1), (TODAY, 5)], 10).rate_bytes_per_month is None
    shrinking = history.forecast([(TODAY - timedelta(days=60), 5 * GB), (TODAY, 4 * GB)], 10 * GB)
    assert shrinking.rate_bytes_per_month < 0 and shrinking.months_left is None
    no_quota = history.forecast([(TODAY - timedelta(days=60), 1 * GB), (TODAY, 2 * GB)], None)
    assert no_quota.rate_bytes_per_month > 0 and no_quota.months_left is None


def test_forecast_uses_only_trend_window():
    old = (TODAY - timedelta(days=400), 0)
    recent = [(TODAY - timedelta(days=history.TREND_DAYS), 30 * GB), (TODAY, 36 * GB)]
    assert history.forecast([old, *recent], None).rate_bytes_per_month == 1 * GB


def test_monthly_last_keeps_last_value_per_month_within_12_months():
    points = [(date(2025, 11, 30), 1), (date(2026, 1, 3), 2), (date(2026, 1, 28), 3), (date(2026, 12, 1), 9)]
    assert history.monthly_last(points, today=TODAY) == [{"month": "2026-01", "bytes": 3}, {"month": "2026-12", "bytes": 9}]


def test_hints_without_alarm():
    codes = lambda **kw: {h["code"] for h in history.hints(config=CONFIG, **kw)}  # noqa: E731
    assert codes(external=False, capacity_bytes=None, sold=0, runway_days=None) == {"capacity_unknown"}
    assert codes(external=False, capacity_bytes=100, sold=151, runway_days=30) == {"oversold", "runway_short"}
    assert codes(external=False, capacity_bytes=100, sold=150, runway_days=200) == set()
    assert codes(external=True, capacity_bytes=None, sold=10**12, runway_days=None) == {"price_missing"}


# --- Job, RLS, Routen (DB) --------------------------------------------------------------------


def _tenant(db, name: str, quota: int | None = 10 * GB):
    from tests.factories import make_tenant

    tenant = make_tenant(db, name=name)
    tenant.storage_quota_bytes = quota
    db.flush()
    return tenant


def _file(db, tenant_id: int, size: int, *, trashed: bool = False) -> None:
    db.add(
        StoredFile(
            tenant_id=tenant_id, original_name="a.bin", mime_type="application/octet-stream",
            storage_path=f"u/{uuid.uuid4().hex}", file_size_bytes=size,
            deleted_at=datetime.now(timezone.utc) if trashed else None,
        )
    )
    db.flush()


def _samples(db, tenant_id: int) -> dict[str, int]:
    rows = db.execute(text("SELECT category, bytes FROM tenant_storage_sample WHERE tenant_id = :t AND day = :d"), {"t": tenant_id, "d": TODAY}).all()
    return {category: int(value) for category, value in rows}


@pytest.fixture()
def clean(db):
    db.execute(text("DELETE FROM tenant_storage_sample"))
    db.execute(text("DELETE FROM platform_storage_sample"))
    return db


def test_run_job_samples_categories_once_per_day(clean):
    db = clean
    tenant = _tenant(db, "Messung")
    _file(db, tenant.id, 300)
    _file(db, tenant.id, 200, trashed=True)
    assert history.run_job(db, today=TODAY)["sampled"] >= 1
    assert _samples(db, tenant.id) == {"other": 300, "trash": 200}
    platform = dict(db.execute(text("SELECT metric, bytes FROM platform_storage_sample WHERE day = :d"), {"d": TODAY}).all())
    assert platform["used_total"] >= 500
    assert platform["sold"] >= 10 * GB
    assert "database" in platform
    _file(db, tenant.id, 1000)
    assert history.run_job(db, today=TODAY) == {"sampled": 0}  # zweiter Tick am selben Tag
    assert _samples(db, tenant.id)["other"] == 300


def test_run_job_notifies_settings_managers_at_thresholds(clean):
    """Integration 1.11: die Messung löst «Speicher fast voll» (inbox.storage_threshold) aus -
    ab 80 % bzw. 95 %, nur an Konten mit settings.manage, je Stufe und Monat einmal."""
    from sqlalchemy import select

    from app.models import InboxItem, Notification
    from tests.factories import make_app_user

    db = clean
    full = _tenant(db, "Fast voll", quota=1000)
    calm = _tenant(db, "Viel Platz", quota=1000)
    admin = make_app_user(db, "admin-storage-threshold@example.com", tenant_id=full.id, role_code="admin")
    reader = make_app_user(db, "reader-storage-threshold@example.com", tenant_id=full.id)
    calm_admin = make_app_user(db, "admin-storage-calm@example.com", tenant_id=calm.id, role_code="admin")
    _file(db, full.id, 850)
    _file(db, calm.id, 100)

    def items(user):
        return db.scalars(select(InboxItem).where(InboxItem.user_id == user.id, InboxItem.kind == "storage.threshold")).all()

    assert history.run_job(db, today=TODAY)["notified"] >= 1
    [item] = items(admin)
    assert item.params == {"percent": 85, "level": 80}
    assert items(reader) == [] and items(calm_admin) == []
    # nächster Tag, gleiche Stufe im selben Monat: kein zweiter Eintrag; 95 % schon
    assert history.notify_thresholds(db, {full.id: 870}, today=TODAY + timedelta(days=1)) == 0
    assert history.notify_thresholds(db, {full.id: 960}, today=TODAY + timedelta(days=1)) == 1
    sent = db.scalars(select(Notification.dedupe_key).where(Notification.kind == "storage.threshold", Notification.recipient_id == admin.id)).all()
    assert sorted(sent) == [f"storage.threshold:{full.id}:2026-12:80:{admin.id}", f"storage.threshold:{full.id}:2026-12:95:{admin.id}"]


def test_run_job_drops_old_samples(clean):
    db = clean
    tenant = _tenant(db, "Alt")
    old = TODAY - timedelta(days=history.RETENTION_DAYS + 1)
    db.execute(text("INSERT INTO tenant_storage_sample (tenant_id, day, category, bytes) VALUES (:t, :d, 'photos', 1)"), {"t": tenant.id, "d": old})
    history.run_job(db, today=TODAY)
    assert db.execute(text("SELECT count(*) FROM tenant_storage_sample WHERE day = :d"), {"d": old}).scalar() == 0


def test_sold_counts_only_active_tenants(clean):
    db = clean
    before = history.sold_bytes(db, TODAY)
    ended = _tenant(db, "Beendet", quota=7 * GB)
    ended.contract_ends_on = TODAY - timedelta(days=1)
    _tenant(db, "Aktiv", quota=3 * GB)
    db.flush()
    assert history.sold_bytes(db, TODAY) == before + 3 * GB


def test_tenant_storage_sample_has_row_level_security(clean):
    db = clean
    tenant_a, tenant_b = _tenant(db, "RLS A"), _tenant(db, "RLS B")
    _file(db, tenant_a.id, 10)
    _file(db, tenant_b.id, 20)
    history.run_job(db, today=TODAY)
    db.execute(text("SET LOCAL ROLE hocx_app"))
    bind_tenant_scope(db, tenant_a.id)
    try:
        visible = set(db.execute(text("SELECT DISTINCT tenant_id FROM tenant_storage_sample")).scalars())
    finally:
        bind_tenant_scope(db, None)
        db.execute(text("RESET ROLE"))
    assert visible == {tenant_a.id}


def test_tenant_history_route_own_tenant_only(clean):
    from tests.factories import make_current_user

    db = clean
    own, other = _tenant(db, "Eigen", quota=100 * GB), _tenant(db, "Fremd")
    for offset, value in ((120, 40 * GB), (30, 46 * GB)):
        db.execute(text("INSERT INTO tenant_storage_sample (tenant_id, day, category, bytes) VALUES (:t, :d, 'photos', :b)"),
                   {"t": own.id, "d": swiss_today() - timedelta(days=offset), "b": value})
    db.execute(text("INSERT INTO tenant_storage_sample (tenant_id, day, category, bytes) VALUES (:t, :d, 'photos', :b)"),
               {"t": other.id, "d": swiss_today() - timedelta(days=1), "b": 99 * GB})
    app.dependency_overrides[get_db] = lambda: db
    try:
        app.dependency_overrides[get_current_user] = lambda: make_current_user(own.id, role="admin")
        body = TestClient(app).get("/api/storage/history").json()
        assert [p["bytes"] for p in body["points"]] == [40 * GB, 46 * GB]
        assert body["rate_bytes_per_month"] == 2 * GB
        assert body["quota_bytes"] == 100 * GB
        app.dependency_overrides[get_current_user] = lambda: make_current_user(own.id, role="reader")
        assert TestClient(app).get("/api/storage/history").status_code == 403
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def _admin(db, role: str) -> CurrentAdmin:
    admin = PlatformAdmin(email=f"st-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name=f"Admin {role}", role=role)
    db.add(admin)
    db.flush()
    return CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role)


def _admin_client(db, actor: CurrentAdmin | None) -> TestClient:
    api = FastAPI()
    api.include_router(admin_storage.router, prefix="/api/admin")
    api.dependency_overrides[get_db] = lambda: db
    if actor is not None:
        api.dependency_overrides[get_current_admin] = lambda: actor
    return TestClient(api)


def test_admin_overview_and_tenants(clean):
    db = clean
    full = _tenant(db, "Fast voll", quota=1000)
    _file(db, full.id, 900)
    history.run_job(db, today=swiss_today())
    client = _admin_client(db, _admin(db, "support"))
    overview = client.get("/api/admin/storage/usage-overview").json()
    assert overview["used_bytes"] >= 900
    assert overview["sold_bytes"] >= 1000
    assert overview["mode"] in ("local", "external")
    rows = client.get("/api/admin/storage/usage-tenants?filter=over80").json()
    assert any(row["tenant_id"] == str(full.public_id) and row["share"] == 0.9 for row in rows["items"])
    assert all(row["share"] >= 0.8 for row in rows["items"])
    assert _admin_client(db, None).get("/api/admin/storage/usage-overview").status_code == 401


def test_admin_settings_write_needs_owner(clean):
    db = clean
    body = {"price_rp_per_tb_month": 2, "oversell_factor": 2.0, "runway_warn_days": 60}
    assert _admin_client(db, _admin(db, "support")).put("/api/admin/storage/usage-settings", json=body).status_code == 403
    response = _admin_client(db, _admin(db, "owner")).put("/api/admin/storage/usage-settings", json=body)
    assert response.status_code == 200
    assert response.json()["oversell_factor"] == 2.0
    assert _admin_client(db, _admin(db, "owner")).put("/api/admin/storage/usage-settings", json={**body, "oversell_factor": 99}).status_code == 422


# --- Sprung im Monat (1.11, Zusatz) -----------------------------------------------------------


def _months(values: list[int], start: str = "2026-01") -> list[dict]:
    first = date.fromisoformat(start + "-01")
    return [{"month": history._shift_month(first, index).strftime("%Y-%m"), "bytes": value} for index, value in enumerate(values)]


def test_detect_jump_needs_clear_outlier_and_minimum():
    steady = _months([10 * GB, 11 * GB, 12 * GB, 13 * GB, 14 * GB])
    assert history.detect_jump(steady, 100 * GB) is None
    jump = _months([10 * GB, 11 * GB, 12 * GB, 18 * GB, 19 * GB])
    assert history.detect_jump(jump, 50 * GB) == {"month": "2026-04", "growth_bytes": 6 * GB}
    # unter 10 % des Kontingents: kein Sprung
    assert history.detect_jump(jump, 100 * GB) is None
    # zu wenig Monate bzw. Lücke zwischen den Monaten
    assert history.detect_jump(jump[:3], None) is None
    gap = [jump[0], jump[1], {"month": "2026-06", "bytes": 30 * GB}, {"month": "2026-07", "bytes": 31 * GB}]
    assert history.detect_jump(gap, None) is None
    # unter 1 GB nie ein Sprung
    small = _months([0, 10, 20, 900_000_000, 900_000_010])
    assert history.detect_jump(small, None) is None


def test_pick_cause_prefers_meaningful_group_with_clear_share():
    rows = {"photos": ("", 9 * GB), "event": ("7", 5 * GB), "album": ("a", 9 * GB), "cloud_import": ("", 9 * GB)}
    assert history.pick_cause(rows, 10 * GB) == ("event", "7", 5 * GB)
    assert history.pick_cause({**rows, "event": ("7", 3 * GB)}, 10 * GB) == ("album", "a", 9 * GB)
    assert history.pick_cause({"photos": ("", 4 * GB)}, 10 * GB) == ("photos", "", 4 * GB)
    assert history.pick_cause({"photos": ("", 3 * GB)}, 10 * GB) is None


def _gallery_file(db, tenant_id: int, size: int, created: datetime, event_id: int | None):
    from app.models import GalleryImage

    stored = StoredFile(tenant_id=tenant_id, original_name="p.jpg", mime_type="image/jpeg", storage_path=f"u/{uuid.uuid4().hex}",
                        file_size_bytes=size, created_at=created)
    db.add(stored)
    db.flush()
    db.add(GalleryImage(tenant_id=tenant_id, stored_file_id=stored.id, event_id=event_id))
    db.flush()


def test_jump_explanation_names_event_only_for_readers_and_own_tenant(clean):
    from tests.factories import make_current_user, make_event

    db = clean
    db.execute(text("DELETE FROM tenant_storage_month_source"))
    own, other = _tenant(db, "Sprung", quota=None), _tenant(db, "Fremd", quota=None)
    camp = make_event(db, own.id, title="Sommerlager")
    foreign = make_event(db, other.id, title="Fremdes Lager")
    july = datetime(2026, 7, 10, 12, tzinfo=timezone.utc)
    _gallery_file(db, own.id, 3 * GB, july, camp.id)
    _gallery_file(db, own.id, 1 * GB, july, None)
    _gallery_file(db, other.id, 9 * GB, july, foreign.id)
    history.compute_month_sources(db, since=date(2026, 1, 1))
    points = _months([1 * GB, 1 * GB + 10, 1 * GB + 20, 1 * GB + 30, 1 * GB + 40, 1 * GB + 50, 5 * GB + 50, 5 * GB + 60])
    reader = make_current_user(own.id, role="admin")
    result = history.jump_explanation(db, reader, own.id, points, None)
    assert result == {"month": "2026-07", "growth_bytes": 4 * GB, "kind": "event", "bytes": 3 * GB, "title": "Sommerlager"}
    # ohne Leserecht für Termine: generisch
    blind = make_current_user(own.id, permissions=frozenset({"settings.manage"}))
    assert history.jump_explanation(db, blind, own.id, points, None)["title"] is None
    # fremder Termin wird nie über den eigenen Mandanten aufgelöst
    assert history._visible_title(db, reader, "event", str(foreign.id)) is None
    # unerwartete ref-Form: generisch statt Fehler
    assert history._visible_title(db, reader, "event", "x1") is None
    assert history._visible_title(db, reader, "album", "kein-uuid") is None
    # RLS: im Mandantenkontext nur eigene Monatsquellen
    db.execute(text("SET LOCAL ROLE hocx_app"))
    bind_tenant_scope(db, own.id)
    try:
        visible = set(db.execute(text("SELECT DISTINCT tenant_id FROM tenant_storage_month_source")).scalars())
    finally:
        bind_tenant_scope(db, None)
        db.execute(text("RESET ROLE"))
    assert visible == {own.id}
