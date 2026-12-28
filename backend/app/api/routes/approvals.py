"""Anfragen mit Entscheid (1.20 K12 FU3): «Zu entscheiden» und «Meine Anfragen» in «Meine Aufgaben».

* ``GET /approvals/to-decide`` - offene Anfragen, die ich entscheiden darf, plus (nur angezeigt, Entscheid E5 a) die
  bestehenden Freigaben der Fachmodule: Lieferantenrechnungen mit Vier-Augen und eingereichte Zeit meiner Projekte.
* ``GET /approvals/mine`` - eigene Anfragen; ``GET /approvals/{id}`` - Detail mit Verlauf (anfragende oder
  entscheidberechtigte Person, sonst 404 wie fremd).
* ``POST /approvals/{id}/decide`` (Recht der Art, bei Geld zweiter Faktor), ``/request-changes``, ``/withdraw``
  (nur die anfragende Person). Die Fachwirkung (z. B. Auslage buchen) läuft in derselben Transaktion.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.error_log import record_system_error
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_permission
from app.models import AppUser, ApprovalRequest, FinanceBook
from app.models.project_entities import Project
from app.models.supplier_invoice_entities import SupplierInvoice
from app.models.time_entities import TimeEntry
from app.schemas import approval as sch
from app.services import approval_kinds  # noqa: F401 - Arten registrieren
from app.services import approval_service as svc
from app.services import finance_confirm
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()
LIST_LIMIT = 200


def _names(db: Session, tenant_id: int, ids: set[int | None]) -> dict[int, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = db.execute(select(AppUser.id, AppUser.display_name).where(AppUser.id.in_(wanted), AppUser.tenant_id == tenant_id)).all()
    return {row.id: row.display_name or "" for row in rows}


def _days(since: datetime | None, now: datetime) -> int:
    return max(0, (now - since).days) if since else 0


def _error(exc: svc.ApprovalError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.code, "field": exc.field})


def _db_error(db: Session, user: CurrentUser, exc: SQLAlchemyError) -> HTTPException:
    """Erwartete Ablehnung der Datenbank (Trigger HX031: Zustand hat sich geändert) als 409; alles andere - auch HX032
    (Vier-Augen-Verstoss im Code) - ins Fehlerprotokoll und 500."""
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    if getattr(diag, "message_hint", None) == "HX031":
        return HTTPException(status_code=409, detail={"code": "conflict", "message": "conflict"})
    record_system_error(db, exc=exc, tenant_id=user.current_tenant_id, actor_user_id=user.user_id)
    return HTTPException(status_code=500, detail={"code": "internal", "message": "internal"})


def _read(db: Session, user: CurrentUser, request: ApprovalRequest, *, with_history: bool) -> sch.ApprovalRead:
    spec = svc.KINDS.get(request.kind)
    entries = svc.history(db, request) if with_history else []
    names = _names(db, request.tenant_id, {request.requested_by, request.decided_by, *(e.actor_user_id for e in entries)})
    return sch.ApprovalRead(
        id=request.public_id, kind=request.kind,
        subject_ref=spec.subject_ref(db, request) if spec is not None and spec.subject_ref is not None else None,
        revision=request.revision, status=request.status, title=request.title, amount_rappen=request.amount_rappen,
        currency=request.currency, requester_name=names.get(request.requested_by or 0) or request.requester_label,
        is_mine=user.user_id in (request.requested_by, request.requester_user_id), reason=request.reason,
        decided_by_name=names.get(request.decided_by or 0), decided_at=request.decided_at, submitted_at=request.submitted_at,
        created_at=request.created_at, can_decide=request.status == "open" and svc.can_decide(user, request),
        can_withdraw=user.user_id in (request.requested_by, request.requester_user_id) and request.status in ("open", "changes_requested"),
        step_up=bool(spec and spec.step_up_action),
        history=[sch.ApprovalEntryRead(action=e.action, revision=e.revision, actor_name=names.get(e.actor_user_id or 0), reason=e.reason,
                                       created_at=e.created_at) for e in entries],
    )


def _visible_or_404(db: Session, user: CurrentUser, approval_id: uuid.UUID) -> ApprovalRequest:
    request = svc.get(db, user.current_tenant_id, approval_id)
    if request is None or not (user.user_id in (request.requested_by, request.requester_user_id) or svc.can_decide(user, request)):
        raise HTTPException(status_code=404, detail="Approval not found")
    return request


# ── Bestehende Freigaben (nur anzeigen) ──────────────────────────────────────────────────────


def _supplier_rows(db: Session, user: CurrentUser, now: datetime) -> list[sch.ApprovalTask]:
    features = user.current_tenant_features
    if not user.can(P.FINANCES_MANAGE) or F.FINANCE not in features or F.BUSINESS_PARTNERS not in features:
        return []
    rows = db.scalars(
        select(SupplierInvoice).join(FinanceBook, FinanceBook.id == SupplierInvoice.book_id).where(
            SupplierInvoice.tenant_id == user.current_tenant_id, FinanceBook.tenant_id == user.current_tenant_id,
            FinanceBook.supplier_four_eyes.is_(True), SupplierInvoice.status.in_(("open", "partially_paid")),
            SupplierInvoice.approved_at.is_(None),
            SupplierInvoice.captured_by.is_distinct_from(user.user_id), SupplierInvoice.created_by.is_distinct_from(user.user_id),
        ).order_by(SupplierInvoice.captured_at, SupplierInvoice.id).limit(LIST_LIMIT)
    ).all()
    names = _names(db, user.current_tenant_id, {row.captured_by for row in rows})
    return [
        sch.ApprovalTask(
            source="supplier_invoice", id=str(row.public_id), kind="supplier_invoice", title=row.number or "",
            amount_rappen=int(row.total_rappen), currency=row.currency, requester_name=names.get(row.captured_by or 0),
            submitted_at=row.captured_at, waiting_days=_days(row.captured_at, now), href="/finances/supplier-invoices",
        )
        for row in rows
    ]


def _time_rows(db: Session, user: CurrentUser, now: datetime) -> list[sch.ApprovalTask]:
    from app.services import time_service

    if not user.can(P.TIME_APPROVE) or F.TIME_TRACKING not in user.current_tenant_features:
        return []
    access = time_service.access_for(db, user)
    rows = db.execute(
        select(TimeEntry, Project).join(Project, Project.id == TimeEntry.project_id).where(
            TimeEntry.tenant_id == user.current_tenant_id, Project.tenant_id == user.current_tenant_id, TimeEntry.status == "submitted",
            (Project.leader_user_id == user.user_id) | (Project.deputy_user_id == user.user_id),
        ).order_by(TimeEntry.submitted_at, TimeEntry.id).limit(2000)
    ).all()
    groups: dict[tuple, dict] = defaultdict(lambda: {"count": 0, "minutes": 0, "since": None})
    for entry, project in rows:
        if not time_service.abilities(access, entry, project).can_decide:
            continue  # eigene Zeit oder ohne Leitung: nicht hier
        group = groups[(entry.person_user_id, entry.person_name, project.public_id, project.title)]
        group["count"] += 1
        group["minutes"] += int(entry.rounded_minutes)
        if group["since"] is None or (entry.submitted_at and entry.submitted_at < group["since"]):
            group["since"] = entry.submitted_at
    return [
        sch.ApprovalTask(
            source="time", id=f"{project_id}:{person_id or 0}", kind="time", title=project_name, requester_name=person_name,
            submitted_at=data["since"], waiting_days=_days(data["since"], now), count=data["count"], minutes=data["minutes"],
            href="/time/approvals",
        )
        for (person_id, person_name, project_id, project_name), data in groups.items()
    ][:LIST_LIMIT]


# ── Routen ───────────────────────────────────────────────────────────────────────────────────


@router.get("/approvals/to-decide", response_model=sch.ApprovalTaskList)
def list_to_decide(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Alles, was auf meinen Entscheid wartet - älteste zuerst."""
    require_any_permission(user, *svc.decide_permissions(), P.FINANCES_MANAGE, P.TIME_APPROVE)
    now = datetime.now(UTC)
    requests = svc.to_decide(db, user, limit=LIST_LIMIT)
    names = _names(db, user.current_tenant_id, {r.requested_by for r in requests})
    items = [
        sch.ApprovalTask(
            source="approval", id=str(r.public_id), kind=r.kind, title=r.title, amount_rappen=r.amount_rappen, currency=r.currency,
            requester_name=names.get(r.requested_by or 0) or r.requester_label, submitted_at=r.submitted_at,
            waiting_days=_days(r.submitted_at, now),
        )
        for r in requests
    ]
    items += _supplier_rows(db, user, now) + _time_rows(db, user, now)
    items.sort(key=lambda item: item.submitted_at or now)
    return sch.ApprovalTaskList(items=items[:LIST_LIMIT], total=len(items))


@router.get("/approvals/mine", response_model=sch.ApprovalMineList)
def list_my_approvals(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene Anfragen (nur die eigene Person im eigenen Mandanten)."""
    return sch.ApprovalMineList(items=[_read(db, user, r, with_history=False) for r in svc.mine(db, user)])


@router.get("/approvals/{approval_id}", response_model=sch.ApprovalRead)
def get_approval(approval_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Detail mit Verlauf: nur für die anfragende Person und wer entscheiden darf (sonst 404 wie fremd)."""
    return _read(db, user, _visible_or_404(db, user, approval_id), with_history=True)


@router.post("/approvals/{approval_id}/decide", response_model=sch.ApprovalRead)
def decide_approval(
    approval_id: uuid.UUID, payload: sch.ApprovalDecision, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    request = _visible_or_404(db, user, approval_id)
    spec = svc.kind_of(request)
    require_permission(user, spec.decide_permission)
    if payload.approve and spec.step_up_action == "finance.expense_approve":
        # Entscheid E6 a: zweiter Faktor bei Geld (feste Kennung je Art, test_finance_step_up)
        finance_confirm.require_confirmation(user, "finance.expense_approve")
    elif payload.approve and spec.step_up_action:
        raise HTTPException(status_code=500, detail={"code": "step_up_unknown", "message": "step_up_unknown"})
    try:
        request = svc.decide(db, user, request, approve=payload.approve, reason=payload.reason, expected_revision=payload.revision,
                             subject_version=payload.subject_version)
        audit.log(db, action=f"approval.{request.status}", actor=user, entity_type="approval_request", entity_id=request.id,
                  details={"kind": request.kind, "revision": request.revision}, commit=False)
        db.commit()
    except svc.ApprovalError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    db.refresh(request)
    return _read(db, user, request, with_history=True)


@router.post("/approvals/{approval_id}/request-changes", response_model=sch.ApprovalRead)
def request_approval_changes(
    approval_id: uuid.UUID, payload: sch.ApprovalChangesRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    request = _visible_or_404(db, user, approval_id)
    require_permission(user, svc.kind_of(request).decide_permission)
    try:
        request = svc.request_changes(db, user, request, reason=payload.reason, expected_revision=payload.revision)
        audit.log(db, action="approval.changes_requested", actor=user, entity_type="approval_request", entity_id=request.id,
                  details={"kind": request.kind, "revision": request.revision}, commit=False)
        db.commit()
    except svc.ApprovalError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    db.refresh(request)
    return _read(db, user, request, with_history=True)


@router.post("/approvals/{approval_id}/withdraw", response_model=sch.ApprovalRead)
def withdraw_approval(approval_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene Anfrage zurückziehen, solange nicht entschieden (nur die anfragende Person)."""
    request = svc.get(db, user.current_tenant_id, approval_id)
    if request is None or request.requested_by != user.user_id:
        raise HTTPException(status_code=404, detail="Approval not found")
    try:
        request = svc.withdraw(db, request, actor_user_id=user.user_id)
        audit.log(db, action="approval.withdrawn", actor=user, entity_type="approval_request", entity_id=request.id,
                  details={"kind": request.kind}, commit=False)
        db.commit()
    except svc.ApprovalError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    db.refresh(request)
    return _read(db, user, request, with_history=True)
