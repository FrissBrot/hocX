"""Finanzbeschluss im Protokoll (1860, Finanz-Grossausbau Paket 2).

- ``POST /finance/decisions``: Finanzbeschluss für ein Protokoll-Element anlegen (schafft/erhöht das
  Budget des Kontos; mehrere Beschlüsse je Konto/Jahr summieren sich = Nachtragskredit). Übernimmt der
  erste Beschluss ein manuelles Budget, meldet die Antwort ``replaced_manual_budget``.
- ``GET /finance/decisions``: Beschlüsse eines Protokolls (``protocol``) oder der Beschluss eines
  Elements (``element``), je mit Ist gegen den beschlossenen Betrag.
- ``GET /finance/decisions/{decision}``: ein Beschluss mit Abgleich.
- ``PUT /finance/decisions/{decision}``: Entwurf ändern (abgeschlossen = 409).
- ``DELETE /finance/decisions/{decision}``: Entwurf löschen.

Lesen mit ``finances.read``, Schreiben mit ``finances.manage`` - immer Feature ``accounting``. Der
Beschluss hängt an einem Protokoll: Schreiben verlangt zusätzlich ein lesbares, **nicht
abgeschlossenes** Protokoll des eigenen Mandanten (Schreiben strenger als Lesen; kein Existenz-Orakel
= 404). Alles je Buch/Mandant gefiltert (RLS). Budget-Überschreitungen werden gemeldet, nie blockiert.
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models.entities import FinanceBook, FinanceDecision, FiscalYear, Protocol, ProtocolElement
from app.schemas.finance_decision import (
    FinanceDecisionCreate,
    FinanceDecisionRead,
    FinanceDecisionSupplement,
    FinanceDecisionUpdate,
)
from app.repositories.protocol_repository import ProtocolRepository
from app.services import finance_book_service, finance_decision_service, public_id_service
from app.services.access_service import AccessService
from app.services.audit_service import AuditService
from app.services.event_service import swiss_today
from app.services.finance_decision_service import DecisionComparison, DecisionError

router = APIRouter()
audit = AuditService()
access_service = AccessService()


# ── Auflösung ──────────────────────────────────────────────────────────────────


def _resolve_book(db: Session, tenant_id: int, book: uuid.UUID | None) -> FinanceBook:
    try:
        resolved = finance_book_service.resolve_book(db, tenant_id, book)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc
    if resolved is None:
        raise HTTPException(status_code=404, detail="Book not found")
    return resolved


def _resolve_year(db: Session, book_id: int, fiscal_year_id: uuid.UUID | None, tenant_id: int) -> FiscalYear:
    if fiscal_year_id is not None:
        year = public_id_service.get_by_public_id(db, FiscalYear, fiscal_year_id, tenant_id=tenant_id)
        if year is None or year.book_id != book_id:
            raise HTTPException(status_code=404, detail="Fiscal year not found")
        return year
    today = swiss_today()
    year = db.scalar(
        select(FiscalYear)
        .where(FiscalYear.book_id == book_id, FiscalYear.start_date <= today, FiscalYear.end_date >= today)
        .order_by(FiscalYear.start_date.desc())
        .limit(1)
    ) or db.scalar(
        select(FiscalYear).where(FiscalYear.book_id == book_id).order_by(FiscalYear.start_date.desc()).limit(1)
    )
    if year is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    return year


def _readable_element(db: Session, user: CurrentUser, element_id: uuid.UUID) -> ProtocolElement:
    """Protokoll-Element des eigenen Mandanten mit lesbarem Protokoll (sonst 404, kein Orakel)."""
    element = public_id_service.get_by_public_id(db, ProtocolElement, element_id, tenant_id=user.current_tenant_id)
    if element is None:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    protocol_id = access_service.repository.protocol_id_for_element(db, protocol_element_id=element.id)
    if protocol_id is None or not access_service.can_read_protocol(db, user, protocol_id):
        raise HTTPException(status_code=404, detail="Protocol element not found")
    return element


def _writable_element(db: Session, user: CurrentUser, element_id: uuid.UUID) -> ProtocolElement:
    """Wie ``_readable_element``, zusätzlich Protokoll des eigenen Mandanten und nicht abgeschlossen (409)."""
    from app.services import protocol_service

    element = _readable_element(db, user, element_id)
    protocol_id = access_service.repository.protocol_id_for_element(db, protocol_element_id=element.id)
    protocol = protocol_service.ProtocolService().get_protocol_or_404_not_frozen(db, protocol_id)
    if protocol.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    # Sperre vor der endgültigen Statusprüfung: ein laufender Abschluss (friert die Beschlüsse ein)
    # wird abgewartet, sonst ändert sich der eingefrorene Stand oder ein Entwurf hängt am
    # abgeschlossenen Protokoll.
    locked = ProtocolRepository().lock_shared(db, protocol.id)
    if locked is None:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    if locked.status == "abgeschlossen":
        raise HTTPException(status_code=409, detail="Protocol is already abgeschlossen")
    return element


def _decision_or_404(db: Session, user: CurrentUser, decision_id: uuid.UUID) -> FinanceDecision:
    decision = finance_decision_service.get_decision(db, user.current_tenant_id, decision_id)
    if decision is None:
        raise HTTPException(status_code=404, detail="Decision not found")
    # Der Beschluss hängt an einem Protokoll: nur lesbar, wenn das Protokoll lesbar ist.
    element = db.get(ProtocolElement, decision.protocol_element_id)
    if element is None:
        raise HTTPException(status_code=404, detail="Decision not found")
    protocol_id = access_service.repository.protocol_id_for_element(db, protocol_element_id=element.id)
    if protocol_id is None or not access_service.can_read_protocol(db, user, protocol_id):
        raise HTTPException(status_code=404, detail="Decision not found")
    return decision


def _comparison_read(db: Session, decision: FinanceDecision) -> FinanceDecisionRead:
    comp: DecisionComparison = finance_decision_service.comparison(db, decision)
    element = db.get(ProtocolElement, decision.protocol_element_id)
    book = db.get(FinanceBook, decision.book_id)
    d = comp.decision
    return FinanceDecisionRead(
        id=d.public_id, element_id=element.public_id, status=d.status, decided_at=d.decided_at,
        editable=d.status == "draft", title=d.title, note=d.note, amount_rappen=int(d.amount_rappen),
        account_id=comp.account_public_id, account_number=comp.account_number, account_name=comp.account_name,
        account_kind=comp.account_kind, account_is_group=comp.account_is_group,
        book_id=book.public_id if book else None,
        currency=comp.currency, fiscal_year_label=comp.fiscal_year_label, fiscal_year_closed=comp.fiscal_year_closed,
        budget_total_rappen=comp.budget_rappen,
        actual_rappen=comp.actual_rappen, remaining_rappen=comp.remaining_rappen, over_budget=comp.over_budget,
        usage_permille=comp.usage_permille, replaced_manual_budget=comp.replaced_manual_budget,
        supplements=[
            FinanceDecisionSupplement(
                id=s.public_id, title=s.title, amount_rappen=s.amount_rappen, status=s.status,
                decided_at=s.decided_at, is_current=s.is_current,
            )
            for s in comp.supplements
        ],
        lock_version=int(d.lock_version),
    )


def _error(exc: DecisionError) -> HTTPException:
    status_code = 409 if exc.code in (
        "decided_frozen", "stale_version", "decision_exists"
    ) else 422
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


# ── Lesen ────────────────────────────────────────────────────────────────────


@router.get("/finance/decisions", response_model=list[FinanceDecisionRead])
def list_decisions(
    protocol: Annotated[uuid.UUID | None, Query()] = None,
    element: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    if element is not None:
        element_obj = _readable_element(db, user, element)
        decision = finance_decision_service.decision_for_element(db, user.current_tenant_id, element_obj)
        return [_comparison_read(db, decision)] if decision is not None else []
    if protocol is not None:
        protocol_obj = public_id_service.get_by_public_id(db, Protocol, protocol, tenant_id=user.current_tenant_id)
        if protocol_obj is None or not access_service.can_read_protocol(db, user, protocol_obj.id):
            raise HTTPException(status_code=404, detail="Protocol not found")
        decisions = finance_decision_service.list_for_protocol(db, user.current_tenant_id, protocol_obj.id)
        return [_comparison_read(db, decision) for decision in decisions]
    raise HTTPException(status_code=422, detail="protocol or element required")


@router.get("/finance/decisions/{decision}", response_model=FinanceDecisionRead)
def read_decision(
    decision: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    obj = _decision_or_404(db, user, decision)
    return _comparison_read(db, obj)


# ── Schreiben ──────────────────────────────────────────────────────────────────


@router.post("/finance/decisions", response_model=FinanceDecisionRead, status_code=201)
def create_decision(
    payload: FinanceDecisionCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    element = _writable_element(db, user, payload.element_id)
    book = _resolve_book(db, user.current_tenant_id, payload.book)
    year = _resolve_year(db, book.id, payload.fiscal_year, user.current_tenant_id)
    try:
        decision = finance_decision_service.create_decision(
            db, user.current_tenant_id, element, book, year, account_public_id=payload.account_id,
            title=payload.title, amount_rappen=payload.amount_rappen, note=payload.note, actor_user_id=user.user_id,
        )
    except DecisionError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Decision could not be saved") from exc
    audit.log(
        db, action="finance.decision_created", actor=user, entity_type="finance_decision", entity_id=decision.id,
        details={"book": str(book.public_id), "fiscal_year": year.label, "amount_rappen": int(decision.amount_rappen)},
        commit=False,
    )
    db.commit()
    return _comparison_read(db, decision)


@router.put("/finance/decisions/{decision}", response_model=FinanceDecisionRead)
def update_decision(
    decision: uuid.UUID,
    payload: FinanceDecisionUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    obj = _decision_or_404(db, user, decision)
    _writable_element(db, user, db.get(ProtocolElement, obj.protocol_element_id).public_id)
    try:
        updated = finance_decision_service.update_decision(
            db, obj, account_public_id=payload.account_id, title=payload.title, amount_rappen=payload.amount_rappen,
            note=payload.note, note_set="note" in payload.model_fields_set,
            expected_lock_version=payload.expected_lock_version, actor_user_id=user.user_id,
        )
    except DecisionError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Decision could not be saved") from exc
    audit.log(
        db, action="finance.decision_updated", actor=user, entity_type="finance_decision", entity_id=updated.id,
        details={"amount_rappen": int(updated.amount_rappen)}, commit=False,
    )
    db.commit()
    return _comparison_read(db, updated)


@router.delete("/finance/decisions/{decision}", response_model=dict[str, str])
def delete_decision(
    decision: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    obj = _decision_or_404(db, user, decision)
    _writable_element(db, user, db.get(ProtocolElement, obj.protocol_element_id).public_id)
    try:
        finance_decision_service.delete_decision(db, obj, actor_user_id=user.user_id)
    except DecisionError as exc:
        db.rollback()
        raise _error(exc) from exc
    audit.log(
        db, action="finance.decision_deleted", actor=user, entity_type="finance_decision", entity_id=obj.id,
        details={}, commit=False,
    )
    db.commit()
    return {"status": "deleted"}
