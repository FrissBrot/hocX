"""Voll-Restore über den Worker mit echtem Datenbanktausch auf der Test-Datenbank.

Läuft bewusst als letzte Testdatei (Name): der Tausch ersetzt die Test-Datenbank durch ihren
wiederhergestellten Stand. Geprüft wird der ganze Ablauf - Rettungspunkt, isolierte Datenbank,
neue Storage-Generation, Referenzprüfung, Wartung, Tausch, Smoke-Test, Freigabe - und der
automatische Rücktausch, wenn der Smoke-Test nach dem Tausch scheitert."""

from __future__ import annotations

import time
import uuid

import pytest

from sqlalchemy import select, update

from app.backup import jobs
from app.backup import run_restore
from app.backup.pgtools import PgTarget, PgTools
from app.core.config import settings
from app.core.db import engine, system_session


def SessionLocal():  # noqa: N802 - Prüf-Sessions dieses Tests: ausdrücklicher Systemkontext (RLS fail-closed, 1.14)
    return system_session("test:backup")
from app.core.storage import get_object_store
from app.models import BackupRestoreJob, BackupSet, BackupSettings, MaintenanceWindow, StorageState, Tenant
from app.models import BackupJob
from app.services import maintenance_service
from app.workers import backup_worker
from tests.backup_support import backup_env  # noqa: F401 - Fixture
from tests.backup_support import put_object, requires_borg, run_backup_job
from tests.storage_support import committed_storage, make_committed_tenant, requires_s3  # noqa: F401 - Fixture

# serial: tauscht die Test-Datenbank aus - unter xdist nach dem parallelen Durchgang allein
# (scripts/pytest-parallel.sh), wie bisher als letzte Datei.
pytestmark = [requires_borg, requires_s3, pytest.mark.serial]


def _drive(env, restore_id, timeout: float = 600) -> BackupRestoreJob:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ctx = jobs.claim(engine, BackupJob, "test-worker") or jobs.claim(engine, BackupRestoreJob, "test-worker")
        if ctx is not None:
            backup_worker.run_job(env, ctx)
        else:
            time.sleep(1)
        with SessionLocal() as db:
            job = db.get(BackupRestoreJob, restore_id)
            if job is not None and job.state in jobs.TERMINAL_RESTORE_STATES:
                return job
    raise AssertionError("Restore nicht rechtzeitig fertig")


def _create_restore(archive: str, **options) -> uuid.UUID:
    with SessionLocal() as db:
        db.execute(update(BackupSettings).values(schedule_enabled=False))
        job = BackupRestoreJob(kind="full", archive_name=archive, options=options, requested_by_email="owner@example.com")
        db.add(job)
        db.commit()
        return job.id


def _drop(name: str | None) -> None:
    if name:
        with PgTools(PgTarget.from_url(settings.database_url)) as pg:
            if pg.database_exists(name):
                pg.drop_database(name)


def test_full_restore_with_rollback_when_smoke_test_fails(backup_env, monkeypatch):  # noqa: F811
    db, env, _ = backup_env
    monkeypatch.setattr(settings, "maintenance_cache_seconds", 0.05)
    put_object(db, "uploads/full/a.bin", b"vor dem backup")
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    later = make_committed_tenant(db, "Nach dem Backup")
    db.close()
    real_smoke = run_restore.smoke_test_database
    calls = {"n": 0}

    def smoke_fails_after_swap(url):
        # 1. Aufruf: Prüfung der isolierten Datenbank (vor dem Tausch) - echt; 2.: nach dem Tausch.
        calls["n"] += 1
        return real_smoke(url) if calls["n"] == 1 else {"ok": False, "problems": ["simuliert"]}

    monkeypatch.setattr(run_restore, "smoke_test_database", smoke_fails_after_swap)
    job = _drive(env, _create_restore(archive))
    assert job.state == "rolled_back", (job.error_code, job.error_message)
    with SessionLocal() as s:
        finished = _audit_rows(s, "backup.restore.finished")
        assert finished and finished[-1].outcome == "failure" and finished[-1].details_json.get("state") == "rolled_back"
        # Live-Zustand unverändert: der Mandant nach dem Backup existiert, nichts ist gesperrt.
        assert s.get(Tenant, later.id) is not None
        assert not s.get(StorageState, 1).write_fenced
        blocking = s.scalars(select(MaintenanceWindow).where(MaintenanceWindow.reason_code == "backup_restore",
                                                             MaintenanceWindow.state.in_(("preparing", "active")))).all()
        assert blocking == []
    _drop(f"hocx_failed_restore_{job.id.hex[:12]}")


def test_full_restore_swaps_database_and_storage_generation(backup_env, monkeypatch):  # noqa: F811
    db, env, generation = backup_env
    monkeypatch.setattr(settings, "maintenance_cache_seconds", 0.05)
    tenant = make_committed_tenant(db, "Restore-Original")
    tenant_id = tenant.id
    put_object(db, f"uploads/tenant-{tenant_id}/bild.jpg", b"original-bild")
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    later = make_committed_tenant(db, "Nach dem Backup")
    later_id = later.id
    db.close()
    restore_id = _create_restore(archive)
    job = _drive(env, restore_id)
    pre = (job.result or {}).get("pre_restore_db")
    try:
        assert job.state == "completed", (job.error_code, job.error_message)
        with SessionLocal() as s:
            # Stand des Backups: der spätere Mandant ist weg, der ursprüngliche da.
            assert s.get(Tenant, later_id) is None
            assert s.get(Tenant, tenant_id) is not None
            state = s.get(StorageState, 1)
            assert state.active_generation > generation and not state.write_fenced
            # Rettungspunkt vor dem Restore ist geschützt und in der Historie (Tabellen übernommen).
            rescue = s.scalars(select(BackupSet).where(BackupSet.trigger == "pre_restore")).all()
            assert rescue and all(r.protected for r in rescue)
            assert s.get(BackupRestoreJob, restore_id).state == "completed"
            open_windows = s.scalars(select(MaintenanceWindow).where(MaintenanceWindow.state.in_(("preparing", "active")))).all()
            assert open_windows == []
        get_object_store().invalidate()
        assert get_object_store().get_bytes("main", f"uploads/tenant-{tenant_id}/bild.jpg") == b"original-bild"
        assert pre and pre.startswith("hocx_pre_restore_")
        with PgTools(PgTarget.from_url(settings.database_url)) as pg:
            assert pg.database_exists(pre)  # bisheriger Stand bleibt für einen Rückweg erhalten
    finally:
        _drop(pre)


def _audit_rows(session, action: str):
    from sqlalchemy import text

    return session.execute(text("SELECT id, tenant_id, actor_email, outcome, details_json FROM audit_log WHERE action = :a ORDER BY id"),
                           {"a": action}).all()


def test_full_restore_keeps_audit_entries_since_the_restore_point(backup_env, monkeypatch):  # noqa: F811
    """W1 (Backup-Redesign 2026-11-25): Der Tausch setzte audit_log auf den Stand des
    Sicherungspunkts zurück - Admin-Aktionen zwischen Punkt und Restore fehlten danach. Jetzt
    werden sie mitgenommen (Verweise auf danach angelegte Mandanten werden NULL), und Ergebnis
    und Ende des Restores stehen im Audit-Log."""
    from app.services.audit_service import AuditService

    db, env, _ = backup_env
    monkeypatch.setattr(settings, "maintenance_cache_seconds", 0.05)
    AuditService().log(db, action="test.audit.before_backup", actor_email="owner@example.com", details={"n": 1})
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    later = make_committed_tenant(db, "Audit nach dem Backup")
    AuditService().log(db, action="test.audit.after_backup", actor_email="owner@example.com", tenant_id=later.id, details={"n": 2})
    from tests.factories import make_app_user

    person = make_app_user(db, email=f"spaeter-{uuid.uuid4().hex[:6]}@example.com", tenant_id=later.id)
    db.commit()
    AuditService().log(db, action="test.audit.person_after_backup", actor_email=person.email, actor_user_id=person.id, tenant_id=later.id)
    db.close()
    restore_id = _create_restore(archive)
    job = _drive(env, restore_id)
    pre = (job.result or {}).get("pre_restore_db")
    try:
        assert job.state == "completed", (job.error_code, job.error_message)
        with SessionLocal() as s:
            assert len(_audit_rows(s, "test.audit.before_backup")) == 1  # weder verloren noch doppelt
            after = _audit_rows(s, "test.audit.after_backup")
            assert len(after) == 1, "Audit-Eintrag nach dem Sicherungspunkt ging beim Tausch verloren"
            assert after[0].tenant_id is None  # Mandant existiert im wiederhergestellten Stand nicht
            assert after[0].actor_email == "owner@example.com"  # Admin-Einträge (ohne Konto) behalten die E-Mail
            assert after[0].details_json.get("carried_from_restore") == str(restore_id)
            # Konto existiert im wiederhergestellten Stand nicht: E-Mail und IP-Hash wie bei forget_actors weg.
            person = _audit_rows(s, "test.audit.person_after_backup")
            assert len(person) == 1 and person[0].actor_email is None
            finished = _audit_rows(s, "backup.restore.finished")
            assert finished and finished[-1].outcome == "success"
            assert finished[-1].details_json.get("state") == "completed"
            assert finished[-1].details_json.get("restore_job_id") == str(restore_id)
            # Neue Einträge kollidieren nicht mit übernommenen IDs (Sequenz nachgezogen).
            AuditService().log(s, action="test.audit.after_restore", actor_email="owner@example.com")
            assert len(_audit_rows(s, "test.audit.after_restore")) == 1
    finally:
        _drop(pre)


def test_failed_audit_carry_releases_maintenance_and_fence(backup_env, monkeypatch):  # noqa: F811
    """Scheitert die Übernahme vor dem Tausch, ist die Live-DB unberührt: Wartung und Schreib-Fence
    werden gelöst statt die Plattform gesperrt zu lassen (Security-Review 2026-11-25)."""
    db, env, _ = backup_env
    monkeypatch.setattr(settings, "maintenance_cache_seconds", 0.05)
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    db.close()

    def broken(*_args, **_kwargs):
        raise RuntimeError("simulierter Fehler bei der Audit-Übernahme")

    monkeypatch.setattr(run_restore, "carry_audit_log", broken)
    job = _drive(env, _create_restore(archive))
    assert job.state == "failed"
    with SessionLocal() as s:
        assert not s.get(StorageState, 1).write_fenced
        blocking = s.scalars(select(MaintenanceWindow).where(MaintenanceWindow.reason_code == "backup_restore",
                                                             MaintenanceWindow.state.in_(("preparing", "active")))).all()
        assert blocking == []
        finished = _audit_rows(s, "backup.restore.finished")
        assert finished and finished[-1].outcome == "failure"
    _drop(f"hocx_restore_{job.id.hex[:12]}")


def _expire_lease(restore_id) -> None:
    with SessionLocal() as s:
        s.execute(update(BackupRestoreJob).where(BackupRestoreJob.id == restore_id).values(lease_expires_at=None))
        s.commit()


def test_crash_after_rename_resumes_without_second_swap(backup_env, monkeypatch):  # noqa: F811
    """BORG-002: Absturz direkt nach restored -> live, bevor das Journal nachgezogen ist. Die
    Start-Recovery erkennt den vollzogenen Tausch am DB-Zustand; der fortgesetzte Auftrag tauscht
    nicht ein zweites Mal, sondern schliesst mit Smoke-Test und Freigabe ab."""
    import json

    db, env, _ = backup_env
    monkeypatch.setattr(settings, "maintenance_cache_seconds", 0.05)
    tenant = make_committed_tenant(db, "Absturz-Original")
    tenant_id = tenant.id
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    db.close()
    restore_id = _create_restore(archive)
    real_write = run_restore._write_journal
    real_rename = run_restore._rename_db
    renames: list[tuple[str, str]] = []
    crashed = {"done": False}

    def write_journal(path, data):
        if data.get("step") == "renamed_restored" and not crashed["done"]:
            crashed["done"] = True
            raise jobs.LeaseLost("simulierter Absturz")  # Worker gibt den Auftrag ohne Statusänderung ab
        real_write(path, data)

    def rename(pg, source, target):
        renames.append((source, target))
        real_rename(pg, source, target)

    monkeypatch.setattr(run_restore, "_write_journal", write_journal)
    monkeypatch.setattr(run_restore, "_rename_db", rename)
    ctx = jobs.claim(engine, BackupRestoreJob, "test-worker")
    while ctx is not None and not crashed["done"]:
        backup_worker.run_job(env, ctx)
        ctx = None if crashed["done"] else (jobs.claim(engine, BackupJob, "test-worker") or jobs.claim(engine, BackupRestoreJob, "test-worker"))
    assert crashed["done"]
    journal_path = env.config.work_dir / "restore-journal" / f"{restore_id.hex}.json"
    journal = json.loads(journal_path.read_text())
    live, restored, pre = journal["live"], journal["restored"], journal["pre"]
    try:
        # Zustand wie nach einem echten Absturz: Journal steht auf dem Schritt VOR dem Tausch,
        # die neue Live-DB nimmt noch keine Verbindungen an.
        real_write(journal_path, {**journal, "step": "renaming_restored"})
        with PgTools(PgTarget.from_url(settings.database_url)) as pg:
            pg.psql(f'ALTER DATABASE "{live}" WITH ALLOW_CONNECTIONS false;', database="postgres")
        engine.dispose()
        actions = run_restore.recover_interrupted_cutover(env)
        assert any("vollzogen" in a for a in actions), actions
        _expire_lease(restore_id)
        job = _drive(env, restore_id)
        assert job.state == "completed", (job.error_code, job.error_message)
        assert renames.count((restored, live)) == 1  # kein zweiter Tausch
        with SessionLocal() as s:
            assert s.get(Tenant, tenant_id) is not None
            assert not s.get(StorageState, 1).write_fenced
        assert not journal_path.exists()
    finally:
        _drop(pre)


def test_failure_between_renames_restores_the_previous_database(backup_env, monkeypatch):  # noqa: F811
    """BORG-002 Fall 4: scheitert restored -> live, wird sofort der bisherige Stand
    zurückbenannt. Der Auftrag endet als failed, keine Datenbank wird gelöscht."""
    db, env, _ = backup_env
    monkeypatch.setattr(settings, "maintenance_cache_seconds", 0.05)
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    later = make_committed_tenant(db, "Nach dem Backup (Fehlertest)")
    later_id = later.id
    db.close()
    restore_id = _create_restore(archive)
    real_rename = run_restore._rename_db
    names: dict[str, str] = {}

    def rename(pg, source, target):
        if source.startswith("hocx_restore_"):
            names["restored"] = source
            raise RuntimeError("simulierter Fehler beim Umbenennen")
        real_rename(pg, source, target)

    monkeypatch.setattr(run_restore, "_rename_db", rename)
    job = _drive(env, restore_id)
    try:
        assert job.state == "failed", (job.error_code, job.error_message)
        with SessionLocal() as s:
            assert s.get(Tenant, later_id) is not None  # bisherige Live-DB ist wieder aktiv
        with PgTools(PgTarget.from_url(settings.database_url)) as pg:
            assert pg.database_exists(names["restored"])  # nichts gelöscht
            assert not pg.database_exists((job.checkpoint or {}).get("pre_restore_db") or "hocx_nonexistent")
        assert not (env.config.work_dir / "restore-journal" / f"{restore_id.hex}.json").exists()
    finally:
        _drop(names.get("restored"))
        with SessionLocal() as s:
            # Wartung/Fence des gescheiterten Tauschs für die folgenden Tests lösen.
            s.execute(update(StorageState).values(write_fenced=False, fence_reason=None, fenced_at=None))
            for window in s.scalars(select(MaintenanceWindow).where(MaintenanceWindow.state.in_(("preparing", "active")))).all():
                maintenance_service.release(s, window.id, actor_email=None, source="job")
            s.commit()


def test_restore_resumes_in_verify_after_the_database_was_configured(backup_env, monkeypatch):  # noqa: F811
    """BORG-003: Abbruch nach configure_restored_database (transienter Fehler in der
    Referenzprüfung). Der Wiederholungsversuch darf nicht an generation_exists scheitern."""
    from app.core.objstore_client import StorageUnavailable

    db, env, _ = backup_env
    monkeypatch.setattr(settings, "maintenance_cache_seconds", 0.05)
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    db.close()
    real_report = run_restore.reference_report
    calls = {"n": 0}

    def flaky_report(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise StorageUnavailable("simulierte Störung")
        return real_report(*args, **kwargs)

    monkeypatch.setattr(run_restore, "reference_report", flaky_report)
    restore_id = _create_restore(archive)
    deadline = time.monotonic() + 600
    job = None
    while time.monotonic() < deadline:
        with SessionLocal() as s:
            # Backoff des Wiederholungsversuchs im Test überspringen.
            s.execute(update(BackupRestoreJob).where(BackupRestoreJob.id == restore_id, BackupRestoreJob.state == "queued")
                      .values(next_attempt_at=None))
            s.commit()
        ctx = jobs.claim(engine, BackupJob, "test-worker") or jobs.claim(engine, BackupRestoreJob, "test-worker")
        if ctx is not None:
            backup_worker.run_job(env, ctx)
        else:
            time.sleep(1)
        with SessionLocal() as s:
            job = s.get(BackupRestoreJob, restore_id)
            if job.state in jobs.TERMINAL_RESTORE_STATES:
                break
    pre = (job.result or {}).get("pre_restore_db") if job else None
    try:
        assert calls["n"] >= 2
        assert job is not None and job.state == "completed", (job.error_code, job.error_message)
    finally:
        _drop(pre)


def test_full_restore_replays_a_file_deletion_made_after_the_restore_point(backup_env, monkeypatch):  # noqa: F811
    """Datenschutz-Audit 2026-11-28 (DEL-03): eine nach dem Sicherungspunkt gelöschte Datei wird
    beim Voll-Restore erneut gelöscht. Das Replay läuft gegen die wiederhergestellte Datenbank mit
    NEUER Speichergeneration - der Objektspeicher muss dafür an sie gebunden sein
    (ObjectStore.bound_to), sonst scheitert der Eintrag an «generation_changed» und der Restore
    bricht mit erasure_replay_failed ab.

    Die Session ``db`` hält hier über das Backup hinweg eine offene Transaktion (Laden von
    public_id nach dem Commit): der Journal-Eintrag trägt damit einen Zeitpunkt VOR dem
    Sicherungspunkt, obwohl die Löschung erst danach committet - der Fall, für den der Restore auch
    die Einträge kurz vor dem Punkt nachspielt (erasure_journal.REPLAY_OVERLAP)."""
    from sqlalchemy import text

    from app.models import StoredFile
    from app.services.file_service import FileService

    db, env, _ = backup_env
    monkeypatch.setattr(settings, "maintenance_cache_seconds", 0.05)
    tenant = make_committed_tenant(db, "Restore-Löschjournal")
    key = f"uploads/tenant-{tenant.id}/geloescht.txt"
    put_object(db, key, b"wird nach dem Backup geloescht")
    kept_key = f"uploads/tenant-{tenant.id}/bleibt.txt"
    put_object(db, kept_key, b"bleibt")
    stored = StoredFile(tenant_id=tenant.id, original_name="geloescht.txt", mime_type="text/plain", storage_path=key, scan_status="clean")
    kept = StoredFile(tenant_id=tenant.id, original_name="bleibt.txt", mime_type="text/plain", storage_path=kept_key, scan_status="clean")
    db.add_all([stored, kept])
    db.commit()
    public_id, kept_public_id = stored.public_id, kept.public_id
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name

    FileService().delete_stored_file(db, stored)
    db.commit()
    assert db.scalar(text("SELECT count(*) FROM erasure_journal WHERE subject_public_id = :p"), {"p": public_id}) == 1
    db.close()

    restore_id = _create_restore(archive)
    job = _drive(env, restore_id)
    pre = (job.result or {}).get("pre_restore_db")
    try:
        assert job.state == "completed", (job.error_code, job.error_message)
        with SessionLocal() as s:
            replayed = s.execute(text("SELECT kind, message, details FROM backup_event WHERE restore_job_id = :j AND kind LIKE 'erasures%'"),
                                 {"j": restore_id}).all()
            assert s.scalar(select(StoredFile.id).where(StoredFile.public_id == public_id).execution_options(include_trashed=True)) is None, replayed
            assert s.scalar(select(StoredFile.id).where(StoredFile.public_id == kept_public_id)) is not None
            # Der Eintrag ist in die neue Datenbank übernommen (ein späterer Restore kennt ihn).
            # (Das Nachspielen schreibt selbst einen weiteren Eintrag mit dem Zeitpunkt des Restores.)
            assert s.scalar(text("SELECT count(*) FROM erasure_journal WHERE subject_public_id = :p"), {"p": public_id}) >= 1
            # Das Objekt ist in der neuen Generation zum Löschen vorgemerkt bzw. schon entfernt.
            status = s.scalar(text("SELECT status FROM storage_object WHERE namespace = 'main' AND key = :k"), {"k": key})
            assert status in (None, "deleted"), status
    finally:
        _drop(pre)


def test_waived_erasure_survives_the_restore_of_a_later_point(backup_env, monkeypatch):  # noqa: F811
    """Security-Review 1.7 (M2), ganzer Ablauf: Datei wird nach Punkt A gelöscht (T0). Restore von A
    OHNE Replay (mit Begründung): Datei ist wieder da, der Eintrag übernommen und als «verzichtet»
    gekennzeichnet. Backup B kurz danach (innerhalb der 24-h-Überlappung) enthält die Datei legitim.
    Restore von B MIT Replay darf sie nicht erneut löschen."""
    from sqlalchemy import text

    from app.models import StoredFile
    from app.services.file_service import FileService

    db, env, _ = backup_env
    monkeypatch.setattr(settings, "maintenance_cache_seconds", 0.05)
    tenant = make_committed_tenant(db, "Restore-Verzicht")
    key = f"uploads/tenant-{tenant.id}/irrtum.txt"
    put_object(db, key, b"irrtuemlich geloescht")
    stored = StoredFile(tenant_id=tenant.id, original_name="irrtum.txt", mime_type="text/plain", storage_path=key, scan_status="clean")
    db.add(stored)
    db.commit()
    public_id = stored.public_id
    db.commit()
    point_a = db.get(BackupSet, run_backup_job(env).backup_set_id).archive_name
    db.commit()

    FileService().delete_stored_file(db, db.get(StoredFile, stored.id))  # T0
    db.commit()
    db.close()

    pres: list[str | None] = []
    try:
        first = _drive(env, _create_restore(point_a, replay_erasures=False, replay_erasures_reason="Irrtümlich gelöscht"))
        pres.append((first.result or {}).get("pre_restore_db"))
        assert first.state == "completed", (first.error_code, first.error_message)
        with SessionLocal() as s:
            assert s.scalar(select(StoredFile.id).where(StoredFile.public_id == public_id)) is not None
            row = s.execute(text("SELECT waived_at, waived_reason FROM erasure_journal WHERE subject_public_id = :p"), {"p": public_id}).one()
            assert row.waived_at is not None and row.waived_reason == "Irrtümlich gelöscht"
        get_object_store().invalidate()

        point_b = run_backup_job(env)  # T2: enthält die Datei wieder
        assert point_b.state in ("completed", "partial"), (point_b.error_code, point_b.error_message)
        with SessionLocal() as s:
            archive_b = s.get(BackupSet, point_b.backup_set_id).archive_name
        second = _drive(env, _create_restore(archive_b))
        pres.append((second.result or {}).get("pre_restore_db"))
        assert second.state == "completed", (second.error_code, second.error_message)
        with SessionLocal() as s:
            replayed = s.execute(text("SELECT message FROM backup_event WHERE restore_job_id = :j AND kind = 'erasures_replayed'"),
                                 {"j": second.id}).all()
            assert s.scalar(select(StoredFile.id).where(StoredFile.public_id == public_id)) is not None, replayed
            assert s.scalar(text("SELECT waived_at FROM erasure_journal WHERE subject_public_id = :p"), {"p": public_id}) is not None
    finally:
        for pre in pres:
            _drop(pre)
