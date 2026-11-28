"""Plattform-Admin: Liste der Unterauftragsbearbeiter pflegen (Privacy-Audit 2026-11-28, LEG-004).

Die Einträge erscheinen unverändert auf der öffentlichen Seite «Unterauftragsbearbeiter»
(GET /api/public/subprocessors) - keine Personendaten, keine internen Angaben eintragen. Ändern:
owner mit Passkey (Zweck platform-settings), Audit-Eintrag; jede Änderung benachrichtigt die
Vereins-Admins (app/notifications/platform.py).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner
from app.core.admin_step_up import require_step_up
from app.core.db import get_db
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
    return SubprocessorListRead(items=[_read(row) for row in subprocessor_service.list_entries(db)], changed_at=subprocessor_service.changed_at(db))


def _get_or_404(db: Session, entry_id: uuid.UUID) -> Subprocessor:
    row = subprocessor_service.get_entry(db, entry_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    return row


def _changed(db: Session, admin: CurrentAdmin, action: str, row_id: int, name: str) -> None:
    """Audit und Benachrichtigung der Vereins-Admins in derselben Transaktion wie die Änderung."""
    notified = platform_notices.on_subprocessors_changed(db)
    audit.log(db, action=action, actor_email=admin.email, entity_type="subprocessor", entity_id=row_id,
              details={"name": name, "notifications": notified})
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
    # Nur eine echte Änderung zählt (und benachrichtigt die Vereine)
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
