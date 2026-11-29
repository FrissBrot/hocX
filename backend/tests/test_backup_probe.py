"""«Verbindung jetzt prüfen» (Backup 1.7, Migration 0291): Anfrage nur owner mit Passkey und Audit,
Prüfung im Worker gegen ein echtes Borg-Repository (Lesen, Schreiben, Sperren)."""
from __future__ import annotations

import os
import subprocess
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text, update

from app.api.routes import admin_backups
from app.backup import probe
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.db import SessionLocal, get_db
from app.models import BackupJob, BackupRestoreJob, BackupSettings, PlatformAdmin
from app.services import backup_admin_service as svc
from app.services.admin_mfa_service import AdminMfaService
from app.workers import backup_worker
from tests.backup_support import backup_env  # noqa: F401 - Fixture
from tests.backup_support import requires_borg
from tests.soft_passkey import SoftPasskey, step_up_header
from tests.storage_support import committed_storage, requires_s3  # noqa: F401 - Fixture

RP_ID = "admin.probe.example"
ORIGIN = f"https://{RP_ID}"
PATH = "/api/admin/backups/probe"


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.setenv("BACKUP_ENABLED", "true")
    import app.services.admin_mfa_service as mfa

    monkeypatch.setattr(mfa.settings, "traefik_admin_domain", RP_ID)
    monkeypatch.setattr(admin_backups, "enforce_rate_limit", lambda *args, **kwargs: None)
    monkeypatch.setattr(mfa, "enforce_rate_limit", lambda *args, **kwargs: None)


def _owner_with_passkey(db, role: str = "owner") -> tuple[PlatformAdmin, SoftPasskey]:
    admin = PlatformAdmin(email=f"{role}-{uuid.uuid4().hex[:6]}@example.com", password_hash="x", display_name=role, role=role)
    db.add(admin)
    db.flush()
    actor = CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role)
    passkey = SoftPasskey()
    service = AdminMfaService()
    start = service.start_self_passkey_registration(db, actor, request_host=RP_ID, request_origin=ORIGIN)
    service.complete_self_passkey_registration(db, actor, flow_token=start.flow_token, label="p", credential=passkey.create(start.public_key, origin=ORIGIN))
    return admin, passkey


def _client(db, admin: PlatformAdmin) -> TestClient:
    app = FastAPI()
    app.include_router(admin_backups.router, prefix="/api/admin")
    current = CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=admin.role)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: current
    return TestClient(app)


def _header(db, admin, passkey) -> dict[str, str]:
    return step_up_header(db, admin.id, passkey, purpose="backup-settings", method="POST", path=PATH, rp_id=RP_ID, origin=ORIGIN)


def _audits(db) -> int:
    return int(db.execute(text("SELECT count(*) FROM audit_log WHERE action = 'backup.probe.request'")).scalar() or 0)


def _reset(db) -> None:
    db.execute(update(BackupSettings).values(probe_requested_at=None, probe_requested_by_email=None, probe_result=None))
    db.flush()


def test_probe_request_needs_owner_passkey_and_is_audited(db):
    _reset(db)
    admin, passkey = _owner_with_passkey(db)
    client = _client(db, admin)
    before = _audits(db)
    assert client.post(PATH).status_code == 403  # ohne Passkey
    assert client.post(PATH, headers=_step_up(db, admin, SoftPasskey())).status_code == 401  # fremder Schlüssel
    first = client.post(PATH, headers=_header(db, admin, passkey))
    assert first.status_code == 202, first.text
    assert first.json()["state"] == "pending" and first.json()["requested_by_email"] == admin.email
    # Doppelklick: dieselbe offene Anfrage, kein zweiter Audit-Eintrag
    second = client.post(PATH, headers=_header(db, admin, passkey))
    assert second.status_code == 202 and second.json()["requested_at"] == first.json()["requested_at"]
    assert _audits(db) == before + 1
    settings = client.get("/api/admin/backups/settings").json()
    assert settings["probe"]["state"] == "pending"


def _step_up(db, admin, passkey):
    return step_up_header(db, admin.id, passkey, purpose="backup-settings", method="POST", path=PATH, rp_id=RP_ID, origin=ORIGIN)


def test_probe_request_forbidden_for_support_and_when_disabled(db, monkeypatch):
    _reset(db)
    support, passkey = _owner_with_passkey(db, role="support")
    assert _client(db, support).post(PATH, headers=_header(db, support, passkey)).status_code == 403
    owner, owner_key = _owner_with_passkey(db)
    monkeypatch.setenv("BACKUP_ENABLED", "false")
    assert _client(db, owner).post(PATH, headers=_header(db, owner, owner_key)).status_code == 409


def test_stale_pending_request_can_be_renewed(db):
    _reset(db)
    old = datetime.now(UTC) - svc.PROBE_STALE - timedelta(minutes=1)
    _first, created = svc.request_probe(db, actor_email="a@example.com", now=old)
    assert created
    again, created_again = svc.request_probe(db, actor_email="b@example.com")
    assert created_again and again.requested_by_email == "b@example.com"


def test_probe_read_states(db):
    row = db.get(BackupSettings, 1)
    _reset(db)
    assert svc.probe_read(row).state == "idle"
    row.probe_requested_at = datetime(2026, 11, 27, 8, 0, tzinfo=UTC)
    assert probe.pending(row) and svc.probe_read(row).state == "pending"
    # wartet die Prüfung auf einen laufenden Auftrag, nennt der Zustand dessen Art (wartende zählen nicht)
    assert svc.probe_read(row, db).waiting_for is None
    queued = BackupJob(kind="backup", trigger="manual", options={}, state="queued")
    db.add(queued)
    db.flush()
    assert svc.probe_read(row, db).waiting_for is None
    queued.state = "running"
    db.flush()
    assert svc.probe_read(row, db).waiting_for == "backup"
    restore = BackupRestoreJob(kind="full", state="cutover", archive_name="a17", options={})
    db.add(restore)
    db.flush()
    assert svc.probe_read(row, db).waiting_for == "restore"
    db.delete(restore)
    db.delete(queued)
    db.flush()
    row.probe_result = {"requested_at": row.probe_requested_at.isoformat(), "finished_at": "2026-11-27T08:00:05+00:00", "ok": False,
                        "steps": {"read": {"state": "ok"}, "write": {"state": "failed", "code": "borg_write_denied"},
                                  "lock": {"state": "failed", "code": "borg_write_denied", "error": "nicht ausgeben"}}}
    read = svc.probe_read(row)
    assert read.state == "done" and read.ok is False and read.waiting_for is None and read.steps["write"].code == "borg_write_denied"
    assert "nicht ausgeben" not in read.model_dump_json()


# ── Worker gegen ein echtes Borg-Repository ─────────────────────────────────────────────────


def _request(db) -> None:
    db.execute(update(BackupSettings).values(probe_requested_at=datetime.now(UTC), probe_requested_by_email="owner@example.com", probe_result=None))
    db.commit()


def _result(db) -> dict:
    with SessionLocal() as fresh:
        return fresh.get(BackupSettings, 1).probe_result


@requires_borg
@requires_s3
def test_worker_probe_reads_writes_and_locks(backup_env):
    db, env, _ = backup_env
    _request(db)
    assert backup_worker.run_requested_probe(env) is True
    result = _result(db)
    assert result["ok"] is True, result
    assert {name: step["state"] for name, step in result["steps"].items()} == {"read": "ok", "write": "ok", "lock": "ok"}
    # erledigt: kein zweiter Lauf
    assert backup_worker.run_requested_probe(env) is False


@requires_borg
@requires_s3
def test_worker_probe_reports_lock_held_by_someone_else(backup_env, monkeypatch):
    db, env, _ = backup_env
    monkeypatch.setattr(probe, "PROBE_LOCK_WAIT_SECONDS", 1)
    holder = subprocess.Popen(env.borg._argv(["with-lock"], "::", "sleep", "30"), env=env.borg.env(),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        lock_dir = os.path.join(str(env.config.repository_url_override), "lock.exclusive")
        for _ in range(100):
            if os.path.exists(lock_dir):
                break
            time.sleep(0.1)
        assert os.path.exists(lock_dir), "Halter hat die Sperre nicht bekommen"
        _request(db)
        started = time.monotonic()
        assert backup_worker.run_requested_probe(env) is True
    finally:
        holder.kill()
        holder.wait()
    waited = time.monotonic() - started
    result = _result(db)
    assert result["ok"] is False
    # auch «borg info» braucht die Sperre: Lesen und Schreiben bleiben unbestimmt, nicht «fehlgeschlagen»
    assert result["steps"]["read"] == {"state": "skipped", "code": None}
    assert result["steps"]["write"] == {"state": "skipped", "code": None}
    assert result["steps"]["lock"] == {"state": "failed", "code": "borg_lock_timeout"}
    # die Probe wartet nur die kurze Frist, nicht das Ende des Halters (30 s) oder BACKUP_LOCK_WAIT_SECONDS
    assert waited < 15, waited
    # eine gehaltene Sperre macht das Repository nicht «unerreichbar»
    assert (db.get(BackupSettings, 1, populate_existing=True).repository_status or {}).get("error_code") != "lock_timeout"


@requires_borg
@requires_s3
def test_worker_probe_reports_read_failure_and_skips_rest(backup_env):
    db, env, _ = backup_env
    env.config.passphrase_file.write_text("falsch\n")
    _request(db)
    assert backup_worker.run_requested_probe(env) is True
    result = _result(db)
    assert result["ok"] is False
    assert result["steps"]["read"] == {"state": "failed", "code": "borg_passphrase_wrong"}
    assert result["steps"]["write"]["state"] == result["steps"]["lock"]["state"] == "skipped"
