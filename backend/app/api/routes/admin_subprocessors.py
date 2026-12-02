"""Plattform-Admin: Liste der Unterauftragsbearbeiter pflegen (Privacy-Audit 2026-11-28, LEG-004).

Die Einträge erscheinen unverändert auf der öffentlichen Seite «Unterauftragsbearbeiter»
(GET /api/public/subprocessors) - keine Personendaten, keine internen Angaben eintragen. Ändern:
owner mit Passkey (Zweck platform-settings), Audit-Eintrag. Die Vereine werden nicht automatisch
benachrichtigt: «Vereine informieren» (POST /subprocessors/notify) löst die Mitteilung an die
Vereins-Admins ausdrücklich aus - optional mit Datum des Wechsels und kurzem Text, mit Vorschau
des Empfängerkreises und der Änderungen seit der letzten Mitteilung, Audit-Eintrag und Rate-Limit
(app/notifications/platform.py). Jede Mitteilung hält eine Momentaufnahme der Liste fest
(``subprocessor_notice``, 1.11), daraus entsteht die Änderungsliste in Popup und Mail.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner
from app.core.admin_step_up import require_step_up
from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.models.legal_entities import Subprocessor
from app.notifications import platform as platform_notices
from app.services import subprocessor_service
from app.services.audit_service import AuditService

router = APIRouter(dependencies=[Depends(get_current_admin)])
audit = AuditService()

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
SortOrder = Annotated[int, Field(ge=0, le=100_000)]


class SubprocessorRead(BaseModel):
    id: uuid.UUID
    name: str
    purpose: str
    country: str
    data_categories: str
    sort_order: int
    updated_at: datetime


class SubprocessorListRead(BaseModel):
    items: list[SubprocessorRead]
    changed_at: datetime | None
    # Letzte ausdrückliche Information der Vereine; notice_pending: seither geändert (oder nie informiert)
    notified_at: datetime | None
    notice_pending: bool


class SubprocessorChangeRead(BaseModel):
    status: Literal["new", "changed", "removed"]
    name: str
    purpose: str
    country: str
    data_categories: str
    # Bei geändertem Namen der bisherige (sonst None)
    previous_name: str | None = None


class SubprocessorNoticePreview(BaseModel):
    tenants: int
    recipients: int
    notice_pending: bool
    changed_at: datetime | None
    notified_at: datetime | None
    # Was die Mitteilung jetzt als Änderung mitteilen würde (1.11, auch für die Popup-Vorschau)
    changes: list[SubprocessorChangeRead] = []
    # snapshot | timestamps (entfallene vor 1.11 nicht bekannt) | initial (noch nie informiert)
    changes_basis: str = "snapshot"


class SubprocessorNotice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Datum des Wechsels (für die Ankündigung vorab), optional
    effective_date: date | None = None
    message: Annotated[str, StringConstraints(strip_whitespace=True, max_length=platform_notices.MESSAGE_MAX)] | None = None


class SubprocessorNoticeResult(SubprocessorListRead):
    tenants: int
    recipients: int


# Höchstens so viele Informationen je Stunde, plattformweit: jede geht an alle Vereins-Admins
NOTICE_LIMIT_PER_HOUR = 3


class SubprocessorCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    purpose: LongText
    country: Name
    data_categories: LongText
    sort_order: SortOrder = 0


class SubprocessorUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    purpose: LongText | None = None
    country: Name | None = None
    data_categories: LongText | None = None
    sort_order: SortOrder | None = None


def _read(row: Subprocessor) -> SubprocessorRead:
    return SubprocessorRead(
        id=row.public_id, name=row.name, purpose=row.purpose, country=row.country, data_categories=row.data_categories,
        sort_order=row.sort_order, updated_at=row.updated_at,
    )


def _list(db: Session) -> SubprocessorListRead:
    state = subprocessor_service.state(db)
    return SubprocessorListRead(
        items=[_read(row) for row in subprocessor_service.list_entries(db)],
        changed_at=state.changed_at if state else None, notified_at=state.notified_at if state else None,
        notice_pending=subprocessor_service.notice_pending(db),
    )


def _get_or_404(db: Session, entry_id: uuid.UUID) -> Subprocessor:
    row = subprocessor_service.get_entry(db, entry_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    return row


def _changed(db: Session, admin: CurrentAdmin, action: str, row_id: int, name: str) -> None:
    """Audit in derselben Transaktion wie die Änderung. Keine automatische Mail: die Information
    der Vereine löst der Betreiber ausdrücklich aus (notify_subprocessors)."""
    audit.log(db, action=action, actor_email=admin.email, entity_type="subprocessor", entity_id=row_id, details={"name": name})
    db.commit()


@router.get("/subprocessors", response_model=SubprocessorListRead)
def list_subprocessors(db: Session = Depends(get_db)):
    return _list(db)


@router.post("/subprocessors", status_code=201, response_model=SubprocessorListRead, dependencies=[Depends(require_step_up("platform-settings"))])
def create_subprocessor(payload: SubprocessorCreate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    try:
        row = subprocessor_service.create_entry(db, **payload.model_dump())
    except subprocessor_service.SubprocessorError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    _changed(db, admin, "admin.subprocessor_created", row.id, row.name)
    return _list(db)


@router.patch("/subprocessors/{entry_id}", response_model=SubprocessorListRead, dependencies=[Depends(require_step_up("platform-settings"))])
def update_subprocessor(
    entry_id: uuid.UUID, payload: SubprocessorUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner),
):
    row = _get_or_404(db, entry_id)
    # Nur eine echte Änderung zählt (Stand der Liste, Audit, ausstehende Information)
    if subprocessor_service.update_entry(db, row, **payload.model_dump(exclude_none=True)):
        _changed(db, admin, "admin.subprocessor_updated", row.id, row.name)
    return _list(db)


@router.delete("/subprocessors/{entry_id}", response_model=SubprocessorListRead, dependencies=[Depends(require_step_up("platform-settings"))])
def delete_subprocessor(entry_id: uuid.UUID, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    row = _get_or_404(db, entry_id)
    row_id, name = row.id, row.name
    subprocessor_service.delete_entry(db, row)
    _changed(db, admin, "admin.subprocessor_deleted", row_id, name)
    return _list(db)


@router.get("/subprocessors/notify-preview", response_model=SubprocessorNoticePreview, dependencies=[Depends(require_admin_owner)])
def preview_subprocessor_notice(db: Session = Depends(get_db)):
    """Empfängerkreis vor dem Versand: Zahl der Vereine und der Konten mit settings.manage (keine Namen)."""
    state = subprocessor_service.state(db)
    pending = subprocessor_service.pending_changes(db)
    return SubprocessorNoticePreview(
        **platform_notices.recipient_preview(db), notice_pending=subprocessor_service.notice_pending(db),
        changed_at=state.changed_at if state else None, notified_at=state.notified_at if state else None,
        changes=[SubprocessorChangeRead(**change) for change in subprocessor_service.public_changes(pending.changes)],
        changes_basis=pending.basis,
    )


@router.post("/subprocessors/notify", response_model=SubprocessorNoticeResult, dependencies=[Depends(require_step_up("platform-settings"))])
def notify_subprocessors(payload: SubprocessorNotice, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    """«Vereine informieren»: Mitteilung an die Vereins-Admins aller Vereine, dass sich die Liste der
    Unterauftragsbearbeiter ändert bzw. geändert hat. Bewusst auch ohne ausstehende Änderung möglich
    (Ankündigung VOR dem Eintrag), aber nie bei leerer Liste und höchstens dreimal je Stunde."""
    if subprocessor_service.count(db) == 0:
        raise HTTPException(status_code=422, detail="Die Liste ist leer. Trage zuerst die Unterauftragsbearbeiter ein.")
    enforce_rate_limit("admin-subprocessor-notice:platform", limit=NOTICE_LIMIT_PER_HOUR, period_seconds=3600)
    # Momentaufnahme + Änderungen seit der letzten Mitteilung festhalten (1.11): Popup und Mail
    # zeigen genau diesen Stand, auch wenn die Liste danach weiter geändert wird
    message = (payload.message or "").strip()[:platform_notices.MESSAGE_MAX] or None
    record = subprocessor_service.record_notice(db, admin_id=admin.admin_id, effective_date=payload.effective_date, message=message)
    result = platform_notices.notify_subprocessors_changed(
        db, effective_date=payload.effective_date, message=message, notice_id=str(record.public_id),
    )
    subprocessor_service.mark_notified(db, admin_id=admin.admin_id)
    # Der Text selbst steht nicht im Audit-Log (nur, ob einer mitging); er geht an die Empfänger
    audit.log(db, action="admin.subprocessor_notice_sent", actor_email=admin.email, entity_type="subprocessor",
              details={**result, "effective_date": payload.effective_date.isoformat() if payload.effective_date else None,
                       "with_message": bool(message), "notice_id": str(record.public_id),
                       "changes": {status: sum(1 for change in record.changes if change["status"] == status) for status in ("new", "changed", "removed")}})
    db.commit()
    return SubprocessorNoticeResult(**_list(db).model_dump(), **result)
