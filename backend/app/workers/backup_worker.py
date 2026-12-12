"""Backup-Worker (eigener Container "backup-worker", gleiches Image wie das Backend).

    python -m app.workers.backup_worker

Einziger Prozess mit Zugang zu den Borg-Repositories (SSH-Schlüssel, Passphrasen als Docker-Secrets).
Mehrere Ziele (1.14, H-08): je Ziel eigene Läufe (eigene Erfassung, eigener Inhaltsindex), eigener
Status und eigene Prüfungen; ein Ziel, das ausfällt, hält die anderen nicht auf (Aufträge tragen
target_id, ein fehlgeschlagener oder wartender Auftrag blockiert nur sein Ziel). Ziele kommen nur
aus der Server-Konfiguration (app/backup/config.py); Änderungen meldet der Worker beim Start an
alle Owner (Admin-Alarm «backup_targets_changed»).
Das Backend legt nur Aufträge an (backup_job, backup_restore_job); dieser Worker
- plant Backups (Takt aus backup_settings, Default alle 6 Stunden), Integritätsprüfungen,
  Restore-Tests und die Retention,
- führt Aufträge mit Lease + Fencing-Token aus (siehe app/backup/jobs.py), höchstens einen
  zugleich (zusätzlich PostgreSQL-Advisory-Lock: Repository und Inhaltsindex haben genau einen
  Schreiber),
- setzt unterbrochene Aufträge nach einem Neustart fort bzw. räumt sie sicher ab,
- meldet Läufe an /admin/jobs (record_job_*) und Ergebnisse von Restores per ntfy. Probleme
  (überfällig, Repository nicht erreichbar, Prüfung fehlgeschlagen, Platz knapp) meldet das
  Systemmonitoring (system_health_service._check_backup*), nicht der Worker selbst - so gibt es
  pro Problem genau eine entprellte Benachrichtigung.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import uuid
from zoneinfo import ZoneInfo
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError

from app.backup import jobs, schedule
from app.backup.borg import Borg, BorgError
from app.backup.config import BackupConfig, BackupConfigError, load_targets
from app.backup.pgtools import PgToolError
from app.backup.restore_core import RestoreError
from app.backup.run_backup import RunEnv, finish_cleanup, preflight_repository
from app.backup.status import settings_row, target_row, update_repository_status
from app.backup.status import target_schedule as status_target_schedule
from app.core.background_loops import RESERVED_LOCK_IDS
from app.core.config import settings
from app.core.db import SessionLocal, engine, system_session
from app.core.tenant_scope import bind_system_scope
from app.core.error_log import record_system_error
from app.core.job_runs import format_job_error, record_job_run
from app.core.objstore_client import StorageError, StorageUnavailable
from app.core.storage import get_object_store
from app.models import BackupJob, BackupRestoreJob, BackupSet, BackupTarget
from app.services import ntfy_client
from app.services.notification_settings_service import NotificationSettingsService
from app.services.storage_profile_service import profile_config

_logger = logging.getLogger("hocx.backup_worker")

JOB_NAME = "backup_worker"
RUN_JOB_NAMES = {"backup": "backup_run", "verify": "backup_verify", "restore_test": "backup_restore_test", "retention": "backup_retention"}
POLL_SECONDS = float(os.environ.get("BACKUP_WORKER_POLL_SECONDS", "10"))
REPOSITORY_PROBE_INTERVAL = timedelta(minutes=30)
ADVISORY_LOCK_ID = RESERVED_LOCK_IDS["backup_worker_repository"]
Envs = dict[int, RunEnv]


def as_envs(env: RunEnv | Envs | None) -> Envs:
    """Einzelnes RunEnv (Tests, ein Ziel) oder Abbildung Ziel -> RunEnv."""
    if env is None:
        return {}
    if isinstance(env, dict):
        return env
    return {int(getattr(env.config, "target_id", 1) or 1): env}


def build_env(config: BackupConfig) -> RunEnv:
    return RunEnv(
        config=config,
        borg=Borg(config),
        engine=engine,
        database_url=settings.database_url,
        store=get_object_store(),
        profile_config=profile_config,
        app_version=os.environ.get("HOCX_VERSION") or "unbekannt",
    )


# --- Planung ----------------------------------------------------------------------------------


def schedule_slot(now: datetime, interval_hours: int, offset_minutes: int) -> datetime:
    """Letzter fälliger Planzeitpunkt (UTC) - Raster in Schweizer Lokalzeit (app/backup/schedule.py)."""
    return schedule.schedule_slot(now, interval_hours, offset_minutes)


# Lokale Stunden [Start, Ende) für Verify/Restore-Test, z. B. "1-5" (BACKUP_HEAVY_WINDOW_HOURS).
_HEAVY_WINDOW_TZ = ZoneInfo("Europe/Zurich")


def _heavy_window_hours() -> tuple[int, int]:
    raw = os.environ.get("BACKUP_HEAVY_WINDOW_HOURS", "1-5").strip()
    try:
        start, end = (int(part) for part in raw.split("-", 1))
    except ValueError:
        start, end = 1, 5
    return start, end


def in_heavy_window(now: datetime) -> bool:
    start, end = _heavy_window_hours()
    hour = now.astimezone(_HEAVY_WINDOW_TZ).hour
    return start <= hour < end if start <= end else (hour >= start or hour < end)


def heavy_due(now: datetime, last_finished: datetime | None, interval: timedelta) -> bool:
    """Ist eine schwere Prüfung (Verify, Restore-Test) im Wartungsfenster fällig?

    Gemessen wird ab dem Ende des letzten Laufs. Ohne Spielraum verschiebt sich dieser Zeitpunkt
    jeden Tag um die Laufzeit nach hinten, bis er hinter dem Fenster liegt und ein ganzer Tag
    ausfällt (F-366). Deshalb gilt ein Lauf schon als fällig, wenn das Intervall abzüglich der
    Fensterlänge vergangen ist - einmal je Fenster, nie zweimal im selben (Fenster < Intervall)."""
    if last_finished is None:
        return True
    start, end = _heavy_window_hours()
    window = timedelta(hours=(end - start) % 24 or 24)
    threshold = interval - window if interval > window else interval
    return now - last_finished > threshold


def _enqueue(db, *, kind: str, trigger: str, key: str, options: dict[str, Any] | None = None, target_id: int = 1) -> bool:
    if db.scalar(select(BackupJob.id).where(BackupJob.idempotency_key == key)) is not None:
        return False
    if db.scalar(select(BackupJob.id).where(BackupJob.target_id == target_id, BackupJob.kind == kind,
                                            BackupJob.state.in_(jobs.OPEN_JOB_STATES))) is not None:
        return False
    db.add(BackupJob(kind=kind, trigger=trigger, idempotency_key=key, options=options or {}, target_id=target_id))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return False
    return True


def target_key(target_id: int, key: str) -> str:
    """Idempotenzschlüssel je Ziel; Ziel 1 behält die bisherige Schreibweise."""
    return key if target_id == 1 else f"t{target_id}:{key}"


def target_schedule(db, target_id: int) -> tuple[int, int]:
    """(Intervall in Stunden, Versatz in Minuten) eines Ziels (app/backup/status.py)."""
    return status_target_schedule(settings_row(db), target_row(db, target_id), target_id)


def active_target_ids(db) -> list[int]:
    ids = list(db.scalars(select(BackupTarget.id).where(BackupTarget.configured.is_(True)).order_by(BackupTarget.id)))
    return ids or [1]


def schedule_tick(db, now: datetime, target_ids: list[int] | None = None) -> list[str]:
    """Plant Backups, Prüfungen, Restore-Tests und Retention je Ziel. Rückgabe: angelegte Arten
    (Ziel 1 ohne Zusatz, weitere als «<art>:t<n>»)."""
    row = settings_row(db)
    created: list[str] = []
    if not row.schedule_enabled:
        return created
    for target_id in (target_ids or active_target_ids(db)):
        created += [kind if target_id == 1 else f"{kind}:t{target_id}" for kind in _schedule_target(db, now, target_id)]
    return created


def _schedule_target(db, now: datetime, target_id: int) -> list[str]:
    row = settings_row(db)
    created: list[str] = []
    interval, offset = target_schedule(db, target_id)
    slot = schedule_slot(now, interval, offset)
    if _enqueue(db, kind="backup", trigger="schedule", key=target_key(target_id, schedule.slot_key(slot)), target_id=target_id):
        created.append("backup")
    has_set = db.scalar(select(BackupSet.id).where(BackupSet.target_id == target_id, BackupSet.state.in_(("completed", "partial"))).limit(1)) is not None
    if not has_set:
        return created
    last_verify = db.scalar(select(BackupJob.finished_at).where(BackupJob.target_id == target_id, BackupJob.kind == "verify", BackupJob.state == "completed")
                            .order_by(BackupJob.finished_at.desc()).limit(1))
    # Verify und Restore-Test belasten Datenbank (pg_restore in dieselbe Instanz) und Speicher
    # stark - nur im nächtlichen Wartungsfenster (Concurrency-Audit CONC-018), nicht zu der Uhrzeit,
    # zu der der letzte Lauf zufällig fertig wurde. Je Ziel; die Aufträge laufen nacheinander.
    heavy_window = in_heavy_window(now)
    if heavy_window and heavy_due(now, last_verify, timedelta(hours=row.verify_interval_hours)):
        if _enqueue(db, kind="verify", trigger="schedule", key=target_key(target_id, f"verify:{now:%Y%m%d%H}"), target_id=target_id):
            created.append("verify")
    last_test = db.scalar(select(BackupJob.finished_at).where(BackupJob.target_id == target_id, BackupJob.kind == "restore_test",
                                                              BackupJob.state == "completed")
                          .order_by(BackupJob.finished_at.desc()).limit(1))
    if heavy_window and heavy_due(now, last_test, timedelta(days=row.restore_test_interval_days)):
        if _enqueue(db, kind="restore_test", trigger="schedule", key=target_key(target_id, f"restore_test:{now:%Y%m%d}"), target_id=target_id):
            created.append("restore_test")
    if _enqueue(db, kind="retention", trigger="schedule", key=target_key(target_id, f"retention:{now:%Y%m%d}"), target_id=target_id):
        created.append("retention")
    return created


# --- Benachrichtigung -------------------------------------------------------------------------


def notify(db, title: str, message: str, *, priority: int = 3, tags: list[str] | None = None) -> None:
    try:
        NotificationSettingsService().send(db, ntfy_client.NtfyMessage(title=title, message=message, priority=priority,
                                                                        tags=tags or [], click="/admin/backups"))
    except ntfy_client.NtfyError:
        # Ergebnis steht am Einstellungsdatensatz (last_send_error) und im Admin-Portal.
        _logger.warning("ntfy-Benachrichtigung fehlgeschlagen", exc_info=True)


def _instance() -> str:
    return f"hocX {settings.traefik_domain}" if settings.traefik_domain else "hocX"


def daily_summary(db, now: datetime) -> None:
    row = settings_row(db)
    if row.success_notification != "daily" or (row.last_daily_summary_at and now - row.last_daily_summary_at < timedelta(hours=23)):
        return
    if now.hour < 6:
        return
    since = now - timedelta(hours=24)
    sets = db.scalars(select(BackupSet).where(BackupSet.snapshot_at >= since, BackupSet.state.in_(("completed", "partial")))).all()
    failed = db.scalar(select(text("COUNT(*)")).select_from(BackupJob).where(BackupJob.kind == "backup", BackupJob.state == "failed",
                                                                             BackupJob.finished_at >= since)) or 0
    new_bytes = sum(s.new_object_bytes for s in sets)
    notify(db, f"{_instance()}: Backup-Zusammenfassung",
           f"{len(sets)} Sicherungen in 24 Stunden ({sum(1 for s in sets if s.state == 'partial')} teilweise), {failed} fehlgeschlagen, "
           f"{round(new_bytes / 1024 ** 2)} MiB neu übertragen.", priority=2, tags=["floppy_disk"])
    row.last_daily_summary_at = now
    db.commit()


# --- Ziele abgleichen (Start des Workers) ----------------------------------------------------


def sync_targets(db, configs: list[BackupConfig], errors: dict[int, str], now: datetime | None = None) -> list[dict[str, Any]]:
    """Trägt die eingerichteten Ziele in backup_target ein (Anzeige, Abweichungen, «unveränderlich»)
    und liefert die Änderungen gegenüber dem letzten Start: hinzugefügt, geändert (Adresse, gepinnte
    Identität, unveränderlich), entfernt. Ziel 1 ohne bisherigen Fingerabdruck (erster Start nach dem
    Update) zählt nicht als Änderung. Keine Secrets: nur Nummer, Name und Art der Änderung."""
    now = now or datetime.now(UTC)
    changes: list[dict[str, Any]] = []
    seen: set[int] = set()
    for config in configs:
        seen.add(config.target_id)
        row = db.get(BackupTarget, config.target_id)
        fingerprint = config.fingerprint()
        if row is None:
            row = BackupTarget(id=config.target_id, first_seen_at=now)
            db.add(row)
            changes.append({"target_id": config.target_id, "name": config.name, "change": "added"})
        elif not row.configured or row.removed_at is not None or (row.config_fingerprint is None and config.target_id != 1):
            # Auch ein bisher nur ungültig eingetragenes Ziel (ohne Fingerabdruck) gilt als neu - sonst
            # liesse sich ein Ziel über einen absichtlich ungültigen Zwischenstand ohne Alarm umleiten.
            changes.append({"target_id": config.target_id, "name": config.name, "change": "added"})
        elif row.config_fingerprint and row.config_fingerprint != fingerprint:
            changes.append({"target_id": config.target_id, "name": config.name, "change": "changed"})
        policy = config.policy
        row.name = config.name
        row.configured = True
        row.removed_at = None
        row.immutable = config.immutable
        row.interval_hours = policy.interval_hours
        row.schedule_offset_minutes = policy.schedule_offset_minutes
        row.keep_within_days = policy.keep_within_days
        row.keep_daily = policy.keep_daily
        row.keep_weekly = policy.keep_weekly
        row.keep_monthly = policy.keep_monthly
        row.config_fingerprint = fingerprint
        row.last_seen_at = now
        row.worker_config = config.public_summary()
        row.updated_at = now
    for target_id, message in errors.items():
        seen.add(target_id)
        row = target_row(db, target_id)
        row.configured = True
        row.removed_at = None
        row.last_seen_at = now
        # Nur die kuratierte Meldung (Variablenname) - keine Werte, keine Pfade zu Secrets
        row.repository_status = {**(row.repository_status or {}), "ok": False, "error_code": "configuration",
                                 "error": message[:300], "checked_at": now.isoformat()}
    for row in db.scalars(select(BackupTarget).where(BackupTarget.configured.is_(True))):
        if row.id not in seen and row.id != 1:
            row.configured = False
            row.removed_at = now
            row.updated_at = now
            changes.append({"target_id": row.id, "name": row.name, "change": "removed"})
    db.commit()
    return changes


def alert_target_changes(db, changes: list[dict[str, Any]]) -> bool:
    """Admin-Alarm an alle Owner (Mail + ntfy), wenn Ziele dazukommen, sich ändern oder wegfallen -
    eine Umleitung der Backups fällt so auf, auch wenn sie jemand mit Serverzugang vornimmt."""
    if not changes:
        return False
    from app.auth_security import admin_action_alert

    return admin_action_alert.alert(db, "backup_targets_changed", actor=None, system_actor="backupWorkerActor",
                                    backup_target_changes=changes, sync=True)


# --- Ausführung -------------------------------------------------------------------------------


def _advisory_lock():
    conn = engine.connect()
    locked = conn.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": ADVISORY_LOCK_ID}).scalar()
    if not locked:
        conn.close()
        return None
    return conn


def _cleanup(env: RunEnv, db, ctx: jobs.JobCtx, job: Any) -> None:
    from app.backup import run_restore

    try:
        if ctx.model is BackupJob and job.kind == "backup":
            finish_cleanup(env, db, job.checkpoint or {})
        elif ctx.model is BackupRestoreJob and job.kind == "full":
            run_restore.recover_interrupted_cutover(env)
            run_restore.cleanup_failed_full_restore(env, db, job)
        elif ctx.model is BackupRestoreJob and job.kind == "tenant_copy":
            run_restore.cleanup_failed_tenant_copy(env, db, job)
    except Exception as exc:  # noqa: BLE001 - Aufräumfehler sichtbar machen, Auftrag bleibt beendet
        db.rollback()
        _logger.exception("Aufräumen nach Auftrag %s fehlgeschlagen", ctx.job_id)
        record_system_error(db, exc=exc)


def _dispatch(env: RunEnv, db, ctx: jobs.JobCtx, job: Any) -> str:
    from app.backup import run_backup, run_maintenance, run_restore

    if ctx.model is BackupRestoreJob:
        return run_restore.run_full_restore(env, db, ctx) if job.kind == "full" else run_restore.run_tenant_copy(env, db, ctx)
    match job.kind:
        case "backup":
            return run_backup.run(env, db, ctx)
        case "retention":
            return run_maintenance.run_retention(env, db, ctx)
        case "verify":
            return run_maintenance.run_verify(env, db, ctx)
        case "restore_test":
            return run_maintenance.run_restore_test(env, db, ctx)
    raise jobs.JobFailure("unknown_kind", f"Unbekannte Auftragsart {job.kind}")


def _classify(exc: BaseException) -> tuple[str, str, bool]:
    if isinstance(exc, jobs.JobFailure):
        return exc.code, str(exc), exc.transient
    if isinstance(exc, BorgError):
        return f"borg_{exc.code}", str(exc), exc.transient
    if isinstance(exc, StorageUnavailable):
        return "storage_unavailable", str(exc), True
    if isinstance(exc, StorageError):
        return "storage_error", str(exc), False
    if isinstance(exc, (RestoreError, PgToolError)):
        return exc.code, str(exc), False
    if isinstance(exc, BackupConfigError):
        return "configuration", str(exc), False
    return "unexpected", f"{type(exc).__name__}: {exc}", False


def run_job(env: RunEnv | Envs, ctx: jobs.JobCtx) -> None:
    envs = as_envs(env)
    lock = _advisory_lock()
    if lock is None:
        jobs.release(ctx)
        return
    heartbeat = threading.Thread(target=jobs.heartbeat_loop, args=(ctx, _heartbeat_job), daemon=True)
    heartbeat.start()
    started = datetime.now(UTC)
    db = SessionLocal()
    bind_system_scope(db, "worker:backup")
    job = None
    final: str | None = None
    final_message: str | None = None
    env = None  # type: ignore[assignment]
    try:
        job = jobs.load(db, ctx)
        env = envs.get(int(job.target_id or 1))  # type: ignore[assignment]
        if env is None:
            # Ziel nicht (mehr) eingerichtet oder ungültig: Auftrag beenden, andere Ziele laufen weiter
            jobs.set_state(db, ctx, "failed", message=f"Backup-Ziel {job.target_id} ist nicht eingerichtet", level="error",
                           error_code="target_not_configured", error_message=f"Backup-Ziel {job.target_id} ist nicht eingerichtet")
            final = "failed"
            final_message = f"Backup-Ziel {job.target_id} ist nicht eingerichtet"
            return
        if ctx.resumed:
            jobs.guarded(db, ctx, attempt=job.attempt + 1)
            jobs.event(db, ctx, "resumed", "Auftrag nach Unterbrechung (Neustart/Absturz) wieder aufgenommen", level="warning")
            db.commit()
            job = jobs.load(db, ctx)
            if job.attempt > jobs.MAX_ATTEMPTS:
                _cleanup(env, db, ctx, job)
                jobs.set_state(db, ctx, "interrupted", message="Zu oft unterbrochen", level="error", error_code="interrupted")
                final = "interrupted"
                return
        if job.cancel_requested:
            ctx.cancel.set()
            ctx.check()
        final = _dispatch(env, db, ctx, job)
    except jobs.JobWait as wait:
        db.rollback()
        jobs.wait_later(db, ctx, seconds=wait.seconds, reason=wait.reason)
    except jobs.LeaseLost:
        db.rollback()
        _logger.warning("Lease für Auftrag %s verloren", ctx.job_id)
    except jobs.JobCancelled:
        db.rollback()
        job = jobs.load(db, ctx)
        if ctx.model is BackupRestoreJob and job.state == "cutover":
            # Während des Tauschs gibt es keinen sicheren Abbruch - weiterlaufen lassen.
            jobs.guarded(db, ctx, cancel_requested=False)
            db.commit()
        else:
            if env is not None:
                _cleanup(env, db, ctx, job)
            jobs.set_state(db, ctx, "cancelled", message="Abgebrochen", level="warning")
            final = "cancelled"
    except Exception as exc:  # noqa: BLE001 - jeder Fehler wird klassifiziert und gemeldet
        db.rollback()
        code, message, transient = _classify(exc)
        if code == "unexpected":
            _logger.exception("Auftrag %s fehlgeschlagen", ctx.job_id)
            record_system_error(db, exc=exc)
        try:
            job = jobs.load(db, ctx)
            in_cutover = ctx.model is BackupRestoreJob and job.state == "cutover"
            if transient and job.attempt < jobs.MAX_ATTEMPTS and not in_cutover:
                jobs.guarded(db, ctx, attempt=job.attempt + 1)
                jobs.retry_later(db, ctx, seconds=jobs.backoff_seconds(job.attempt + 1), code=code, message=message)
            else:
                if not in_cutover and env is not None:
                    _cleanup(env, db, ctx, job)
                jobs.set_state(db, ctx, "failed", message=message, level="error", error_code=code, error_message=message[:2000])
                final = "failed"
                final_message = message
        except jobs.LeaseLost:
            pass
    finally:
        ctx.stop.set()
        heartbeat.join(timeout=5)
        try:
            if final is None:
                pass
            elif ctx.model is BackupJob and job is not None:
                status = "success" if final == "completed" else "failure"
                error = None if final == "completed" else (final_message or f"Auftrag endete mit Zustand {final}")
                record_job_run(RUN_JOB_NAMES.get(job.kind, "backup_run"), status=status, started_at=started,
                               finished_at=datetime.now(UTC), error=error)
            _after_job(ctx, job, final)
        finally:
            db.close()
            try:
                lock.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": ADVISORY_LOCK_ID})
            except OperationalError:
                # Verbindung beendet (Datenbanktausch beim Voll-Restore) - der Lock endete mit ihr.
                pass
            finally:
                lock.close()
            try:
                jobs.release(ctx)
            except Exception:  # noqa: BLE001 - Lease läuft notfalls ab
                _logger.warning("Lease konnte nicht freigegeben werden", exc_info=True)


def _audit_restore_finished(db, job: Any, fresh: Any, final: str) -> None:
    """Ergebnis und Ende jeder Wiederherstellung ins Audit-Log (Backup-Redesign W1). Läuft gegen die
    Datenbank, die danach aktiv ist (nach einem Voll-Restore die neue). Fehler hier dürfen den
    Abschluss nicht verhindern, landen aber im Fehlerprotokoll."""
    from app.services.audit_service import AuditService

    try:
        result = (fresh.result if fresh is not None else None) or {}
        details: dict[str, Any] = {
            "restore_job_id": str(job.id), "kind": job.kind, "state": final, "archive": job.archive_name,
            "backup_set_id": str(job.backup_set_id) if job.backup_set_id else None, "requested_by": job.requested_by_email,
            "error_code": fresh.error_code if fresh is not None else None,
        }
        if job.kind == "tenant_copy":
            details.update({k: result.get(k) for k in ("tenant_id", "tenant_public_id", "source_tenant_id", "files_imported") if k in result})
        else:
            details.update({k: result.get(k) for k in ("generation", "pre_restore_db") if k in result})
        AuditService().log(db, action="backup.restore.finished", actor_email=None, entity_type="backup", details=details,
                           outcome="success" if final == "completed" else "failure")
    except Exception as exc:  # noqa: BLE001 - Abschluss des Auftrags hat Vorrang, Fehler sichtbar machen
        _logger.exception("Audit-Eintrag zum Restore %s fehlgeschlagen", job.id)
        try:
            db.rollback()
            record_system_error(db, exc=exc)
        except Exception:  # noqa: BLE001 - Verbindung tot: bleibt im Log (oben), Lease/Lock gibt run_job frei
            _logger.exception("Fehlerprotokoll für den Audit-Eintrag zum Restore %s nicht geschrieben", job.id)


def _target_label(db, target_id: int) -> str:
    row = db.get(BackupTarget, target_id)
    name = (row.name if row is not None else None) or f"Ziel {target_id}"
    return name if target_id == 1 and not (row is not None and row.name) else f"{name} (Ziel {target_id})"


def _after_job(ctx: jobs.JobCtx, job: Any, final: str | None) -> None:
    if final is None or job is None:
        return
    if ctx.model is BackupRestoreJob or job.kind == "backup":
        # Nach jedem Backup eine frische Journal-Kopie; nach einem Restore ist die Datenbank eine andere.
        request_erasure_export()
    with system_session("worker:backup") as db:
        if ctx.model is BackupRestoreJob:
            labels = {"completed": "erfolgreich abgeschlossen", "failed": "fehlgeschlagen", "rolled_back": "zurückgerollt",
                      "cancelled": "abgebrochen", "interrupted": "abgebrochen (Unterbrechungen)"}
            kind = "Voll-Restore" if job.kind == "full" else "Mandanten-Restore"
            fresh = db.get(BackupRestoreJob, job.id)
            notify(db, f"{_instance()}: {kind} {labels.get(final, final)}",
                   f"Sicherungspunkt {job.archive_name} aus {_target_label(db, int(job.target_id or 1))}. {(fresh.error_message if fresh is not None and fresh.error_message else '')}".strip(),
                   priority=2 if final == "completed" else 5, tags=["white_check_mark" if final == "completed" else "rotating_light"])
            # Nach der Meldung: ein Fehler beim Audit-Eintrag darf den Alarm nicht verhindern.
            _audit_restore_finished(db, job, fresh, final)
            return
        if job.kind == "backup" and final in ("completed", "partial"):
            fresh = db.get(BackupJob, job.id)
            target_id = int(job.target_id or 1)
            if fresh is not None and fresh.backup_set_id:
                _enqueue(db, kind="retention", trigger="schedule", key=target_key(target_id, f"retention:{fresh.backup_set_id}"),
                         target_id=target_id)
            if final == "completed" and settings_row(db).success_notification == "each":
                notify(db, f"{_instance()}: Backup erfolgreich",
                       f"Sicherung {(fresh.result or {}).get('archive', '')} auf {_target_label(db, target_id)} abgeschlossen.",
                       priority=2, tags=["floppy_disk"])


# --- Löschjournal ins Repository (Datenschutz-Audit DEL-01) -------------------------------------

ERASURE_EXPORT_JOB = "erasure_journal_export"


class _ErasureExportState:
    """Nur im Speicher: ein in der Datenbank gemerkter Stand käme mit einem Restore zurück und
    könnte neue Einträge verdecken. Nach einem Neustart wird einmal mehr exportiert."""

    def __init__(self) -> None:
        self.signature: tuple[Any, ...] | None = None
        self.checked_at: datetime | None = None
        self.force = True


_erasure_exports: dict[int, _ErasureExportState] = {}


def _erasure_state(target_id: int) -> _ErasureExportState:
    return _erasure_exports.setdefault(target_id, _ErasureExportState())


def request_erasure_export() -> None:
    """Nächster Leerlauf exportiert unabhängig von Intervall und Änderung (nach Backup und Restore),
    in jedes Ziel - jedes Repository braucht das Journal für seinen eigenen Restore."""
    for state in _erasure_exports.values():
        state.force = True


def export_erasure_journal(env: RunEnv, now: datetime, *, state: _ErasureExportState | None = None) -> dict[str, Any] | None:
    """Im Leerlauf des Workers: Journal ins Repository schreiben, wenn es sich geändert hat oder ein
    Export angefordert ist. Hält denselben Advisory-Lock wie ein Auftrag (ein Schreiber am Repository)."""
    from app.backup import erasure_export
    from app.services import erasure_journal

    state = state or _erasure_state(int(getattr(env.config, "target_id", 1) or 1))
    if not state.force and state.checked_at is not None and now - state.checked_at < erasure_export.EXPORT_INTERVAL:
        return None
    lock = _advisory_lock()
    if lock is None:
        return None
    started = datetime.now(UTC)
    result: dict[str, Any] | None = None
    error: str | None = None
    try:
        with system_session("worker:backup") as db:
            try:
                signature = tuple(db.execute(text("SELECT count(*), max(id), max(created_at) FROM erasure_journal")).one())
                if state.force or signature != state.signature:
                    entries = erasure_journal.entries_since(db, datetime(1970, 1, 1, tzinfo=UTC))
                    result = erasure_export.export(env.borg, entries, retention_days=erasure_journal.retention_days(db), now=now)
                state.signature = signature
                state.force = False
            except Exception as exc:  # noqa: BLE001 - Leerlaufschritt: melden, beim nächsten Intervall erneut versuchen
                db.rollback()
                error = format_job_error(exc)
                _logger.exception("Export des Löschjournals fehlgeschlagen")
                # Storage Box vorübergehend nicht erreichbar: das meldet schon der Repository-Check
                # (Monitoring) und dieser Job als fehlgeschlagen - nicht alle 15 Minuten ins Fehlerprotokoll.
                if not (isinstance(exc, BorgError) and exc.transient):
                    record_system_error(db, exc=exc)
                # Nicht in jeder Schleife erneut versuchen: nächster Versuch nach dem Intervall
                # (Stand verworfen, also gilt das Journal dann als geändert).
                state.signature = None
                state.force = False
        state.checked_at = now
    finally:
        try:
            lock.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": ADVISORY_LOCK_ID})
        finally:
            lock.close()
    # Meldung erst nach Freigabe von Lock-Verbindung und Session (CLAUDE.md, Hintergrundjobs).
    record_job_run(ERASURE_EXPORT_JOB, status="failure" if error else "success", started_at=started,
                   finished_at=datetime.now(UTC), error=error, keep_history=False)
    return result


LIVENESS_FILE = os.environ.get("BACKUP_WORKER_LIVENESS_FILE", "/tmp/hocx-backup-worker.alive")


def _touch_liveness() -> None:
    """Für den Container-Healthcheck: Datei im tmpfs, die jede Schleife und jeder Heartbeat erneuert."""
    try:
        with open(LIVENESS_FILE, "w", encoding="utf-8") as handle:
            handle.write(datetime.now(UTC).isoformat())
    except OSError:
        pass


def _heartbeat_job() -> None:
    _touch_liveness()
    try:
        with engine.begin() as conn:
            conn.execute(text("SELECT record_job_heartbeat(:job)"), {"job": JOB_NAME})
    except Exception:
        _logger.warning("Job-Heartbeat fehlgeschlagen", exc_info=True)


def probe_repository(env: RunEnv, db) -> None:
    row = target_row(db, int(getattr(env.config, "target_id", 1) or 1))
    checked = row.repository_checked_at
    if checked is not None and datetime.now(UTC) - checked < REPOSITORY_PROBE_INTERVAL:
        return
    try:
        preflight_repository(env, db)
    except Exception:  # noqa: BLE001 - Ergebnis steht im Repository-Status (Monitoring meldet es)
        db.rollback()
        _logger.warning("Repository nicht erreichbar", exc_info=True)


def run_requested_probe(env: RunEnv | Envs) -> bool:
    """«Verbindung jetzt prüfen» (0291, je Ziel seit 0920) vor wartenden Aufträgen ausführen, unter dem
    Repository-Lock (nie parallel zu einem Auftrag). Liefert True, wenn geprüft wurde."""
    for target_env in as_envs(env).values():
        if _run_requested_probe(target_env):
            return True
    return False


def _run_requested_probe(env: RunEnv) -> bool:
    from app.backup import probe

    target_id = int(getattr(env.config, "target_id", 1) or 1)
    with system_session("worker:backup") as db:
        if not probe.pending(target_row(db, target_id)):
            return False
    lock = _advisory_lock()
    if lock is None:
        return False
    try:
        with system_session("worker:backup") as db:
            if not probe.pending(target_row(db, target_id)):
                return False
            try:
                probe.run(env, db)
            except Exception as exc:  # noqa: BLE001 - Ergebnis «fehlgeschlagen» speichern, Fehler sichtbar machen
                db.rollback()
                _logger.exception("Verbindungsprüfung fehlgeschlagen (Ziel %s)", target_id)
                record_system_error(db, exc=exc)
                row = target_row(db, target_id)
                row.probe_result = {
                    "requested_at": row.probe_requested_at.isoformat() if row.probe_requested_at else None,
                    "requested_by_email": row.probe_requested_by_email, "finished_at": datetime.now(UTC).isoformat(),
                    "ok": False, "steps": {name: {"state": "failed", "code": "unexpected"} for name in ("read", "write", "lock")},
                }
                db.commit()
        return True
    finally:
        try:
            lock.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": ADVISORY_LOCK_ID})
        finally:
            lock.close()


def run_once(env: RunEnv | Envs | None, owner: str, *, disabled_reason: str = "disabled") -> float:
    envs = as_envs(env)
    _heartbeat_job()
    with system_session("worker:backup") as db:
        if not envs:
            update_repository_status(db, 1, ok=False, error_code=disabled_reason, checked_at=datetime.now(UTC).isoformat())
            return 60.0
        now = datetime.now(UTC)
        schedule_tick(db, now, sorted(envs))
        daily_summary(db, now)
    for target_env in envs.values():
        # Ein Ziel ohne bisherigen Zustand (Start des Workers) beginnt mit force=True.
        state = _erasure_state(target_env.config.target_id)
        if state.force:
            # Angefordert (Start, Ende eines Backups oder Restores): sofort, VOR dem nächsten Auftrag -
            # während eines langen Backups konnte nichts exportiert werden, und die danach eingeplante
            # Retention soll die Kopie nicht weiter verzögern.
            export_erasure_journal(target_env, datetime.now(UTC), state=state)
    if run_requested_probe(envs):
        return 1.0
    for model in (BackupJob, BackupRestoreJob):
        ctx = jobs.claim(engine, model, owner)
        if ctx is not None:
            run_job(envs, ctx)
            return 1.0
    for target_env in envs.values():
        # Ein Ziel, das nicht antwortet, bremst die anderen nur um seine Verbindungsfrist.
        with system_session("worker:backup") as db:
            probe_repository(target_env, db)
        export_erasure_journal(target_env, datetime.now(UTC))
    return POLL_SECONDS


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # Niedrige CPU-Priorität für Worker und alle Kindprozesse (borg, pg_dump, pg_restore): bei
    # Konkurrenz um die Host-Kerne gehen Requests vor (Concurrency-Audit CONC-018).
    try:
        os.nice(10)
    except OSError:
        pass
    owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    envs: Envs = {}
    disabled_reason = "disabled"
    try:
        configs, errors = load_targets()
        primary = next((c for c in configs if c.target_id == 1), None)
        if 1 in errors:
            _logger.error("Backup-Konfiguration von Ziel 1 ungültig: %s", errors[1])
            disabled_reason = "configuration"
        if primary is not None and not primary.enabled:
            _logger.warning("BACKUP_ENABLED ist nicht gesetzt - der Worker plant und führt keine Backups aus")
        else:
            for config in configs:
                if config.enabled:
                    envs[config.target_id] = build_env(config)
            for target_id, message in errors.items():
                _logger.error("Backup-Ziel %s ungültig, übersprungen: %s", target_id, message)
            with system_session("worker:backup") as db:
                changes = sync_targets(db, [c for c in configs if c.enabled], errors)
                if changes:
                    _logger.warning("Backup-Ziele geändert: %s", changes)
                    alert_target_changes(db, changes)
            if envs:
                from app.backup.run_restore import recover_interrupted_cutover

                # Das Restore-Journal liegt im gemeinsamen Arbeitsverzeichnis (nicht je Ziel).
                for action in recover_interrupted_cutover(next(iter(envs.values()))):
                    _logger.warning("Restore-Journal: %s", action)
    except BackupConfigError:
        _logger.exception("Backup-Konfiguration ungültig - Worker läuft ohne Backups weiter (Status im Admin-Portal)")
        envs = {}
        disabled_reason = "configuration"
    _logger.info("backup-worker %s gestartet", owner)
    while not stopping.is_set():
        try:
            delay = run_once(envs, owner, disabled_reason=disabled_reason)
        except Exception as exc:  # DB weg o. ä.: protokollieren, weiter versuchen
            _logger.exception("backup-worker: Durchlauf fehlgeschlagen")
            try:
                with system_session("worker:backup") as db:
                    record_system_error(db, exc=exc)
            except Exception:
                pass
            delay = 30
        stopping.wait(delay)


if __name__ == "__main__":
    main()
