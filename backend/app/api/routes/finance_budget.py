"""Jahresbudget je Finanzbuch und Geschäftsjahr (Budget-Kern, F-Budget, hocX 1.18).

- ``GET /finance/budget``: Budget und Ist je Ertrags-/Aufwandkonto bzw. -Gruppe für ein Buch und
  Geschäftsjahr (``book``/``fiscal_year`` wie der übrige Finanzteil; Standard = laufendes Jahr).
- ``PUT /finance/budget/accounts/{account}``: Budgetwert eines Kontos/einer Gruppe setzen (legt das
  Jahresbudget bei Bedarf an). Entscheid 18.12.: grobe Gruppen **und** feine Konten erlaubt.
- ``DELETE /finance/budget/accounts/{account}``: Budgetwert eines Kontos entfernen.

Lesen mit ``finances.read``, Verwalten mit ``finances.manage`` - immer Feature ``accounting`` (voll;
bei ausgeschaltetem Buchhaltungs-Schalter blendet ``accounting_switch`` das Feature aus → 403). Alles
je Buch/Mandant gefiltert (RLS). Budget-Überschreitungen werden gemeldet, nie blockiert.
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models.entities import FinanceBook, FiscalYear
from app.schemas.budget import BudgetLineRead, BudgetLineWrite, BudgetRead
from app.services import budget_service, finance_book_service, public_id_service
from app.services.audit_service import AuditService
from app.services.budget_service import BudgetError, BudgetComparison, BudgetLineResult
from app.services.event_service import swiss_today

router = APIRouter()
audit = AuditService()


# ── Auflösung ──────────────────────────────────────────────────────────────────


def _resolve_book(db: Session, tenant_id: int, book: uuid.UUID | None) -> FinanceBook | None:
    try:
        return finance_book_service.resolve_book(db, tenant_id, book)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _resolve_year(db: Session, book_id: int, fiscal_year_id: uuid.UUID | None, tenant_id: int) -> FiscalYear | None:
    if fiscal_year_id is not None:
        year = public_id_service.get_by_public_id(db, FiscalYear, fiscal_year_id, tenant_id=tenant_id)
        if year is None or year.book_id != book_id:
            raise HTTPException(status_code=404, detail="Fiscal year not found")
        return year
    today = swiss_today()
    return db.scalar(
        select(FiscalYear)
        .where(FiscalYear.book_id == book_id, FiscalYear.start_date <= today, FiscalYear.end_date >= today)
        .order_by(FiscalYear.start_date.desc())
        .limit(1)
    ) or db.scalar(
        select(FiscalYear).where(FiscalYear.book_id == book_id).order_by(FiscalYear.start_date.desc()).limit(1)
    )


def _line(result: BudgetLineResult) -> BudgetLineRead:
    return BudgetLineRead(
        line_id=result.line_public_id, account_id=result.account_public_id, number=result.number, name=result.name,
        kind=result.kind, is_group=result.is_group, parent_id=result.parent_public_id,
        budget_rappen=result.budget_rappen, actual_rappen=result.actual_rappen,
        remaining_rappen=result.remaining_rappen, over_budget=result.over_budget,
        usage_permille=result.usage_permille, subsumed=result.subsumed, note=result.note,
        lock_version=result.lock_version, from_decision=result.from_decision,
        decision_count=result.decision_count, replaced_manual_budget=result.replaced_manual_budget,
    )


def _read(book: FinanceBook | None, comp: BudgetComparison) -> BudgetRead:
    return BudgetRead(
        book_id=book.public_id if book else None, currency=comp.currency,
        fiscal_year_label=comp.fiscal_year_label, fiscal_year_closed=comp.fiscal_year_closed,
        has_budget=comp.budget is not None, lines=[_line(line) for line in comp.lines],
        income_budget_rappen=comp.income_budget_rappen, income_actual_rappen=comp.income_actual_rappen,
        expense_budget_rappen=comp.expense_budget_rappen, expense_actual_rappen=comp.expense_actual_rappen,
        over_count=comp.over_count,
    )


def _empty(book: FinanceBook | None, currency: str) -> BudgetRead:
    return BudgetRead(
        book_id=book.public_id if book else None, currency=currency, fiscal_year_label=None,
        fiscal_year_closed=False, has_budget=False, lines=[], income_budget_rappen=0, income_actual_rappen=0,
        expense_budget_rappen=0, expense_actual_rappen=0, over_count=0,
    )


def _error(exc: BudgetError, status_code: int) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


# ── Lesen ────────────────────────────────────────────────────────────────────


@router.get("/finance/budget", response_model=BudgetRead)
def read_budget(
    book: Annotated[uuid.UUID | None, Query()] = None,
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    if book_obj is None:
        return _empty(None, "CHF")
    year = _resolve_year(db, book_obj.id, fiscal_year, user.current_tenant_id)
    if year is None:
        return _empty(book_obj, book_obj.currency)
    return _read(book_obj, budget_service.comparison(db, book_obj, year))


# ── Verwalten ──────────────────────────────────────────────────────────────────


@router.put("/finance/budget/accounts/{account}", response_model=BudgetRead)
def set_budget_line(
    account: uuid.UUID,
    payload: BudgetLineWrite,
    book: Annotated[uuid.UUID | None, Query()] = None,
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    if book_obj is None:
        raise HTTPException(status_code=404, detail="Book not found")
    year = _resolve_year(db, book_obj.id, fiscal_year, user.current_tenant_id)
    if year is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    try:
        budget = budget_service.ensure_budget(
            db, user.current_tenant_id, book_obj.id, year.id, actor_user_id=user.user_id
        )
        line = budget_service.set_line(
            db, budget, account, amount_rappen=payload.amount_rappen, note=payload.note, actor_user_id=user.user_id
        )
    except BudgetError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Budget line could not be saved") from exc
    audit.log(
        db, action="finance.budget_line_set", actor=user, entity_type="budget_line", entity_id=line.id,
        details={"book": str(book_obj.public_id), "fiscal_year": year.label, "amount_rappen": line.amount_rappen},
        commit=False,
    )
    db.commit()
    return _read(book_obj, budget_service.comparison(db, book_obj, year))


@router.delete("/finance/budget/accounts/{account}", response_model=BudgetRead)
def delete_budget_line(
    account: uuid.UUID,
    book: Annotated[uuid.UUID | None, Query()] = None,
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    if book_obj is None:
        raise HTTPException(status_code=404, detail="Book not found")
    year = _resolve_year(db, book_obj.id, fiscal_year, user.current_tenant_id)
    if year is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    budget = budget_service.get_budget(db, book_obj.id, year.id)
    if budget is None:
        return _read(book_obj, budget_service.comparison(db, book_obj, year))
    removed = budget_service.remove_line(db, budget, account, actor_user_id=user.user_id)
    if removed:
        audit.log(
            db, action="finance.budget_line_removed", actor=user, entity_type="budget", entity_id=budget.id,
            details={"book": str(book_obj.public_id), "fiscal_year": year.label}, commit=False,
        )
        db.commit()
    return _read(book_obj, budget_service.comparison(db, book_obj, year))
