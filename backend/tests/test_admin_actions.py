"""Admin-Handaktionen 1.10 (Plan Admin-Panel §6.1-6.5): Notizen, Sammelaktionen, Fehlergruppen,
Job ausführen, E-Mail erneut senden, Mahnung, Domains prüfen.

Passkey-Bestätigungen sind hier per Override erfüllt (Inventar: test_admin_step_up.py); die
Drosselung (Redis) ist abgeschaltet, sie prüfen die Rate-Limit-Tests."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.api.routes import admin as admin_routes
from app.api.routes import admin_actions
from app.core import job_triggers
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.admin_step_up import PURPOSES, require_step_up
from app.core.db import get_db
from app.models import Notification, Plan, PlatformAdmin, SystemErrorGroup, TenantAdminNote, TenantCharge
from app.services import domain_health_check_service
from app.services.admin_error_log_service import AdminErrorLogService, fingerprint_for
from tests.factories import make_app_user, make_tenant, make_tenant_domain
from app.core.swiss_date import swiss_today


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(admin_actions, "enforce_rate_limit", lambda *args, **kwargs: None)


def _admin(db, role: str = "owner") -> CurrentAdmin:
    admin = PlatformAdmin(email=f"act-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name=f"Admin {role}", role=role)
    db.add(admin)
    db.flush()
    return CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role)


def _client(db, actor: CurrentAdmin, *, step_up: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/api/admin")
    app.include_router(admin_actions.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    if step_up:
        for purpose in PURPOSES:
            app.dependency_overrides[require_step_up(purpose)] = lambda: actor
    return TestClient(app)


def _audit(db, action: str) -> list[dict]:
    return [row[0] for row in db.execute(text("SELECT details_json FROM audit_log WHERE action = :a ORDER BY id"), {"a": action})]


# ── Notizen ────────────────────────────────────────────────────────────────────────────────


def test_tenant_notes_crud_owner_only_and_scoped_to_the_tenant(db):
    tenant, other = make_tenant(db, "Notiz-Verein"), make_tenant(db, "Anderer Verein")
    owner = _client(db, _admin(db))
    support = _client(db, _admin(db, "support"))

    created = owner.post(f"/api/admin/tenants/{tenant.public_id}/notes", json={"body": "  Kassier Max ruft zurück  "})
    assert created.status_code == 201
    note = created.json()
    assert note["body"] == "Kassier Max ruft zurück" and note["author_name"] == "Admin owner"
    # Lesen darf jeder Admin, schreiben nur Owner
    assert [item["id"] for item in support.get(f"/api/admin/tenants/{tenant.public_id}/notes").json()] == [note["id"]]
    assert support.post(f"/api/admin/tenants/{tenant.public_id}/notes", json={"body": "x"}).status_code == 403
    assert support.delete(f"/api/admin/tenants/{tenant.public_id}/notes/{note['id']}").status_code == 403
    # Notiz-ID über einen anderen Mandanten: 404 wie eine unbekannte ID
    assert owner.patch(f"/api/admin/tenants/{other.public_id}/notes/{note['id']}", json={"body": "y"}).status_code == 404
    assert owner.get(f"/api/admin/tenants/{other.public_id}/notes").json() == []
    assert owner.post(f"/api/admin/tenants/{tenant.public_id}/notes", json={"body": "   "}).status_code == 422
    assert owner.post(f"/api/admin/tenants/{tenant.public_id}/notes", json={"body": "x" * 2001}).status_code == 422

    updated = owner.patch(f"/api/admin/tenants/{tenant.public_id}/notes/{note['id']}", json={"body": "Erledigt"}).json()
    assert updated["body"] == "Erledigt" and updated["edited_by_name"] == "Admin owner"
    assert owner.delete(f"/api/admin/tenants/{tenant.public_id}/notes/{note['id']}").status_code == 204
    assert owner.get(f"/api/admin/tenants/{tenant.public_id}/notes").json() == []
    # Audit ohne Notiztext
    for action in ("admin.tenant_note_created", "admin.tenant_note_updated", "admin.tenant_note_deleted"):
        assert len(_audit(db, action)) >= 1
    assert "Kassier" not in str(db.execute(text("SELECT details_json FROM audit_log WHERE action LIKE 'admin.tenant_note%'")).all())


def test_tenant_notes_follow_the_tenant(db):
    tenant = make_tenant(db, "Notiz-Löschung")
    db.add(TenantAdminNote(tenant_id=tenant.id, body="intern"))
    db.flush()
    db.execute(text("DELETE FROM tenant WHERE id = :id"), {"id": tenant.id})
    assert db.scalar(select(TenantAdminNote).where(TenantAdminNote.tenant_id == tenant.id)) is None


# ── Fehlergruppen ──────────────────────────────────────────────────────────────────────────


def _error(db, error_type: str, method: str | None, path: str | None, at: datetime) -> str:
    return db.execute(
        text(
            "INSERT INTO system_error_log (source, error_type, error_message, request_method, request_path, created_at) "
            "VALUES ('backend', :t, 'm', :method, :path, :at) RETURNING fingerprint"
        ),
        {"t": error_type, "method": method, "path": path, "at": at},
    ).scalar()


def test_error_fingerprint_matches_python_normalization(db):
    now = datetime.now(timezone.utc)
    cases = [
        ("KeyError", "GET", "/api/photos/albums/12"),
        ("KeyError", "GET", f"/api/photos/{uuid.uuid4()}/thumb"),
        ("KeyError", None, "/api/x/7"),
        ("TimeoutError", None, None),
        ("ValueErrorZ", "POST", "/api/protocols/7a/export"),
    ]
    for error_type, method, path in cases:
        assert _error(db, error_type, method, path, now) == fingerprint_for(error_type, method, path)


def test_error_group_status_regression_and_ignored_not_counted(db):
    db.execute(text("DELETE FROM system_error_log"))
    owner = _client(db, _admin(db))
    now = datetime.now(timezone.utc)
    fingerprint = _error(db, "GroupErrorA", "GET", "/api/lists/3", now - timedelta(minutes=30))
    _error(db, "GroupErrorA", "GET", "/api/lists/4", now - timedelta(minutes=20))
    noisy = _error(db, "NoisyError", "GET", "/api/noise/1", now - timedelta(minutes=10))

    groups = owner.get("/api/admin/error-logs/groups?group_by=route").json()
    by_fp = {group["fingerprint"]: group for group in groups}
    assert by_fp[fingerprint]["count"] == 2 and by_fp[fingerprint]["status"] == "open"
    assert by_fp[fingerprint]["route"] == "GET /api/lists/{id}"

    resolved = owner.patch(f"/api/admin/error-logs/groups/{fingerprint}", json={"status": "resolved", "note": "Fix in 1.10"})
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"
    assert owner.patch(f"/api/admin/error-logs/groups/{noisy}", json={"status": "ignored"}).json()["status"] == "ignored"
    assert [group["fingerprint"] for group in owner.get("/api/admin/error-logs/groups?group_by=route&status=resolved").json()] == [fingerprint]
    # Ignorierte zählen nicht in Kennzahlen und Monitoring
    summary = AdminErrorLogService().summary(db, now=now)
    assert summary.last_24h == 2 and summary.top_error_type == "GroupErrorA"

    # Regression: tritt der erledigte Fehler erneut auf, ist die Gruppe wieder offen
    _error(db, "GroupErrorA", "GET", "/api/lists/5", now)
    group = db.get(SystemErrorGroup, fingerprint)
    db.refresh(group)
    assert group.status == "open" and group.regressed_at is not None and group.note == "Fix in 1.10"
    # Ignoriert bleibt ignoriert
    _error(db, "NoisyError", "GET", "/api/noise/2", now)
    ignored = db.get(SystemErrorGroup, noisy)
    db.refresh(ignored)
    assert ignored.status == "ignored"

    support = _client(db, _admin(db, "support"))
    assert support.patch(f"/api/admin/error-logs/groups/{fingerprint}", json={"status": "resolved"}).status_code == 403
    assert owner.patch(f"/api/admin/error-logs/groups/{'0' * 32}", json={"status": "resolved"}).status_code == 404
    assert owner.patch("/api/admin/error-logs/groups/kein-hash", json={"status": "resolved"}).status_code == 422
    assert owner.patch(f"/api/admin/error-logs/groups/{fingerprint}", json={"status": "weg"}).status_code == 422


# ── Job ausführen ──────────────────────────────────────────────────────────────────────────


def test_run_job_only_manual_jobs_once_and_claimed_once(db):
    db.execute(text("DELETE FROM job_trigger"))
    owner = _client(db, _admin(db))
    assert owner.post("/api/admin/jobs/file_trash_purge/run").status_code == 404
    assert owner.post("/api/admin/jobs/unbekannt/run").status_code == 404
    assert owner.post("/api/admin/jobs/metrics_rollup/run").status_code == 202
    assert owner.post("/api/admin/jobs/metrics_rollup/run").status_code == 409
    assert job_triggers.pending_since(db, "metrics_rollup") is not None
    overview = owner.get("/api/admin/jobs").json()["items"]
    row = next(item for item in overview if item["name"] == "metrics_rollup")
    assert row["manual"] is True and row["trigger_pending_since"] is not None
    assert next(item for item in overview if item["name"] == "file_trash_purge")["manual"] is False

    assert job_triggers.claim(db, "metrics_rollup") is True
    assert job_triggers.claim(db, "metrics_rollup") is False
    # Nach dem Abholen darf erneut angefordert werden
    assert owner.post("/api/admin/jobs/metrics_rollup/run").status_code == 202
    assert _audit(db, "admin.job_run_requested")[-1] == {"job": "metrics_rollup"}
    support = _client(db, _admin(db, "support"), step_up=False)
    assert support.post("/api/admin/jobs/metrics_rollup/run").status_code == 403


def test_run_job_requires_step_up(db):
    owner = _client(db, _admin(db), step_up=False)
    response = owner.post("/api/admin/jobs/metrics_rollup/run")
    assert response.status_code == 403 and response.json()["detail"]["code"] == "admin_step_up_required"


def test_stale_trigger_can_be_requested_again(db):
    db.execute(text("DELETE FROM job_trigger"))
    db.execute(text("INSERT INTO job_trigger (job_name, requested_at) VALUES ('holiday_sync', now() - interval '1 hour')"))
    assert job_triggers.pending_since(db, "holiday_sync") is None
    assert job_triggers.request_run(db, "holiday_sync", admin_id=None) is True
    with pytest.raises(ValueError):
        job_triggers.request_run(db, "file_trash_purge", admin_id=None)


# ── E-Mail erneut senden ──────────────────────────────────────────────────────────────────


def test_retry_failed_notification_only(db):
    user = make_app_user(db, email=f"retry-{uuid.uuid4().hex[:6]}@example.com", role_code="admin")
    failed = Notification(tenant_id=user.tenant_id, recipient_id=user.id, kind="todo.assigned", group_key="todo.new", status="failed", attempts=5, last_error="SMTP 550")
    skipped = Notification(tenant_id=user.tenant_id, recipient_id=user.id, kind="todo.assigned", group_key="todo.new", status="skipped", skip_reason="preference_off")
    db.add_all([failed, skipped])
    db.flush()
    owner = _client(db, _admin(db))
    assert owner.post(f"/api/admin/notifications/log/{skipped.public_id}/retry").status_code == 409
    assert owner.post(f"/api/admin/notifications/log/{uuid.uuid4()}/retry").status_code == 404
    assert owner.post(f"/api/admin/notifications/log/{failed.public_id}/retry").status_code == 202
    db.refresh(failed)
    assert (failed.status, failed.attempts) == ("pending", 0)
    assert owner.post(f"/api/admin/notifications/log/{failed.public_id}/retry").status_code == 409
    assert _client(db, _admin(db, "support")).post(f"/api/admin/notifications/log/{failed.public_id}/retry").status_code == 403
    # Einmal-Links nicht: neuer Link nur über den eigenen Weg mit Passkey
    reset = Notification(tenant_id=user.tenant_id, recipient_id=user.id, kind="account.password_reset", group_key="account.password_reset", status="failed", attempts=5)
    db.add(reset)
    db.flush()
    assert owner.post(f"/api/admin/notifications/log/{reset.public_id}/retry").status_code == 409


# ── Sammelaktionen ──────────────────────────────────────────────────────────────────────────


def _plan(db, code: str, **values) -> Plan:
    plan = Plan(code=code, name=f"Plan {code}", **values)
    db.add(plan)
    db.flush()
    return plan


def test_bulk_subscription_preview_and_apply(db):
    small = _plan(db, f"s{uuid.uuid4().hex[:6]}", price_monthly_rp=1000, price_yearly_rp=10000, included_user_limit=1)
    big = _plan(db, f"b{uuid.uuid4().hex[:6]}", price_monthly_rp=3000, price_yearly_rp=30000)
    first, second = make_tenant(db, "Bulk A"), make_tenant(db, "Bulk B")
    for tenant in (first, second):
        tenant.plan_code = big.code
    second.billing_cycle = "yearly"
    make_app_user(db, email=f"bulk-a1-{uuid.uuid4().hex[:6]}@example.com", tenant_id=first.id, role_code="admin")
    make_app_user(db, email=f"bulk-a2-{uuid.uuid4().hex[:6]}@example.com", tenant_id=first.id, role_code="writer")
    db.flush()
    owner = _client(db, _admin(db))
    missing = uuid.uuid4()
    body = {"tenant_ids": [str(first.public_id), str(second.public_id), str(missing)], "plan_code": small.code}

    preview = owner.post("/api/admin/tenants/bulk/subscription/preview", json=body).json()
    items = {item["id"]: item for item in preview["items"]}
    assert items[str(first.public_id)]["new_price_rp"] == 1000 and items[str(second.public_id)]["new_price_rp"] == 10000
    assert items[str(first.public_id)]["exceeds_user_limit"] is True
    assert items[str(missing)]["found"] is False
    assert db.get(type(first), first.id).plan_code == big.code  # Vorschau ändert nichts

    result = owner.post("/api/admin/tenants/bulk/subscription", json=body).json()
    outcomes = {item["id"]: item["outcome"] for item in result["items"]}
    assert outcomes == {str(first.public_id): "ok", str(second.public_id): "ok", str(missing): "not_found"}
    db.expire_all()
    assert db.get(type(first), first.id).plan_code == small.code
    assert db.get(type(second), second.id).billing_cycle == "yearly"  # übrige Abo-Daten bleiben
    assert len([d for d in _audit(db, "admin.tenant_subscription_updated") if d.get("bulk")]) >= 2

    assert owner.post("/api/admin/tenants/bulk/subscription", json={**body, "plan_code": "gibt-es-nicht"}).status_code == 400
    too_many = {"tenant_ids": [str(uuid.uuid4()) for _ in range(101)], "plan_code": small.code}
    assert owner.post("/api/admin/tenants/bulk/subscription/preview", json=too_many).status_code == 422
    support = _client(db, _admin(db, "support"), step_up=False)
    assert support.post("/api/admin/tenants/bulk/subscription/preview", json=body).status_code == 403
    assert support.post("/api/admin/tenants/bulk/subscription", json=body).status_code == 403
    assert _client(db, _admin(db), step_up=False).post("/api/admin/tenants/bulk/subscription", json=body).status_code == 403


def test_bulk_announcement_preview_send_and_limit(db, monkeypatch):
    tenant = make_tenant(db, "Mitteilung Verein")
    empty = make_tenant(db, "Ohne Admins")
    admin_user = make_app_user(db, email=f"ann-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="admin")
    make_app_user(db, email=f"ann-r-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="reader")
    owner = _client(db, _admin(db))
    body = {"tenant_ids": [str(tenant.public_id), str(empty.public_id)], "subject": "Wartung am Samstag", "message": "Zeile 1\n<b>Zeile 2</b>"}

    preview = owner.post("/api/admin/tenants/bulk/announcement/preview", json=body).json()
    assert preview["total_recipients"] == 1
    assert "Wartung am Samstag" in preview["sample_subject"] and "<b>Zeile 2</b>" in preview["sample_text"]
    assert db.scalar(select(Notification).where(Notification.recipient_id == admin_user.id)) is None

    result = owner.post("/api/admin/tenants/bulk/announcement", json=body).json()
    assert result["recipients"] == 1
    outcomes = {item["id"]: item["outcome"] for item in result["items"]}
    assert outcomes[str(tenant.public_id)] == "ok" and outcomes[str(empty.public_id)] == "unchanged"
    sent = db.scalar(select(Notification).where(Notification.recipient_id == admin_user.id))
    assert sent.kind == "platform.announcement" and sent.payload["subject"] == "Wartung am Samstag"
    details = _audit(db, "admin.tenant_announcement_sent")[-1]
    assert details["recipients"] == 1 and "Wartung" not in str(details)

    from app.services import admin_bulk_service

    monkeypatch.setattr(admin_bulk_service, "MAX_ANNOUNCEMENT_RECIPIENTS", 0)
    assert owner.post("/api/admin/tenants/bulk/announcement", json=body).json()["detail"]["code"] == "too_many_recipients"


def test_announcement_renders_escaped_and_can_be_switched_off(db):
    from app.notifications.catalog import CATEGORIES, KINDS
    from app.notifications.render import render

    assert CATEGORIES[KINDS["platform.announcement"].category].configurable is True
    assert CATEGORIES[KINDS["platform.charge_reminder"].category].configurable is False
    rendered = render(
        lang="fr", group="platform.announcement", items=[{"subject": "Info", "message": "<script>x</script>"}],
        recipient_name="Anna", tenant_name="Club", base_url=None, can_login=True,
    )
    assert "<script>" not in rendered.html and "&lt;script&gt;" in rendered.html


def _charge(db, tenant, *, period_start: date, status: str = "open") -> TenantCharge:
    charge = TenantCharge(
        tenant_id=tenant.id, tenant_name=tenant.name, period_start=period_start, period_end=period_start + timedelta(days=29),
        billing_cycle="monthly", amount_rp=2500, status=status, paid_on=period_start if status == "paid" else None,
    )
    db.add(charge)
    db.flush()
    return charge


def test_bulk_charges_and_reminders(db):
    tenant = make_tenant(db, "Mahn-Verein")
    admin_user = make_app_user(db, email=f"dun-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="admin")
    overdue = _charge(db, tenant, period_start=swiss_today() - timedelta(days=90))
    fresh = _charge(db, tenant, period_start=swiss_today())
    other = _charge(db, tenant, period_start=swiss_today() - timedelta(days=200))
    owner = _client(db, _admin(db))

    # Mahnung: nur überfällig
    assert owner.post(f"/api/admin/cashflow/charges/{fresh.id}/reminder").json()["detail"]["code"] == "not_overdue"
    preview = owner.post(f"/api/admin/cashflow/charges/{overdue.id}/reminder/preview").json()
    assert preview["level"] == 1 and preview["recipients"] == 1
    sent = owner.post(f"/api/admin/cashflow/charges/{overdue.id}/reminder").json()
    assert sent["level"] == 1 and sent["recipients"] == 1
    db.refresh(overdue)
    assert overdue.reminder_level == 1 and overdue.reminder_sent_at is not None
    notification = db.scalar(select(Notification).where(Notification.recipient_id == admin_user.id, Notification.kind == "platform.charge_reminder"))
    assert notification.payload == {"charge_id": str(overdue.id), "level": 1}
    assert owner.post(f"/api/admin/cashflow/charges/{overdue.id}/reminder").json()["detail"]["code"] == "too_soon"

    from app.notifications import platform as platform_notices

    items = platform_notices.charge_reminder_items_for(db, [notification], admin_user.id, base_url="https://app.example.com")
    assert items[notification.id]["amount_rp"] == 2500

    # Sammelaktion: bezahlt/erlassen
    body = {"charge_ids": [str(overdue.id), str(other.id), str(uuid.uuid4())], "status": "paid"}
    result = owner.post("/api/admin/cashflow/charges/bulk", json=body).json()
    assert [item["outcome"] for item in result["items"]] == ["ok", "ok", "not_found"]
    db.expire_all()
    assert db.get(TenantCharge, overdue.id).status == "paid" and db.get(TenantCharge, overdue.id).paid_on is not None
    # Bezahlt: die vorgemerkte Mahnung gilt als überholt
    assert platform_notices.charge_reminder_items_for(db, [notification], admin_user.id) == {}
    again = owner.post("/api/admin/cashflow/charges/bulk", json={**body, "status": "waived"}).json()
    assert [item["outcome"] for item in again["items"]][:2] == ["ok", "ok"]
    assert owner.post("/api/admin/cashflow/charges/bulk", json={**body, "status": "open"}).status_code == 422
    assert _client(db, _admin(db), step_up=False).post("/api/admin/cashflow/charges/bulk", json=body).status_code == 403
    assert _client(db, _admin(db, "support")).post(f"/api/admin/cashflow/charges/{fresh.id}/reminder").status_code == 403


# ── Domains ────────────────────────────────────────────────────────────────────────────────


def test_domain_detail_and_check(db, monkeypatch):
    tenant = make_tenant(db, "Domain-Verein")
    domain = make_tenant_domain(db, tenant.id, domain=f"d{uuid.uuid4().hex[:6]}.example.org")
    from app.services import domain_verification_service, traefik_config_service

    monkeypatch.setattr(traefik_config_service, "target_host_for_purpose", lambda purpose: "app.example.net")
    monkeypatch.setattr(domain_verification_service, "_resolve_ips", lambda host: {"203.0.113.7"})
    expires = datetime.now(timezone.utc) + timedelta(days=5)
    calls = []
    monkeypatch.setattr(domain_health_check_service, "_read_certificate", lambda ip, name: calls.append((ip, name)) or (expires, "ok"))
    monkeypatch.setattr(domain_health_check_service, "is_booked", lambda db, domain_id: True)
    # _check_one öffnet eine eigene Session - im Test dieselbe
    from app.core import db as core_db

    class _Same:
        """Dieselbe Test-Session, ob als ``with SessionLocal() as db`` oder über ``system_session``
        (bindet den Systemkontext und schliesst am Ende - hier ohne die Test-Session zu schliessen)."""

        def __init__(self):
            self._saved = dict(db.info)

        def __getattr__(self, name):
            return getattr(db, name)

        def __enter__(self):
            return db

        def __exit__(self, *args):
            return False

        def close(self):
            db.info.clear()
            db.info.update(self._saved)

    monkeypatch.setattr(core_db, "SessionLocal", lambda: _Same())
    owner = _client(db, _admin(db))

    checked = owner.post(f"/api/admin/domains/{domain.public_id}/check").json()
    assert checked["check_code"] == "ok" and checked["expected_ips"] == ["203.0.113.7"] and checked["found_ips"] == ["203.0.113.7"]
    assert checked["cert_expires_at"] is not None and calls == [("203.0.113.7", domain.domain)]
    assert owner.get(f"/api/admin/domains/{domain.public_id}").json()["check_code"] == "ok"
    assert owner.get(f"/api/admin/domains/{uuid.uuid4()}").status_code == 404
    assert _client(db, _admin(db, "support")).post(f"/api/admin/domains/{domain.public_id}/check").status_code == 403

    # DNS zeigt woanders hin: kein TLS-Handshake zu fremden Hosts
    monkeypatch.setattr(domain_verification_service, "_resolve_ips", lambda host: {"203.0.113.7"} if host == "app.example.net" else {"198.51.100.9"})
    calls.clear()
    detail = domain_health_check_service.check_domain(domain, booked=True)
    assert detail["code"] == "dns_mismatch" and calls == [] and domain.is_healthy is False

    db.execute(text("DELETE FROM job_trigger"))
    assert owner.post("/api/admin/domains/check").json()["requested"] is True
    assert owner.post("/api/admin/domains/check").json()["requested"] is False


def test_domain_cert_check(db):
    from app.services.system_health_service import _check_domain_certs

    tenant = make_tenant(db, "Zertifikat-Verein")
    now = datetime.now(timezone.utc)
    db.execute(text("UPDATE tenant_domain SET cert_expires_at = NULL"))
    domain = make_tenant_domain(db, tenant.id, domain=f"c{uuid.uuid4().hex[:6]}.example.org")
    assert _check_domain_certs(db, now).status == "ok"
    domain.cert_expires_at = now + timedelta(days=3)
    db.flush()
    check = _check_domain_certs(db, now)
    assert check.status == "warning" and check.params["expiring"] == 1
    domain.cert_expires_at = now - timedelta(days=1)
    db.flush()
    assert _check_domain_certs(db, now).status == "critical"
