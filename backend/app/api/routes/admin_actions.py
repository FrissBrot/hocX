"""Plattform-Admin: Handaktionen (hocX 1.10, Plan Admin-Panel §6.1-6.5).

- Sammelaktionen: Plan ändern und Mitteilung an die Vereins-Admins für mehrere Mandanten,
  Forderungen als bezahlt/erlassen markieren. Immer zuerst eine Vorschau (ohne Step-up), die
  Ausführung braucht eine Passkey-Bestätigung für die ganze Aktion, höchstens 100 IDs, ein
  Audit-Eintrag je Mandant bzw. Forderung.
- Interne Notizen je Mandant (lesen jeder Admin, schreiben Owner; Notiztext nie im Audit).
- Fehlergruppen: Status offen/erledigt/ignoriert.
- Betrieb: Job jetzt ausführen (Step-up), fehlgeschlagene E-Mail erneut senden, Mahnung senden.
- Domains: Details, «Jetzt prüfen» (eine Domain sofort, alle über den Prüf-Job).

Jede schreibende Aktion: Owner (require_admin_write bzw. Step-up), Rate-Limit, Audit.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core import job_triggers
from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner, require_admin_write
from app.core.admin_step_up import require_step_up
from app.core.db import get_db
from app.core.job_registry import JOBS_BY_NAME
from app.core.rate_limit import enforce_rate_limit
from app.models import Notification, Plan, Tenant, TenantCharge, TenantDomain
from app.notifications import log as notification_log
from app.notifications import platform as platform_notices
from app.schemas.admin import AdminDomainDetail, SystemErrorGroupUpdate, SystemErrorLogGroup
from app.schemas.admin_actions import (
    BulkAnnouncementPreview,
    BulkAnnouncementRequest,
    BulkAnnouncementResult,
    BulkChargeRequest,
    BulkResult,
    BulkSubscriptionPreview,
    BulkSubscriptionRequest,
    ChargeReminderPreview,
    ChargeReminderResult,
    TenantAdminNoteRead,
    TenantAdminNoteWrite,
)
from app.services import admin_bulk_service, public_id_service, tenant_admin_note_service
from app.services.admin_domain_service import domain_detail
from app.services.admin_error_log_service import AdminErrorLogService
from app.services.audit_service import AuditService
from app.services.cashflow_service import due_on, today_local

router = APIRouter(dependencies=[Depends(get_current_admin)])
audit = AuditService()
error_log_service = AdminErrorLogService()

HOUR = 60 * 60
DAY = 24 * HOUR
# Mahnstufen: höchstens drei, frühestens 7 Tage nach der vorherigen
MAX_REMINDER_LEVEL = 3
REMINDER_MIN_GAP = timedelta(days=7)


def _tenant_internal_id(db: Session, tenant_id: uuid.UUID) -> int:
    internal_id = public_id_service.resolve_internal_id(db, Tenant, tenant_id)  # nosemgrep: public-id-lookup-without-tenant -- Plattform-Admin, mandantenübergreifend by design (wie admin._resolve_tenant_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return internal_id


def _note_read(db: Session, tenant_id: int, note_id: uuid.UUID) -> TenantAdminNoteRead:
    return next(note for note in tenant_admin_note_service.list_notes(db, tenant_id) if note.id == note_id)


# ── Interne Notizen je Mandant ──────────────────────────────────────────────────────────────


@router.get("/tenants/{tenant_id}/notes", response_model=list[TenantAdminNoteRead])
def list_tenant_notes(tenant_id: uuid.UUID, db: Session = Depends(get_db)):
    return tenant_admin_note_service.list_notes(db, _tenant_internal_id(db, tenant_id))


@router.post("/tenants/{tenant_id}/notes", response_model=TenantAdminNoteRead, status_code=201)
def create_tenant_note(
    tenant_id: uuid.UUID, payload: TenantAdminNoteWrite, db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    enforce_rate_limit(f"admin-tenant-note:{current_admin.admin_id}", limit=60, period_seconds=HOUR)
    internal_id = _tenant_internal_id(db, tenant_id)
    try:
        note = tenant_admin_note_service.create_note(db, internal_id, payload.body, admin_id=current_admin.admin_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Ohne Notiztext (kann Personen nennen), nur dass es eine Notiz gibt
    audit.log(db, action="admin.tenant_note_created", actor_email=current_admin.email, tenant_id=internal_id,
              entity_type="tenant_admin_note", entity_id=note.id, commit=False)
    db.commit()
    return _note_read(db, internal_id, note.public_id)


@router.patch("/tenants/{tenant_id}/notes/{note_id}", response_model=TenantAdminNoteRead)
def update_tenant_note(
    tenant_id: uuid.UUID, note_id: uuid.UUID, payload: TenantAdminNoteWrite, db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    enforce_rate_limit(f"admin-tenant-note:{current_admin.admin_id}", limit=60, period_seconds=HOUR)
    internal_id = _tenant_internal_id(db, tenant_id)
    note = tenant_admin_note_service.update_note(db, internal_id, note_id, payload.body, admin_id=current_admin.admin_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")
    audit.log(db, action="admin.tenant_note_updated", actor_email=current_admin.email, tenant_id=internal_id,
              entity_type="tenant_admin_note", entity_id=note.id, commit=False)
    db.commit()
    return _note_read(db, internal_id, note.public_id)


@router.delete("/tenants/{tenant_id}/notes/{note_id}", status_code=204)
def delete_tenant_note(
    tenant_id: uuid.UUID, note_id: uuid.UUID, db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    enforce_rate_limit(f"admin-tenant-note:{current_admin.admin_id}", limit=60, period_seconds=HOUR)
    internal_id = _tenant_internal_id(db, tenant_id)
    note = tenant_admin_note_service.delete_note(db, internal_id, note_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")
    audit.log(db, action="admin.tenant_note_deleted", actor_email=current_admin.email, tenant_id=internal_id,
              entity_type="tenant_admin_note", entity_id=note.id, commit=False)
    db.commit()
    return Response(status_code=204)


# ── Sammelaktionen: Mandanten ────────────────────────────────────────────────────────────────


def _plan(db: Session, code: str) -> Plan:
    plan = db.get(Plan, code)
    if plan is None:
        raise HTTPException(status_code=400, detail="Plan existiert nicht")
    return plan


@router.post("/tenants/bulk/subscription/preview", response_model=BulkSubscriptionPreview)
def preview_bulk_subscription(
    payload: BulkSubscriptionRequest, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    enforce_rate_limit(f"admin-bulk-preview:{current_admin.admin_id}", limit=60, period_seconds=HOUR)
    return admin_bulk_service.subscription_preview(db, admin_bulk_service.resolve_tenants(db, payload.tenant_ids), _plan(db, payload.plan_code))


@router.post("/tenants/bulk/subscription", dependencies=[Depends(require_step_up("tenant-bulk"))], response_model=BulkResult)
def apply_bulk_subscription(
    payload: BulkSubscriptionRequest, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_write),
):
    enforce_rate_limit(f"admin-bulk-subscription:{current_admin.admin_id}", limit=10, period_seconds=HOUR)
    plan = _plan(db, payload.plan_code)
    items = []
    for resolved in admin_bulk_service.resolve_tenants(db, payload.tenant_ids):
        before = resolved.tenant.plan_code if resolved.tenant else None
        item = admin_bulk_service.apply_subscription(db, resolved, plan.code, admin_id=current_admin.admin_id)
        items.append(item)
        if item.outcome == "ok" and resolved.tenant is not None:
            audit.log(
                db, action="admin.tenant_subscription_updated", actor_email=current_admin.email, tenant_id=resolved.tenant.id,
                entity_type="tenant", entity_id=resolved.tenant.id, details={"plan_code": plan.code, "previous_plan_code": before, "bulk": True},
            )
    return BulkResult(items=items, succeeded=sum(item.outcome == "ok" for item in items), failed=sum(item.outcome in ("error", "not_found") for item in items))


@router.post("/tenants/bulk/announcement/preview", response_model=BulkAnnouncementPreview)
def preview_bulk_announcement(
    payload: BulkAnnouncementRequest, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    enforce_rate_limit(f"admin-bulk-preview:{current_admin.admin_id}", limit=60, period_seconds=HOUR)
    return admin_bulk_service.announcement_preview(db, admin_bulk_service.resolve_tenants(db, payload.tenant_ids), payload.subject, payload.message)


@router.post("/tenants/bulk/announcement", dependencies=[Depends(require_step_up("tenant-bulk"))], response_model=BulkAnnouncementResult)
def send_bulk_announcement(
    payload: BulkAnnouncementRequest, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_write),
):
    tenants = admin_bulk_service.resolve_tenants(db, payload.tenant_ids)
    managers = platform_notices.managers_for(db, [resolved.tenant.id for resolved in tenants if resolved.tenant is not None])
    total = sum(len(ids) for ids in managers.values())
    if total > admin_bulk_service.MAX_ANNOUNCEMENT_RECIPIENTS:
        raise HTTPException(status_code=400, detail={"code": "too_many_recipients", "message": "Zu viele Empfänger für eine Mitteilung", "max": admin_bulk_service.MAX_ANNOUNCEMENT_RECIPIENTS})
    # Massen-E-Mail: wenige Mitteilungen je Tag (Zähler erst nach der Prüfung der Obergrenze)
    enforce_rate_limit(f"admin-bulk-announcement:{current_admin.admin_id}", limit=5, period_seconds=DAY)
    announcement_id = str(uuid.uuid4())
    items = []
    recipients = 0
    for resolved in tenants:
        recipient_ids = managers.get(resolved.tenant.id, []) if resolved.tenant else []
        item, created = admin_bulk_service.apply_announcement(
            db, resolved, recipient_ids, subject=payload.subject, message=payload.message, announcement_id=announcement_id,
            admin_id=current_admin.admin_id,
        )
        items.append(item)
        recipients += created
        if item.outcome == "ok" and resolved.tenant is not None:
            # Ohne Betreff und Text, nur Kennung und Zahl
            audit.log(
                db, action="admin.tenant_announcement_sent", actor_email=current_admin.email, tenant_id=resolved.tenant.id,
                entity_type="tenant", entity_id=resolved.tenant.id, details={"announcement_id": announcement_id, "recipients": created},
            )
    return BulkAnnouncementResult(
        items=items, succeeded=sum(item.outcome == "ok" for item in items),
        failed=sum(item.outcome in ("error", "not_found") for item in items), recipients=recipients,
    )


# ── Sammelaktion und Mahnung: Forderungen ────────────────────────────────────────────────────


@router.post("/cashflow/charges/bulk", dependencies=[Depends(require_step_up("charge-bulk"))], response_model=BulkResult)
def bulk_update_charges(
    payload: BulkChargeRequest, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_write),
):
    enforce_rate_limit(f"admin-bulk-charges:{current_admin.admin_id}", limit=20, period_seconds=HOUR)
    items = []
    for charge_id in dict.fromkeys(payload.charge_ids):
        item, charge = admin_bulk_service.apply_charge_status(db, charge_id, payload.status, payload.paid_on, admin_id=current_admin.admin_id)
        items.append(item)
        if item.outcome == "ok" and charge is not None:
            audit.log(
                db, action="admin.cashflow_charge_updated", actor_email=current_admin.email, tenant_id=charge.tenant_id,
                entity_type="tenant_charge", details={"charge_id": str(charge_id), "status": charge.status, "paid_on": charge.paid_on.isoformat() if charge.paid_on else None, "bulk": True},
            )
    return BulkResult(items=items, succeeded=sum(item.outcome == "ok" for item in items), failed=sum(item.outcome in ("error", "not_found") for item in items))


def _reminder_target(db: Session, charge_id: uuid.UUID) -> tuple[TenantCharge, Tenant, list[int], int]:
    """Forderung, Mandant, Empfänger und nächste Stufe - oder ein kuratierter Fehler."""
    charge = db.get(TenantCharge, charge_id)
    if charge is None:
        raise HTTPException(status_code=404, detail="Forderung nicht gefunden")
    tenant = db.get(Tenant, charge.tenant_id) if charge.tenant_id is not None else None
    if tenant is None:
        raise HTTPException(status_code=409, detail={"code": "tenant_gone", "message": "Der Mandant existiert nicht mehr"})
    if charge.status != "open" or due_on(charge.period_start) >= today_local():
        raise HTTPException(status_code=409, detail={"code": "not_overdue", "message": "Nur überfällige, offene Forderungen können gemahnt werden"})
    if charge.reminder_level >= MAX_REMINDER_LEVEL:
        raise HTTPException(status_code=409, detail={"code": "max_level", "message": "Die letzte Mahnstufe ist erreicht"})
    if charge.reminder_sent_at is not None and datetime.now(timezone.utc) - charge.reminder_sent_at < REMINDER_MIN_GAP:
        raise HTTPException(status_code=409, detail={"code": "too_soon", "message": "Die letzte Mahnung ist weniger als 7 Tage her"})
    recipients = platform_notices.managers_for(db, [tenant.id]).get(tenant.id, [])
    return charge, tenant, recipients, charge.reminder_level + 1


@router.post("/cashflow/charges/{charge_id}/reminder/preview", response_model=ChargeReminderPreview)
def preview_charge_reminder(charge_id: uuid.UUID, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_owner)):
    charge, tenant, recipients, level = _reminder_target(db, charge_id)
    return ChargeReminderPreview(
        charge_id=charge.id, tenant_name=tenant.name, level=level, recipients=len(recipients), amount_rp=charge.amount_rp,
        due_on=due_on(charge.period_start), last_reminder_at=charge.reminder_sent_at,
    )


@router.post("/cashflow/charges/{charge_id}/reminder", response_model=ChargeReminderResult)
def send_charge_reminder(charge_id: uuid.UUID, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_write)):
    enforce_rate_limit(f"admin-charge-reminder:{current_admin.admin_id}", limit=30, period_seconds=HOUR)
    charge, tenant, recipients, level = _reminder_target(db, charge_id)
    if not recipients:
        raise HTTPException(status_code=409, detail={"code": "no_recipients", "message": "Der Mandant hat keine Admins mit E-Mail-Versand"})
    try:
        created = platform_notices.publish_charge_reminder(db, tenant_id=tenant.id, recipient_ids=recipients, charge_id=str(charge.id), level=level)
        charge.reminder_level = level
        charge.reminder_sent_at = datetime.now(timezone.utc)
        audit.log(
            db, action="admin.cashflow_charge_reminder_sent", actor_email=current_admin.email, tenant_id=tenant.id,
            entity_type="tenant_charge", details={"charge_id": str(charge.id), "level": level, "recipients": created}, commit=False,
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail="Mahnung konnte nicht vorgemerkt werden") from exc
    return ChargeReminderResult(charge_id=charge.id, level=level, recipients=created)


# ── Fehlergruppen ─────────────────────────────────────────────────────────────────────────


@router.patch("/error-logs/groups/{fingerprint}", response_model=SystemErrorLogGroup)
def update_error_group(
    payload: SystemErrorGroupUpdate,
    fingerprint: str = Path(pattern=r"^[0-9a-f]{32}$"),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    enforce_rate_limit(f"admin-error-group:{current_admin.admin_id}", limit=120, period_seconds=HOUR)
    group = error_log_service.set_group_status(db, fingerprint, status=payload.status, note=payload.note, admin_id=current_admin.admin_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Error group not found")
    audit.log(
        db, action="admin.error_group_status_changed", actor_email=current_admin.email, entity_type="system_error_group",
        details={"fingerprint": fingerprint, "status": payload.status, "note": payload.note is not None}, commit=False,
    )
    db.commit()
    return SystemErrorLogGroup(
        error_type=group.error_type, route=group.route, count=0, tenants=0, first_at=group.first_seen, last_at=group.last_seen,
        fingerprint=group.fingerprint, status=group.status, status_changed_at=group.status_changed_at,
        status_changed_by=current_admin.email, regressed_at=group.regressed_at, note=group.note,
    )


# ── Betrieb: Job ausführen, E-Mail erneut senden ─────────────────────────────────────────────


@router.post("/jobs/{job_name}/run", dependencies=[Depends(require_step_up("job-run"))], status_code=202)
def run_job_now(
    job_name: str = Path(pattern=r"^[a-z0-9_]{1,64}$"),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    definition = JOBS_BY_NAME.get(job_name)
    if definition is None or not definition.manual:
        raise HTTPException(status_code=404, detail={"code": "job_not_manual", "message": "Dieser Job kann nicht von Hand gestartet werden"})
    enforce_rate_limit(f"admin-job-run:{current_admin.admin_id}", limit=20, period_seconds=HOUR)
    if not job_triggers.request_run(db, job_name, admin_id=current_admin.admin_id):
        raise HTTPException(status_code=409, detail={"code": "already_requested", "message": "Der Job ist bereits angefordert"})
    audit.log(db, action="admin.job_run_requested", actor_email=current_admin.email, entity_type="job", details={"job": job_name}, commit=False)
    db.commit()
    return {"job": job_name, "requested": True}


@router.post("/notifications/log/{notification_id}/retry", status_code=202)
def retry_notification(notification_id: uuid.UUID, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_write)):
    enforce_rate_limit(f"admin-notification-retry:{current_admin.admin_id}", limit=30, period_seconds=10 * 60)
    notification = public_id_service.get_by_public_id(db, Notification, notification_id)  # nosemgrep: public-id-lookup-without-tenant -- Plattform-Admin: Versandprotokoll aller Mandanten (wie /notifications/log)
    if notification is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    if not notification_log.retry(db, notification):
        raise HTTPException(status_code=409, detail={"code": "not_failed", "message": "Nur fehlgeschlagene E-Mails können erneut gesendet werden"})
    audit.log(
        db, action="admin.notification_retry", actor_email=current_admin.email, tenant_id=notification.tenant_id,
        entity_type="notification", entity_id=notification.id, details={"kind": notification.kind}, commit=False,
    )
    db.commit()
    return {"status": "pending"}


# ── Domains ───────────────────────────────────────────────────────────────────────────────


def _domain(db: Session, domain_id: uuid.UUID) -> tuple[TenantDomain, Tenant]:
    domain = public_id_service.get_by_public_id(db, TenantDomain, domain_id)  # nosemgrep: public-id-lookup-without-tenant -- Plattform-Admin, mandantenübergreifende Domain-Übersicht
    tenant = db.get(Tenant, domain.tenant_id) if domain is not None else None
    if domain is None or tenant is None:
        raise HTTPException(status_code=404, detail="Domain not found")
    return domain, tenant


@router.get("/domains/{domain_id}", response_model=AdminDomainDetail)
def get_domain(domain_id: uuid.UUID, db: Session = Depends(get_db)):
    return domain_detail(*_domain(db, domain_id))


def _check_one(domain_id: int) -> bool:
    """Eine Domain prüfen (DNS + TLS-Handshake, eigene Session, im Threadpool). False: die Domain
    gibt es nicht (mehr) - auch wenn der Verein sie während DNS/TLS entfernt oder ersetzt hat
    (StaleDataError beim Speichern; wie der Prüf-Job, domain_health_check_service)."""
    from sqlalchemy.orm.exc import StaleDataError

    from app.core.db import system_session
    from app.services import domain_health_check_service

    # Eigene Session im Threadpool: Plattform-Admin arbeitet mandantenübergreifend (M8)
    with system_session("admin:domain_check") as db:
        row = db.get(TenantDomain, domain_id)
        if row is None:
            return False
        domain_health_check_service.check_domain(row, booked=domain_health_check_service.is_booked(db, domain_id))
        try:
            db.commit()
        except StaleDataError:
            db.rollback()
            return False
    return True


@router.post("/domains/{domain_id}/check", response_model=AdminDomainDetail)
def check_domain_now(domain_id: uuid.UUID, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_write)):
    """Eine Domain sofort prüfen (DNS + TLS-Handshake, höchstens einige Sekunden). Gedrosselt je
    Admin und je Domain; kein ACME-Vorgang (Traefik), nur ein Handshake."""
    enforce_rate_limit(f"admin-domain-check:{current_admin.admin_id}", limit=30, period_seconds=10 * 60)
    domain, tenant = _domain(db, domain_id)
    enforce_rate_limit(f"admin-domain-check-domain:{domain.id}", limit=2, period_seconds=60)
    internal_id = domain.id
    try:
        found = _check_one(internal_id)
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail="Domain konnte nicht geprüft werden") from exc
    if not found:
        raise HTTPException(status_code=404, detail="Domain not found")
    audit.log(db, action="admin.domain_checked", actor_email=current_admin.email, tenant_id=tenant.id,
              entity_type="tenant_domain", entity_id=internal_id, details={"domain": domain.domain})
    db.expire_all()
    return domain_detail(*_domain(db, domain_id))


@router.post("/domains/check", status_code=202)
def check_all_domains(db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_write)):
    """Alle Domains prüfen: stösst den Prüf-Job an (kein Netzverkehr im Web-Prozess)."""
    enforce_rate_limit(f"admin-domain-check-all:{current_admin.admin_id}", limit=6, period_seconds=HOUR)
    requested = job_triggers.request_run(db, "domain_health_check", admin_id=current_admin.admin_id)
    if requested:
        audit.log(db, action="admin.job_run_requested", actor_email=current_admin.email, entity_type="job",
                  details={"job": "domain_health_check"}, commit=False)
    db.commit()
    return {"job": "domain_health_check", "requested": requested}
