"""Restore-Aufträge des Workers: Voll-Restore (kind=full) und Mandanten-Restore als Kopie
(kind=tenant_copy). Ablauf siehe docs-site/docs/technik/backup/restore.md.

Voll-Restore, Phasen (checkpoint["phase"]):
  rescue     Rettungspunkt des aktuellen Zustands (geschützter Backup-Auftrag), ausser bewusst
             abgewählt
  prepare    Repository, Metadaten, Schema-Kompatibilität, Zielprofil, neue Generation reservieren
  database   Dump in eine neue Datenbank hocx_restore_<id>
  objects    Objekte aus Borg in die neue Generation des Zielprofils
  verify     ggf. Alembic-Upgrade (erst nach erfolgreicher Wiederherstellung), Speicher auf die
             neue Generation umstellen, Referenzprüfung, Anwendungstest
  cutover    Wartung, Schreib-Fence, Backup-Tabellen übernehmen, Datenbanken tauschen
             (Umbenennen), Smoke-Test, Freigabe - scheitert der Smoke-Test, wird automatisch
             zurückgetauscht (rolled_back).
Die bisherige Datenbank bleibt als hocx_pre_restore_<zeit> erhalten, die bisherige Generation
unberührt. Ein lokales Journal (BACKUP_WORK_DIR/restore-journal) macht den Tausch
absturzsicher: recover_interrupted_cutover() stellt beim Start immer einen Zustand mit
erreichbarer Live-Datenbank her.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.backup import jobs
from app.backup.pgtools import PgTarget, PgTools, validate_db_name
from app.backup.repository import RepositoryView
from app.backup.restore_core import (
    BACKUP_PRE_S3_CODE,
    BACKUP_PRE_S3_MESSAGE,
    PROFILE_COLUMNS,
    RestoreError,
    configure_restored_database,
    ensure_empty_generation,
    is_pre_s3_backup,
    iter_manifest_slices,
    load_restore_point,
    purge_generation_objects,
    reference_report,
    restore_database,
    restore_objects,
    restored_keys_from_manifest,
    run_alembic_upgrade,
    schema_compatibility,
    write_contents_sink,
)
from app.backup.run_backup import RunEnv, preflight_repository
from app.backup.run_maintenance import smoke_test_database
from app.backup.tenant_recovery import (
    HistoricalTenantExport,
    ManifestLookup,
    RecoveryFileSource,
    load_manifest_table,
    prepare_copy_manifest,
    purge_staging,
    resolve_manifest_entries,
    staging_key,
)
from app.models import BackupJob, BackupRestoreJob, StorageGeneration, StorageMigration, StorageProfile, StorageState

_logger = logging.getLogger("hocx.backup.restore_job")

BACKUP_TABLES = ("backup_settings", "backup_target", "backup_set", "backup_job", "backup_pool_archive", "backup_content", "backup_restore_job", "backup_event")
# Audit-Log: Einträge seit dem Sicherungspunkt werden beim Voll-Restore angehängt (Backup-Redesign
# 2026-11-25, W1) - sonst fehlten Admin-Aktionen zwischen Punkt und Restore im laufenden System.
AUDIT_CARRY_TABLE = "_restore_audit_carry"
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")
APP_ROLES = ("hocx_app", "hocx_abgabebox", "hocx_photo_worker", "hocx_geo", "hocx_connector")
CUTOVER_LOCK_TIMEOUT = "20s"


def _journal_dir(env: RunEnv) -> Path:
    path = env.config.work_dir / "restore-journal"
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- 0700: nur Besitzer
    return path


def _write_journal(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    with tmp.open("rb") as handle:
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _profile_values(profile: StorageProfile) -> dict[str, Any]:
    values = {column: getattr(profile, column) for column in PROFILE_COLUMNS}
    values["public_id"] = profile.public_id
    values["name"] = profile.name
    return values


# --- Voll-Restore -----------------------------------------------------------------------------


def _rescue(env: RunEnv, db: Session, ctx: jobs.JobCtx, job: BackupRestoreJob) -> None:
    options = job.options or {}
    checkpoint = job.checkpoint or {}
    if options.get("skip_rescue_backup"):
        jobs.event(db, ctx, "rescue_skipped", "Rettungspunkt bewusst übersprungen", level="warning",
                   reason=options.get("skip_rescue_reason"))
        jobs.checkpoint(db, ctx, phase="prepare")
        return
    rescue_id = checkpoint.get("rescue_job_id")
    if rescue_id:
        rescue = db.get(BackupJob, uuid.UUID(rescue_id), populate_existing=True)
        if rescue is None or rescue.state in ("failed", "cancelled", "interrupted"):
            raise jobs.JobFailure("rescue_backup_failed", "Der Rettungspunkt vor dem Restore konnte nicht erstellt werden - Restore abgebrochen")
        if rescue.state in ("completed", "partial"):
            jobs.event(db, ctx, "rescue_done", f"Rettungspunkt erstellt ({rescue.state})", backup_set_id=rescue.backup_set_id)
            jobs.checkpoint(db, ctx, phase="prepare", rescue_backup_set_id=str(rescue.backup_set_id))
            return
        raise jobs.JobWait(15, "rescue_backup_running")
    # Rettungspunkt auf dem Ziel, aus dem wiederhergestellt wird: es ist gerade erreichbar, das
    # Hauptziel vielleicht nicht (Restore aus dem zweiten Ziel nach Verlust des ersten Kontos).
    rescue = BackupJob(kind="backup", trigger="pre_restore", target_id=job.target_id, idempotency_key=f"pre_restore:{job.id}",
                       requested_by_email=job.requested_by_email,
                       options={"protected": True, "protected_reason": f"Rettungspunkt vor Restore {job.id}"})
    db.add(rescue)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # Ein anderer Backup-Auftrag läuft gerade - danach den Rettungspunkt anlegen.
        raise jobs.JobWait(30, "backup_running") from exc
    jobs.checkpoint(db, ctx, rescue_job_id=str(rescue.id))
    jobs.event(db, ctx, "rescue_started", "Rettungspunkt des aktuellen Zustands wird erstellt", backup_job_id=rescue.id)
    db.commit()
    raise jobs.JobWait(10, "rescue_backup_running")


def _prepare(env: RunEnv, db: Session, ctx: jobs.JobCtx, job: BackupRestoreJob, view: RepositoryView) -> dict[str, Any]:
    metadata = load_restore_point(view, job.archive_name)
    compat = schema_compatibility(metadata.get("alembic_revision"))
    if compat["state"] in ("newer", "unknown"):
        raise jobs.JobFailure("schema_incompatible",
                              f"Das Backup stammt von einer neueren/unbekannten hocX-Version (Revision {compat['revision']}) - zuerst diese Version einspielen")
    if is_pre_s3_backup(metadata):
        raise jobs.JobFailure(BACKUP_PRE_S3_CODE, BACKUP_PRE_S3_MESSAGE)
    open_migration = db.scalar(select(StorageMigration.id).where(StorageMigration.state.notin_(("completed", "failed", "cancelled"))).limit(1))
    if open_migration is not None:
        raise jobs.JobFailure("storage_migration_open", "Während einer Storage-Migration ist kein Restore möglich")
    options = job.options or {}
    state = db.get(StorageState, 1)
    profile_id = options.get("target_profile_id")
    profile = (db.scalars(select(StorageProfile).where(StorageProfile.public_id == uuid.UUID(profile_id))).first()
               if profile_id else db.get(StorageProfile, state.active_profile_id))
    # Das alte Dateisystem-Profil ist seit 0168 deaktiviert und fällt hier mit heraus.
    if profile is None or not profile.is_enabled:
        raise jobs.JobFailure("target_profile_invalid", "Zielprofil nicht gefunden oder deaktiviert")
    live_max = int(db.scalar(select(func.max(StorageGeneration.generation))) or 0)
    generation = max(live_max, int((metadata.get("storage") or {}).get("generation") or 0)) + 1
    db.add(StorageGeneration(profile_id=profile.id, generation=generation, status="preparing"))
    db.commit()
    backend = env.store.make_backend(env.profile_config(profile, generation))
    ensure_empty_generation(backend)
    target = PgTarget.from_url(env.database_url)
    restore_db = f"hocx_restore_{ctx.job_id.hex[:12]}"
    values = {"phase": "database", "generation": generation, "profile_id": profile.id, "restore_db": restore_db,
              "live_db": target.database, "schema": compat, "object_count": metadata.get("object_count"),
              "missing_objects": int(metadata.get("missing_objects") or 0)}
    jobs.checkpoint(db, ctx, **values)
    jobs.event(db, ctx, "prepared", f"Ziel: Profil {profile.name}, neue Generation {generation}, Datenbank {restore_db}")
    db.commit()
    return values


def _database(env: RunEnv, db: Session, ctx: jobs.JobCtx, job: BackupRestoreJob, view: RepositoryView, cp: dict[str, Any]) -> None:
    metadata = load_restore_point(view, job.archive_name)
    target = PgTarget.from_url(env.database_url)
    with PgTools(target) as pg:
        if pg.database_exists(cp["restore_db"]):
            pg.drop_database(cp["restore_db"])  # unvollständiger Versuch eines früheren Laufs
        owner = pg.psql(f"SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '{validate_db_name(cp['live_db'])}';", database="postgres")
        result = restore_database(view, job.archive_name, metadata, pg, cp["restore_db"], env.config.staging_dir / f"restore-{ctx.job_id.hex}",
                                  max_bytes=env.config.staging_max_bytes, jobs=env.config.pg_restore_jobs, owner=owner or None)
        pg.psql(f'GRANT CONNECT ON DATABASE "{cp["restore_db"]}" TO {", ".join(APP_ROLES)};', database="postgres")
    jobs.event(db, ctx, "database_restored", f"Datenbank {cp['restore_db']} wiederhergestellt", **result)
    jobs.checkpoint(db, ctx, phase="objects")


def _objects(env: RunEnv, db: Session, ctx: jobs.JobCtx, job: BackupRestoreJob, view: RepositoryView, cp: dict[str, Any]) -> None:
    metadata = load_restore_point(view, job.archive_name)
    profile = db.get(StorageProfile, cp["profile_id"])
    backend = env.store.make_backend(env.profile_config(profile, cp["generation"]))
    result = restore_objects(view, job.archive_name, metadata, backend, env.config.staging_dir / f"restore-{ctx.job_id.hex}",
                             should_stop=ctx.check, skip_existing=ctx.resumed,
                             progress=lambda values: jobs.progress(db, ctx, phase="objects", **values))
    if not result["ok"]:
        raise jobs.JobFailure("objects_incomplete", f"{result['missing_count']} Inhalte fehlen, {result['corrupt_count']} sind beschädigt - Restore abgebrochen")
    jobs.event(db, ctx, "objects_restored", f"{result['contents_restored']} Inhalte in Generation {cp['generation']} geschrieben", **result)
    jobs.checkpoint(db, ctx, phase="verify")


def _verify(env: RunEnv, db: Session, ctx: jobs.JobCtx, job: BackupRestoreJob, view: RepositoryView, cp: dict[str, Any]) -> None:
    metadata = load_restore_point(view, job.archive_name)
    target = PgTarget.from_url(env.database_url)
    restored_url = target.with_database(cp["restore_db"]).sqlalchemy_url()
    if cp["schema"]["state"] == "upgrade":
        jobs.progress(db, ctx, phase="alembic")
        run_alembic_upgrade(restored_url)
        jobs.event(db, ctx, "alembic_upgraded", f"Schema von {cp['schema']['revision']} auf {cp['schema']['head']} aktualisiert")
        db.commit()
    profile = db.get(StorageProfile, cp["profile_id"])
    configured = configure_restored_database(restored_url, profile=_profile_values(profile), generation=cp["generation"])
    jobs.progress(db, ctx, phase="references")
    report = reference_report(restored_url, restored_keys_from_manifest(view, job.archive_name, metadata, env.config.staging_dir / f"restore-{ctx.job_id.hex}"))
    if report["registry_without_object_count"] != cp.get("missing_objects", 0):
        raise jobs.JobFailure("reference_check_failed", f"{report['registry_without_object_count']} registrierte Objekte ohne wiederhergestellten Inhalt")
    restored_engine = create_engine(restored_url, poolclass=NullPool, hide_parameters=True)
    try:
        # Der Objektspeicher muss für das Replay den Stand der wiederhergestellten Datenbank sehen
        # (neue Generation), sonst lehnt er jede nachgespielte Dateilöschung ab (ObjectStore.bound_to).
        with Session(restored_engine) as restored_session, env.store.bound_to(restored_engine.connect):
            erasures = _replay_erasures(db, ctx, job, metadata, restored_session)
    finally:
        restored_engine.dispose()
    if erasures is not None and erasures["failed"]:
        from app.services import erasure_journal

        raise jobs.JobFailure("erasure_replay_failed", f"{erasures['failed']} Löschungen konnten nicht erneut angewendet werden: "
                              f"{erasure_journal.describe(erasures.get('failures') or [])} - Einzelheiten im Fehlerprotokoll")
    smoke = smoke_test_database(restored_url)
    if not smoke["ok"]:
        raise jobs.JobFailure("smoke_test_failed", f"Anwendungstest gegen die wiederhergestellte Datenbank fehlgeschlagen: {smoke['problems'][:3]}")
    jobs.guarded(db, ctx, result={"configured": configured, "references": report, "smoke": smoke})
    jobs.event(db, ctx, "verified", f"Prüfung ok: {report['tenants']} Mandanten, {report['users']} Benutzer, "
               f"{report['missing_reference_count']} vorbestehende Referenzlücken", references=report["missing_reference_count"])
    jobs.checkpoint(db, ctx, phase="cutover")


def _replay_erasures(db: Session, ctx: jobs.JobCtx, job: BackupRestoreJob, metadata: dict[str, Any], target: Session, *,
                     tenant_id: int | None = None, tenant_public_id: str | None = None) -> dict[str, Any] | None:
    """Löschungen nach dem Sicherungspunkt erneut anwenden (Löschjournal, Datenschutz-Audit PRIV-010).
    ``db``: laufende Datenbank (Quelle des Journals), ``target``: wiederhergestellte Datenbank bzw. die
    laufende Datenbank bei der Mandanten-Kopie. Abschaltbar nur mit Begründung (Restore-Auftrag)."""
    from app.services import erasure_journal

    options = job.options or {}
    # Claude-Zugriff: Tokens aus dem Sicherungsstand nie weiterverwenden (auch ohne Replay)
    erasure_journal.invalidate_claude_tokens(target, tenant_id=tenant_id)
    target.commit()
    snapshot_at = datetime.fromisoformat(str(metadata["snapshot_at"]))
    # Kandidaten (auch verzichtete - sie werden mit übernommen, aber nie angewendet).
    candidates = erasure_journal.entries_since(db, erasure_journal.replay_since(snapshot_at))
    if tenant_id is None:
        # Voll-Restore: was das Journal des Sicherungsstands noch nicht kennt und nicht verzichtet ist.
        entries = erasure_journal.pending(target, candidates)
    else:
        # Mandanten-Kopie in die laufende Datenbank (Quelle und Ziel des Journals sind dieselbe):
        # Einträge des Quellmandanten nach dem Punkt.
        entries = [entry for entry in erasure_journal.not_waived(candidates)
                   if entry.created_at > snapshot_at and str(entry.tenant_public_id) == str(tenant_public_id)]
    if not options.get("replay_erasures", True):
        reason = str(options.get("replay_erasures_reason") or "")
        # Verzicht (Security-Review M2): die Einträge der Objekte, die dieser Restore bewusst wieder
        # in Kraft setzt, werden als «verzichtet» gekennzeichnet und von jedem späteren Replay
        # ausgenommen. Das Journal selbst bleibt vollständig (Übernahme in die neue Datenbank).
        waived = erasure_journal.waive_existing(target, entries, reason=reason or "ohne Begründung", tenant_id=tenant_id)
        carried = waived if tenant_id is not None else [entry for entry in candidates if entry.waived_at is not None] + waived
        erasure_journal.copy_entries(target, carried)
        target.commit()
        jobs.event(db, ctx, "erasures_not_replayed", "Löschungen nach dem Sicherungspunkt bewusst NICHT erneut angewendet",
                   level="warning", reason=reason, entries=len(entries), waived=sum(1 for entry in waived if entry.waived_at is not None))
        db.commit()
        return None
    resolved: list[Any] = []
    result = erasure_journal.apply(target, entries, tenant_id=tenant_id, skip_kinds=("tenant",) if tenant_id is not None else (),
                                   resolved=resolved)
    if tenant_id is None:
        erasure_journal.copy_entries(target, [entry for entry in candidates if entry.waived_at is not None] + resolved)
        target.commit()
    message = (f"{result['applied']} Löschungen nach dem Sicherungspunkt erneut angewendet "
               f"({result['missing']} bereits weg, {result['failed']} fehlgeschlagen, {result['relinked']} neu verknüpft und belassen)")
    # Fehlgeschlagene und belassene Einträge einzeln (Art, ID, Grund) - nicht nur als Zahl.
    for label, key in (("Fehlgeschlagen", "failures"), ("Belassen", "relinked_items")):
        if result[key]:
            message += f". {label}: {erasure_journal.describe(result[key], limit=20)}"
    jobs.event(db, ctx, "erasures_replayed", message, level="error" if result["failed"] else ("warning" if result["relinked"] else "info"), **result)
    db.commit()
    return result


def _insert_window(database_url: str, job_id: uuid.UUID) -> uuid.UUID:
    engine = create_engine(database_url, poolclass=NullPool, hide_parameters=True)
    try:
        with engine.begin() as conn:
            return conn.execute(text("""
                INSERT INTO maintenance_window (kind, block_scope, state, reason_code, affected_features, source_job_type, source_job_id,
                                                started_at, internal_note)
                VALUES ('full', 'all', 'active', 'backup_restore', '["all"]'::jsonb, 'backup_restore', :job, NOW(),
                        'Wiederherstellung aus dem Backup - Freigabe nach erfolgreichem Smoke-Test')
                RETURNING id
            """), {"job": str(job_id)}).scalar_one()
    finally:
        engine.dispose()


# --- Journal des Datenbanktauschs ---------------------------------------------------------------
#
# Write-ahead: jeder Schritt wird VOR der zugehörigen Umbenennung ins Journal geschrieben. Die
# Auswertung (reconcile_swap) richtet sich danach nicht nach dem Schritt allein, sondern nach den
# tatsächlich vorhandenen Datenbanken - so ist jeder Absturzzeitpunkt eindeutig auflösbar.
#   copied               Backup-Tabellen in die Restore-DB übernommen, noch nichts umbenannt
#   renaming_live        gleich: live -> pre
#   renaming_restored    gleich: restored -> live   (Altbestand: renamed_live)
#   renamed_restored     Tausch vollzogen, Smoke-Test/Freigabe stehen aus
#   rolling_back         gleich: live -> failed, pre -> live (Rücktausch nach Smoke-Fehler)
#   rolled_back          Rücktausch vollzogen, Abschluss (Fence/Wartung/Status) steht aus
#   inconsistent         unerwarteter Zustand: nichts wird automatisch umbenannt oder gelöscht,
#                        der Auftrag endet mit cutover_inconsistent (manuelle Prüfung)
FORWARD_STEPS = ("copied", "renaming_live", "renamed_live", "renaming_restored", "renamed_restored")
ROLLBACK_STEPS = ("rolling_back", "rolled_back")


def _audit_columns(pg: PgTools, database: str) -> list[str]:
    out = pg.psql("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'audit_log' "
                  "ORDER BY ordinal_position;", database=database)
    columns = [line.strip() for line in out.splitlines() if line.strip()]
    if not all(_IDENTIFIER.match(column) for column in columns):
        raise jobs.JobFailure("cutover_inconsistent", "Unerwarteter Spaltenname in audit_log - Audit-Übernahme abgebrochen, nichts getauscht")
    return columns


def carry_audit_log(pg: PgTools, *, live: str, restored: str, restore_job_id: uuid.UUID) -> int:
    """Hängt die Audit-Einträge der Live-DB, die nach dem Sicherungspunkt entstanden sind (ID grösser
    als die grösste ID der wiederhergestellten DB), an die wiederhergestellte DB an. Nur anhängen,
    nie ändern; Verweise auf Mandanten/Konten, die es im wiederhergestellten Stand nicht gibt,
    werden NULL (wie ON DELETE SET NULL); fällt ein Konto weg, auch E-Mail und IP-Hash (wie
    audit_log_forget_actors - sonst erreichte kein Löschpfad diese Einträge mehr). Übernommene Einträge
    tragen ``carried_from_restore`` in details_json (ihre entity_id kann im wiederhergestellten Stand
    neu vergeben sein). Idempotent: ein fortgesetzter Tausch übernimmt nichts doppelt. Siegel-Spalten
    der Hash-Kette (0950) leert der INSERT-Trigger: übernommene Einträge werden als neue Zeilen versiegelt."""
    marker = str(uuid.UUID(str(restore_job_id)))
    # Rest eines abgebrochenen Laufs nie liegen lassen (stünde ausserhalb von Frist und Anonymisierung).
    pg.psql(f"DROP TABLE IF EXISTS public.{AUDIT_CARRY_TABLE};", database=restored)  # sql-ok: feste Bezeichner
    max_id = int(pg.psql("SELECT coalesce(max(id), 0) FROM public.audit_log;", database=restored) or 0)
    live_columns = set(_audit_columns(pg, live))
    columns = [column for column in _audit_columns(pg, restored) if column in live_columns]
    if "id" not in columns:
        raise jobs.JobFailure("cutover_inconsistent", "audit_log ohne id-Spalte - Audit-Übernahme abgebrochen, nichts getauscht")
    column_list = ", ".join(f'"{column}"' for column in columns)
    # Feste Bezeichner aus information_schema (geprüft), max_id ist eine Zahl aus der DB.
    copy_out = f"COPY (SELECT {column_list} FROM public.audit_log WHERE id > {max_id} ORDER BY id) TO STDOUT WITH (FORMAT csv, ENCODING 'UTF8')"  # sql-ok: geprüfte Spaltennamen, Zahl
    data = pg._run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", f"--dbname={live}", "-c", copy_out], timeout=3600).stdout
    if not data.strip():
        return 0
    pg.psql(f"CREATE TABLE public.{AUDIT_CARRY_TABLE} (LIKE public.audit_log INCLUDING DEFAULTS);", database=restored)
    pg._run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", f"--dbname={restored}", "-c",
             f"COPY public.{AUDIT_CARRY_TABLE} ({column_list}) FROM STDIN WITH (FORMAT csv, ENCODING 'UTF8')"], timeout=3600, input_bytes=data)  # sql-ok: feste Bezeichner
    references = {"tenant_id": "public.tenant", "actor_user_id": "public.app_user"}
    actor_gone = "(c.actor_user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.app_user u WHERE u.id = c.actor_user_id))"

    def expression(column: str) -> str:
        if column in references:
            return f"CASE WHEN c.{column} IS NOT NULL AND EXISTS (SELECT 1 FROM {references[column]} r WHERE r.id = c.{column}) THEN c.{column} END"
        if column in ("actor_email", "ip_hash") and "actor_user_id" in columns:
            return f'CASE WHEN {actor_gone} THEN NULL ELSE c."{column}" END'
        if column == "details_json":
            return f"coalesce(c.details_json, '{{}}'::jsonb) || jsonb_build_object('carried_from_restore', '{marker}')"
        return f'c."{column}"'

    select_list = ", ".join(expression(column) for column in columns)
    inserted = pg.psql(
        "BEGIN;\n"
        f"WITH moved AS (INSERT INTO public.audit_log ({column_list}) SELECT {select_list} FROM public.{AUDIT_CARRY_TABLE} c ORDER BY c.id "  # sql-ok: feste Bezeichner
        "ON CONFLICT (id) DO NOTHING RETURNING 1) SELECT count(*) FROM moved;\n"
        "SELECT setval(pg_get_serial_sequence('public.audit_log', 'id'), GREATEST((SELECT coalesce(max(id), 0) FROM public.audit_log), 1));\n"
        f"DROP TABLE public.{AUDIT_CARRY_TABLE};\n"  # sql-ok: feste Bezeichner
        "COMMIT;", database=restored)
    numbers = [line for line in inserted.splitlines() if line.strip().isdigit()]
    return int(numbers[0]) if numbers else 0


_SEAL_HEAD = re.compile(r"^(audit_log|auth_event|security_incident_activity)\|([0-9]+)\|([0-9a-f]{64})$")


def seal_restore(pg: PgTools, *, live: str, restored: str, restore_job_id: uuid.UUID) -> int:
    """Hash-Kette (1.14, TM-06): in der wiederhergestellten DB je Tabelle ein Restore-Siegel mit dem
    Kopf der bisherigen Live-Kette setzen. Die Kette läuft danach vom Stand des Sicherungspunkts weiter;
    das Siegel hält fest, welcher Live-Stand ersetzt wurde (Abgleich mit älteren Ankern). Übernommene
    Audit-Einträge versiegelt danach der Job als neue Zeilen. Idempotent je Auftrag; ohne Hash-Kette
    in einer der Datenbanken (Stand vor 0950) nichts zu tun."""
    probe = "SELECT to_regprocedure('public.hocx_log_seal_restore(jsonb, text)') IS NOT NULL;"
    if pg.psql(probe, database=restored).strip() != "t":
        return 0
    heads: dict[str, dict[str, object]] = {}
    if pg.psql("SELECT to_regclass('public.log_seal') IS NOT NULL;", database=live).strip() == "t":
        out = pg.psql("SELECT DISTINCT ON (table_name) table_name || '|' || seq || '|' || seal_hash FROM public.log_seal "
                      "ORDER BY table_name, seq DESC;", database=live)
        for line in out.splitlines():
            match = _SEAL_HEAD.match(line.strip())
            if match:
                heads[match.group(1)] = {"seq": int(match.group(2)), "hash": match.group(3)}
    marker = str(uuid.UUID(str(restore_job_id)))
    # Nur geprüfte Werte (Tabellennamen, Zahlen, Hex) und eine UUID - als JSON-Literal eingebettet
    payload = json.dumps(heads, separators=(",", ":"))
    out = pg.psql(f"SELECT public.hocx_log_seal_restore('{payload}'::jsonb, '{marker}');", database=restored)  # sql-ok: geprüfte Werte, siehe oben
    numbers = [line for line in out.splitlines() if line.strip().isdigit()]
    return int(numbers[0]) if numbers else 0


def _rename_db(pg: PgTools, source: str, target: str) -> None:
    pg.psql(f'ALTER DATABASE "{validate_db_name(source)}" RENAME TO "{validate_db_name(target)}";', database="postgres")


def _allow_connections(pg: PgTools, name: str, allow: bool) -> None:
    pg.psql(f'ALTER DATABASE "{validate_db_name(name)}" WITH ALLOW_CONNECTIONS {"true" if allow else "false"};', database="postgres")


def reconcile_swap(pg: PgTools, journal: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    """Bringt einen (ggf. unterbrochenen) Tausch anhand der vorhandenen Datenbanken in einen
    eindeutigen Zustand. Liefert (neues Journal oder None = Tausch neu beginnen, Aktionen).

    Grundsatz: Fehlt die Live-DB und existiert die bisherige (pre), wird immer die bisherige
    zurückbenannt - das ist der zuletzt bekannte gute Stand. Alles, was sich nicht eindeutig
    zuordnen lässt, wird NICHT angefasst (Schritt inconsistent)."""
    live, restored, pre, step = journal["live"], journal["restored"], journal["pre"], journal["step"]
    failed = journal.get("failed")
    actions: list[str] = []

    def exists(name: str | None) -> bool:
        return bool(name) and pg.database_exists(name)

    def inconsistent(reason: str) -> tuple[dict[str, Any], list[str]]:
        if exists(live):
            _allow_connections(pg, live, True)
        actions.append(f"Tausch für Auftrag {journal['job_id']} nicht eindeutig ({reason}) - keine automatische Änderung, manuelle Prüfung nötig")
        return {**journal, "step": "inconsistent", "reason": reason}, actions

    if step == "inconsistent":
        return inconsistent(journal.get("reason") or "bereits als inkonsistent markiert")
    if step not in FORWARD_STEPS + ROLLBACK_STEPS:
        return inconsistent(f"unbekannter Schritt {step!r}")

    if not exists(live):
        if not exists(pre):
            return inconsistent(f"weder {live} noch {pre} existiert")
        # Live-DB umbenannt, Ersatz nicht an ihrem Platz: bisherigen Stand zurückbenennen.
        _rename_db(pg, pre, live)
        actions.append(f"{pre} -> {live} zurückbenannt")
        _allow_connections(pg, live, True)
        if step in ROLLBACK_STEPS:
            if not exists(failed):
                return inconsistent(f"Rücktausch: {failed} fehlt")
            return {**journal, "step": "rolled_back"}, actions
        if not exists(restored):
            return inconsistent(f"{restored} fehlt nach dem Zurückbenennen")
        _allow_connections(pg, restored, True)
        actions.append(f"Tausch für Auftrag {journal['job_id']} wird neu begonnen")
        return None, actions

    # Live-DB existiert: welche ist es?
    _allow_connections(pg, live, True)
    if step in ROLLBACK_STEPS:
        if exists(pre):
            # live -> failed noch nicht passiert: live ist die (fehlerhafte) neue DB, der
            # Auftrag läuft darin weiter und wiederholt den Rücktausch.
            return {**journal, "step": "rolling_back"}, actions
        if exists(failed):
            return {**journal, "step": "rolled_back"}, actions
        return inconsistent(f"Rücktausch: weder {pre} noch {failed} existiert")
    if exists(restored):
        if exists(pre):
            return inconsistent(f"{live}, {restored} und {pre} existieren gleichzeitig")
        # Nichts umbenannt (oder schon zurückbenannt): Tausch neu beginnen.
        _allow_connections(pg, restored, True)
        if step != "copied":
            actions.append(f"Tausch für Auftrag {journal['job_id']} wird neu begonnen")
        return None, actions
    if exists(pre):
        # restored -> live ist erfolgt (auch wenn das Journal das noch nicht wusste).
        if step != "renamed_restored":
            actions.append(f"Tausch für Auftrag {journal['job_id']} war vollzogen ({restored} -> {live})")
        return {**journal, "step": "renamed_restored"}, actions
    return inconsistent(f"weder {restored} noch {pre} existiert")


def _reconcile_journal_file(pg: PgTools, journal_path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    data = json.loads(journal_path.read_text())
    result, actions = reconcile_swap(pg, data)
    if result is None:
        journal_path.unlink(missing_ok=True)
    elif result != data:
        _write_journal(journal_path, result)
    return result, actions


def _cutover(env: RunEnv, db: Session, ctx: jobs.JobCtx, job: BackupRestoreJob, cp: dict[str, Any]) -> str:
    from app.services import maintenance_service

    target = PgTarget.from_url(env.database_url)
    live, restored = cp["live_db"], cp["restore_db"]
    pre = cp.get("pre_restore_db") or f"hocx_pre_restore_{datetime.now(UTC):%Y%m%d%H%M%S}"
    journal_path = _journal_dir(env) / f"{ctx.job_id.hex}.json"
    journal: dict[str, Any] | None = None
    with PgTools(target) as pg:
        if journal_path.exists():
            # Fortsetzung: Journal immer zuerst gegen die tatsächlich vorhandenen Datenbanken abgleichen.
            journal, actions = _reconcile_journal_file(pg, journal_path)
            for action in actions:
                jobs.event(db, ctx, "cutover_recovery", action, level="warning")
            db.commit()
        elif not pg.database_exists(restored):
            # Ohne Journal muss die Restore-DB noch existieren, sonst ist der Zustand unklar
            # (z. B. Journal verloren nach vollzogenem Tausch) - nichts automatisch tun.
            raise jobs.JobFailure("cutover_inconsistent", f"Restore-Datenbank {restored} fehlt und kein Tausch-Journal vorhanden - "
                                  f"Datenbanken {live}/{pre} manuell prüfen, es wurde nichts verändert")
    step = (journal or {}).get("step")
    if step == "inconsistent":
        raise jobs.JobFailure("cutover_inconsistent", f"Datenbanktausch nicht eindeutig ({journal.get('reason')}) - es wurde nichts "
                              f"automatisch verändert; Datenbanken {live}, {restored}, {pre} manuell prüfen, danach {journal_path.name} entfernen")
    if step == "renamed_restored":
        return _after_swap(env, ctx, job, cp, journal, journal_path)
    if step in ROLLBACK_STEPS:
        return _rollback_swap(env, ctx, job, cp, journal, journal_path, list(journal.get("problems") or ["resumed"]))
    restored_url = target.with_database(restored).sqlalchemy_url()

    # 1. Wartung (Live-DB) und Fence: niemand schreibt mehr.
    if not cp.get("window_live"):
        window = maintenance_service.create_window(
            db, kind="full", reason_code="backup_restore", state="preparing", affected_features=["all"],
            source_job_type="backup_restore", source_job_id=str(job.id), release_conditions=[],
        )
        db.commit()
        cp = jobs.checkpoint(db, ctx, window_live=str(window.id), pre_restore_db=pre)
    window = maintenance_service.lock_window(db, uuid.UUID(cp["window_live"]))
    if window.state == "preparing":
        maintenance_service.transition(db, window, "active", details={"source": "backup_restore"})
    db.commit()
    time.sleep(max(2 * float(os.environ.get("MAINTENANCE_CACHE_SECONDS", "2")), 1) + 3)
    db.execute(text("SELECT set_config('lock_timeout', :timeout, true)"), {"timeout": CUTOVER_LOCK_TIMEOUT})
    db.execute(text("""
        UPDATE storage_state SET write_fenced = true, fence_reason = :reason, fence_token = fence_token + 1, fenced_at = NOW(), updated_at = NOW()
        WHERE id = 1
    """), {"reason": f"restore:{job.id}"})
    db.commit()
    if not cp.get("window_restored"):
        cp = jobs.checkpoint(db, ctx, window_restored=str(_insert_window(restored_url, job.id)))
    jobs.set_state(db, ctx, "cutover", message="Wartung aktiv, Datenbanken werden getauscht")

    # 2. Backup-Verwaltung in die wiederhergestellte DB übernehmen (Historie, laufender Auftrag).
    work = env.config.staging_dir / f"restore-{ctx.job_id.hex}"
    work.mkdir(parents=True, exist_ok=True)
    tables_dump = work / "backup-tables.pgdump"
    with PgTools(target) as pg:
        base = {"job_id": str(ctx.job_id), "live": live, "restored": restored, "pre": pre}
        try:
            # Audit-Log zuerst übernehmen, damit das Ereignis darüber mit den Backup-Tabellen umzieht.
            # Ab hier keine ORM-Attribute mehr laden (job.* nach dem Commit): eine dabei geöffnete
            # Transaktion auf der Live-DB würde beim Umbenennen beendet (AdminShutdown beim Schliessen).
            carried = carry_audit_log(pg, live=live, restored=restored, restore_job_id=ctx.job_id)
            jobs.event(db, ctx, "audit_carried", f"{carried} Audit-Einträge seit dem Sicherungspunkt übernommen", count=carried)
            db.commit()
            pg._run(["pg_dump", "--format=custom", "--data-only", *[f"--table=public.{t}" for t in BACKUP_TABLES],
                     f"--file={tables_dump}", f"--dbname={live}"], timeout=3600)
            pg.psql("SET session_replication_role = replica;\nTRUNCATE " + ", ".join(BACKUP_TABLES) + " CASCADE;", database=restored)
            pg._run(["pg_restore", "--data-only", "--disable-triggers", "--exit-on-error", f"--dbname={restored}", str(tables_dump)], timeout=3600)
            tables_dump.unlink(missing_ok=True)
            # Nachzügler zwischen erster Übernahme und Tausch (idempotent, nur neuere IDs).
            carry_audit_log(pg, live=live, restored=restored, restore_job_id=ctx.job_id)
            # Restore-Siegel der Hash-Kette mit Verweis auf den bisherigen Live-Kopf (idempotent)
            seal_restore(pg, live=live, restored=restored, restore_job_id=ctx.job_id)
            if pg.database_exists(pre):
                raise jobs.JobFailure("cutover_inconsistent", f"Zielname {pre} für die bisherige Datenbank ist bereits belegt - nichts umbenannt")
        except (jobs.LeaseLost, jobs.JobWait, jobs.JobCancelled):
            raise  # ein anderer Worker setzt fort - Wartung und Fence bleiben bewusst stehen
        except BaseException:
            # Vor dem Journal-Schritt «copied» ist die Live-DB nie berührt: Wartung und Fence lösen,
            # statt die Plattform bis zu einem manuellen Eingriff gesperrt zu lassen (Review 2026-11-25).
            _release_live_after_failed_copy(db, job, cp)
            raise
        _write_journal(journal_path, {**base, "step": "copied"})
        # 3. Tausch per Umbenennen - vorher alle Verbindungen sperren und beenden. Jeder Schritt
        # steht VOR der Umbenennung im Journal (write-ahead, siehe reconcile_swap).
        try:
            for name in (live, restored):
                _allow_connections(pg, name, False)
            _write_journal(journal_path, {**base, "step": "renaming_live"})
            for attempt in range(10):
                pg.psql(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('{live}', '{restored}') AND pid <> pg_backend_pid();",
                        database="postgres")
                try:
                    _rename_db(pg, live, pre)
                    break
                except Exception:  # noqa: BLE001 - Verbindung noch nicht weg: erneut (letzter Fehler wird weitergereicht)
                    if attempt == 9:
                        raise
                    time.sleep(1)
            _write_journal(journal_path, {**base, "step": "renaming_restored"})
            _rename_db(pg, restored, live)
            _write_journal(journal_path, {**base, "step": "renamed_restored"})
            _allow_connections(pg, live, True)
        except BaseException as exc:
            # Fehler mitten im Tausch (ohne Absturz): sofort anhand der vorhandenen Datenbanken
            # auflösen - danach existiert wieder eine erreichbare Live-DB. Der ursprüngliche
            # Fehler bleibt der gemeldete.
            try:
                _, actions = _reconcile_journal_file(pg, journal_path)
                for action in actions:
                    _logger.warning("Restore-Journal: %s", action)
            except Exception as recovery_exc:  # noqa: BLE001 - Start-Recovery des Workers übernimmt
                _logger.exception("Auflösen des unterbrochenen Tauschs fehlgeschlagen - beim nächsten Worker-Start erneut")
                raise exc from recovery_exc
            raise
    env.engine.dispose()
    return _after_swap(env, ctx, job, cp, {**base, "step": "renamed_restored"}, journal_path)


def _release_live_after_failed_copy(db: Session, job: BackupRestoreJob, cp: dict[str, Any]) -> None:
    """Fence und Wartung der (unberührten) Live-DB lösen, wenn die Übernahme vor dem Tausch scheitert."""
    from app.services import maintenance_service

    try:
        db.rollback()
        db.execute(text("UPDATE storage_state SET write_fenced = false, fence_reason = NULL, fenced_at = NULL WHERE id = 1 AND fence_reason = :r"),
                   {"r": f"restore:{job.id}"})
        db.commit()
        if cp.get("window_live"):
            maintenance_service.release(db, uuid.UUID(cp["window_live"]), actor_email=None, source="job")
            db.commit()
    except Exception:  # noqa: BLE001 - der ursprüngliche Fehler bleibt der gemeldete; Rest im Log
        db.rollback()
        _logger.exception("Restore %s: Wartung/Fence nach fehlgeschlagener Übernahme nicht gelöst - manuell freigeben", job.id)


def _after_swap(env: RunEnv, ctx: jobs.JobCtx, job: BackupRestoreJob, cp: dict[str, Any], journal: dict[str, Any], journal_path: Path) -> str:
    """Läuft gegen die NEUE Live-Datenbank (Kopie des Auftrags mit demselben Fencing-Token)."""
    from app.core.db import system_session
    from app.services import maintenance_service

    target = PgTarget.from_url(env.database_url)
    live, pre = journal["live"], journal["pre"]
    problems: list[str] = []
    smoke = smoke_test_database(target.sqlalchemy_url())
    if not smoke["ok"]:
        problems += smoke["problems"]
    env.store.invalidate()
    sample_ok = True
    with system_session("cli:restore") as db:
        state = db.get(StorageState, 1)
        if state.active_generation != cp["generation"] or state.write_fenced:
            problems.append("storage_state")
        # Stichprobe über den regulären Lesepfad der Anwendung.
        rows = db.execute(text("SELECT namespace, key, size_bytes, sha256 FROM storage_object WHERE status = 'active' ORDER BY random() LIMIT 25")).all()
        for row in rows:
            try:
                if not env.store.verify(row.namespace, row.key, sha256=row.sha256, size=row.size_bytes, full=True):
                    sample_ok = False
            except Exception:  # noqa: BLE001 - als Befund
                sample_ok = False
        if not sample_ok:
            problems.append("object_sample")
    if problems:
        return _rollback_swap(env, ctx, job, cp, journal, journal_path, problems)
    with system_session("cli:restore") as db:
        ctx_job = jobs.load(db, ctx)
        try:
            maintenance_service.release(db, uuid.UUID(cp["window_restored"]), actor_email=None, source="job")
            db.commit()
        except maintenance_service.MaintenanceError:
            db.rollback()
            db.execute(text("UPDATE maintenance_window SET state = 'completed', ended_at = NOW() WHERE id = :id"), {"id": cp["window_restored"]})
            db.commit()
        jobs.guarded(db, ctx, result={**(ctx_job.result or {}), "pre_restore_db": pre, "generation": cp["generation"], "smoke": smoke})
        jobs.event(db, ctx, "cutover_done", f"Wiederherstellung aktiv. Bisherige Datenbank: {pre}, neue Generation {cp['generation']}")
        db.commit()
        jobs.set_state(db, ctx, "completed", message="Voll-Restore abgeschlossen")
    journal_path.unlink(missing_ok=True)
    shutil.rmtree(env.config.staging_dir / f"restore-{ctx.job_id.hex}", ignore_errors=True)
    return "completed"


def _rollback_swap(env: RunEnv, ctx: jobs.JobCtx, job: BackupRestoreJob, cp: dict[str, Any], journal: dict[str, Any], journal_path: Path,
                   problems: list[str]) -> str:
    """Rücktausch nach fehlgeschlagenem Smoke-Test: live -> failed, pre -> live. Journal
    write-ahead (rolling_back) und idempotent - nach einem Absturz setzt der Auftrag hier fort."""
    target = PgTarget.from_url(env.database_url)
    live, pre = journal["live"], journal["pre"]
    failed = journal.get("failed") or f"hocx_failed_restore_{ctx.job_id.hex[:12]}"
    base = {key: journal[key] for key in ("job_id", "live", "restored", "pre")}
    rollback = {**base, "failed": failed, "problems": problems}
    with PgTools(target) as pg:
        if journal.get("step") != "rolled_back":
            _write_journal(journal_path, {**rollback, "step": "rolling_back"})
            try:
                if pg.database_exists(pre):
                    if pg.database_exists(live):
                        if pg.database_exists(failed):
                            raise jobs.JobFailure("cutover_inconsistent", f"Rücktausch: Zielname {failed} ist bereits belegt - nichts umbenannt")
                        for name in (live, pre):
                            _allow_connections(pg, name, False)
                        pg.psql(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('{live}', '{pre}') AND pid <> pg_backend_pid();",
                                database="postgres")
                        _rename_db(pg, live, failed)
                    _rename_db(pg, pre, live)
                    _allow_connections(pg, live, True)
            except BaseException as exc:
                try:
                    _, actions = _reconcile_journal_file(pg, journal_path)
                    for action in actions:
                        _logger.warning("Restore-Journal: %s", action)
                except Exception as recovery_exc:  # noqa: BLE001 - Start-Recovery des Workers übernimmt
                    _logger.exception("Auflösen des unterbrochenen Rücktauschs fehlgeschlagen - beim nächsten Worker-Start erneut")
                    raise exc from recovery_exc
                raise
            # Ergebnis am tatsächlichen Zustand festmachen (rolled_back nur, wenn live und failed
            # existieren und pre nicht mehr).
            result, actions = reconcile_swap(pg, {**rollback, "step": "rolling_back"})
            for action in actions:
                _logger.warning("Restore-Journal: %s", action)
            if result is None or result["step"] != "rolled_back":
                if result is not None:
                    _write_journal(journal_path, result)
                raise jobs.JobFailure("cutover_inconsistent", "Rücktausch nicht eindeutig abgeschlossen - Datenbanken "
                                      f"{live}, {pre}, {failed} manuell prüfen; es wurde nichts gelöscht")
            _write_journal(journal_path, {**rollback, "step": "rolled_back"})
    env.engine.dispose()
    return _finish_rollback(env, ctx, job, cp, failed, problems, journal_path)


def _finish_rollback(env: RunEnv, ctx: jobs.JobCtx, job: BackupRestoreJob, cp: dict[str, Any], failed: str, problems: list[str],
                     journal_path: Path) -> str:
    """Läuft gegen die wieder aktive BISHERIGE Datenbank: Fence und Wartung lösen, Status setzen."""
    from app.core.db import system_session
    from app.services import maintenance_service

    with system_session("cli:restore") as db:
        db.execute(text("UPDATE storage_state SET write_fenced = false, fence_reason = NULL, fenced_at = NULL WHERE id = 1 AND fence_reason = :r"),
                   {"r": f"restore:{job.id}"})
        db.commit()
        try:
            maintenance_service.release(db, uuid.UUID(cp["window_live"]), actor_email=None, source="job")
            db.commit()
        except maintenance_service.MaintenanceError:
            db.rollback()
        jobs.event(db, ctx, "rolled_back", f"Smoke-Test nach dem Tausch fehlgeschlagen ({', '.join(problems)}) - bisherige Datenbank wieder aktiv. "
                   f"Fehlgeschlagene Wiederherstellung liegt in {failed}.", level="error")
        db.commit()
        jobs.set_state(db, ctx, "rolled_back", message="Zurückgetauscht", level="error", error_code="smoke_test_failed",
                       error_message=", ".join(problems)[:500])
    journal_path.unlink(missing_ok=True)
    return "rolled_back"


def cleanup_failed_full_restore(env: RunEnv, db: Session, job: BackupRestoreJob) -> None:
    """Fehler VOR dem Tausch: Live-Zustand war nie berührt; Zwischenstände entfernen."""
    cp = job.checkpoint or {}
    if (env.config.work_dir / "restore-journal" / f"{job.id.hex}.json").exists():
        # Tausch begonnen und nicht eindeutig aufgelöst: nichts löschen (Restore-DB/Generation
        # könnten die Live-Daten sein) - manuelle Prüfung, siehe restore.md.
        _logger.error("Restore %s: Tausch-Journal vorhanden - keine automatische Bereinigung", job.id)
        return
    if cp.get("restore_db"):
        with PgTools(PgTarget.from_url(env.database_url)) as pg:
            try:
                pg.drop_database(cp["restore_db"])
            except Exception:  # noqa: BLE001 - sichtbar im Log, nicht kritisch
                _logger.warning("Restore-Datenbank %s nicht gelöscht", cp["restore_db"], exc_info=True)
    if cp.get("generation") and cp.get("profile_id"):
        generation = db.scalars(select(StorageGeneration).where(StorageGeneration.generation == cp["generation"])).first()
        if generation is not None and generation.status == "preparing":
            profile = db.get(StorageProfile, cp["profile_id"])
            try:
                purge_generation_objects(env.store.make_backend(env.profile_config(profile, cp["generation"])))
                generation.status = "abandoned"
            except Exception:  # noqa: BLE001 - Generation bleibt zur manuellen Bereinigung stehen
                generation.status = "abandoned"
                generation.purge_error = "Objekte des abgebrochenen Restores konnten nicht gelöscht werden"
    if cp.get("window_live"):
        from app.services import maintenance_service

        db.execute(text("UPDATE storage_state SET write_fenced = false, fence_reason = NULL, fenced_at = NULL WHERE id = 1 AND fence_reason = :r"),
                   {"r": f"restore:{job.id}"})
        try:
            maintenance_service.release(db, uuid.UUID(cp["window_live"]), actor_email=None, source="job")
        except maintenance_service.MaintenanceError:
            pass
    db.commit()
    shutil.rmtree(env.config.staging_dir / f"restore-{job.id.hex}", ignore_errors=True)


def recover_interrupted_cutover(env: RunEnv) -> list[str]:
    """Beim Start des Workers, VOR jedem Datenbankzugriff: ein abgebrochener Datenbanktausch wird
    anhand der vorhandenen Datenbanken so aufgelöst, dass wieder eine erreichbare Live-Datenbank
    existiert (siehe reconcile_swap). Unklare Zustände werden nur gemeldet, nie geraten."""
    journal_dir = env.config.work_dir / "restore-journal"
    if not journal_dir.is_dir():
        return []
    actions: list[str] = []
    target = PgTarget.from_url(env.database_url)
    with PgTools(target) as pg:
        for path in sorted(journal_dir.glob("*.json")):
            try:
                _, found = _reconcile_journal_file(pg, path)
            except Exception as exc:  # noqa: BLE001 - übrige Journale trotzdem auswerten
                _logger.exception("Restore-Journal %s nicht auswertbar", path.name)
                found = [f"Journal {path.name} nicht auswertbar ({type(exc).__name__}) - manuelle Prüfung nötig"]
            actions += found
    return actions


def run_full_restore(env: RunEnv, db: Session, ctx: jobs.JobCtx) -> str:
    job = jobs.load(db, ctx)
    cp = dict(job.checkpoint or {})
    phase = cp.get("phase") or "rescue"
    if job.state == "queued":
        jobs.set_state(db, ctx, "preparing", message="Restore wird vorbereitet")
    if phase == "rescue":
        _rescue(env, db, ctx, job)
        job = jobs.load(db, ctx)
        cp = dict(job.checkpoint or {})
        phase = cp.get("phase")
    view = RepositoryView(env.borg)
    if phase != "cutover":
        preflight_repository(env, db)
    if phase == "prepare":
        cp = _prepare(env, db, ctx, job, view)
        phase = "database"
    cp = dict(jobs.load(db, ctx).checkpoint or {})
    if phase in ("database", "objects", "verify"):
        jobs.set_state(db, ctx, "running", message=f"Phase {phase}")
    if phase == "database":
        _database(env, db, ctx, job, view, cp)
        phase = "objects"
    if phase == "objects":
        _objects(env, db, ctx, job, view, cp)
        phase = "verify"
    if phase == "verify":
        jobs.set_state(db, ctx, "verifying", message="Prüfung der Wiederherstellung")
        _verify(env, db, ctx, job, view, cp)
        phase = "cutover"
    cp = dict(jobs.load(db, ctx).checkpoint or {})
    return _cutover(env, db, ctx, job, cp)


# --- Mandant als Kopie ------------------------------------------------------------------------


def run_tenant_copy(env: RunEnv, db: Session, ctx: jobs.JobCtx) -> str:
    from app.core.storage import get_object_store
    from app.services.tenant_import_service import TenantImportService
    from app.models import Tenant

    job = jobs.load(db, ctx)
    options = job.options or {}
    cp = dict(job.checkpoint or {})
    source_tenant_id = int(options["source_tenant_id"])
    new_name = str(options["new_name"]).strip()
    jobs.set_state(db, ctx, "running", message="Mandant wird aus dem Sicherungspunkt gelesen")
    preflight_repository(env, db)
    view = RepositoryView(env.borg)
    metadata = load_restore_point(view, job.archive_name)
    compat = schema_compatibility(metadata.get("alembic_revision"))
    if compat["state"] in ("newer", "unknown"):
        raise jobs.JobFailure("schema_incompatible", "Das Backup stammt von einer neueren/unbekannten hocX-Version")
    # Auch hier wird die Sicherung bei älterem Schema hochmigriert - 0168 lehnt Dateisystem-Stände ab.
    if is_pre_s3_backup(metadata):
        raise jobs.JobFailure(BACKUP_PRE_S3_CODE, BACKUP_PRE_S3_MESSAGE)
    work = env.config.staging_dir / f"tenant-{ctx.job_id.hex}"
    work.mkdir(parents=True, exist_ok=True)
    target = PgTarget.from_url(env.database_url)
    temp_db = f"hocx_tsrc_{ctx.job_id.hex[:12]}"
    temp_url = target.with_database(temp_db).sqlalchemy_url()
    store = get_object_store()

    # Ein abgebrochener Import eines früheren Versuchs: halben Mandanten entfernen.
    if cp.get("created_tenant_id"):
        stale = db.get(Tenant, int(cp["created_tenant_id"]))
        if stale is not None:
            db.delete(stale)
            db.commit()
        TenantImportService()._remove_imported_objects_for(db, int(cp["created_tenant_id"]))
        cp = jobs.checkpoint(db, ctx, created_tenant_id=None)

    with PgTools(target) as pg:
        try:
            if pg.database_exists(temp_db):
                pg.drop_database(temp_db)
            jobs.progress(db, ctx, phase="database")
            restore_database(view, job.archive_name, metadata, pg, temp_db, work, max_bytes=env.config.staging_max_bytes,
                             jobs=env.config.pg_restore_jobs)
            if compat["state"] == "upgrade":
                jobs.progress(db, ctx, phase="alembic")
                run_alembic_upgrade(temp_url)

            # Verfügbare Objekte des Sicherungspunkts für die Export-Logik: als Hilfstabelle in der
            # temporären DB statt im Speicher (Installationen mit Millionen Objekten).
            jobs.progress(db, ctx, phase="collect")
            temp_engine = create_engine(temp_url, poolclass=NullPool, hide_parameters=True)
            try:
                load_manifest_table(temp_engine, iter_manifest_slices(view, job.archive_name, metadata, work))
                with Session(temp_engine) as temp_session, temp_engine.connect() as lookup_conn:
                    if temp_session.get(Tenant, source_tenant_id) is None:
                        raise jobs.JobFailure("tenant_not_in_backup", "Der Mandant ist in diesem Sicherungspunkt nicht enthalten")
                    exporter = HistoricalTenantExport(ManifestLookup(lookup_conn))
                    manifest, pending = exporter.collect(temp_session, source_tenant_id, "full_abgabebox", include_credentials=True)
                    available = resolve_manifest_entries(lookup_conn, sorted({(ns, key) for ns, key, _member in pending}))
            finally:
                temp_engine.dispose()
        finally:
            try:
                pg.drop_database(temp_db)
            except Exception:  # noqa: BLE001 - best effort, im Log sichtbar
                _logger.warning("Temporäre Datenbank %s nicht gelöscht", temp_db, exc_info=True)
    manifest, excluded_tables = prepare_copy_manifest(manifest)
    members: dict[str, tuple[str, str, int]] = {}
    needed = []
    from app.backup.manifest import ManifestEntry

    for namespace, key, member in pending:
        sha, size, pool = available[(namespace, key)]
        members[member] = (namespace, sha, size)
        needed.append(ManifestEntry(namespace, key, size, sha, 1, pool))
    total_bytes = sum(entry.size for entry in {e.sha256: e for e in needed}.values())
    jobs.event(db, ctx, "collected", f"{len(pending)} Dateien ({total_bytes} Bytes) des Mandanten im Sicherungspunkt",
               files=len(pending), bytes=total_bytes, excluded_tables=excluded_tables)
    db.commit()

    # Inhalte direkt aus Borg in den Restore-Bereich des aktiven Speichers (nach SHA-256 benannt).
    state_before = store.active_state(force=True)
    backend = store.active_backend(force=True)
    jobs.progress(db, ctx, phase="objects", files=len(pending), bytes_total=total_bytes)
    report = view.fetch_contents(needed, write_contents_sink(backend, key_for=lambda e: (e.namespace, staging_key(ctx.job_id, e.sha256))),
                                 should_stop=ctx.check)
    try:
        if not report.ok:
            raise jobs.JobFailure("objects_incomplete", f"{len(report.missing)} Dateien fehlen, {len(report.corrupt)} beschädigt")
        if store.active_state(force=True).config.cache_key() != state_before.config.cache_key():
            raise jobs.JobFailure("storage_changed", "Der aktive Speicher hat während des Restores gewechselt - bitte erneut starten")
        jobs.progress(db, ctx, phase="import")
        source = RecoveryFileSource(store, backend, ctx.job_id, members, work)
        importer = TenantImportService()
        importer.on_tenant_created = lambda tenant_id: jobs.checkpoint(db, ctx, created_tenant_id=tenant_id)
        new_tenant, warnings = importer.import_manifest(db, manifest, source, new_name)
        jobs.checkpoint(db, ctx, created_tenant_id=None)
        jobs.set_state(db, ctx, "verifying", message="Prüfung des importierten Mandanten")
        check = verify_tenant_files(db, store, new_tenant.id)
        result = {"tenant_id": new_tenant.id, "tenant_public_id": str(new_tenant.public_id), "tenant_name": new_tenant.name,
                  "files_expected": len(pending), "files_imported": source.stored, "warnings": warnings[:200],
                  "excluded_tables": excluded_tables, "source_tenant_id": source_tenant_id, "file_check": check}
        if check["missing"]:
            raise jobs.JobFailure("tenant_files_missing", f"{check['missing']} Dateien des neuen Mandanten fehlen im Speicher")
        source_public_id = (manifest.get("tables") or {}).get("tenant", {}).get("public_id")
        erasures = _replay_erasures(db, ctx, job, metadata, db, tenant_id=new_tenant.id, tenant_public_id=source_public_id)
        result["erasures"] = erasures
        jobs.guarded(db, ctx, result=result)
        db.commit()
    finally:
        try:
            purge_staging(backend, ctx.job_id)
        except Exception:  # noqa: BLE001 - Restbereich räumt der nächste Lauf/Retention, im Log sichtbar
            _logger.warning("Restore-Bereich %s nicht vollständig gelöscht", ctx.job_id, exc_info=True)
        shutil.rmtree(work, ignore_errors=True)
    jobs.set_state(db, ctx, "completed", message=f"Mandant als '{new_tenant.name}' wiederhergestellt")
    return "completed"


def verify_tenant_files(db: Session, store: Any, tenant_id: int) -> dict[str, int]:
    """Jede Datei des neuen Mandanten liegt im aktiven Speicher."""
    from app.models import StoredFile, SubmissionUploadFile, Tenant

    abgabebox_ids = set(db.scalars(select(SubmissionUploadFile.stored_file_id)))
    checked = missing = 0
    # Auch Papierkorb-Dateien: der Import stellt sie mit ihren Objekten wieder her.
    files = select(StoredFile.id, StoredFile.storage_path).where(StoredFile.tenant_id == tenant_id).execution_options(include_trashed=True)
    for file_id, path in db.execute(files).all():
        checked += 1
        if not store.exists("abgabebox" if file_id in abgabebox_ids else "main", path):
            missing += 1
    logo = db.scalar(select(Tenant.profile_image_path).where(Tenant.id == tenant_id))
    if logo:
        checked += 1
        missing += 0 if store.exists("main", logo) else 1
    return {"checked": checked, "missing": missing}


def cleanup_failed_tenant_copy(env: RunEnv, db: Session, job: BackupRestoreJob) -> None:
    from app.core.storage import get_object_store
    from app.models import Tenant
    from app.services.tenant_import_service import TenantImportService

    cp = job.checkpoint or {}
    if cp.get("created_tenant_id"):
        stale = db.get(Tenant, int(cp["created_tenant_id"]))
        if stale is not None:
            db.delete(stale)
            db.commit()
        TenantImportService()._remove_imported_objects_for(db, int(cp["created_tenant_id"]))
    try:
        purge_staging(get_object_store().active_backend(force=True), job.id)
    except Exception:  # noqa: BLE001 - best effort
        _logger.warning("Restore-Bereich %s nicht gelöscht", job.id, exc_info=True)
    shutil.rmtree(env.config.staging_dir / f"tenant-{job.id.hex}", ignore_errors=True)


__all__ = ["run_full_restore", "run_tenant_copy", "recover_interrupted_cutover", "cleanup_failed_full_restore", "cleanup_failed_tenant_copy"]
