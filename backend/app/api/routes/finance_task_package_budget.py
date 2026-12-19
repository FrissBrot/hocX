"""Aufgabenpaket-Budget je Aufgabenpaket (Kostenstelle) (Paket 3b, 1.18).

Budget je Aufgabenpaket (``task_package``), zusätzlich zum Jahresbudget des Budget-Kerns und
orthogonal zum Projekt-/Lagerbudget je Termin. Das Ist rechnet der Dienst unabhängig aus den
Hauptbuch-Zeilen dieses Aufgabenpakets
(``COALESCE(ledger_line.task_package_id, finance_transaction.task_package_id)``), buch-/jahr-scoped,
Rappen-Ganzzahlen. Überschreitungen werden gemeldet, nie blockiert (18.12.).

Lesen mit ``finances.read``, Verwalten mit ``finances.manage`` - immer Feature ``accounting`` (voll;
bei ausgeschaltetem Buchhaltungs-Schalter blendet ``accounting_switch`` das Feature aus → 403).
Aufgabenpakete werden wie an der Buchung aufgelöst: nur Aufgabenpakete, die die Person sieht (eigener
Mandant, Modulrecht ``templates.manage``, ``finance_task_package_service``); so bleibt der
Aufgabenpaket-Bezug tenant-sauber (keine Cross-Tenant-Pakete, keine Namensleckage). Alles je
Buch/Mandant gefiltert (RLS).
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
from app.models.entities import FinanceBook, FiscalYear, TaskPackage
from app.schemas.task_package_budget import (
    TaskPackageBudgetDetail,
    TaskPackageBudgetLineRead,
    TaskPackageBudgetLineWrite,
    TaskPackageBudgetOverview,
    TaskPackageBudgetSummary,
)
from app.services import finance_book_service, finance_task_package_service, public_id_service, task_package_budget_service
from app.services.audit_service import AuditService
from app.services.event_service import swiss_today
from app.services.task_package_budget_service import (
    TaskPackageBudgetComparison,
    TaskPackageBudgetError,
    TaskPackageBudgetLineResult,
)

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


def _resolve_package(db: Session, user: CurrentUser, package: uuid.UUID) -> TaskPackage:
    """Aufgabenpaket wie an der Buchung: nur sichtbar (eigener Mandant, Modulrecht). Fremde/unbekannte
    IDs → 404 (kein Existenz-Orakel)."""
    resolved = finance_task_package_service.visible_task_package(db, user, package)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Task package not found")
    return resolved


def _line(result: TaskPackageBudgetLineResult) -> TaskPackageBudgetLineRead:
    return TaskPackageBudgetLineRead(
        line_id=result.line_public_id, account_id=result.account_public_id, number=result.number, name=result.name,
        kind=result.kind, is_group=result.is_group, parent_id=result.parent_public_id,
        budget_rappen=result.budget_rappen, actual_rappen=result.actual_rappen,
        remaining_rappen=result.remaining_rappen, over_budget=result.over_budget,
        usage_permille=result.usage_permille, subsumed=result.subsumed, note=result.note,
        lock_version=result.lock_version,
    )


# ``label`` ist ein sichtbares Aufgabenpaket (TaskPackageLabel, über visible_task_package bzw.
# task_package_labels), bereits durch die Sichtregel gefiltert (finance_task_package_service).
def _detail(book: FinanceBook | None, label, comp: TaskPackageBudgetComparison) -> TaskPackageBudgetDetail:
    return TaskPackageBudgetDetail(
        task_package_id=label.public_id, task_package_name=label.name, is_active=bool(label.is_active),
        book_id=book.public_id if book else None, currency=comp.currency,
        fiscal_year_label=comp.fiscal_year_label, fiscal_year_closed=comp.fiscal_year_closed,
        has_budget=comp.budget is not None, note=comp.note, lines=[_line(line) for line in comp.lines],
        income_budget_rappen=comp.income_budget_rappen, income_actual_rappen=comp.income_actual_rappen,
        expense_budget_rappen=comp.expense_budget_rappen, expense_actual_rappen=comp.expense_actual_rappen,
        expense_remaining_rappen=comp.expense_remaining_rappen, over_count=comp.over_count,
    )


def _summary(label, comp: TaskPackageBudgetComparison) -> TaskPackageBudgetSummary:
    return TaskPackageBudgetSummary(
        task_package_id=label.public_id, task_package_name=label.name, is_active=bool(label.is_active),
        income_budget_rappen=comp.income_budget_rappen, income_actual_rappen=comp.income_actual_rappen,
        expense_budget_rappen=comp.expense_budget_rappen, expense_actual_rappen=comp.expense_actual_rappen,
        expense_remaining_rappen=comp.expense_remaining_rappen, over_count=comp.over_count,
    )


def _empty_overview(book: FinanceBook | None, currency: str) -> TaskPackageBudgetOverview:
    return TaskPackageBudgetOverview(
        book_id=book.public_id if book else None, currency=currency, fiscal_year_label=None,
        fiscal_year_closed=False, items=[], income_budget_rappen=0, income_actual_rappen=0,
        expense_budget_rappen=0, expense_actual_rappen=0, over_count=0,
    )


def _error(exc: TaskPackageBudgetError, status_code: int) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


# ── Lesen ────────────────────────────────────────────────────────────────────


@router.get("/finance/task-package-budget", response_model=TaskPackageBudgetOverview)
def read_overview(
    book: Annotated[uuid.UUID | None, Query()] = None,
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    if book_obj is None:
        return _empty_overview(None, "CHF")
    year = _resolve_year(db, book_obj.id, fiscal_year, user.current_tenant_id)
    if year is None:
        return _empty_overview(book_obj, book_obj.currency)
    comps = task_package_budget_service.overview(db, book_obj, year)
    # Sichtbarkeit zentral über die Sichtregel: nur Aufgabenpakete mit Label (sichtbar) erscheinen; der
    # Name eines nicht sichtbaren Aufgabenpakets wird nie ausgegeben (finance_task_package_service).
    labels = finance_task_package_service.task_package_labels(db, user, {c.task_package_id for c in comps})
    visible = sorted(
        ((labels[c.task_package_id], c) for c in comps if c.task_package_id in labels),
        key=lambda pair: (pair[0].name, pair[0].public_id),
    )
    return TaskPackageBudgetOverview(
        book_id=book_obj.public_id, currency=book_obj.currency, fiscal_year_label=year.label,
        fiscal_year_closed=year.status == "closed", items=[_summary(label, comp) for label, comp in visible],
        income_budget_rappen=sum(c.income_budget_rappen for _, c in visible),
        income_actual_rappen=sum(c.income_actual_rappen for _, c in visible),
        expense_budget_rappen=sum(c.expense_budget_rappen for _, c in visible),
        expense_actual_rappen=sum(c.expense_actual_rappen for _, c in visible),
        over_count=sum(c.over_count for _, c in visible),
    )


@router.get("/finance/task-package-budget/packages/{package}", response_model=TaskPackageBudgetDetail)
def read_package_budget(
    package: uuid.UUID,
    book: Annotated[uuid.UUID | None, Query()] = None,
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    if book_obj is None:
        raise HTTPException(status_code=404, detail="Book not found")
    year = _resolve_year(db, book_obj.id, fiscal_year, user.current_tenant_id)
    if year is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    package_obj = _resolve_package(db, user, package)
    label = finance_task_package_service.TaskPackageLabel(
        public_id=package_obj.public_id, name=package_obj.name, is_active=bool(package_obj.is_active)
    )
    return _detail(book_obj, label, task_package_budget_service.comparison(db, book_obj, year, package_obj.id))


# ── Verwalten ──────────────────────────────────────────────────────────────────


@router.put("/finance/task-package-budget/packages/{package}/accounts/{account}", response_model=TaskPackageBudgetDetail)
def set_task_package_budget_line(
    package: uuid.UUID,
    account: uuid.UUID,
    payload: TaskPackageBudgetLineWrite,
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
    package_obj = _resolve_package(db, user, package)
    label = finance_task_package_service.TaskPackageLabel(
        public_id=package_obj.public_id, name=package_obj.name, is_active=bool(package_obj.is_active)
    )
    try:
        budget = task_package_budget_service.ensure_task_package_budget(
            db, user.current_tenant_id, book_obj.id, year.id, package_obj.id, actor_user_id=user.user_id
        )
        line = task_package_budget_service.set_line(
            db, budget, account, amount_rappen=payload.amount_rappen, note=payload.note, actor_user_id=user.user_id
        )
    except TaskPackageBudgetError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Task package budget line could not be saved") from exc
    audit.log(
        db, action="finance.task_package_budget_line_set", actor=user, entity_type="task_package_budget_line",
        entity_id=line.id,
        details={"book": str(book_obj.public_id), "fiscal_year": year.label, "task_package": str(package_obj.public_id),
                 "amount_rappen": line.amount_rappen},
        commit=False,
    )
    db.commit()
    return _detail(book_obj, label, task_package_budget_service.comparison(db, book_obj, year, package_obj.id))


@router.delete("/finance/task-package-budget/packages/{package}/accounts/{account}", response_model=TaskPackageBudgetDetail)
def delete_task_package_budget_line(
    package: uuid.UUID,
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
    package_obj = _resolve_package(db, user, package)
    label = finance_task_package_service.TaskPackageLabel(
        public_id=package_obj.public_id, name=package_obj.name, is_active=bool(package_obj.is_active)
    )
    budget = task_package_budget_service.get_task_package_budget(db, book_obj.id, year.id, package_obj.id)
    if budget is not None:
        removed = task_package_budget_service.remove_line(db, budget, account, actor_user_id=user.user_id)
        if removed:
            audit.log(
                db, action="finance.task_package_budget_line_removed", actor=user, entity_type="task_package_budget",
                entity_id=budget.id,
                details={"book": str(book_obj.public_id), "fiscal_year": year.label,
                         "task_package": str(package_obj.public_id)},
                commit=False,
            )
            db.commit()
    return _detail(book_obj, label, task_package_budget_service.comparison(db, book_obj, year, package_obj.id))
