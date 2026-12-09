"""Backups an mehrere Orte (1.14, Register H-08).

Mehrere Borg-Ziele nebeneinander (eines fällt aus), «unveränderliches» Ziel ohne Retention,
Restore aus dem zweiten Ziel, Verbindungsprüfung je Ziel, Abgleich der Ziele mit Alarm, Bewertung
je Ziel (Adminportal, Systemstatus) und: keine Secrets in Status, Ereignissen oder Logs.
"""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.api.routes import admin_backups
from app.backup import jobs
from app.backup.borg import Borg
from app.backup.config import BackupConfigError, load_config, load_targets
from app.backup.run_backup import RunEnv
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.admin_step_up import require_step_up
from app.core.db import engine, get_db, system_session
from app.models import (
    BackupContent,
    BackupEvent,
    BackupJob,
    BackupRestoreJob,
    BackupSet,
    BackupSettings,
    BackupTarget,
    StoredFile,
    Tenant,
)
from app.services import backup_admin_service as svc
from app.services import system_health_service, tenant_import_service
from app.workers import backup_worker
from tests.backup_support import backup_env  # noqa: F401 - Fixture
from tests.backup_support import local_config, put_object, requires_borg, run_backup_job
from tests.storage_support import committed_storage, make_committed_tenant, requires_s3  # noqa: F401 - Fixture

PASSPHRASE = "test-passphrase-not-secret"


# --- Konfiguration (ohne Datenbank) -----------------------------------------------------------------


def _target_env(monkeypatch, n: int, tmp_path, **values: str) -> None:
    key = tmp_path / f"t{n}-key"
    key.write_text("platzhalter-kein-schluessel\n")
    passphrase = tmp_path / f"t{n}-pass"
    passphrase.write_text("geheime-passphrase-ziel\n")
    known = tmp_path / f"t{n}-known"
    known.write_text("u2.example.net ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAItest\n")
    defaults = {"ENABLED": "true", "NAME": f"Ziel Nummer {n}", "HOST": f"u{n}.example.net", "USER": f"u{n}",
                "SSH_KEY_FILE": str(key), "PASSPHRASE_FILE": str(passphrase), "KNOWN_HOSTS_FILE": str(known)}
    for name, value in {**defaults, **values}.items():
        monkeypatch.setenv(f"BACKUP_TARGET{n}_{name}", value)


def test_targets_load_independently_and_invalid_one_is_isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("BACKUP_ENABLED", "true")
    monkeypatch.setenv("BACKUP_REPOSITORY_URL", str(tmp_path / "repo1"))
    (tmp_path / "p1").write_text("x\n")
    monkeypatch.setenv("BACKUP_PASSPHRASE_FILE", str(tmp_path / "p1"))
    monkeypatch.setenv("BACKUP_WORK_DIR", str(tmp_path / "work"))
    _target_env(monkeypatch, 2, tmp_path, IMMUTABLE="true", INTERVAL_HOURS="12", KEEP_DAILY="30")
    _target_env(monkeypatch, 3, tmp_path, HOST="host;rm -rf /")
    configs, errors = load_targets()
    assert [c.target_id for c in configs] == [1, 2]
    assert list(errors) == [3] and "BACKUP_TARGET3_HOST" in errors[3] and "rm -rf" not in errors[3]
    second = configs[1]
    assert second.immutable and second.policy.interval_hours == 12 and second.policy.keep_daily == 30
    assert second.repository_url == "ssh://u2@u2.example.net:23/./hocx-borg"
    # eigenes Arbeitsverzeichnis je Ziel (Borg-Cache, Security-Verzeichnis, Staging)
    assert configs[0].borg_base_dir == tmp_path / "work" / "borg"
    assert second.borg_base_dir == tmp_path / "work" / "targets" / "2" / "borg"
    assert second.staging_dir != configs[0].staging_dir
    # ohne BACKUP_ENABLED läuft kein weiteres Ziel
    monkeypatch.setenv("BACKUP_ENABLED", "false")
    assert not load_config(2).enabled
    with pytest.raises(BackupConfigError):
        load_config(4)


def test_fingerprint_tracks_identity_not_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("BACKUP_ENABLED", "true")
    _target_env(monkeypatch, 2, tmp_path)
    base = load_config(2)
    base_fp = base.fingerprint()
    summary = json.dumps(base.public_summary())
    assert "geheime-passphrase" not in summary and str(tmp_path) not in summary
    (tmp_path / "t2-pass").write_text("andere-passphrase\n")
    assert load_config(2).fingerprint() == base_fp  # Passphrase-Wechsel ist keine Umleitung
    monkeypatch.setenv("BACKUP_TARGET2_HOST", "fremd.example.net")
    assert load_config(2).fingerprint() != base_fp
    monkeypatch.setenv("BACKUP_TARGET2_HOST", "u2.example.net")
    (tmp_path / "t2-known").write_text("u2.example.net ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIother\n")
    assert load_config(2).fingerprint() != base_fp


# --- Abgleich der Ziele und Alarm ------------------------------------------------------------------


def test_sync_targets_reports_added_changed_removed(db, tmp_path):
    db.execute(update(BackupTarget).where(BackupTarget.id == 1).values(config_fingerprint=None))
    db.execute(BackupTarget.__table__.delete().where(BackupTarget.id != 1))
    first = local_config(tmp_path)
    second = replace(local_config(tmp_path, repository_url_override=str(tmp_path / "repo2")), target_id=2, name="Konto 2")
    changes = backup_worker.sync_targets(db, [first, second], {})
    # Ziel 1 ohne bisherigen Fingerabdruck (erster Start nach dem Update) ist keine Änderung
    assert changes == [{"target_id": 2, "name": "Konto 2", "change": "added"}]
    assert backup_worker.sync_targets(db, [first, second], {}) == []
    moved = replace(second, repository_url_override=str(tmp_path / "anderswo"))
    assert backup_worker.sync_targets(db, [first, moved], {}) == [{"target_id": 2, "name": "Konto 2", "change": "changed"}]
    assert backup_worker.sync_targets(db, [first], {}) == [{"target_id": 2, "name": "Konto 2", "change": "removed"}]
    row = db.get(BackupTarget, 2)
    assert row.configured is False and row.removed_at is not None
    # Ungültige Konfiguration: Ziel bleibt sichtbar, Status «configuration» ohne Werte
    backup_worker.sync_targets(db, [first], {3: "BACKUP_TARGET3_HOST fehlt oder ist ungültig"})
    assert db.get(BackupTarget, 3).repository_status["error_code"] == "configuration"
    # erst ungültig, dann gültig: das zählt als neues Ziel (kein Umleiten ohne Alarm)
    third = replace(second, target_id=3, name="Konto 3")
    assert backup_worker.sync_targets(db, [first, third], {}) == [{"target_id": 3, "name": "Konto 3", "change": "added"}]


# --- Bewertung je Ziel (Adminportal, Systemstatus) --------------------------------------------------


def _client(db, role: str = "owner") -> TestClient:
    app = FastAPI()
    app.include_router(admin_backups.router, prefix="/api/admin")
    current = CurrentAdmin(admin_id=1, admin_public_id=uuid.uuid4(), email=f"{role}@example.com", display_name=role, role=role)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: current
    app.dependency_overrides[require_step_up("backup-settings")] = lambda: current
    return TestClient(app)


def _second_target(db, **values) -> BackupTarget:
    db.execute(BackupTarget.__table__.delete().where(BackupTarget.id != 1))
    row = BackupTarget(id=2, name="Konto 2", configured=True, first_seen_at=datetime.now(UTC),
                       worker_config={"repository": "ssh://u2@u2.example.net:23/./hocx-borg"},
                       repository_status={"ok": True}, **values)
    db.add(row)
    db.flush()
    return row


def _set(db, target_id: int, hours: float) -> BackupSet:
    from app.backup.restore_core import schema_compatibility

    row = BackupSet(id=uuid.uuid4(), target_id=target_id, archive_name=f"hocx-rp-20261015T000000Z-{uuid.uuid4().hex}", state="completed",
                    snapshot_at=datetime.now(UTC) - timedelta(hours=hours), alembic_revision=schema_compatibility(None)["head"],
                    object_count=1, object_bytes=1, db_dump_bytes=10, tenants=[])
    db.add(row)
    db.flush()
    return row


def test_overdue_second_target_warns_per_target(db, monkeypatch):
    monkeypatch.setenv("BACKUP_ENABLED", "true")
    db.execute(update(BackupSettings).values(schedule_enabled=True, interval_hours=6))
    db.get(BackupTarget, 1).repository_status = {"ok": True}
    _second_target(db)
    _set(db, 1, 1)
    _set(db, 2, 30)  # Ziel 2: seit 30 h keine erfolgreiche Sicherung
    now = datetime.now(UTC)
    overall_1, problems_1 = svc.evaluate(db, now, 1)
    assert not any(p.code == "overdue" for p in problems_1)
    overall_2, problems_2 = svc.evaluate(db, now, 2)
    assert overall_2 == "critical" and any(p.code == "overdue" for p in problems_2)
    check = system_health_service._check_backup_targets(db, now, disabled=False)
    assert check.status == "critical" and check.params["target"] == 2 and check.params["code"] == "overdue"
    assert "u2.example.net" not in json.dumps(check.params)
    # Übersicht: schlechtester Zustand aller Ziele
    status = _client(db).get("/api/admin/backups/status").json()
    assert [t["id"] for t in status["targets"]] == [1, 2]
    assert status["targets"][1]["overall"] == "critical" and status["overall"] == "critical"
    assert status["targets"][1]["repository_url"] == "ssh://u2@u2.example.net:23/./hocx-borg"
    # Support sieht keine Adresse
    support = _client(db, role="support").get("/api/admin/backups/status").json()
    assert support["targets"][1]["repository_url"] is None


def test_restore_requires_explicit_matching_target_and_targets_are_not_creatable(db, monkeypatch):
    monkeypatch.setenv("BACKUP_ENABLED", "true")
    _second_target(db)
    on_two = _set(db, 2, 1)
    client = _client(db)
    wrong = client.post("/api/admin/restores/preview", json={"target_id": 1, "backup_set_id": str(on_two.id), "kind": "full"})
    assert wrong.status_code == 409
    right = client.post("/api/admin/restores/preview", json={"target_id": 2, "backup_set_id": str(on_two.id), "kind": "full"})
    assert right.status_code == 200 and right.json()["target_id"] == 2 and right.json()["target_name"] == "Konto 2"
    # ohne Ziel keine Vorschau (ausdrückliche Wahl)
    assert client.post("/api/admin/restores/preview", json={"backup_set_id": str(on_two.id), "kind": "full"}).status_code == 422
    # Backup nur an eingerichtete Ziele; Ziele lassen sich nicht anlegen
    assert client.post("/api/admin/backups", json={"target_id": 3}).status_code == 409
    created = client.post("/api/admin/backups", json={"target_id": 2})
    assert created.status_code == 202 and created.json()["target_id"] == 2
    assert not any(route.path.endswith("/targets") and "POST" in route.methods for route in admin_backups.router.routes)
    # Sicherungspunkte je Ziel
    listed = client.get("/api/admin/backups/sets?target_id=2").json()
    assert [row["id"] for row in listed] == [str(on_two.id)]


def test_probe_is_requested_per_target(db, monkeypatch):
    monkeypatch.setenv("BACKUP_ENABLED", "true")
    _second_target(db)
    client = _client(db)
    response = client.post("/api/admin/backups/probe?target_id=2")
    assert response.status_code == 202 and response.json()["state"] == "pending"
    assert db.get(BackupTarget, 2).probe_requested_at is not None
    assert db.get(BackupTarget, 1).probe_requested_at is None
    assert client.post("/api/admin/backups/probe?target_id=3").status_code == 409


# --- Echte Repositories ----------------------------------------------------------------------------


def _env_for(base: RunEnv, tmp_path, target_id: int, *, init: bool = True, **overrides) -> RunEnv:
    config = replace(local_config(tmp_path, batch_max_objects=3, repository_url_override=str(tmp_path / f"repo{target_id}"), **overrides),
                     target_id=target_id, name=f"Ziel {target_id}")
    borg = Borg(config)
    if init:
        borg.init()
    return replace(base, config=config, borg=borg)


def _register(db, envs: dict[int, RunEnv]) -> None:
    backup_worker.sync_targets(db, [env.config for env in envs.values()], {})


def _drain(envs: dict[int, RunEnv], *, kinds=("backup",), rounds: int = 20) -> None:
    """Arbeitet alle fälligen Aufträge der Arten ab, wie der Worker (ein Auftrag nach dem anderen)."""
    for _ in range(rounds):
        with system_session("test:backup") as db:
            db.execute(update(BackupJob).where(BackupJob.state == "queued", BackupJob.kind.notin_(kinds)).values(state="cancelled"))
            db.commit()
        ctx = jobs.claim(engine, BackupJob, "test-worker")
        if ctx is None:
            return
        backup_worker.run_job(envs, ctx)


@requires_borg
@requires_s3
def test_parallel_targets_one_failing_never_stops_the_others(backup_env, tmp_path, caplog):
    db, env, _ = backup_env
    put_object(db, f"uploads/targets/{uuid.uuid4().hex}.bin", b"mehrere Orte")
    second = _env_for(env, tmp_path, 2)
    # Ziel 3: Repository existiert nicht (z. B. Konto gesperrt, Schlüssel entfernt)
    broken = _env_for(env, tmp_path, 3, init=False)
    envs = {1: env, 2: second, 3: broken}
    _register(db, envs)
    caplog.set_level(logging.DEBUG)
    created = backup_worker.schedule_tick(db, datetime.now(UTC), [1, 2, 3])
    assert {"backup", "backup:t2", "backup:t3"} <= set(created)
    _drain(envs)
    db.expire_all()
    by_target = {job.target_id: job for job in db.scalars(select(BackupJob).where(BackupJob.kind == "backup"))}
    assert by_target[1].state == "completed", by_target[1].error_message
    assert by_target[2].state == "completed", by_target[2].error_message
    assert by_target[3].state in ("failed", "queued") and by_target[3].error_code
    sets = {row.target_id: row for row in db.scalars(select(BackupSet).where(BackupSet.state == "completed"))}
    assert set(sets) == {1, 2}
    # eigener Inhaltsindex je Repository: derselbe Inhalt steht an beiden Zielen
    contents = {(row.target_id, row.sha256) for row in db.scalars(select(BackupContent))}
    assert {sha for target, sha in contents if target == 1} == {sha for target, sha in contents if target == 2}
    # Status je Ziel, Ziel 3 nicht erreichbar, Ziel 1 unberührt davon
    assert db.get(BackupTarget, 1, populate_existing=True).repository_status["ok"] is True
    assert db.get(BackupTarget, 2, populate_existing=True).repository_status["ok"] is True
    assert db.get(BackupTarget, 3, populate_existing=True).repository_status["ok"] is False
    # Keine Secrets in Status, Konfiguration, Ereignissen oder Logs
    text = json.dumps([
        [row.repository_status, row.worker_config, row.probe_result] for row in db.scalars(select(BackupTarget))
    ] + [[event.message, event.details] for event in db.scalars(select(BackupEvent))], default=str)
    assert PASSPHRASE not in text and PASSPHRASE not in caplog.text


@requires_borg
@requires_s3
def test_immutable_target_is_never_pruned(backup_env, tmp_path):
    db, env, _ = backup_env
    target = _env_for(env, tmp_path, 2)
    target = replace(target, config=replace(target.config, immutable=True))
    envs = {2: target}
    _register(db, envs)
    first = run_backup_job(target)
    second = run_backup_job(target)
    assert first.state == second.state == "completed"
    db.execute(update(BackupSettings).values(keep_within_days=0, keep_daily=1, keep_weekly=0, keep_monthly=0))
    db.execute(update(BackupSet).where(BackupSet.id == first.backup_set_id).values(snapshot_at=datetime.now(UTC) - timedelta(days=3)))
    # Die nach dem Backup automatisch eingeplante Retention ersetzt der explizite Lauf unten.
    db.execute(update(BackupJob).where(BackupJob.state == "queued").values(state="cancelled"))
    db.commit()
    retention = run_backup_job(target, "retention", force_gc=True)
    assert retention.state == "completed", retention.error_message
    assert retention.result["immutable"] is True and retention.result["removed"] == 0 and "gc" not in retention.result
    db.expire_all()
    assert db.get(BackupSet, first.backup_set_id).state == "completed"
    names = {archive["name"] for archive in target.borg.list_archives(glob="hocx-rp-*")}
    assert db.get(BackupSet, first.backup_set_id).archive_name in names


@requires_borg
@requires_s3
def test_restore_from_second_target(backup_env, tmp_path, monkeypatch):
    db, env, _ = backup_env
    monkeypatch.setattr(tenant_import_service.scanner, "scan_file", lambda *args, **kwargs: "clean")
    second = _env_for(env, tmp_path, 2)
    _register(db, {1: env, 2: second})
    tenant = make_committed_tenant(db, "Zweitziel")
    key = f"uploads/tenant-{tenant.id}/gallery/{uuid.uuid4().hex}.jpg"
    put_object(db, key, b"nur am zweiten Ort gesichert")
    db.add(StoredFile(tenant_id=tenant.id, original_name="a.jpg", storage_path=key, mime_type="image/jpeg"))
    db.commit()
    backup = run_backup_job(second)
    assert backup.state == "completed", backup.error_message
    backup_set = db.get(BackupSet, backup.backup_set_id)
    assert backup_set.target_id == 2
    # Restore-Test im Repository von Ziel 2
    test = run_backup_job(second, "restore_test", backup_set_id=str(backup_set.id))
    assert test.state == "completed", (test.error_code, test.error_message)
    assert db.get(BackupSet, backup_set.id, populate_existing=True).restore_test_state == "passed"
    # Mandanten-Kopie aus Ziel 2 (das Hauptziel kennt diesen Punkt nicht)
    new_name = f"Kopie {uuid.uuid4().hex[:6]}"
    with system_session("test:backup") as session:
        job = BackupRestoreJob(kind="tenant_copy", target_id=2, archive_name=backup_set.archive_name, backup_set_id=backup_set.id,
                               options={"source_tenant_id": tenant.id, "new_name": new_name}, requested_by_email="owner@example.com")
        session.add(job)
        session.commit()
        job_id = job.id
    for _ in range(10):
        ctx = jobs.claim(engine, BackupRestoreJob, "test-worker")
        if ctx is None:
            break
        backup_worker.run_job({1: env, 2: second}, ctx)
    db.expire_all()
    restored = db.get(BackupRestoreJob, job_id)
    assert restored.state == "completed", (restored.error_code, restored.error_message)
    assert db.scalar(select(Tenant.id).where(Tenant.name == new_name)) is not None
    # Ein Restore-Auftrag für ein nicht eingerichtetes Ziel endet sofort, ohne andere Ziele anzufassen
    db.merge(BackupTarget(id=3, configured=False))
    db.commit()
    with system_session("test:backup") as session:
        orphan = BackupRestoreJob(kind="tenant_copy", target_id=3, archive_name="x", options={})
        session.add(orphan)
        session.commit()
        orphan_id = orphan.id
    ctx = jobs.claim(engine, BackupRestoreJob, "test-worker")
    backup_worker.run_job({1: env, 2: second}, ctx)
    db.expire_all()
    assert db.get(BackupRestoreJob, orphan_id).error_code == "target_not_configured"


@requires_borg
@requires_s3
def test_probe_runs_per_target(backup_env, tmp_path):
    db, env, _ = backup_env
    second = _env_for(env, tmp_path, 2)
    _register(db, {1: env, 2: second})
    db.execute(update(BackupTarget).where(BackupTarget.id == 2).values(
        probe_requested_at=datetime.now(UTC), probe_requested_by_email="owner@example.com", probe_result=None))
    db.commit()
    assert backup_worker.run_requested_probe({1: env, 2: second}) is True
    db.expire_all()
    result = db.get(BackupTarget, 2).probe_result
    assert result["ok"] is True and {name: step["state"] for name, step in result["steps"].items()} == {"read": "ok", "write": "ok", "lock": "ok"}
    assert db.get(BackupTarget, 1).probe_result is None
    assert PASSPHRASE not in json.dumps(result)
    assert backup_worker.run_requested_probe({1: env, 2: second}) is False
