"""Restore-Wege gegen echte Komponenten: Mandanten-Restore als Kopie (historische Quelle, kein
ZIP) und Voll-Restore über die unabhängige Recovery-CLI in eine neue Datenbank und einen neuen
Objektspeicher (Restore nach Anbieterwechsel). Der Voll-Restore über das Admin-Portal mit
Datenbanktausch steht in test_zz_backup_full_restore.py (läuft zuletzt)."""

from __future__ import annotations

import os
import uuid

import pytest

from sqlalchemy import create_engine, select, text
from sqlalchemy.pool import NullPool

from app.backup import jobs
from app.backup.cli import main as cli_main
from app.backup.pgtools import PgTarget, PgTools
from app.core.config import settings
from app.core.db import engine, system_session


def SessionLocal():  # noqa: N802 - Prüf-Sessions dieses Tests: ausdrücklicher Systemkontext (RLS fail-closed, 1.14)
    return system_session("test:backup")
from app.core.objstore_client import ProfileConfig, S3Backend
from app.core.storage import get_object_store
from app.models import BackupRestoreJob, BackupSet, StoredFile, Tenant
from app.services import tenant_import_service
from app.workers import backup_worker
from tests.backup_support import backup_env  # noqa: F401 - Fixture
from tests.backup_support import export_erasure_journal, put_object, requires_borg, run_backup_job
from tests.factories import make_app_user
from tests.storage_support import S3_ENDPOINT, committed_storage, make_committed_tenant, requires_s3  # noqa: F401 - Fixture

pytestmark = [requires_borg, requires_s3]


def _run_restore(env, archive: str, kind: str, options: dict) -> BackupRestoreJob:
    with SessionLocal() as db:
        job = BackupRestoreJob(kind=kind, archive_name=archive, options=options, requested_by_email="owner@example.com")
        db.add(job)
        db.commit()
        job_id = job.id
    for _ in range(10):
        ctx = jobs.claim(engine, BackupRestoreJob, "test-worker")
        if ctx is None:
            break
        backup_worker.run_job(env, ctx)
        with SessionLocal() as db:
            job = db.get(BackupRestoreJob, job_id)
            if job.state in jobs.TERMINAL_RESTORE_STATES:
                return job
    return job


def test_tenant_restore_as_copy_from_historical_backup(backup_env, monkeypatch):  # noqa: F811
    db, env, _ = backup_env
    monkeypatch.setattr(tenant_import_service.scanner, "scan_file", lambda *args, **kwargs: "clean")
    tenant = make_committed_tenant(db, "Original")
    make_app_user(db, f"copy-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
    keys = [f"uploads/tenant-{tenant.id}/gallery/{uuid.uuid4().hex}.jpg" for _ in range(3)]
    for i, key in enumerate(keys):
        put_object(db, key, f"historisch-{i}".encode())
        db.add(StoredFile(tenant_id=tenant.id, original_name=f"{i}.jpg", storage_path=key, mime_type="image/jpeg"))
    db.commit()
    backup = run_backup_job(env)
    assert backup.state == "completed", backup.error_message
    archive = db.get(BackupSet, backup.backup_set_id).archive_name

    # Nach dem Backup ändert sich das Original - die Kopie muss den alten Stand zeigen.
    original_name = tenant.name
    first = db.scalars(select(StoredFile).where(StoredFile.storage_path == keys[0])).one()
    db.delete(first)
    get_object_store().delete(db, "main", keys[0])
    db.commit()

    new_name = f"Kopie {uuid.uuid4().hex[:6]}"
    job = _run_restore(env, archive, "tenant_copy", {"source_tenant_id": tenant.id, "new_name": new_name})
    assert job.state == "completed", (job.error_code, job.error_message)
    db.expire_all()
    copy = db.get(Tenant, job.result["tenant_id"])
    db.info["test_tenant_ids"].append(copy.id)
    assert copy.name == new_name and copy.id != tenant.id
    files = db.scalars(select(StoredFile).where(StoredFile.tenant_id == copy.id)).all()
    assert len(files) == 3
    contents = sorted(get_object_store().get_bytes("main", f.storage_path) for f in files)
    assert contents == [b"historisch-0", b"historisch-1", b"historisch-2"]
    assert all(f.storage_path.startswith(f"tenant_imports/tenant-{copy.id}/") for f in files)
    assert job.result["file_check"] == {"checked": 3, "missing": 0}
    # Original unverändert, Benutzer mit bestehender E-Mail nicht übernommen (Warnung).
    assert db.get(Tenant, tenant.id).name == original_name
    assert any("existiert auf dieser Installation bereits" in w for w in job.result["warnings"])
    # Restore-Bereich und temporäre Datenbank sind weg.
    assert not list(env.store.active_backend(force=True).list("main", "_hocx-restore/"))
    with PgTools(PgTarget.from_url(settings.database_url)) as pg:
        assert not pg.database_exists(f"hocx_tsrc_{job.id.hex[:12]}")


def test_tenant_restore_of_unknown_tenant_fails_cleanly(backup_env):  # noqa: F811
    db, env, _ = backup_env
    put_object(db, "uploads/x/a.bin", b"a")
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    job = _run_restore(env, archive, "tenant_copy", {"source_tenant_id": 987654321, "new_name": "Gibt es nicht"})
    assert job.state == "failed" and job.error_code == "tenant_not_in_backup"
    assert db.scalar(select(Tenant.id).where(Tenant.name == "Gibt es nicht")) is None


def _s3_target_args(tmp_path, prefix: str) -> list[str]:
    """Ziel-Speicher für restore-full: das Test-S3 unter einem eigenen Präfix (= anderer Anbieter)."""
    (tmp_path / "ak").write_text(os.environ["TEST_S3_ACCESS_KEY"])
    (tmp_path / "sk").write_text(os.environ["TEST_S3_SECRET_KEY"])
    return ["--storage", "s3", "--s3-provider", "garage_local", "--s3-endpoint", S3_ENDPOINT, "--s3-region", "garage",
            "--s3-bucket", "hocx-main", "--s3-abgabebox-bucket", "hocx-abgabebox", "--s3-prefix", prefix, "--s3-addressing", "path",
            "--s3-access-key-file", str(tmp_path / "ak"), "--s3-secret-key-file", str(tmp_path / "sk"), "--s3-insecure"]


def test_cli_full_restore_into_new_database_and_new_provider(backup_env, tmp_path, monkeypatch):  # noqa: F811
    """Restore ohne laufendes Backend: CLI liest nur das Repository, schreibt in eine neue
    Datenbank und in einen ANDEREN Speicher (neuer Präfix = anderer Anbieter)."""
    db, env, _ = backup_env
    tenant = make_committed_tenant(db, "CLI")
    key = f"uploads/tenant-{tenant.id}/a.bin"
    put_object(db, key, b"cli-inhalt")
    db.add(StoredFile(tenant_id=tenant.id, original_name="a.bin", storage_path=key))
    db.commit()
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    for name, value in (("BACKUP_REPOSITORY_URL", env.config.repository_url), ("BACKUP_PASSPHRASE_FILE", str(env.config.passphrase_file)),
                        ("BACKUP_WORK_DIR", str(env.config.work_dir)), ("BACKUP_ENABLED", "true")):
        monkeypatch.setenv(name, value)
    target_db = f"hocx_cli_{uuid.uuid4().hex[:8]}"
    prefix = f"cli-{uuid.uuid4().hex[:8]}"
    try:
        assert cli_main(["--json", "list"]) == 0
        rc = cli_main(["restore-full", "--archive", archive, "--target-db", target_db, *_s3_target_args(tmp_path, prefix),
                       "--database-url", settings.database_url, "--yes"])
        assert rc == 0
        url = PgTarget.from_url(settings.database_url).with_database(target_db).sqlalchemy_url()
        restored = create_engine(url, poolclass=NullPool)
        with restored.connect() as conn:
            state = conn.execute(text("""
                SELECT s.active_generation, p.prefix, p.bucket, s.write_fenced FROM storage_state s JOIN storage_profile p ON p.id = s.active_profile_id
            """)).one()
            maintenance = conn.execute(text("SELECT COUNT(*) FROM maintenance_window WHERE reason_code = 'backup_restore' AND state = 'active'")).scalar()
        restored.dispose()
        assert state.prefix == prefix and not state.write_fenced and maintenance == 1
        backend = S3Backend(ProfileConfig(profile_id=0, generation=state.active_generation, provider="garage_local", endpoint_url=S3_ENDPOINT,
                                          region="garage", bucket="hocx-main", abgabebox_bucket="hocx-abgabebox", prefix=prefix,
                                          addressing_style="path", access_key=os.environ["TEST_S3_ACCESS_KEY"],
                                          secret_key=os.environ["TEST_S3_SECRET_KEY"], tls_verify=False))
        assert b"".join(backend.open_read("main", key)) == b"cli-inhalt"
        # Ein zweiter Restore in dieselbe Datenbank wird verweigert (nie überschreiben).
        other_prefix = f"cli-{uuid.uuid4().hex[:8]}"
        assert cli_main(["restore-full", "--archive", archive, "--target-db", target_db, *_s3_target_args(tmp_path, other_prefix),
                         "--database-url", settings.database_url, "--yes"]) == 1
    finally:
        with PgTools(PgTarget.from_url(settings.database_url)) as pg:
            pg.drop_database(target_db)


def test_cli_full_restore_applies_the_erasure_journal_from_the_repository(backup_env, tmp_path, monkeypatch):  # noqa: F811
    """Datenschutz-Audit 2026-11-28 (DEL-01): Katastrophen-Restore über die CLI. Die Person wurde
    NACH dem Sicherungspunkt gelöscht; die laufende Datenbank steht der CLI nicht zur Verfügung -
    die Löschung kommt aus der Journal-Kopie im Repository und wird erneut angewendet. Überspringen
    geht nur mit Begründung und steht im Audit-Log."""
    from app.services.participant_service import ParticipantService

    db, env, _ = backup_env
    tenant = make_committed_tenant(db, "CLI-Löschjournal")
    make_app_user(db, email=f"bleibt-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="admin")
    person = make_app_user(db, email=f"weg-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
    db.commit()
    public_id = person.public_id
    archive = db.get(BackupSet, run_backup_job(env).backup_set_id).archive_name
    ParticipantService().delete_participant(db, person.id, tenant_id=tenant.id)
    db.commit()
    # Fortlaufende Kopie: der Worker schreibt sie im Leerlauf, sobald sich das Journal ändert.
    exported = export_erasure_journal(env)
    assert exported and exported["archive"].startswith("hocx-erasure-")
    for name, value in (("BACKUP_REPOSITORY_URL", env.config.repository_url), ("BACKUP_PASSPHRASE_FILE", str(env.config.passphrase_file)),
                        ("BACKUP_WORK_DIR", str(env.config.work_dir)), ("BACKUP_ENABLED", "true")):
        monkeypatch.setenv(name, value)
    assert cli_main(["erasure-journal", "show"]) == 0

    def restore(target_db: str, *extra: str) -> int:
        return cli_main(["restore-full", "--archive", archive, "--target-db", target_db,
                         *_s3_target_args(tmp_path, f"cli-{uuid.uuid4().hex[:8]}"), "--database-url", settings.database_url, "--yes", *extra])

    def query(target_db: str, sql: str, **params):
        restored = create_engine(PgTarget.from_url(settings.database_url).with_database(target_db).sqlalchemy_url(), poolclass=NullPool)
        try:
            with restored.connect() as conn:
                return conn.execute(text(sql), params).scalar()
        finally:
            restored.dispose()

    def execute(target_db: str, sql: str, **params) -> None:
        restored = create_engine(PgTarget.from_url(settings.database_url).with_database(target_db).sqlalchemy_url(), poolclass=NullPool)
        try:
            with restored.begin() as conn:
                conn.execute(text(sql), params)
        finally:
            restored.dispose()

    applied_db, skipped_db = f"hocx_cli_{uuid.uuid4().hex[:8]}", f"hocx_cli_{uuid.uuid4().hex[:8]}"
    try:
        assert restore(applied_db) == 0
        assert query(applied_db, "SELECT count(*) FROM app_user WHERE public_id = :p", p=public_id) == 0
        # Übernommen aus dem Repository; das Nachspielen schreibt selbst einen weiteren Eintrag.
        assert query(applied_db, "SELECT count(*) FROM erasure_journal WHERE kind = 'app_user' AND subject_public_id = :p", p=public_id) >= 1
        assert query(applied_db, "SELECT count(*) FROM audit_log WHERE action = 'backup.restore.erasures_replayed'") == 1

        # Überspringen ohne Begründung: abgelehnt, bevor irgendetwas angefasst wird.
        with pytest.raises(SystemExit, match="Begründung"):
            restore(skipped_db, "--skip-erasure-replay")
        assert restore(skipped_db, "--skip-erasure-replay", "--skip-erasure-reason", "Rechtsstreit: Daten müssen erhalten bleiben") == 0
        assert query(skipped_db, "SELECT count(*) FROM app_user WHERE public_id = :p", p=public_id) == 1
        # Der Eintrag bleibt für später erhalten, der Verzicht ist auditiert.
        assert query(skipped_db, "SELECT count(*) FROM erasure_journal WHERE subject_public_id = :p", p=public_id) == 1
        assert query(skipped_db, "SELECT details_json->>'reason' FROM audit_log WHERE action = 'backup.restore.erasures_not_replayed'") \
            == "Rechtsstreit: Daten müssen erhalten bleiben"
        # Verzicht (Security-Review M2): der Eintrag ist gekennzeichnet und wird nie mehr angewendet -
        # auch nicht vom Handgriff «erasure-journal apply».
        assert query(skipped_db, "SELECT waived_reason FROM erasure_journal WHERE subject_public_id = :p", p=public_id) \
            == "Rechtsstreit: Daten müssen erhalten bleiben"
        url = PgTarget.from_url(settings.database_url).with_database(skipped_db).sqlalchemy_url()
        assert cli_main(["erasure-journal", "apply", "--since", archive, "--database-url", url, "--yes"]) == 0
        assert query(skipped_db, "SELECT count(*) FROM app_user WHERE public_id = :p", p=public_id) == 1
        # Handgriff nach einem Restore, der das Journal gar nicht kannte (restore_db.sh, altes Image):
        # die Datenbank führt den Eintrag nicht - er kommt aus dem Repository und wird angewendet.
        execute(skipped_db, "DELETE FROM erasure_journal WHERE subject_public_id = :p", p=public_id)
        assert cli_main(["erasure-journal", "apply", "--since", archive, "--database-url", url, "--yes"]) == 0
        assert query(skipped_db, "SELECT count(*) FROM app_user WHERE public_id = :p", p=public_id) == 0
    finally:
        with PgTools(PgTarget.from_url(settings.database_url)) as pg:
            for name in (applied_db, skipped_db):
                if pg.database_exists(name):
                    pg.drop_database(name)


def test_cli_replay_shows_and_withholds_tenant_erasures_without_the_explicit_flag(backup_env, capsys):  # noqa: F811
    """Security-Review N3: ein Journal-Eintrag der Art ``tenant`` löscht einen ganzen Mandanten. Die
    CLI zeigt ID und Name immer an und wendet ihn nur mit --allow-tenant-erasure an."""
    from datetime import UTC, datetime

    from app.backup import cli
    from app.services.erasure_journal import ErasureEntry

    db, _env, _ = backup_env
    tenant = make_committed_tenant(db, f"Zurückhalten {uuid.uuid4().hex[:6]}")
    tenant_id, public_id, name = tenant.id, tenant.public_id, tenant.name
    entry = ErasureEntry("tenant", public_id, public_id, datetime.now(UTC))
    db.close()
    confirmations: list[str] = []

    withheld = cli._replay_erasure_journal(settings.database_url, [entry], archive=None, skip_reason=None, source="test")

    err = capsys.readouterr().err
    assert str(public_id) in err and name in err and "--allow-tenant-erasure" in err
    assert withheld["tenants_withheld"] == [{"id": str(public_id), "name": name}] and withheld["applied"] == 0
    with SessionLocal() as s:
        assert s.get(Tenant, tenant_id) is not None
        # Zurückgehalten ist nicht erledigt: der Eintrag steht nicht im Journal und bleibt nachholbar.
        assert s.scalar(text("SELECT count(*) FROM erasure_journal WHERE kind = 'tenant' AND subject_public_id = :p"), {"p": public_id}) == 0

    erased = cli._replay_erasure_journal(settings.database_url, [entry], archive=None, skip_reason=None, source="test",
                                         allow_tenant=True, confirm=confirmations.append)

    assert name in capsys.readouterr().err  # Anzeige auch mit Flag
    assert confirmations and erased["tenants_withheld"] == [] and erased["applied"] == 1, erased
    with SessionLocal() as s:
        assert s.get(Tenant, tenant_id) is None


def _local_s3_env(monkeypatch) -> None:
    """LOCAL_S3_* wie im backup-worker beim geführten Restore (deploy.sh --restore-from-backup)."""
    for name, value in (("LOCAL_S3_ENDPOINT", S3_ENDPOINT), ("LOCAL_S3_BUCKET", "hocx-main"), ("LOCAL_S3_ABGABEBOX_BUCKET", "hocx-abgabebox"),
                        ("LOCAL_S3_ACCESS_KEY", os.environ["TEST_S3_ACCESS_KEY"]), ("LOCAL_S3_SECRET_KEY", os.environ["TEST_S3_SECRET_KEY"]),
                        ("LOCAL_S3_ABGABEBOX_ACCESS_KEY", os.environ["TEST_S3_ACCESS_KEY"]),
                        ("LOCAL_S3_ABGABEBOX_SECRET_KEY", os.environ["TEST_S3_SECRET_KEY"])):
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize("backup_has_local_profile", [True, False])
def test_cli_full_restore_into_local_s3_reuses_the_builtin_profile(backup_env, monkeypatch, backup_has_local_profile):  # noqa: F811
    """--local-s3 (neuer Server): Ziel ist das Garage der Installation. Das eingebaute Profil
    «Lokales S3» der Sicherung wird weiterverwendet - sonst legte das Backend beim Start ein
    zweites an und die Abgabebox hätte im aktiven Profil keinen eingeschränkten Schlüssel."""
    db, env, _ = backup_env
    if not backup_has_local_profile:
        db.execute(text("UPDATE storage_profile SET is_builtin = false"))  # committed_storage stellt es wieder her
        db.commit()
    builtin_before = db.execute(text(
        "SELECT public_id FROM storage_profile WHERE provider = 'garage_local' AND is_builtin ORDER BY id LIMIT 1")).scalar()
    tenant = make_committed_tenant(db, "Lokal")
    key = f"uploads/tenant-{tenant.id}/l.bin"
    put_object(db, key, b"lokal-inhalt")
    db.add(StoredFile(tenant_id=tenant.id, original_name="l.bin", storage_path=key))
    db.commit()
    archive = db.get(BackupSet, run_backup_job(env).backup_set_id).archive_name
    for name, value in (("BACKUP_REPOSITORY_URL", env.config.repository_url), ("BACKUP_PASSPHRASE_FILE", str(env.config.passphrase_file)),
                        ("BACKUP_WORK_DIR", str(env.config.work_dir)), ("BACKUP_ENABLED", "true")):
        monkeypatch.setenv(name, value)
    _local_s3_env(monkeypatch)
    target_db = f"hocx_cli_{uuid.uuid4().hex[:8]}"
    generation = 1000 + uuid.uuid4().int % 100000  # eigener, leerer Bereich im geteilten Test-Bucket
    try:
        assert cli_main(["restore-full", "--archive", archive, "--target-db", target_db, "--local-s3", "--generation", str(generation),
                         "--database-url", settings.database_url, "--yes"]) == 0
        url = PgTarget.from_url(settings.database_url).with_database(target_db).sqlalchemy_url()
        restored = create_engine(url, poolclass=NullPool)
        with restored.connect() as conn:
            active = conn.execute(text("""
                SELECT p.public_id, p.provider, p.is_builtin, p.prefix, p.bucket, p.abgabebox_bucket, p.restricted_access_key_enc
                FROM storage_state s JOIN storage_profile p ON p.id = s.active_profile_id WHERE s.active_generation = :g
            """), {"g": generation}).one()
            local_profiles = conn.execute(text("SELECT COUNT(*) FROM storage_profile WHERE provider = 'garage_local' AND is_builtin")).scalar()
        restored.dispose()
        assert (active.provider, active.is_builtin, active.prefix, active.bucket, active.abgabebox_bucket) == (
            "garage_local", True, "hocx", "hocx-main", "hocx-abgabebox")
        assert active.restricted_access_key_enc and local_profiles == 1
        if backup_has_local_profile:
            assert active.public_id == builtin_before
        backend = S3Backend(ProfileConfig(profile_id=0, generation=generation, provider="garage_local", endpoint_url=S3_ENDPOINT,
                                          region="garage", bucket="hocx-main", abgabebox_bucket="hocx-abgabebox", prefix="hocx",
                                          addressing_style="path", access_key=os.environ["TEST_S3_ACCESS_KEY"],
                                          secret_key=os.environ["TEST_S3_SECRET_KEY"], tls_verify=False))
        assert b"".join(backend.open_read("main", key)) == b"lokal-inhalt"
    finally:
        with PgTools(PgTarget.from_url(settings.database_url)) as pg:
            pg.drop_database(target_db)


def test_cli_local_s3_rejects_explicit_s3_target():
    """Widersprüchliche Zielangaben werden abgelehnt, bevor Repository oder Datenbank berührt werden."""
    with pytest.raises(SystemExit, match="--local-s3 nicht zusammen"):
        cli_main(["restore-full", "--archive", "x", "--target-db", "hocx_x", "--local-s3", "--s3-bucket", "fremd",
                  "--database-url", settings.database_url, "--yes"])


def test_cli_full_restore_resumes_after_abort_in_the_object_phase(backup_env, tmp_path, monkeypatch):  # noqa: F811
    """BORG-011: Abbruch in der Objektphase, Fortsetzung mit --resume ohne erneuten DB-Restore.
    Eine Zieldatenbank ohne Abschlussmarkierung wird dagegen nie übernommen."""
    from app.backup import cli as cli_module
    from app.backup.restore_core import RestoreError

    db, env, _ = backup_env
    put_object(db, "uploads/resume/a.bin", b"fortsetzen")
    backup = run_backup_job(env)
    archive = db.get(BackupSet, backup.backup_set_id).archive_name
    for name, value in (("BACKUP_REPOSITORY_URL", env.config.repository_url), ("BACKUP_PASSPHRASE_FILE", str(env.config.passphrase_file)),
                        ("BACKUP_WORK_DIR", str(env.config.work_dir)), ("BACKUP_ENABLED", "true")):
        monkeypatch.setenv(name, value)
    url_file = tmp_path / "db-url"
    url_file.write_text(settings.database_url)
    target_db = f"hocx_cli_{uuid.uuid4().hex[:8]}"
    prefix = f"cli-resume-{uuid.uuid4().hex[:8]}"
    argv = ["restore-full", "--archive", archive, "--target-db", target_db, *_s3_target_args(tmp_path, prefix),
            "--database-url-file", str(url_file), "--yes"]
    real_objects = cli_module.restore_objects
    real_database = cli_module.restore_database
    calls = {"database": 0}

    def abort_objects(*args, **kwargs):
        raise RestoreError("objects_interrupted", "simulierter Abbruch in der Objektphase")

    def counting_database(*args, **kwargs):
        result = real_database(*args, **kwargs)
        calls["database"] += 1  # nur tatsächlich durchgeführte DB-Restores
        return result

    monkeypatch.setattr(cli_module, "restore_database", counting_database)
    try:
        monkeypatch.setattr(cli_module, "restore_objects", abort_objects)
        assert cli_main(argv) == 1
        monkeypatch.setattr(cli_module, "restore_objects", real_objects)
        assert cli_main(argv) == 1  # ohne --resume: Zieldatenbank existiert -> verweigert
        assert cli_main([*argv, "--resume"]) == 0
        assert calls["database"] == 1
        with PgTools(PgTarget.from_url(settings.database_url)) as pg:
            # Ohne Markierung (z. B. Abbruch in pg_restore) wird nichts übernommen.
            pg.psql(f'COMMENT ON DATABASE "{target_db}" IS NULL;', database="postgres")
        assert cli_main([*argv, "--resume"]) == 1
        assert calls["database"] == 1
    finally:
        with PgTools(PgTarget.from_url(settings.database_url)) as pg:
            pg.drop_database(target_db)


def test_cli_rejects_untrusted_archive_names(backup_env, monkeypatch, capsys):  # noqa: F811
    _db, env, _ = backup_env
    for name, value in (("BACKUP_REPOSITORY_URL", env.config.repository_url), ("BACKUP_PASSPHRASE_FILE", str(env.config.passphrase_file)),
                        ("BACKUP_WORK_DIR", str(env.config.work_dir))):
        monkeypatch.setenv(name, value)
    assert cli_main(["show", "../../etc/passwd"]) == 1
    assert cli_main(["restore-full", "--archive", "x", "--target-db", "Robert'); DROP TABLE x;--", "--storage", "s3",
                     "--database-url", "postgresql://u:p@localhost/db"]) == 1


def _scratch_db(pg: PgTools, name: str) -> None:
    if pg.database_exists(name):
        pg.drop_database(name)
    pg.create_database(name)
    pg.psql(f"CREATE TABLE marker (name text); INSERT INTO marker VALUES ('{name}');", database=name)


def _marker(pg: PgTools, database: str) -> str:
    return pg.psql("SELECT name FROM marker;", database=database)


def test_cli_swap_database_keeps_the_previous_database(monkeypatch):
    suffix = uuid.uuid4().hex[:8]
    live, restored, keep = f"hocx_swaplive_{suffix}", f"hocx_swaprest_{suffix}", f"hocx_swapkeep_{suffix}"
    with PgTools(PgTarget.from_url(settings.database_url)) as pg:
        try:
            _scratch_db(pg, live)
            _scratch_db(pg, restored)
            assert cli_main(["swap-database", "--live", live, "--restored", restored, "--keep-as", keep,
                             "--database-url", settings.database_url, "--yes"]) == 0
            assert _marker(pg, live) == restored
            # Die abgelöste DB nimmt keine Verbindungen mehr an (kein versehentliches Schreiben in
            # den alten Stand) - zum Prüfen bewusst öffnen.
            pg.psql(f'ALTER DATABASE "{keep}" WITH ALLOW_CONNECTIONS true;', database="postgres")
            assert _marker(pg, keep) == live
            assert not pg.database_exists(restored)
        finally:
            for name in (live, restored, keep):
                pg.drop_database(name)


def test_interrupted_database_swap_is_recovered_on_worker_start(backup_env):  # noqa: F811
    """Absturz genau zwischen den beiden Umbenennungen: Live-DB weg, neue noch nicht an ihrem
    Platz. Beim Start stellt der Worker den bisherigen Stand wieder her."""
    import json

    from app.backup.run_restore import recover_interrupted_cutover

    _db, env, _ = backup_env
    suffix = uuid.uuid4().hex[:8]
    live, restored, pre = f"hocx_jlive_{suffix}", f"hocx_jrest_{suffix}", f"hocx_jpre_{suffix}"
    with PgTools(PgTarget.from_url(settings.database_url)) as pg:
        try:
            _scratch_db(pg, pre)  # = ehemalige Live-DB, bereits umbenannt
            _scratch_db(pg, restored)
            pg.psql(f'ALTER DATABASE "{pre}" WITH ALLOW_CONNECTIONS false;', database="postgres")
            journal = env.config.work_dir / "restore-journal"
            journal.mkdir(parents=True, exist_ok=True)
            (journal / f"{suffix}.json").write_text(json.dumps({"job_id": suffix, "live": live, "restored": restored, "pre": pre,
                                                                 "step": "renamed_live"}))
            actions = recover_interrupted_cutover(env)
            assert any("zurückbenannt" in action for action in actions)
            assert pg.database_exists(live) and not pg.database_exists(pre)
            assert _marker(pg, live) == pre  # Inhalt der bisherigen Live-DB
            assert not (journal / f"{suffix}.json").exists()
        finally:
            for name in (live, restored, pre):
                if pg.database_exists(name):
                    pg.psql(f'ALTER DATABASE "{name}" WITH ALLOW_CONNECTIONS true;', database="postgres")
                    pg.drop_database(name)


def test_cli_script_outputs_for_the_guided_restore(backup_env, monkeypatch, capsys):  # noqa: F811
    """deploy.sh --restore-from-backup liest list --tsv und show --schema-state (ohne jq)."""
    db, env, _ = backup_env
    archive = db.get(BackupSet, run_backup_job(env).backup_set_id).archive_name
    for name, value in (("BACKUP_REPOSITORY_URL", env.config.repository_url), ("BACKUP_PASSPHRASE_FILE", str(env.config.passphrase_file)),
                        ("BACKUP_WORK_DIR", str(env.config.work_dir))):
        monkeypatch.setenv(name, value)
    capsys.readouterr()
    assert cli_main(["list", "--details", "--tsv"]) == 0
    rows = [line.split("\t") for line in capsys.readouterr().out.splitlines() if line]
    row = next(row for row in rows if row[0] == archive)
    assert len(row) == 5 and row[4] == "False" and row[2]  # Archiv, Zeit, Version, Objekte, ungültig
    assert cli_main(["show", archive, "--schema-state"]) == 0
    assert capsys.readouterr().out.strip() == "same"
