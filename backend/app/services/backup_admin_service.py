"""Backup-Verwaltung für das Plattform-Admin-Portal und das Systemmonitoring.

Das Backend führt selbst nichts aus: es legt Aufträge an (idempotent), liest den Zustand, den
der backup-worker meldet, und leitet daraus Status und Probleme ab. Dieselbe Bewertung
(evaluate) nutzt system_health_service für /admin/system und die ntfy-Alarme."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.backup import schedule
from app.backup.retention import PROTECT_MAX_DAYS, default_protected_until, is_protected
from app.core.config import settings
from app.models import (
    BackupEvent,
    BackupJob,
    BackupRestoreJob,
    BackupSet,
    BackupSettings,
    BackupTarget,
    StorageMigration,
    StorageProfile,
    StorageState,
    SystemJobStatus,
    Tenant,
)
from app.schemas.backup_admin import (
    BackupEventRead,
    BackupJobDetailRead,
    BackupJobPage,
    BackupJobRead,
    BackupProbeRead,
    BackupProbeStepRead,
    BackupProblemRead,
    BackupSetRead,
    BackupSettingsRead,
    BackupSettingsUpdate,
    BackupStatusRead,
    RecoveryTimeRead,
    BackupTargetRead,
    BackupTenantRead,
    RepositoryStatusRead,
    RestoreJobRead,
    RestorePreviewRead,
    RestorePreviewRequest,
)

OPEN_JOB_STATES = ("queued", "preparing", "running", "verifying")
OPEN_RESTORE_STATES = ("queued", "preparing", "running", "verifying", "cutover")
TERMINAL_JOB_STATES = ("completed", "partial", "failed", "cancelled", "interrupted")
WORKER_JOB_NAME = "backup_worker"
WORKER_STALE = timedelta(minutes=5)
# Fehlermeldungen von Borg/SSH/pg können Pfade oder Hostnamen enthalten - nie Secrets (die werden
# nie in Meldungen geschrieben), aber gekürzt, damit die Oberfläche lesbar bleibt.
_MESSAGE_LIMIT = 600


class BackupAdminError(ValueError):
    """Kuratierter, erwarteter Fehler (wird als 409/422 an die Oberfläche gegeben)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def settings_row(db: Session) -> BackupSettings:
    row = db.get(BackupSettings, 1)
    if row is None:
        row = BackupSettings(id=1)
        db.add(row)
        db.flush()
    return row


def target_row(db: Session, target_id: int = 1) -> BackupTarget | None:
    """Ziel (0920). Ziel 1 legt die Migration an; fehlt es trotzdem, wird es angelegt."""
    row = db.get(BackupTarget, target_id)
    if row is None and target_id == 1:
        row = BackupTarget(id=1, first_seen_at=datetime.now(UTC))
        db.add(row)
        db.flush()
    return row


def _require_target(db: Session, target_id: int) -> BackupTarget:
    """Nur eingerichtete Ziele - neue Ziele entstehen ausschliesslich auf dem Server (.env)."""
    row = target_row(db, target_id)
    if row is None or not row.configured:
        raise BackupAdminError("target_not_configured", "Dieses Backup-Ziel ist nicht eingerichtet")
    return row


def backup_enabled() -> bool:
    import os

    return (os.environ.get("BACKUP_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


# --- Darstellung ------------------------------------------------------------------------------


def backup_job_ids(db: Session, set_ids: list[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """Backup-Auftrag je Sicherungspunkt (aus dem Repository rekonstruierte Punkte haben keinen)."""
    if not set_ids:
        return {}
    rows = db.execute(select(BackupJob.backup_set_id, BackupJob.id).where(BackupJob.kind == "backup", BackupJob.backup_set_id.in_(set_ids))
                      .order_by(BackupJob.created_at)).all()
    return {set_id: job_id for set_id, job_id in rows}


def set_reads(db: Session, rows: list[BackupSet]) -> list[BackupSetRead]:
    job_ids = backup_job_ids(db, [row.id for row in rows])
    return [set_read(row, job_id=job_ids.get(row.id)) for row in rows]


def set_read_with_job(db: Session, row: BackupSet) -> BackupSetRead:
    return set_reads(db, [row])[0]


def set_read(row: BackupSet, *, job_id: uuid.UUID | None = None) -> BackupSetRead:
    # Wirksamer Schutz: ein abgelaufener gilt sofort als aufgehoben, nicht erst nach dem nächsten
    # Retention-Lauf; ein Punkt ohne Frist (älterer Worker) zeigt die Standardfrist.
    protected = is_protected(bool(row.protected), row.protected_until, trigger=row.trigger, snapshot_at=row.snapshot_at, now=datetime.now(UTC))
    until = (row.protected_until or default_protected_until(row.trigger, row.snapshot_at)) if protected else None
    return BackupSetRead(
        id=row.id, target_id=row.target_id, archive_name=row.archive_name, state=row.state, trigger=row.trigger, protected=protected,
        protected_reason=row.protected_reason, protected_until=until, snapshot_at=row.snapshot_at, finished_at=row.finished_at, app_version=row.app_version,
        alembic_revision=row.alembic_revision, generation=row.generation, profile_name=row.profile_name,
        profile_provider=row.profile_provider, db_dump_bytes=row.db_dump_bytes, object_count=row.object_count,
        object_bytes=row.object_bytes, new_object_count=row.new_object_count, new_object_bytes=row.new_object_bytes,
        deduplicated_bytes=row.deduplicated_bytes, duration_seconds=row.duration_seconds, verify_state=row.verify_state,
        verified_at=row.verified_at, restore_test_state=row.restore_test_state, restore_tested_at=row.restore_tested_at,
        warnings=[{"code": w.get("code"), "count": w.get("count"), "items": (w.get("items") or [])[:20]} for w in (row.warnings or [])],
        tenant_count=len(row.tenants or []), reconstructed=row.reconstructed, job_id=job_id,
    )


def _worker_active(lease_expires_at: datetime | None) -> bool:
    return lease_expires_at is not None and lease_expires_at > datetime.now(UTC)


def _duration(started: datetime | None, finished: datetime | None) -> int | None:
    if started is None:
        return None
    return int(((finished or datetime.now(UTC)) - started).total_seconds())


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def job_summary(job: BackupJob) -> dict[str, Any]:
    """Nur Zahlen und Flags aus dem Ergebnis - nie Texte, Pfade oder Meldungen (auch für Support)."""
    result = job.result or {}
    if job.kind == "retention":
        return {k: v for k, v in {"removed": _int(result.get("removed")), "kept": _int(result.get("kept"))}.items() if v is not None}
    if job.kind == "verify":
        sample = result.get("content_sample") or {}
        summary: dict[str, Any] = {"contents_checked": _int(sample.get("contents_checked")), "deep": result.get("verify_data") == "ok"}
        return {k: v for k, v in summary.items() if v is not None}
    if job.kind == "restore_test":
        objects = result.get("objects") or {}
        application = result.get("application") or {}
        summary = {"ok": result.get("ok") if isinstance(result.get("ok"), bool) else None,
                   "contents_checked": _int(objects.get("contents_checked")),
                   "application_ok": application.get("ok") if isinstance(application.get("ok"), bool) else None,
                   "mode": objects.get("mode") if objects.get("mode") in ("all", "sample") else None}
        return {k: v for k, v in summary.items() if v is not None}
    return {}


def job_read(db: Session, job: BackupJob, *, job_ids: dict[uuid.UUID, uuid.UUID] | None = None) -> BackupJobRead:
    backup_set = db.get(BackupSet, job.backup_set_id) if job.backup_set_id else None
    set_job_id = None
    if backup_set is not None:
        if job.kind == "backup":
            set_job_id = job.id
        else:
            set_job_id = (job_ids if job_ids is not None else backup_job_ids(db, [backup_set.id])).get(backup_set.id)
    return BackupJobRead(
        id=job.id, target_id=job.target_id, kind=job.kind, trigger=job.trigger, state=job.state, requested_by_email=job.requested_by_email,
        created_at=job.created_at, started_at=job.started_at, finished_at=job.finished_at, heartbeat_at=job.heartbeat_at,
        worker_active=_worker_active(job.lease_expires_at) and job.lease_owner != "wait", attempt=job.attempt,
        cancel_requested=job.cancel_requested, progress=job.progress or {}, error_code=job.error_code,
        error_message=(job.error_message or "")[:_MESSAGE_LIMIT] or None, warning_count=job.warning_count,
        duration_seconds=_duration(job.started_at, job.finished_at) if job.state not in ("queued",) else None,
        backup_set=set_read(backup_set, job_id=set_job_id) if backup_set else None, summary=job_summary(job),
    )


def _events(db: Session, *, job_id: uuid.UUID | None = None, restore_job_id: uuid.UUID | None = None) -> list[BackupEventRead]:
    query = select(BackupEvent)
    query = query.where(BackupEvent.job_id == job_id) if job_id else query.where(BackupEvent.restore_job_id == restore_job_id)
    return [BackupEventRead(id=e.id, created_at=e.created_at, level=e.level, kind=e.kind, actor_email=e.actor_email,
                            message=(e.message or "")[:_MESSAGE_LIMIT] or None, details=e.details or {})
            for e in db.scalars(query.order_by(BackupEvent.id.desc()).limit(200))]


def job_detail(db: Session, job: BackupJob) -> BackupJobDetailRead:
    base = job_read(db, job)
    backup_set = db.get(BackupSet, job.backup_set_id) if job.backup_set_id else None
    tenants = [BackupTenantRead(**{k: t.get(k) for k in ("id", "public_id", "name", "users", "objects", "bytes")})
               for t in (backup_set.tenants if backup_set else [])]
    return BackupJobDetailRead(**base.model_dump(), result=job.result, events=_events(db, job_id=job.id), tenants=tenants)


def _sanitize_options(options: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in (options or {}).items() if k not in ("totp_code", "step_up")}


def restore_read(db: Session, job: BackupRestoreJob, *, with_events: bool = True) -> RestoreJobRead:
    return RestoreJobRead(
        id=job.id, target_id=job.target_id, kind=job.kind, state=job.state, archive_name=job.archive_name, backup_set_id=job.backup_set_id,
        options=_sanitize_options(job.options), plan=job.plan or {}, requested_by_email=job.requested_by_email,
        created_at=job.created_at, started_at=job.started_at, finished_at=job.finished_at, heartbeat_at=job.heartbeat_at,
        worker_active=_worker_active(job.lease_expires_at) and job.lease_owner != "wait", progress=job.progress or {},
        error_code=job.error_code, error_message=(job.error_message or "")[:_MESSAGE_LIMIT] or None, result=job.result,
        cancel_requested=job.cancel_requested, events=_events(db, restore_job_id=job.id) if with_events else [],
    )


def repository_read(row: BackupTarget | None) -> RepositoryStatusRead:
    data = dict((row.repository_status if row is not None else None) or {})
    allowed = RepositoryStatusRead.model_fields
    return RepositoryStatusRead(**{k: v for k, v in data.items() if k in allowed})


# --- Bewertung (Admin-Portal + Monitoring) ----------------------------------------------------


def next_backup_at(row: BackupSettings, now: datetime) -> datetime | None:
    if not row.schedule_enabled:
        return None
    return schedule.next_slot(now, row.interval_hours, row.schedule_offset_minutes)


def evaluate(db: Session, now: datetime | None = None, target_id: int = 1) -> tuple[str, list[BackupProblemRead]]:
    """Zustand und Probleme EINES Ziels (Default: Ziel 1). Codes werden in admin.backups.problems.<code>
    übersetzt. Weitere Ziele bewertet dieselbe Funktion (Karten, Systemstatus «backup_targets»)."""
    from app.backup.status import target_schedule

    now = now or datetime.now(UTC)
    row = settings_row(db)
    target = target_row(db, target_id)
    repo = dict((target.repository_status if target is not None else None) or {})
    problems: list[BackupProblemRead] = []
    if not backup_enabled() or repo.get("error_code") == "disabled":
        severity = "warning" if settings.is_production and target_id == 1 else None
        if severity:
            problems.append(BackupProblemRead(code="disabled", severity="warning"))
        return ("disabled", problems)
    if target is None or not target.configured:
        return ("disabled", problems)
    in_target = BackupSet.target_id == target_id
    job_in_target = BackupJob.target_id == target_id
    if repo.get("error_code") == "configuration":
        problems.append(BackupProblemRead(code="configuration", severity="critical"))
    elif repo.get("ok") is False:
        problems.append(BackupProblemRead(code="repository_unreachable" if repo.get("error_code") not in ("repository_id_mismatch", "repository_not_encrypted", "passphrase_wrong", "host_key_mismatch") else repo["error_code"],
                                          severity="critical", params={"errorCode": repo.get("error_code")}))
    used = repo.get("used_percent")
    if isinstance(used, (int, float)) and used >= 85:
        problems.append(BackupProblemRead(code="capacity_low", severity="critical" if used >= 95 else "warning", params={"usedPercent": used}))
    latest = db.scalars(select(BackupSet).where(in_target, BackupSet.state.in_(("completed", "partial"))).order_by(BackupSet.snapshot_at.desc()).limit(1)).first()
    free = repo.get("staging_free_bytes")
    if latest is not None and isinstance(free, int) and latest.db_dump_bytes and free < 2 * latest.db_dump_bytes:
        problems.append(BackupProblemRead(code="staging_low", severity="warning", params={"freeBytes": free}))
    interval_hours, _ = target_schedule(row, target, target_id)
    interval = timedelta(hours=interval_hours)
    last_ok = db.scalars(select(BackupSet).where(in_target, BackupSet.state == "completed").order_by(BackupSet.snapshot_at.desc()).limit(1)).first()
    if not row.schedule_enabled:
        problems.append(BackupProblemRead(code="schedule_disabled", severity="warning"))
    else:
        if last_ok is None:
            first_job = db.scalar(select(func.min(BackupJob.created_at)).where(job_in_target, BackupJob.kind == "backup"))
            if first_job is not None and now - first_job > interval + timedelta(hours=1):
                problems.append(BackupProblemRead(code="never_succeeded", severity="critical"))
        else:
            age = now - last_ok.snapshot_at
            if age > interval * 2 + timedelta(hours=1):
                problems.append(BackupProblemRead(code="overdue", severity="critical", params={"hours": int(age.total_seconds() // 3600)}))
            elif age > interval + timedelta(minutes=90):
                problems.append(BackupProblemRead(code="overdue", severity="warning", params={"hours": int(age.total_seconds() // 3600)}))
    if latest is not None and latest.state == "partial":
        missing = next((w.get("count") for w in (latest.warnings or []) if w.get("code") == "missing_objects"), 0)
        problems.append(BackupProblemRead(code="partial", severity="warning", params={"missing": missing}))
    last_job = db.scalars(select(BackupJob).where(job_in_target, BackupJob.kind == "backup", BackupJob.state.in_(TERMINAL_JOB_STATES))
                          .order_by(BackupJob.finished_at.desc().nulls_last()).limit(1)).first()
    if last_job is not None and last_job.state in ("failed", "interrupted"):
        problems.append(BackupProblemRead(code="last_failed", severity="warning", params={"errorCode": last_job.error_code}))
    for kind, code in (("verify", "verify_failed"), ("restore_test", "restore_test_failed")):
        last = db.scalars(select(BackupJob).where(job_in_target, BackupJob.kind == kind, BackupJob.state.in_(TERMINAL_JOB_STATES))
                          .order_by(BackupJob.finished_at.desc().nulls_last()).limit(1)).first()
        if last is not None and last.state == "failed":
            problems.append(BackupProblemRead(code=code, severity="critical" if kind == "verify" else "warning", params={"errorCode": last.error_code}))
    if last_ok is not None:
        verified = db.scalar(select(func.max(BackupSet.verified_at)).where(in_target, BackupSet.verify_state == "verified"))
        if verified is None or now - verified > timedelta(hours=row.verify_interval_hours * 2):
            problems.append(BackupProblemRead(code="verify_overdue", severity="warning"))
        tested = db.scalar(select(func.max(BackupSet.restore_tested_at)).where(in_target, BackupSet.restore_test_state == "passed"))
        if tested is None or now - tested > timedelta(days=row.restore_test_interval_days * 2):
            problems.append(BackupProblemRead(code="restore_test_overdue", severity="warning"))
    overall = "critical" if any(p.severity == "critical" for p in problems) else ("warning" if problems else "ok")
    return overall, problems


_OVERALL_RANK = {"disabled": 0, "ok": 1, "warning": 2, "critical": 3}


def evaluate_all(db: Session, now: datetime | None = None) -> str:
    """Schlechtester Zustand über alle eingerichteten Ziele (Übersicht, Navigation)."""
    now = now or datetime.now(UTC)
    overall, _ = evaluate(db, now)
    for target in db.scalars(select(BackupTarget).where(BackupTarget.id != 1, BackupTarget.configured.is_(True))):
        target_overall, _ = evaluate(db, now, target.id)
        if _OVERALL_RANK[target_overall] > _OVERALL_RANK[overall]:
            overall = target_overall
    return overall


def configured_targets(db: Session) -> list[BackupTarget]:
    target_row(db, 1)
    return list(db.scalars(select(BackupTarget).order_by(BackupTarget.id)))


def target_read(db: Session, target: BackupTarget, now: datetime) -> BackupTargetRead:
    from app.backup.status import target_retention, target_schedule

    row = settings_row(db)
    overall, problems = evaluate(db, now, target.id)
    interval, offset = target_schedule(row, target, target.id)
    in_target = BackupSet.target_id == target.id
    last_ok = db.scalars(select(BackupSet).where(in_target, BackupSet.state == "completed").order_by(BackupSet.snapshot_at.desc()).limit(1)).first()
    last_failure = db.scalars(select(BackupJob).where(BackupJob.target_id == target.id, BackupJob.kind == "backup",
                                                      BackupJob.state.in_(("failed", "interrupted")))
                              .order_by(BackupJob.finished_at.desc().nulls_last()).limit(1)).first()
    points = int(db.scalar(select(func.count()).select_from(BackupSet).where(in_target, BackupSet.state.in_(("completed", "partial")))) or 0)
    verified = db.scalar(select(func.max(BackupSet.verified_at)).where(in_target, BackupSet.verify_state == "verified"))
    tested = db.scalar(select(func.max(BackupSet.restore_tested_at)).where(in_target, BackupSet.restore_test_state == "passed"))
    next_at = (schedule.next_slot(now, interval, offset)
               if backup_enabled() and row.schedule_enabled and target.configured else None)
    return BackupTargetRead(
        id=target.id, name=target.name, configured=target.configured, immutable=target.immutable, overall=overall, problems=problems,  # type: ignore[arg-type]
        interval_hours=interval, schedule_offset_minutes=offset, **target_retention(row, target),
        next_backup_at=next_at, last_success_at=last_ok.snapshot_at if last_ok else None,
        last_success_archive=last_ok.archive_name if last_ok else None,
        last_failure_at=last_failure.finished_at if last_failure else None, last_failure_code=last_failure.error_code if last_failure else None,
        restore_point_count=points, last_verified_at=verified, last_restore_test_at=tested,
        repository_url=(target.worker_config or {}).get("repository") or None, repository=repository_read(target),
        probe=probe_read(target, db), first_seen_at=target.first_seen_at, removed_at=target.removed_at,
    )


def target_reads(db: Session, now: datetime | None = None) -> list[BackupTargetRead]:
    now = now or datetime.now(UTC)
    return [target_read(db, target, now) for target in configured_targets(db)]


def status(db: Session) -> BackupStatusRead:
    """Hauptziel (Ziel 1) wie bisher plus alle Ziele als Karten; overall = schlechtester Zustand."""
    now = datetime.now(UTC)
    row = settings_row(db)
    overall, problems = evaluate(db, now)
    targets = target_reads(db, now)
    for target in targets:
        if target.configured and _OVERALL_RANK[target.overall] > _OVERALL_RANK[overall]:
            overall = target.overall
    primary = BackupSet.target_id == 1
    sets = select(BackupSet).where(primary, BackupSet.state.in_(("completed", "partial")))
    last_success = db.scalars(select(BackupSet).where(primary, BackupSet.state == "completed").order_by(BackupSet.snapshot_at.desc()).limit(1)).first()
    latest = db.scalars(sets.order_by(BackupSet.snapshot_at.desc()).limit(1)).first()
    last_failure = db.scalars(select(BackupJob).where(BackupJob.target_id == 1, BackupJob.kind == "backup", BackupJob.state.in_(("failed", "interrupted")))
                              .order_by(BackupJob.finished_at.desc().nulls_last()).limit(1)).first()
    verified = db.scalars(select(BackupSet).where(primary, BackupSet.verify_state == "verified").order_by(BackupSet.verified_at.desc()).limit(1)).first()
    tested = db.scalars(select(BackupSet).where(primary, BackupSet.restore_test_state == "passed").order_by(BackupSet.restore_tested_at.desc()).limit(1)).first()
    current = db.scalars(select(BackupJob).where(BackupJob.state.in_(OPEN_JOB_STATES)).order_by(BackupJob.created_at).limit(1)).first()
    restore = db.scalars(select(BackupRestoreJob).where(BackupRestoreJob.state.in_(OPEN_RESTORE_STATES)).limit(1)).first()
    worker = db.get(SystemJobStatus, WORKER_JOB_NAME)
    heartbeat = None
    if worker is not None:
        heartbeat = max((v for v in (getattr(worker, "last_heartbeat_at", None), getattr(worker, "last_finished_at", None)) if v), default=None)
    return BackupStatusRead(
        enabled=backup_enabled(), overall=overall, problems=problems,
        last_success=set_read_with_job(db, last_success) if last_success else None,
        last_failure=job_read(db, last_failure) if last_failure else None,
        next_backup_at=next_backup_at(row, now) if backup_enabled() else None,
        restore_point_count=int(db.scalar(select(func.count()).select_from(sets.subquery())) or 0),
        protected_count=int(db.scalar(select(func.count()).select_from(BackupSet).where(
            primary, BackupSet.protected, or_(BackupSet.protected_until.is_(None), BackupSet.protected_until > now),
            BackupSet.state.in_(("completed", "partial")))) or 0),
        latest_object_bytes=latest.object_bytes if latest else None, latest_db_bytes=latest.db_dump_bytes if latest else None,
        repository=repository_read(target_row(db, 1)), last_verified_at=verified.verified_at if verified else None,
        last_verified_archive=verified.archive_name if verified else None,
        last_restore_test_at=tested.restore_tested_at if tested else None, last_restore_test_archive=tested.archive_name if tested else None,
        current_job=job_read(db, current) if current else None, current_restore=restore_read(db, restore, with_events=False) if restore else None,
        worker_heartbeat_at=heartbeat, worker_alive=heartbeat is not None and now - heartbeat < WORKER_STALE, targets=targets,
        recovery_time=_recovery_time(db, now),
    )


def _recovery_time(db: Session, now: datetime) -> RecoveryTimeRead:
    """Gemessene Wiederherstellungsdauern und Notfallübung (H-01); nur Zeitpunkte und Dauern."""
    from app.services import recovery_time_service

    data = recovery_time_service.summary(db, now)
    for key in ("last_restore_test", "last_full_restore", "last_tenant_copy", "last_drill"):
        if data.get(key):
            data[key] = {k: v for k, v in data[key].items() if k not in ("bytes", "all_objects")}
    return RecoveryTimeRead.model_validate(data)


# --- Aufträge ---------------------------------------------------------------------------------


def list_jobs(db: Session, *, kind: str | None, state: str | None, trigger: str | None, offset: int, limit: int,
              since: datetime | None = None, target_id: int | None = None) -> BackupJobPage:
    base = select(BackupJob)
    if target_id is not None:
        base = base.where(BackupJob.target_id == target_id)
    if kind:
        base = base.where(BackupJob.kind == kind)
    if trigger:
        base = base.where(BackupJob.trigger == trigger)
    if since is not None:
        base = base.where(BackupJob.created_at >= since)
    scoped = base.subquery()
    counts = {row_state: int(count) for row_state, count in db.execute(select(scoped.c.state, func.count()).group_by(scoped.c.state)).all()}
    query = base.where(BackupJob.state == state) if state else base
    total = int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = db.scalars(query.order_by(BackupJob.created_at.desc()).offset(offset).limit(limit)).all()
    set_ids = list({job.backup_set_id for job in rows if job.backup_set_id})
    job_ids = backup_job_ids(db, set_ids)
    return BackupJobPage(items=[job_read(db, job, job_ids=job_ids) for job in rows], total=total, offset=offset, limit=limit, counts=counts)


# --- Schutz von Sicherungspunkten (DEL-02) ------------------------------------------------------

_PROTECTION_TZ = ZoneInfo("Europe/Zurich")


def protection_deadline_from_date(day: date | None, *, now: datetime | None = None) -> datetime:
    """Pflichtdatum eines von Hand gesetzten Schutzes -> Ende dieses Tages (Schweizer Zeit).
    Muss in der Zukunft liegen und darf PROTECT_MAX_DAYS nicht überschreiten."""
    now = now or datetime.now(UTC)
    if day is None:
        raise BackupAdminError("protection_date_missing", "Für einen geschützten Sicherungspunkt ist ein Ablaufdatum erforderlich")
    deadline = datetime.combine(day, time(23, 59, 59), _PROTECTION_TZ)
    if deadline <= now:
        raise BackupAdminError("protection_date_invalid", "Das Ablaufdatum des Schutzes muss in der Zukunft liegen")
    if deadline > now + timedelta(days=PROTECT_MAX_DAYS):
        raise BackupAdminError("protection_date_invalid", f"Das Ablaufdatum des Schutzes darf höchstens {PROTECT_MAX_DAYS} Tage in der Zukunft liegen")
    return deadline


def reduces_protection(backup_set: BackupSet, *, protected: bool, until: date | None, now: datetime | None = None) -> bool:
    """Schwächt die Änderung den wirksamen Schutz - aufheben oder Frist verkürzen? Das verlangt eine
    Passkey-Bestätigung (wie das Ändern der Aufbewahrungsregeln): danach kann die Retention den Punkt
    früher entfernen. Schützen und Verlängern nicht."""
    now = now or datetime.now(UTC)
    if not is_protected(bool(backup_set.protected), backup_set.protected_until, trigger=backup_set.trigger,
                        snapshot_at=backup_set.snapshot_at, now=now):
        return False  # nichts Wirksames da, das geschwächt würde
    if not protected:
        return True
    current = backup_set.protected_until or default_protected_until(backup_set.trigger, backup_set.snapshot_at)
    return protection_deadline_from_date(until, now=now) < current


def set_protection(db: Session, backup_set: BackupSet, *, protected: bool, until: date | None, reason: str | None,
                   allow_reduce: bool = False) -> dict[str, Any]:
    """Schutz setzen/verlängern (mit Pflichtdatum) oder - nur mit ``allow_reduce`` (Route mit
    Passkey-Bestätigung) - aufheben bzw. verkürzen. Liefert die Änderung fürs Audit-Log."""
    if backup_set.state not in ("completed", "partial"):
        raise BackupAdminError("set_not_available", "Dieser Sicherungspunkt ist nicht mehr vorhanden")
    if not allow_reduce and reduces_protection(backup_set, protected=protected, until=until):
        raise BackupAdminError("protection_step_up_required", "Schutz aufheben oder verkürzen verlangt eine Passkey-Bestätigung")
    before = {"protected": bool(backup_set.protected), "protected_until": backup_set.protected_until.isoformat() if backup_set.protected_until else None}
    if protected:
        backup_set.protected_until = protection_deadline_from_date(until)
        backup_set.protected = True
        backup_set.protected_reason = (reason or "").strip() or backup_set.protected_reason or "Manuell geschützt"
    else:
        # Frist und Grund bleiben als Nachweis stehen; ob der Punkt geht, entscheidet die Retention.
        backup_set.protected = False
    backup_set.updated_at = datetime.now(UTC)
    db.commit()
    return {"before": before, "after": {"protected": bool(backup_set.protected),
                                         "protected_until": backup_set.protected_until.isoformat() if backup_set.protected_until else None}}


def _require_enabled() -> None:
    if not backup_enabled():
        raise BackupAdminError("disabled", "Das Backup-System ist nicht eingerichtet (BACKUP_ENABLED)")


def create_job(db: Session, *, kind: str, trigger: str, actor_email: str, idempotency_key: str | None,
               options: dict[str, Any] | None = None, target_id: int = 1) -> tuple[BackupJob, bool]:
    """Legt einen Auftrag an oder liefert den bestehenden (gleicher Idempotenzschlüssel oder
    bereits offener Auftrag derselben Art am selben Ziel). Rückgabe: (Auftrag, neu angelegt)."""
    _require_enabled()
    _require_target(db, target_id)
    key = f"admin:{actor_email}:{idempotency_key}" if idempotency_key else None
    if key:
        existing = db.scalars(select(BackupJob).where(BackupJob.idempotency_key == key)).first()
        if existing is not None:
            return existing, False
    open_job = db.scalars(select(BackupJob).where(BackupJob.target_id == target_id, BackupJob.kind == kind,
                                                  BackupJob.state.in_(OPEN_JOB_STATES))).first()
    if open_job is not None:
        return open_job, False
    job = BackupJob(kind=kind, trigger=trigger, idempotency_key=key, requested_by_email=actor_email, options=options or {},
                    target_id=target_id)
    db.add(job)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalars(select(BackupJob).where(BackupJob.target_id == target_id, BackupJob.kind == kind,
                                                      BackupJob.state.in_(OPEN_JOB_STATES))).first()
        if existing is None:
            raise
        return existing, False
    db.add(BackupEvent(job_id=job.id, kind="requested", actor_email=actor_email, message="Auftrag im Admin-Portal angelegt"))
    db.commit()
    return job, True


def cancel_job(db: Session, job: BackupJob, *, actor_email: str) -> BackupJob:
    if job.state not in OPEN_JOB_STATES:
        raise BackupAdminError("not_cancellable", "Der Auftrag ist bereits beendet")
    job.cancel_requested = True
    if job.state == "queued" and not _worker_active(job.lease_expires_at):
        job.state = "cancelled"
        job.finished_at = datetime.now(UTC)
    db.add(BackupEvent(job_id=job.id, kind="cancel_requested", actor_email=actor_email, message="Abbruch angefordert", level="warning"))
    db.commit()
    return job


PROBE_WAITING_KINDS = ("backup", "verify", "restore_test", "retention")


def probe_waiting_for(db: Session) -> str | None:
    """Worauf eine offene Verbindungsprüfung wartet: der Worker arbeitet in einem Thread, ein laufender
    Auftrag blockiert die Prüfung bis zu seinem Ende. Nur die Art, keine Details."""
    if db.scalar(select(BackupRestoreJob.id).where(BackupRestoreJob.state.in_(OPEN_RESTORE_STATES), BackupRestoreJob.state != "queued").limit(1)):
        return "restore"
    kind = db.scalar(
        select(BackupJob.kind).where(BackupJob.state.in_(OPEN_JOB_STATES), BackupJob.state != "queued").limit(1)
    )
    if kind is None:
        return None
    return kind if kind in PROBE_WAITING_KINDS else "job"


def probe_read(row: BackupTarget | None, db: Session | None = None) -> BackupProbeRead:
    from app.backup import probe

    if row is None or row.probe_requested_at is None:
        return BackupProbeRead(state="idle")
    if probe.pending(row):
        return BackupProbeRead(state="pending", requested_at=row.probe_requested_at, requested_by_email=row.probe_requested_by_email,
                               waiting_for=probe_waiting_for(db) if db is not None else None)
    result = row.probe_result or {}
    steps = {name: BackupProbeStepRead(**{k: v for k, v in step.items() if k in ("state", "code")})
             for name, step in (result.get("steps") or {}).items() if name in ("read", "write", "lock") and isinstance(step, dict)}
    return BackupProbeRead(state="done", requested_at=row.probe_requested_at, requested_by_email=result.get("requested_by_email"),
                           finished_at=result.get("finished_at"), ok=bool(result.get("ok")), steps=steps)


# Eine offene Anfrage gilt als hängengeblieben (Worker aus), wenn sie so alt ist - dann darf neu angefordert werden.
PROBE_STALE = timedelta(minutes=10)


def request_probe(db: Session, *, actor_email: str, now: datetime | None = None, target_id: int = 1) -> tuple[BackupProbeRead, bool]:
    """«Verbindung jetzt prüfen» für ein Ziel anfordern. Eine noch offene, frische Anfrage wird nicht
    ersetzt (Doppelklick, zweiter Owner). Rückgabe: (Zustand, neu angefordert)."""
    from app.backup import probe

    _require_enabled()
    now = now or datetime.now(UTC)
    row = _require_target(db, target_id)
    if probe.pending(row) and row.probe_requested_at is not None and now - row.probe_requested_at < PROBE_STALE:
        return probe_read(row, db), False
    row.probe_requested_at = now
    row.probe_requested_by_email = actor_email
    db.commit()
    return probe_read(row, db), True


def read_settings(db: Session) -> BackupSettingsRead:
    from app.services.notification_settings_service import NotificationSettingsService

    row = settings_row(db)
    primary = target_row(db, 1)
    notification = NotificationSettingsService().get_row(db)
    return BackupSettingsRead(
        schedule_enabled=row.schedule_enabled, interval_hours=row.interval_hours, schedule_offset_minutes=row.schedule_offset_minutes,
        keep_within_days=row.keep_within_days, keep_daily=row.keep_daily, keep_weekly=row.keep_weekly, keep_monthly=row.keep_monthly,
        verify_interval_hours=row.verify_interval_hours, verify_sample_objects=row.verify_sample_objects,
        restore_test_interval_days=row.restore_test_interval_days, success_notification=row.success_notification,  # type: ignore[arg-type]
        worker_config=(primary.worker_config if primary is not None else None) or {}, repository=repository_read(primary),
        ntfy_configured=bool(notification.ntfy_server_url and notification.ntfy_topic),
        updated_at=row.updated_at, updated_by_email=row.updated_by_email, probe=probe_read(primary, db),
    )


def update_settings(db: Session, payload: BackupSettingsUpdate, *, actor_email: str) -> tuple[BackupSettingsRead, dict[str, Any]]:
    row = settings_row(db)
    changes: dict[str, Any] = {}
    for field, value in payload.model_dump().items():
        if getattr(row, field) != value:
            changes[field] = {"from": getattr(row, field), "to": value}
            setattr(row, field, value)
    row.updated_at = datetime.now(UTC)
    row.updated_by_email = actor_email
    db.commit()
    return read_settings(db), changes


# --- Restore ----------------------------------------------------------------------------------


def _restorable_set(db: Session, backup_set_id: uuid.UUID, target_id: int) -> BackupSet:
    """Der Punkt muss im ausdrücklich gewählten Ziel liegen (1.14) - sonst dieselbe Antwort wie für
    einen unbekannten Punkt."""
    backup_set = db.get(BackupSet, backup_set_id)
    if backup_set is None or backup_set.state not in ("completed", "partial") or backup_set.target_id != target_id:
        raise BackupAdminError("backup_not_restorable", "Sicherungspunkt nicht gefunden oder nicht wiederherstellbar")
    return backup_set


def confirmation_phrase(kind: str, backup_set: BackupSet) -> str:
    short = backup_set.id.hex[:8]
    return f"WIEDERHERSTELLEN {short}" if kind == "full" else f"KOPIE {short}"


def preview(db: Session, request: RestorePreviewRequest) -> RestorePreviewRead:
    from app.backup.restore_core import BACKUP_PRE_S3_CODE, schema_compatibility

    _require_enabled()
    target = _require_target(db, request.target_id)
    backup_set = _restorable_set(db, request.backup_set_id, request.target_id)
    compat = schema_compatibility(backup_set.alembic_revision)
    blockers: list[str] = []
    risks: list[str] = []
    if compat["state"] in ("newer", "unknown"):
        blockers.append("schema_newer")
    # Sicherung vom Dateisystem-Speicher: mit dieser Version (nur S3) nicht wiederherstellbar.
    if backup_set.profile_provider == "filesystem":
        blockers.append(BACKUP_PRE_S3_CODE)
    if db.scalar(select(BackupRestoreJob.id).where(BackupRestoreJob.state.in_(OPEN_RESTORE_STATES)).limit(1)) is not None:
        blockers.append("restore_running")
    if backup_set.state == "partial":
        risks.append("partial_backup")
    if any(w.get("code") == "dangling_references" for w in backup_set.warnings or []):
        risks.append("dangling_references")
    if backup_set.verify_state != "verified":
        risks.append("not_verified")
    if compat["state"] == "upgrade":
        risks.append("schema_upgrade")
    tenant = None
    profile = None
    name_conflict = False
    if request.kind == "full":
        if db.scalar(select(StorageMigration.id).where(StorageMigration.state.notin_(("completed", "failed", "cancelled"))).limit(1)) is not None:
            blockers.append("storage_migration_open")
        state = db.get(StorageState, 1)
        profile = (db.scalars(select(StorageProfile).where(StorageProfile.public_id == request.target_profile_id)).first()
                   if request.target_profile_id else db.get(StorageProfile, state.active_profile_id))
        # Das alte Dateisystem-Profil ist seit 0168 deaktiviert und fällt hier mit heraus.
        if profile is None or not profile.is_enabled:
            blockers.append("target_profile_invalid")
        risks += ["full_replaces_data", "maintenance_downtime", "sessions_reset"]
        steps = ["rescue_backup", "restore_database", "restore_objects", "verify", "maintenance", "swap", "smoke_test", "release"]
        estimated = backup_set.object_bytes + int(backup_set.db_dump_bytes or 0)
    else:
        entry = next((t for t in backup_set.tenants or [] if int(t.get("id", 0)) == request.source_tenant_id), None)
        if entry is None:
            raise BackupAdminError("tenant_not_in_backup", "Der Mandant ist in diesem Sicherungspunkt nicht enthalten")
        tenant = BackupTenantRead(**{k: entry.get(k) for k in ("id", "public_id", "name", "users", "objects", "bytes")})
        if not request.new_name or not request.new_name.strip():
            blockers.append("name_missing")
        else:
            name_conflict = db.scalar(select(Tenant.id).where(func.lower(Tenant.name) == request.new_name.strip().lower())) is not None
            if name_conflict:
                risks.append("name_exists")
        risks += ["copy_users_existing_skipped", "copy_no_partner_relations"]
        steps = ["restore_temp_database", "collect_tenant", "restore_files", "import_new_tenant", "verify"]
        estimated = int(tenant.bytes) + int(backup_set.db_dump_bytes or 0)
    return RestorePreviewRead(
        kind=request.kind, target_id=target.id, target_name=target.name, backup_set=set_read_with_job(db, backup_set), schema_state=compat["state"], schema_revision=compat.get("revision"),
        schema_head=compat.get("head"), target_profile_name=profile.name if profile else None,
        target_profile_provider=profile.provider if profile else None, tenant=tenant, new_name=(request.new_name or "").strip() or None,
        name_conflict=name_conflict, steps=steps, risks=risks, blockers=blockers,
        confirmation_phrase=confirmation_phrase(request.kind, backup_set), estimated_bytes=estimated,
    )


def _restore_idempotency_key(request: Any, actor_email: str) -> str | None:
    return f"admin:{actor_email}:{request.idempotency_key}" if request.idempotency_key else None


def find_existing_restore(db: Session, *, request: Any, actor_email: str) -> BackupRestoreJob | None:
    """Wiederholung derselben Anfrage (gleicher Idempotenzschlüssel desselben Admins): der schon
    angelegte Auftrag - es wird nichts Neues ausgelöst."""
    key = _restore_idempotency_key(request, actor_email)
    if not key:
        return None
    return db.scalars(select(BackupRestoreJob).where(BackupRestoreJob.idempotency_key == key)).first()


def validate_restore(db: Session, request: Any) -> RestorePreviewRead:
    """Alle fachlichen Prüfungen VOR der Passkey-Bestätigung (ein Tippfehler in der Phrase
    verbraucht so keine Bestätigung)."""
    plan = preview(db, request)
    if plan.blockers:
        raise BackupAdminError(plan.blockers[0], "Wiederherstellung derzeit nicht möglich")
    if request.confirmation.strip() != plan.confirmation_phrase:
        raise BackupAdminError("confirmation_mismatch", "Die Bestätigung stimmt nicht")
    if request.kind == "full" and request.skip_rescue_backup and not (request.skip_rescue_reason or "").strip():
        raise BackupAdminError("rescue_reason_missing", "Ohne Rettungspunkt ist eine Begründung erforderlich")
    if not getattr(request, "replay_erasures", True) and not (getattr(request, "replay_erasures_reason", None) or "").strip():
        raise BackupAdminError("erasure_reason_missing", "Ohne erneutes Anwenden der Löschungen ist eine Begründung erforderlich")
    return plan


def create_restore(db: Session, *, request: Any, actor_email: str, plan: RestorePreviewRead | None = None) -> tuple[BackupRestoreJob, bool]:
    """request: RestoreCreate (Passkey-Step-up wurde von der Route bereits geprüft). plan: Ergebnis von
    validate_restore, sonst wird hier geprüft."""
    key = _restore_idempotency_key(request, actor_email)
    existing = find_existing_restore(db, request=request, actor_email=actor_email)
    if existing is not None:
        return existing, False
    plan = plan or validate_restore(db, request)
    backup_set = _restorable_set(db, request.backup_set_id, request.target_id)
    options: dict[str, Any] = {}
    if request.kind == "full":
        options = {"target_profile_id": str(request.target_profile_id) if request.target_profile_id else None,
                   "skip_rescue_backup": bool(request.skip_rescue_backup), "skip_rescue_reason": request.skip_rescue_reason}
    else:
        options = {"source_tenant_id": request.source_tenant_id, "new_name": request.new_name.strip()}
    options["replay_erasures"] = bool(getattr(request, "replay_erasures", True))
    options["replay_erasures_reason"] = getattr(request, "replay_erasures_reason", None)
    now = datetime.now(UTC)
    job = BackupRestoreJob(kind=request.kind, idempotency_key=key, target_id=backup_set.target_id, backup_set_id=backup_set.id,
                           archive_name=backup_set.archive_name,
                           options=options, plan=plan.model_dump(mode="json", exclude={"backup_set"}), requested_by_email=actor_email,
                           confirmed_at=now, mfa_verified_at=now)
    db.add(job)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise BackupAdminError("restore_running", "Es läuft bereits eine Wiederherstellung") from exc
    db.add(BackupEvent(restore_job_id=job.id, kind="requested", actor_email=actor_email,
                       message="Wiederherstellung bestätigt (Phrase und frische Passkey-Bestätigung)",
                       details={"kind": request.kind, "target_id": backup_set.target_id}))
    db.commit()
    return job, True


def cancel_restore(db: Session, job: BackupRestoreJob, *, actor_email: str) -> BackupRestoreJob:
    if job.state not in ("queued", "preparing", "running", "verifying"):
        raise BackupAdminError("not_cancellable", "In diesem Zustand ist kein Abbruch möglich")
    job.cancel_requested = True
    if job.state == "queued" and not _worker_active(job.lease_expires_at):
        job.state = "cancelled"
        job.finished_at = datetime.now(UTC)
    db.add(BackupEvent(restore_job_id=job.id, kind="cancel_requested", actor_email=actor_email, message="Abbruch angefordert", level="warning"))
    db.commit()
    return job


# --- Nur-Lese-Ansicht (Support-Admins) ----------------------------------------------------------
# Support sieht Status, Verlauf und Punkte wie Owner, aber weder Adresse/Benutzer der Storage Box
# noch rohe Fehlermeldungen von Borg, SSH oder PostgreSQL (können Hostnamen, Benutzer und Pfade
# enthalten). Die Oberfläche zeigt stattdessen den übersetzten Fehlercode (User-Entscheid 2026-11-25).

_SUPPORT_HIDDEN_CONFIG = ("repository", "remote_path")


def _redact_repository(repo: RepositoryStatusRead) -> RepositoryStatusRead:
    return repo.model_copy(update={"error": None})


_SUPPORT_EVENT_DETAILS = ("code", "state", "delay_seconds")
# Ergebnis einer Wiederherstellung für Support: nur, was die Oberfläche anzeigt (keine DB-Namen,
# Speicherschlüssel, Importhinweise oder Freitext-Begründungen).
_SUPPORT_RESTORE_RESULT = ("tenant_name", "tenant_public_id", "files_imported", "files_expected", "generation")


def _redact_events(events: list[BackupEventRead]) -> list[BackupEventRead]:
    # Warnungen/Fehler tragen die Rohmeldung (z. B. Retry mit SSH-Fehler) - nur Art und Codes bleiben.
    return [event if event.level not in ("warning", "error") else
            event.model_copy(update={"message": None, "details": {k: v for k, v in (event.details or {}).items() if k in _SUPPORT_EVENT_DETAILS}})
            for event in events]


def redact_job(job: BackupJobRead) -> BackupJobRead:
    update: dict[str, Any] = {"error_message": None}
    if isinstance(job, BackupJobDetailRead):
        # Rohes Ergebnis (Schlüssel fehlender/beschädigter Objekte, Prüfdetails) nur für Owner;
        # Support bekommt die kuratierte Kurzfassung (summary).
        update["events"] = _redact_events(job.events)
        update["result"] = None
    return job.model_copy(update=update)


def redact_page(page: BackupJobPage) -> BackupJobPage:
    return page.model_copy(update={"items": [redact_job(item) for item in page.items]})


def redact_restore(job: RestoreJobRead) -> RestoreJobRead:
    result = {k: v for k, v in (job.result or {}).items() if k in _SUPPORT_RESTORE_RESULT} if job.result is not None else None
    options = {k: v for k, v in (job.options or {}).items() if isinstance(v, bool)}
    return job.model_copy(update={"error_message": None, "events": _redact_events(job.events), "result": result, "options": options})


def redact_target(value: BackupTargetRead) -> BackupTargetRead:
    return value.model_copy(update={"repository_url": None, "repository": _redact_repository(value.repository)})


def redact_status(value: BackupStatusRead) -> BackupStatusRead:
    return value.model_copy(update={
        "targets": [redact_target(target) for target in value.targets],
        "repository": _redact_repository(value.repository),
        "last_failure": redact_job(value.last_failure) if value.last_failure else None,
        "current_job": redact_job(value.current_job) if value.current_job else None,
        "current_restore": redact_restore(value.current_restore) if value.current_restore else None,
    })


def redact_settings(value: BackupSettingsRead) -> BackupSettingsRead:
    config = {k: v for k, v in (value.worker_config or {}).items() if k not in _SUPPORT_HIDDEN_CONFIG}
    return value.model_copy(update={"worker_config": config, "repository": _redact_repository(value.repository)})
