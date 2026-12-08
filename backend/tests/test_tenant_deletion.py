"""Organisation löschen erst nach Frist (1.13, Bedrohungsmodell-Review TM-05).

DELETE /api/admin/tenants/{id} merkt nur noch vor: die Organisation ist ab sofort gesperrt (keine
Anmeldung, keine Sitzung, öffentliche Links und Abgabebox wie unbekannt), die Daten bleiben. Jeder
Owner kann abbrechen; nach Ablauf der Frist löscht der Job ``tenant_deletion_purge`` endgültig.
Sofort löschen nur über die Server-Konsole mit ``--immediately``.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.routes import admin as admin_routes
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.admin_step_up import PURPOSES, require_step_up
from app.core.background_loops import BACKGROUND_LOCK_IDS
from app.core.config import settings
from app.core.db import get_db
from app.core.job_registry import JOB_DEFINITIONS
from app.core.security import create_session_token, validate_session_token
from app.models import Participant, PlatformAdmin, Tenant
from app.schemas.submission import SubmissionLinkCreate
from app.services import share_link_service, tenant_deletion_service
from app.services.submission_link_service import SubmissionLinkService
from tests.factories import make_app_user, make_participant, make_tenant
from tests.test_abgabebox_link_bound_functions import _as_abgabebox
from tests.test_auth_hardening import PASSWORD, _login


def _admin(db, role: str = "owner") -> CurrentAdmin:
    row = PlatformAdmin(email=f"td-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name="Lösch Admin", role=role, is_active=True)
    db.add(row)
    db.flush()
    return CurrentAdmin(admin_id=row.id, admin_public_id=row.public_id, email=row.email, display_name=row.display_name, role=role)


def _client(db, actor: CurrentAdmin) -> TestClient:
    """Passkey-Bestätigung ersetzt (eigene Tests in test_admin_step_up), Rolle wird echt geprüft."""
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    for purpose in PURPOSES:
        app.dependency_overrides[require_step_up(purpose)] = lambda: actor
    return TestClient(app)


@pytest.fixture
def alerts(monkeypatch):
    from app.auth_security import admin_action_alert

    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(admin_action_alert, "alert", lambda db, action, **kwargs: sent.append((action, kwargs)) or True)
    return sent


def _tenant_with_data(db, name: str = "Lösch Organisation"):
    tenant = make_tenant(db, f"{name} {uuid.uuid4().hex[:6]}")
    user = make_app_user(db, email=f"td-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="writer")
    make_participant(db, tenant.id, "Bleibt Erhalten")
    return tenant, user


def _audit(db, action: str, entity_id: int) -> list:
    return db.execute(text("SELECT actor_email, tenant_id, details_json AS details FROM audit_log WHERE action = :a AND entity_id = :id"),
                      {"a": action, "id": entity_id}).all()


# ── Vormerken über das Adminportal ─────────────────────────────────────────────────────


def test_delete_route_only_schedules_locks_and_keeps_data(db, alerts):
    actor = _admin(db)
    tenant, user = _tenant_with_data(db)
    participants = db.query(Participant).filter(Participant.tenant_id == tenant.id).count()
    before = datetime.now(UTC)

    response = _client(db, actor).delete(f"/api/admin/tenants/{tenant.public_id}")

    assert response.status_code == 200, response.text
    body = response.json()
    due = datetime.fromisoformat(body["deletion_due_at"])
    assert timedelta(days=settings.tenant_deletion_grace_days) - timedelta(minutes=1) <= due - before <= timedelta(days=settings.tenant_deletion_grace_days, minutes=1)
    db.expire_all()
    row = db.get(Tenant, tenant.id)
    assert row is not None and row.deletion_requested_by_admin_id == actor.admin_id
    # Daten unverändert
    assert db.query(Participant).filter(Participant.tenant_id == tenant.id).count() == participants >= 1
    assert db.get(type(user), user.id) is not None
    assert [action for action, _ in alerts] == ["tenant_deletion_scheduled"]
    assert alerts[0][1]["due_at"] == row.deletion_due_at
    [audit] = _audit(db, "admin.tenant_deletion_scheduled", tenant.id)
    assert audit.actor_email == actor.email and audit.tenant_id == tenant.id

    # Zweites Vormerken: Frist läuft nicht neu an
    again = _client(db, actor).delete(f"/api/admin/tenants/{tenant.public_id}")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "tenant_deletion_already_scheduled"
    db.expire_all()
    assert db.get(Tenant, tenant.id).deletion_due_at == row.deletion_due_at


def test_support_admin_cannot_schedule_or_cancel(db, alerts):
    tenant, _user = _tenant_with_data(db)
    support = _client(db, _admin(db, role="support"))
    assert support.delete(f"/api/admin/tenants/{tenant.public_id}").status_code == 403
    tenant_deletion_service.schedule(db, tenant.id, admin_id=None)
    assert support.post(f"/api/admin/tenants/{tenant.public_id}/deletion/cancel").status_code == 403
    db.expire_all()
    assert db.get(Tenant, tenant.id).deletion_due_at is not None
    assert alerts == []


def test_unknown_tenant_is_404(db, alerts):
    client = _client(db, _admin(db))
    assert client.delete(f"/api/admin/tenants/{uuid.uuid4()}").status_code == 404
    assert client.post(f"/api/admin/tenants/{uuid.uuid4()}/deletion/cancel").status_code == 404


# ── Sperre ─────────────────────────────────────────────────────────────────────────────


def _valid(db, token) -> bool:
    """Sitzung gültig? validate_session_token bindet bei Erfolg den Mandanten des Kontos (RLS
    fail-closed, 1.14) - wie eine Anfrage; für die nächste Prüfung wieder lösen."""
    from app.core.tenant_scope import bind_tenant_scope

    try:
        return validate_session_token(db, token) is not None
    finally:
        bind_tenant_scope(db, None)


def test_scheduled_tenant_blocks_sessions_and_login_but_not_other_tenants(db, alerts):
    tenant, user = _tenant_with_data(db)
    other, other_user = _tenant_with_data(db, "Andere Organisation")
    token, other_token = create_session_token(user.id), create_session_token(other_user.id)
    assert _valid(db, token)

    tenant_deletion_service.schedule(db, tenant.id, admin_id=None)
    db.expire_all()

    assert not _valid(db, token)
    assert _valid(db, other_token)
    with pytest.raises(HTTPException) as exc_info:
        _login(db, user.email, PASSWORD)
    assert exc_info.value.status_code == 403 and exc_info.value.detail["code"] == "tenant_locked"
    result, _response = _login(db, other_user.email, PASSWORD)
    assert result.authenticated

    # Nach dem Abbruch gilt die alte Sitzung wieder (Daten und Konten unverändert)
    tenant_deletion_service.cancel(db, tenant.id)
    db.expire_all()
    assert _valid(db, token)


def test_scheduled_tenant_hides_share_links(db, alerts):
    tenant, user = _tenant_with_data(db)
    link = share_link_service.create_for_files(db, tenant_id=tenant.id, name="Fotos", file_ids=[uuid.uuid4()], expires_at=None, created_by=user.id)
    assert share_link_service.resolve_active(db, link.token) is not None
    tenant_deletion_service.schedule(db, tenant.id, admin_id=None)
    db.expire_all()
    assert share_link_service.resolve_active(db, link.token) is None


def test_scheduled_tenant_hides_calendar_feed(db, alerts):
    from tests.test_calendar_feeds import _enable, _fetch, _token, _user

    tenant = make_tenant(db, f"Kalender Organisation {uuid.uuid4().hex[:6]}")
    _app_user, user = _user(db, tenant.id)
    token = _token(_enable(db, user))
    assert _fetch(db, token).status_code == 200
    tenant_deletion_service.schedule(db, tenant.id, admin_id=None)
    db.expire_all()
    with pytest.raises(HTTPException) as exc_info:
        _fetch(db, token)
    assert exc_info.value.status_code == 404


@pytest.mark.owner_setup(reason="wechselt per SESSION AUTHORIZATION auf die Laufzeitrolle der Abgabebox (nur als Eigentümerin möglich)")
def test_abgabebox_sees_the_lock_only_for_the_tenant_of_its_link(db, alerts):
    tenant, other = make_tenant(db), make_tenant(db)
    links = SubmissionLinkService()
    link = links.create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    other_link = links.create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=other.id)
    sql = "SELECT public.abgabebox_tenant_locked()"

    rows, error = _as_abgabebox(db, sql, link_token=link.token)
    assert error is None and rows[0][0] is False
    tenant_deletion_service.schedule(db, tenant.id, admin_id=None)
    rows, error = _as_abgabebox(db, sql, link_token=link.token)
    assert error is None and rows[0][0] is True
    rows, error = _as_abgabebox(db, sql, link_token=other_link.token)
    assert error is None and rows[0][0] is False
    # Ohne Link: nichts (kein Mandant)
    rows, error = _as_abgabebox(db, sql)
    assert error is None and rows[0][0] is False
    # Weiterhin kein Recht auf tenant selbst
    rows, error = _as_abgabebox(db, "SELECT deletion_due_at FROM tenant", link_token=link.token)
    assert rows is None and "permission denied" in error


# ── Abbrechen ──────────────────────────────────────────────────────────────────────────


def test_cancel_restores_access_and_alerts(db, alerts):
    actor = _admin(db)
    tenant, _user = _tenant_with_data(db)
    client = _client(db, actor)
    assert client.delete(f"/api/admin/tenants/{tenant.public_id}").status_code == 200

    response = client.post(f"/api/admin/tenants/{tenant.public_id}/deletion/cancel")

    assert response.status_code == 200 and response.json()["deletion_due_at"] is None
    db.expire_all()
    row = db.get(Tenant, tenant.id)
    assert row.deletion_due_at is None and row.deletion_scheduled_at is None and row.deletion_requested_by_admin_id is None
    assert [action for action, _ in alerts] == ["tenant_deletion_scheduled", "tenant_deletion_cancelled"]
    assert len(_audit(db, "admin.tenant_deletion_cancelled", tenant.id)) == 1
    again = client.post(f"/api/admin/tenants/{tenant.public_id}/deletion/cancel")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "tenant_deletion_not_scheduled"


# ── Job nach Ablauf der Frist (Zeitreise über now=) ────────────────────────────────────


def test_purge_deletes_only_after_the_grace_period(db, alerts):
    tenant, _user = _tenant_with_data(db)
    untouched, _other = _tenant_with_data(db, "Unbeteiligt")
    scheduled = tenant_deletion_service.schedule(db, tenant.id, admin_id=None)
    due = scheduled.deletion_due_at

    assert tenant_deletion_service.purge_due(db, now=due - timedelta(minutes=1)) == {"deleted": 0, "failed": 0}
    db.expire_all()
    assert db.get(Tenant, tenant.id) is not None

    assert tenant_deletion_service.purge_due(db, now=due + timedelta(seconds=1)) == {"deleted": 1, "failed": 0}
    db.expire_all()
    assert db.get(Tenant, tenant.id) is None
    assert db.get(Tenant, untouched.id) is not None
    [audit] = _audit(db, "admin.tenant_deleted", tenant.id)
    assert audit.tenant_id is None and audit.actor_email == "job:tenant_deletion_purge"
    assert [(action, kwargs.get("system_actor")) for action, kwargs in alerts] == [("tenant_deleted", "jobActor")]


def test_purge_skips_cancelled_schedule(db, alerts):
    tenant, _user = _tenant_with_data(db)
    due = tenant_deletion_service.schedule(db, tenant.id, admin_id=None).deletion_due_at
    tenant_deletion_service.cancel(db, tenant.id)
    assert tenant_deletion_service.purge_due(db, now=due + timedelta(days=30)) == {"deleted": 0, "failed": 0}
    db.expire_all()
    assert db.get(Tenant, tenant.id) is not None


def test_purge_failure_keeps_schedule_and_logs(db, alerts, monkeypatch):
    tenant, _user = _tenant_with_data(db)
    due = tenant_deletion_service.schedule(db, tenant.id, admin_id=None).deletion_due_at

    def boom(db_, tenant_id):
        raise RuntimeError("Speicher nicht erreichbar")

    recorded: list = []
    monkeypatch.setattr(tenant_deletion_service, "delete_now", boom)
    # Session.rollback() verwirft in der Test-Session auch die äussere Testtransaktion (conftest.db)
    monkeypatch.setattr(db, "rollback", lambda: None)
    monkeypatch.setattr(tenant_deletion_service, "record_system_error", lambda db_, *, exc: recorded.append(exc))
    assert tenant_deletion_service.purge_due(db, now=due + timedelta(seconds=1)) == {"deleted": 0, "failed": 1}
    db.expire_all()
    assert db.get(Tenant, tenant.id).deletion_due_at == due
    assert len(recorded) == 1 and alerts == []


def test_job_is_registered_with_its_own_lock():
    assert BACKGROUND_LOCK_IDS["tenant_deletion_purge"] == 202600810
    [job] = [job for job in JOB_DEFINITIONS if job.name == "tenant_deletion_purge"]
    assert job.service == "job-worker" and job.interval_seconds == 3600


# ── Server-Konsole ─────────────────────────────────────────────────────────────────────


def _cli(db, monkeypatch, *argv) -> int:
    from app import admin_cli

    def same():
        yield db

    monkeypatch.setattr(admin_cli, "SessionLocal", contextmanager(same))
    return admin_cli.main(list(argv))


def test_cli_without_flag_only_schedules(db, alerts, monkeypatch):
    tenant, _user = _tenant_with_data(db)
    assert _cli(db, monkeypatch, "delete-tenant", "--tenant", str(tenant.public_id), "--confirm-name", tenant.name) == 0
    db.expire_all()
    assert db.get(Tenant, tenant.id).deletion_due_at is not None
    assert [action for action, _ in alerts] == ["tenant_deletion_scheduled"]


def test_cli_immediately_deletes_with_exact_name_only(db, alerts, monkeypatch):
    tenant, _user = _tenant_with_data(db)
    assert _cli(db, monkeypatch, "delete-tenant", "--tenant", str(tenant.public_id), "--confirm-name", "falsch", "--immediately") == 1
    db.expire_all()
    assert db.get(Tenant, tenant.id) is not None and alerts == []

    assert _cli(db, monkeypatch, "delete-tenant", "--tenant", str(tenant.public_id), "--confirm-name", tenant.name, "--immediately") == 0
    db.expire_all()
    assert db.get(Tenant, tenant.id) is None
    assert [(action, kwargs["actor"], kwargs["sync"]) for action, kwargs in alerts] == [("tenant_deleted", None, True)]
    [audit] = _audit(db, "admin.tenant_deleted", tenant.id)
    assert audit.actor_email == "cli" and audit.details["via"] == "cli_immediately"


def test_cli_rejects_malformed_or_unknown_tenant(db, alerts, monkeypatch):
    assert _cli(db, monkeypatch, "delete-tenant", "--tenant", "kein-uuid", "--confirm-name", "x", "--immediately") == 2
    assert _cli(db, monkeypatch, "delete-tenant", "--tenant", str(uuid.uuid4()), "--confirm-name", "x", "--immediately") == 1
    assert alerts == []
