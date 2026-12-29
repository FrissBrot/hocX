"""Plattform-Admin: Vier-Augen-Anträge (hocX 1.20, RBAC Phase 1 Paket RB3, Register TM-05).

Liste offener und entschiedener Anträge, Freigabe (anderer Owner, eigener Passkey), Ablehnung und
Rückzug des eigenen Antrags. Angelegt werden Anträge nicht hier, sondern beim Auslösen der Aktion
selbst (``core/admin_step_up.py`` -> ``services/admin_approval_service.enforce``). Rechte aus dem
Katalog (``platform.approvals.read``/``.decide``, nur Owner).
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner, require_admin_write
from app.core.admin_step_up import require_step_up
from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.services import admin_approval_service as service

router = APIRouter(dependencies=[Depends(get_current_admin)])

_STATUS = {"not_found": 404, "not_pending": 409, "expired": 409, "self": 403, "not_own": 403}


class ApprovalAdminRef(BaseModel):
    id: uuid.UUID | None = None
    name: str | None = None


class ApprovalRead(BaseModel):
    id: uuid.UUID
    code: str
    group: str
    status: str
    method: str
    path: str
    requested_by: ApprovalAdminRef
    requested_at: datetime
    expires_at: datetime
    decided_by: ApprovalAdminRef | None = None
    decided_via: str | None = None
    decided_at: datetime | None = None
    approved_until: datetime | None = None
    executed_at: datetime | None = None
    note: str | None = None
    # geheimnisfreie Zusammenfassung der Anfrage (Felder, Organisation, Zielkonto)
    summary: dict = Field(default_factory=dict)
    # mindestens zwei aktive Owner: Freigabe im Panel möglich (sonst nur admin_cli approve)
    second_owner: bool = False
    own: bool = False


class ApprovalDecision(BaseModel):
    note: str | None = Field(default=None, max_length=500)


def _error(exc: service.ApprovalError) -> HTTPException:
    return HTTPException(status_code=_STATUS.get(exc.code, 409), detail={"code": f"approval_{exc.code}", "message": str(exc)})


def _read(row: dict, admin: CurrentAdmin) -> ApprovalRead:
    item = ApprovalRead.model_validate(row)
    return item.model_copy(update={"own": item.requested_by.id == admin.admin_public_id})


@router.get("/approvals", response_model=list[ApprovalRead])
def list_approvals(db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    return [_read(row, admin) for row in service.list_recent(db)]


def _one(db: Session, approval_id: uuid.UUID, admin: CurrentAdmin) -> ApprovalRead:
    rows = [row for row in service.list_recent(db, limit=500) if row["id"] == approval_id]
    if not rows:
        raise HTTPException(status_code=404, detail="Approval not found")
    return _read(rows[0], admin)


@router.post("/approvals/{approval_id}/approve", dependencies=[Depends(require_step_up("approval-decide"))], response_model=ApprovalRead)
def approve(approval_id: uuid.UUID, body: ApprovalDecision, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    enforce_rate_limit(f"admin-approval-decide:{admin.admin_id}", limit=30, period_seconds=3600)
    try:
        service.decide_in_panel(db, approval_id, admin_id=admin.admin_id, approve=True, note=body.note)
    except service.ApprovalError as exc:
        # nichts geschrieben (der Ablauf eines verfallenen Antrags ist schon committet)
        raise _error(exc) from exc
    return _one(db, approval_id, admin)


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalRead)
def reject(approval_id: uuid.UUID, body: ApprovalDecision, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    enforce_rate_limit(f"admin-approval-decide:{admin.admin_id}", limit=30, period_seconds=3600)
    try:
        service.decide_in_panel(db, approval_id, admin_id=admin.admin_id, approve=False, note=body.note)
    except service.ApprovalError as exc:
        # nichts geschrieben (der Ablauf eines verfallenen Antrags ist schon committet)
        raise _error(exc) from exc
    return _one(db, approval_id, admin)


@router.post("/approvals/{approval_id}/cancel", response_model=ApprovalRead)
def cancel(approval_id: uuid.UUID, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    enforce_rate_limit(f"admin-approval-cancel:{admin.admin_id}", limit=30, period_seconds=3600)
    try:
        service.cancel(db, approval_id, admin_id=admin.admin_id)
    except service.ApprovalError as exc:
        # nichts geschrieben (der Ablauf eines verfallenen Antrags ist schon committet)
        raise _error(exc) from exc
    return _one(db, approval_id, admin)
