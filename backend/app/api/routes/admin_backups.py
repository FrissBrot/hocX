"""Plattform-Admin: System -> Backups (/admin/backups).

Das Backend legt nur Aufträge an und liest den Zustand - ausgeführt wird alles vom
backup-worker. Mutierende Aktionen: Owner (require_admin_write), Rate-Limit, Audit-Log,
Idempotenzschlüssel. Restores zusätzlich mit Bestätigungsphrase und frischer Passkey-Bestätigung
(Step-up «backup-restore»), Einstellungen und «Verbindung jetzt prüfen» mit Step-up «backup-settings».
Kein Endpunkt nimmt Dateipfade, Archivpfade oder Borg-Befehle entgegen - Sicherungspunkte werden
nur über ihre ID aus der Datenbank adressiert.
Lesen dürfen alle Admins; Support (nur lesen) bekommt die Antworten ohne Adresse/Benutzer der
Storage Box und ohne rohe Fehlermeldungen (svc.redact_*).
Notfallmappe (1.9.1): nur Owner; das Skript erst nach Passkey-Bestätigung (Step-up «recovery-kit»). Es
enthält keine Secret-Werte - die liest es erst auf dem Server."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.schemas.base import MAX_QUERY_OFFSET
from app.auth_security import admin_action_alert
from app.core.admin_step_up import StepUpProof, require_step_up, step_up_proof
from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner, require_admin_write
from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.models import BackupJob, BackupRestoreJob, BackupSet
from app.schemas.backup_admin import (
    BackupCreate,
    BackupJobDetailRead,
    BackupJobPage,
    BackupJobRead,
    BackupProbeRead,
    BackupSetProtection,
    BackupSetRead,
    BackupSettingsRead,
    BackupSettingsUpdate,
    BackupStatusRead,
    BackupTenantRead,
    RestoreCreate,
    RestoreJobRead,
    RestorePreviewRead,
    RecoveryKitConfirm,
    RecoveryKitScriptRead,
    RecoveryKitStatusRead,
    RestorePreviewRequest,
    VerifyCreate,
)
from app.services import backup_admin_service as svc
from app.services.recovery_kit import service as recovery_kit
from app.services.audit_service import AuditService

router = APIRouter(dependencies=[Depends(get_current_admin)])
audit = AuditService()

_KINDS = ("backup", "verify", "restore_test", "retention")
_STATES = ("queued", "preparing", "running", "verifying", "completed", "partial", "failed", "cancelled", "interrupted")
_TRIGGERS = ("schedule", "manual", "pre_restore", "pre_deploy", "cli")


def _limit(admin: CurrentAdmin, scope: str, limit: int = 20) -> None:
    enforce_rate_limit(f"admin-backup:{scope}:{admin.admin_id}", limit=limit, period_seconds=60)


def _audit(db: Session, admin: CurrentAdmin, action: str, **details) -> None:
    audit.log(db, action=action, actor_email=admin.email, entity_type="backup",
              details={k: str(v) if isinstance(v, uuid.UUID) else v for k, v in details.items()})


def _support(admin: CurrentAdmin) -> bool:
    return admin.role != "owner"


def _error(exc: svc.BackupAdminError) -> HTTPException:
    invalid_input = ("confirmation_mismatch", "rescue_reason_missing", "name_missing", "protection_date_missing", "protection_date_invalid")
    code = status.HTTP_409_CONFLICT if exc.code not in invalid_input else status.HTTP_422_UNPROCESSABLE_CONTENT
    return HTTPException(status_code=code, detail=str(exc))


# --- Notfallmappe (1.9.1) ----------------------------------------------------------------------
# Vor den Routen mit {job_id}, damit «recovery-kit» nie als Auftrags-ID gelesen wird.


@router.get("/backups/recovery-kit", response_model=RecoveryKitStatusRead)
def recovery_kit_status(admin: CurrentAdmin = Depends(require_admin_owner), db: Session = Depends(get_db)) -> RecoveryKitStatusRead:
    return recovery_kit.status(db)


@router.post("/backups/recovery-kit/script", dependencies=[Depends(require_step_up("recovery-kit"))], response_model=RecoveryKitScriptRead)
def recovery_kit_script(admin: CurrentAdmin = Depends(require_admin_write), db: Session = Depends(get_db)) -> RecoveryKitScriptRead:
    _limit(admin, "recovery-kit", limit=10)
    result = recovery_kit.build_script(db)
    # Nur Metadaten ins Audit-Log (das Skript selbst enthält keine Werte, ist aber Betriebsinformation)
    _audit(db, admin, "backup.recovery_kit.script", environment=result.environment, key_fingerprint=result.key_fingerprint)
    admin_action_alert.alert(db, "recovery_kit_script", actor=admin)
    return result


@router.post("/backups/recovery-kit/confirm", response_model=RecoveryKitStatusRead)
def recovery_kit_confirm(payload: RecoveryKitConfirm, admin: CurrentAdmin = Depends(require_admin_write), db: Session = Depends(get_db)) -> RecoveryKitStatusRead:
    _limit(admin, "recovery-kit-confirm", limit=10)
    result = recovery_kit.confirm(db, key_fingerprint=payload.key_fingerprint, actor_email=admin.email)
    _audit(db, admin, "backup.recovery_kit.confirm", key_fingerprint=payload.key_fingerprint,
           current=payload.key_fingerprint == result.key_fingerprint)
    return result


# --- Übersicht und Verlauf --------------------------------------------------------------------


@router.get("/backups/status", response_model=BackupStatusRead)
def backup_status(admin: CurrentAdmin = Depends(get_current_admin), db: Session = Depends(get_db)) -> BackupStatusRead:
    result = svc.status(db)
    return svc.redact_status(result) if _support(admin) else result


@router.get("/backups/settings", response_model=BackupSettingsRead)
def backup_settings(admin: CurrentAdmin = Depends(get_current_admin), db: Session = Depends(get_db)) -> BackupSettingsRead:
    result = svc.read_settings(db)
    return svc.redact_settings(result) if _support(admin) else result


@router.put("/backups/settings", dependencies=[Depends(require_step_up("backup-settings"))], response_model=BackupSettingsRead)
def update_backup_settings(payload: BackupSettingsUpdate, admin: CurrentAdmin = Depends(require_admin_write), db: Session = Depends(get_db)) -> BackupSettingsRead:
    _limit(admin, "settings")
    result, changes = svc.update_settings(db, payload, actor_email=admin.email)
    if changes:
        _audit(db, admin, "backup.settings.update", changes=changes)
        admin_action_alert.alert(db, "security_settings_changed", actor=admin, area="backup_settings")
    return result


@router.post("/backups/probe", dependencies=[Depends(require_step_up("backup-settings"))], response_model=BackupProbeRead,
             status_code=status.HTTP_202_ACCEPTED)
def request_backup_probe(target_id: int = Query(1, ge=1, le=9), admin: CurrentAdmin = Depends(require_admin_write),
                         db: Session = Depends(get_db)) -> BackupProbeRead:
    """«Verbindung jetzt prüfen» (1.7, je Ziel seit 1.14): der backup-worker prüft Lesen, Schreiben und
    Sperren auf dem Ziel beim nächsten Durchlauf (vor wartenden Aufträgen). Owner, Passkey wie bei den
    Einstellungen, Audit. Das Ergebnis steht danach in ``GET /backups/status`` (``targets[].probe``),
    für Ziel 1 auch in ``GET /backups/settings`` (``probe``)."""
    _limit(admin, "probe", 5)
    try:
        result, created = svc.request_probe(db, actor_email=admin.email, target_id=target_id)
    except svc.BackupAdminError as exc:
        raise _error(exc) from None
    if created:
        _audit(db, admin, "backup.probe.request", target_id=target_id)
    return result


@router.get("/backups/sets", response_model=list[BackupSetRead])
def backup_sets(include_pruned: bool = False, limit: int = Query(200, ge=1, le=1000), target_id: int | None = Query(None, ge=1, le=9),
                admin: CurrentAdmin = Depends(get_current_admin), db: Session = Depends(get_db)) -> list[BackupSetRead]:
    query = select(BackupSet)
    if target_id is not None:
        query = query.where(BackupSet.target_id == target_id)
    if not include_pruned:
        query = query.where(BackupSet.state.in_(("completed", "partial")))
    result = svc.set_reads(db, list(db.scalars(query.order_by(BackupSet.snapshot_at.desc()).limit(limit))))
    return [svc.redact_set(item) for item in result] if _support(admin) else result


@router.get("/backups/sets/{set_id}/tenants", response_model=list[BackupTenantRead])
def backup_set_tenants(set_id: uuid.UUID, db: Session = Depends(get_db)) -> list[BackupTenantRead]:
    backup_set = db.get(BackupSet, set_id)
    if backup_set is None:
        raise HTTPException(status_code=404, detail="Sicherungspunkt nicht gefunden")
    return [BackupTenantRead(**{k: t.get(k) for k in ("id", "public_id", "name", "users", "objects", "bytes")}) for t in backup_set.tenants or []]


def _set_protection(db: Session, admin: CurrentAdmin, set_id: uuid.UUID, payload: BackupSetProtection, *, allow_reduce: bool) -> BackupSetRead:
    backup_set = db.get(BackupSet, set_id)
    if backup_set is None:
        raise HTTPException(status_code=404, detail="Sicherungspunkt nicht gefunden")
    try:
        change = svc.set_protection(db, backup_set, protected=payload.protected, until=payload.protected_until, reason=payload.reason,
                                    allow_reduce=allow_reduce)
    except svc.BackupAdminError as exc:
        if exc.code == "protection_step_up_required":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": exc.code, "message": str(exc)}) from None
        raise _error(exc) from None
    _audit(db, admin, "backup.set.protect" if payload.protected else "backup.set.unprotect", backup_set_id=backup_set.id,
           archive=backup_set.archive_name, step_up=allow_reduce, **change)
    if allow_reduce:
        admin_action_alert.alert(db, "security_settings_changed", actor=admin, area="backup_protection")
    result = svc.set_read_with_job(db, backup_set)
    return svc.redact_set(result) if _support(admin) else result


@router.put("/backups/sets/{set_id}/protection", response_model=BackupSetRead)
def set_backup_set_protection(set_id: uuid.UUID, payload: BackupSetProtection, admin: CurrentAdmin = Depends(require_admin_write),
                              db: Session = Depends(get_db)) -> BackupSetRead:
    """Sicherungspunkt schützen oder die Frist VERLÄNGERN (nur mit Ablaufdatum, DEL-02). Aufheben
    und Verkürzen lehnt diese Route ab (403 protection_step_up_required) - dafür gibt es
    .../protection/reduce mit Passkey-Bestätigung."""
    _limit(admin, "protection")
    return _set_protection(db, admin, set_id, payload, allow_reduce=False)


@router.put("/backups/sets/{set_id}/protection/reduce", dependencies=[Depends(require_step_up("backup-settings"))],
            response_model=BackupSetRead)
def reduce_backup_set_protection(set_id: uuid.UUID, payload: BackupSetProtection, admin: CurrentAdmin = Depends(require_admin_write),
                                 db: Session = Depends(get_db)) -> BackupSetRead:
    """Schutz aufheben oder Frist verkürzen: danach kann die Retention den Punkt früher entfernen -
    darum mit frischer Passkey-Bestätigung, wie das Ändern der Aufbewahrungsregeln."""
    _limit(admin, "protection")
    return _set_protection(db, admin, set_id, payload, allow_reduce=True)


@router.get("/backups", response_model=BackupJobPage)
def backup_jobs(
    kind: str | None = Query(None), state: str | None = Query(None), trigger: str | None = Query(None),
    since: datetime | None = Query(None, description="nur Aufträge ab diesem Zeitpunkt (7-Tage-Leiste)"),
    offset: int = Query(0, ge=0, le=MAX_QUERY_OFFSET), limit: int = Query(25, ge=1, le=200),
    target_id: int | None = Query(None, ge=1, le=9),
    admin: CurrentAdmin = Depends(get_current_admin), db: Session = Depends(get_db),
) -> BackupJobPage:
    if (kind and kind not in _KINDS) or (state and state not in _STATES) or (trigger and trigger not in _TRIGGERS):
        raise HTTPException(status_code=422, detail="Ungültiger Filter")
    if since is not None and since.tzinfo is None:
        raise HTTPException(status_code=422, detail="Zeitpunkt mit Zeitzone angeben")
    page = svc.list_jobs(db, kind=kind, state=state, trigger=trigger, offset=offset, limit=limit, since=since, target_id=target_id)
    return svc.redact_page(page) if _support(admin) else page


@router.post("/backups", response_model=BackupJobRead, status_code=status.HTTP_202_ACCEPTED)
def create_backup(payload: BackupCreate, admin: CurrentAdmin = Depends(require_admin_write), db: Session = Depends(get_db)) -> BackupJobRead:
    _limit(admin, "create", 10)
    try:
        options = {}
        if payload.protected:
            # Von Hand geschützt: nur mit Ablaufdatum (kein Schutz «für immer»).
            options = {"protected": True, "protected_reason": payload.reason or "Manuell geschützt",
                       "protected_until": svc.protection_deadline_from_date(payload.protected_until).isoformat()}
        job, created = svc.create_job(db, kind="backup", trigger="manual", actor_email=admin.email, idempotency_key=payload.idempotency_key,
                                      options=options, target_id=payload.target_id)
    except svc.BackupAdminError as exc:
        raise _error(exc) from None
    if created:
        _audit(db, admin, "backup.create", job_id=job.id, target_id=payload.target_id, protected=payload.protected,
               protected_until=options.get("protected_until"))
    return svc.job_read(db, job)


@router.post("/backups/restore-test", response_model=BackupJobRead, status_code=status.HTTP_202_ACCEPTED)
def create_restore_test(payload: VerifyCreate, admin: CurrentAdmin = Depends(require_admin_write), db: Session = Depends(get_db)) -> BackupJobRead:
    _limit(admin, "restore-test", 5)
    try:
        job, created = svc.create_job(db, kind="restore_test", trigger="manual", actor_email=admin.email, idempotency_key=payload.idempotency_key,
                                      options={"objects": "all" if payload.deep else "sample"}, target_id=payload.target_id)
    except svc.BackupAdminError as exc:
        raise _error(exc) from None
    if created:
        _audit(db, admin, "backup.restore_test.create", job_id=job.id, target_id=payload.target_id, deep=payload.deep)
    return svc.job_read(db, job)


@router.get("/backups/{job_id}", response_model=BackupJobDetailRead)
def backup_job(job_id: uuid.UUID, admin: CurrentAdmin = Depends(get_current_admin), db: Session = Depends(get_db)) -> BackupJobDetailRead:
    job = db.get(BackupJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Auftrag nicht gefunden")
    detail = svc.job_detail(db, job)
    return svc.redact_job(detail) if _support(admin) else detail


@router.post("/backups/{job_id}/verify", response_model=BackupJobRead, status_code=status.HTTP_202_ACCEPTED)
def verify_backup(job_id: uuid.UUID, payload: VerifyCreate, admin: CurrentAdmin = Depends(require_admin_write), db: Session = Depends(get_db)) -> BackupJobRead:
    _limit(admin, "verify", 5)
    job = db.get(BackupJob, job_id)
    if job is None or job.backup_set_id is None:
        raise HTTPException(status_code=404, detail="Kein Sicherungspunkt zu diesem Auftrag")
    try:
        # Geprüft wird im Repository des Ziels, in dem der Punkt liegt
        verify, created = svc.create_job(db, kind="verify", trigger="manual", actor_email=admin.email, idempotency_key=payload.idempotency_key,
                                         options={"backup_set_id": str(job.backup_set_id), "deep": payload.deep}, target_id=job.target_id)
    except svc.BackupAdminError as exc:
        raise _error(exc) from None
    if created:
        _audit(db, admin, "backup.verify.create", job_id=verify.id, backup_set_id=job.backup_set_id, deep=payload.deep)
    return svc.job_read(db, verify)


@router.post("/backups/{job_id}/cancel", response_model=BackupJobRead)
def cancel_backup(job_id: uuid.UUID, admin: CurrentAdmin = Depends(require_admin_write), db: Session = Depends(get_db)) -> BackupJobRead:
    _limit(admin, "cancel")
    job = db.get(BackupJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Auftrag nicht gefunden")
    try:
        svc.cancel_job(db, job, actor_email=admin.email)
    except svc.BackupAdminError as exc:
        raise _error(exc) from None
    _audit(db, admin, "backup.cancel", job_id=job.id)
    return svc.job_read(db, job)


# --- Restore ----------------------------------------------------------------------------------


@router.get("/restores", response_model=list[RestoreJobRead])
def restore_jobs(limit: int = Query(25, ge=1, le=200), admin: CurrentAdmin = Depends(get_current_admin), db: Session = Depends(get_db)) -> list[RestoreJobRead]:
    rows = db.scalars(select(BackupRestoreJob).order_by(BackupRestoreJob.created_at.desc()).limit(limit)).all()
    items = [svc.restore_read(db, row, with_events=False) for row in rows]
    return [svc.redact_restore(item) for item in items] if _support(admin) else items


@router.post("/restores/preview", response_model=RestorePreviewRead)
def restore_preview(payload: RestorePreviewRequest, admin: CurrentAdmin = Depends(require_admin_write), db: Session = Depends(get_db)) -> RestorePreviewRead:
    _limit(admin, "preview", 30)
    try:
        return svc.preview(db, payload)
    except svc.BackupAdminError as exc:
        raise _error(exc) from None


@router.post("/restores", response_model=RestoreJobRead, status_code=status.HTTP_202_ACCEPTED)
def create_restore(
    payload: RestoreCreate,
    admin: CurrentAdmin = Depends(require_admin_write),
    db: Session = Depends(get_db),
    proof: StepUpProof = Depends(step_up_proof("backup-restore")),
) -> RestoreJobRead:
    _limit(admin, "restore", 5)
    # Wiederholung derselben Anfrage (z. B. nach Netzwerkfehler): laufenden Auftrag zurückgeben,
    # es wird nichts Neues ausgelöst - die Passkey-Bestätigung ist dann bereits verbraucht.
    existing = svc.find_existing_restore(db, request=payload, actor_email=admin.email)
    if existing is not None:
        return svc.restore_read(db, existing)
    try:
        # Fachliche Prüfung (Blocker, Bestätigungsphrase) VOR dem Passkey: ein Tippfehler verbraucht
        # keine Bestätigung.
        plan = svc.validate_restore(db, payload)
        # Frische Passkey-Bestätigung - unabhängig davon, wie lange die Sitzung schon besteht.
        # Bestätigung gilt nur für genau diese Anfrage (Methode, Pfad, Body-Hash - Review L7).
        proof.verify(db, admin.admin_id)
        job, created = svc.create_restore(db, request=payload, actor_email=admin.email, plan=plan)
    except svc.BackupAdminError as exc:
        _audit(db, admin, "backup.restore.rejected", reason=exc.code, kind=payload.kind, backup_set_id=payload.backup_set_id,
               target_id=payload.target_id)
        raise _error(exc) from None
    if created:
        _audit(db, admin, "backup.restore.create", restore_job_id=job.id, kind=job.kind, backup_set_id=job.backup_set_id,
               target_id=job.target_id, archive=job.archive_name, options=svc._sanitize_options(job.options))
        _restore_alert(db, admin, job, backup_set_id=payload.backup_set_id, source_tenant_id=payload.source_tenant_id,
                       new_name=payload.new_name)
    return svc.restore_read(db, job)


def _restore_alert(db: Session, admin: CurrentAdmin, job: BackupRestoreJob, *, backup_set_id: uuid.UUID,
                   source_tenant_id: int | None, new_name: str | None) -> None:
    """Admin-Alarm für einen neu angelegten Restore. Organisation einer Mandantenkopie aus dem
    Inventar des Sicherungspunkts (Name + public_id zum Zeitpunkt der Sicherung)."""
    if job.kind == "full":
        admin_action_alert.alert(db, "restore_full", actor=admin)
        return
    tenant = None
    backup_set = db.get(BackupSet, backup_set_id)
    for entry in (backup_set.tenants or []) if backup_set is not None else []:
        if entry.get("id") == source_tenant_id and entry.get("public_id"):
            try:
                public_id = uuid.UUID(str(entry["public_id"]))
            except ValueError:
                break  # Inventar unerwartet: Alarm ohne Organisation statt mit ungeprüftem Text
            tenant = admin_action_alert.TenantRef(name=str(entry.get("name") or ""), public_id=public_id)
            break
    admin_action_alert.alert(db, "restore_tenant", actor=admin, tenant=tenant, new_name=new_name)


@router.get("/restores/{restore_id}", response_model=RestoreJobRead)
def restore_job(restore_id: uuid.UUID, admin: CurrentAdmin = Depends(get_current_admin), db: Session = Depends(get_db)) -> RestoreJobRead:
    job = db.get(BackupRestoreJob, restore_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Wiederherstellung nicht gefunden")
    result = svc.restore_read(db, job)
    return svc.redact_restore(result) if _support(admin) else result


@router.post("/restores/{restore_id}/cancel", response_model=RestoreJobRead)
def cancel_restore(restore_id: uuid.UUID, admin: CurrentAdmin = Depends(require_admin_write), db: Session = Depends(get_db)) -> RestoreJobRead:
    _limit(admin, "cancel")
    job = db.get(BackupRestoreJob, restore_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Wiederherstellung nicht gefunden")
    try:
        svc.cancel_restore(db, job, actor_email=admin.email)
    except svc.BackupAdminError as exc:
        raise _error(exc) from None
    _audit(db, admin, "backup.restore.cancel", restore_job_id=job.id)
    return svc.restore_read(db, job)
