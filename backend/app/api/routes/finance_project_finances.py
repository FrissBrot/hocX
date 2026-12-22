"""Projekt als Kostenstelle (1.19 P3): Budget, Ist, Abweichung und Buchungsliste eines Projekts.

Lesen mit ``finances.read`` UND Sicht aufs Projekt (``projects.read`` ∧ Kreis ∧ Stufe, Feature ``projects``
mindestens nur lesend; ``finance_project_service.visible_project``). Fremde, unbekannte und nicht sichtbare
Projekte, Bücher und Geschäftsjahre ergeben dieselbe 404. Gerechnet wird in ``project_finance_service``
(eine Quelle: ``project_id`` der Hauptbuch-Zeile). Termin-Titel nur für sichtbare Termine; Namen gebüsster
Personen im Buchungstext nur mit ``reports.personal``. Rein lesend, kein Audit (wie die Termin-Budgets).
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.features_generated import F
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models import Event
from app.models.entities import FinanceBook, FiscalYear, LedgerAccount
from app.models.project_entities import Project
from app.schemas.base import MAX_QUERY_OFFSET
from app.schemas.project_finance import (
    ProjectFinanceAccount,
    ProjectFinanceEventBudget,
    ProjectFinanceLine,
    ProjectFinanceLinePage,
    ProjectFinances,
)
from app.services import finance_book_service, finance_event_service, finance_project_service, project_finance_service, public_id_service
from app.services.event_service import swiss_today
from app.services.fine_name_masking import fine_names_by_transaction, hidden_fine_tasks, hides_fine_names, mask_name, mask_task

router = APIRouter()


def _project(db: Session, user: CurrentUser, project_id: uuid.UUID) -> Project:
    project = finance_project_service.visible_project(db, user, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _book(db: Session, user: CurrentUser, book: uuid.UUID | None) -> FinanceBook | None:
    try:
        return finance_book_service.resolve_book(db, user.current_tenant_id, book)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _year(db: Session, user: CurrentUser, book: FinanceBook, fiscal_year: uuid.UUID | None) -> FiscalYear | None:
    if fiscal_year is not None:
        year = public_id_service.get_by_public_id(db, FiscalYear, fiscal_year, tenant_id=user.current_tenant_id)
        if year is None or year.book_id != book.id:
            raise HTTPException(status_code=404, detail="Fiscal year not found")
        return year
    today = swiss_today()
    return db.scalar(
        select(FiscalYear)
        .where(FiscalYear.book_id == book.id, FiscalYear.start_date <= today, FiscalYear.end_date >= today)
        .order_by(FiscalYear.start_date.desc()).limit(1)
    ) or db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id).order_by(FiscalYear.start_date.desc()).limit(1))


@router.get("/finance/projects/{project_id}/financials", response_model=ProjectFinances)
def read_project_finances(
    project_id: uuid.UUID,
    book: Annotated[uuid.UUID | None, Query()] = None,
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    # Wie Termin-/Aufgabenpaket-Budget und Journal: Hauptbuch-Zeilen und Budgets nur mit Buchhaltung
    require_feature(user, F.ACCOUNTING, write=False)
    project = _project(db, user, project_id)
    resolved_book = _book(db, user, book)
    year = _year(db, user, resolved_book, fiscal_year) if resolved_book is not None else None
    if resolved_book is None:
        # Noch kein Finanzbuch: nichts gebucht, nichts budgetiert
        direct = int(project.budget_rappen) if project.budget_rappen is not None else None
        return ProjectFinances(
            project_id=project.public_id, book_id=None, currency="CHF", fiscal_year_id=None, fiscal_year_label=None,
            fiscal_year_closed=False, event_budgets=[], direct_budget_rappen=direct, direct_remaining_rappen=direct,
            income_budget_rappen=0, expense_budget_rappen=0, result_budget_rappen=0, income_actual_rappen=0,
            expense_actual_rappen=0, result_actual_rappen=0, expense_remaining_rappen=0,
            income_deviation_rappen=0, line_count=0, accounts=[], unassigned_line_count=0, unassigned_result_rappen=0,
            conflicting_line_count=0, hidden_event_budget_count=0,
        )
    result = project_finance_service.finances(db, resolved_book, year, project)
    event_ids = {part.event_id for part in result.event_budgets}
    labels = finance_event_service.event_labels(db, user, event_ids) if event_ids else {}
    event_public = public_id_service.resolve_public_ids(db, Event, list(event_ids)) if event_ids else {}
    account_public = {row.account.parent_id for row in result.accounts if row.account.parent_id is not None}
    parent_public = public_id_service.resolve_public_ids(db, LedgerAccount, list(account_public)) if account_public else {}
    return ProjectFinances(
        project_id=project.public_id, book_id=resolved_book.public_id, currency=result.currency,
        fiscal_year_id=year.public_id if year else None, fiscal_year_label=year.label if year else None,
        fiscal_year_closed=bool(year and year.status == "closed"),
        event_budgets=[
            ProjectFinanceEventBudget(
                event_id=event_public[part.event_id],
                event_title=labels[part.event_id].title if part.event_id in labels else None,
                event_date=labels[part.event_id].event_date,
                income_budget_rappen=part.income_budget_rappen, expense_budget_rappen=part.expense_budget_rappen,
                over_count=part.over_count,
            )
            # Termin-Budgets unsichtbarer Termine nicht einzeln (wie /finance/project-budget); sie zählen in die
            # Summen des Projekts (eine Quelle, unabhängig vom Betrachter) und nur als Anzahl
            for part in result.event_budgets if part.event_id in labels
        ],
        hidden_event_budget_count=sum(1 for part in result.event_budgets if part.event_id not in labels),
        direct_budget_rappen=result.direct_budget_rappen, direct_expense_actual_rappen=result.direct_expense_actual_rappen,
        direct_remaining_rappen=result.direct_remaining_rappen,
        income_budget_rappen=result.income_budget_rappen, expense_budget_rappen=result.expense_budget_rappen,
        result_budget_rappen=result.result_budget_rappen,
        income_actual_rappen=result.income_actual_rappen, expense_actual_rappen=result.expense_actual_rappen,
        result_actual_rappen=result.result_actual_rappen,
        expense_remaining_rappen=result.expense_remaining_rappen, income_deviation_rappen=result.income_deviation_rappen,
        line_count=result.line_count,
        accounts=[
            ProjectFinanceAccount(
                account_id=row.account.public_id, number=row.account.number, name=row.account.name, kind=row.account.kind,
                is_group=bool(row.account.is_group),
                parent_id=parent_public.get(row.account.parent_id) if row.account.parent_id else None,
                budget_rappen=row.budget_rappen, actual_rappen=row.actual_rappen,
            )
            for row in result.accounts
        ],
        unassigned_line_count=result.unassigned_line_count, unassigned_result_rappen=result.unassigned_result_rappen,
        conflicting_line_count=result.conflicting_line_count,
    )


@router.get("/finance/projects/{project_id}/lines", response_model=ProjectFinanceLinePage)
def list_project_lines(
    project_id: uuid.UUID,
    book: Annotated[uuid.UUID | None, Query()] = None,
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    offset: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    limit: int = Query(default=50, ge=1, le=project_finance_service.LINE_LIST_LIMIT_MAX),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Buchungsliste des Projekts: die Hauptbuch-Zeilen, die das Ist bilden (neueste zuerst)."""
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    project = _project(db, user, project_id)
    resolved_book = _book(db, user, book)
    year = _year(db, user, resolved_book, fiscal_year) if resolved_book is not None else None
    if resolved_book is None or year is None:
        return ProjectFinanceLinePage(items=[], has_more=False)
    items, has_more = project_finance_service.lines(db, resolved_book, year, project, offset=offset, limit=limit)
    event_ids = {item.event_id for item in items if item.event_id is not None}
    labels = finance_event_service.event_labels(db, user, event_ids) if event_ids else {}
    event_public = public_id_service.resolve_public_ids(db, Event, list(event_ids)) if event_ids else {}
    tx_ids = [item.transaction.id for item in items if item.transaction is not None]
    fine_names = fine_names_by_transaction(db, tx_ids) if hides_fine_names(user) else {}
    hidden_tasks = hidden_fine_tasks(db, user, tx_ids)

    def _text(value: str | None, item) -> str | None:
        # Wie die Kasse: Namen gebüsster Personen nur mit reports.personal (Fachentscheid 2026-11-25), Aufgabe
        # einer unsichtbaren Pendenz nie (1.14)
        if value is None or item.transaction is None:
            return value
        if item.transaction.id in fine_names:
            value = mask_name(value, fine_names[item.transaction.id])
        if item.transaction.id in hidden_tasks:
            value = mask_task(value, hidden_tasks[item.transaction.id])
        return value

    return ProjectFinanceLinePage(
        items=[
            ProjectFinanceLine(
                entry_id=item.entry.public_id, entry_number=item.entry.entry_number, entry_date=item.entry.entry_date,
                source=item.entry.source, description=_text(item.entry.description, item) or "", text=_text(item.line.text, item),
                transaction_id=item.transaction.public_id if item.transaction is not None else None,
                account_id=item.account.public_id, account_number=item.account.number, account_name=item.account.name,
                kind=item.account.kind, debit_rappen=int(item.line.debit_rappen), credit_rappen=int(item.line.credit_rappen),
                signed_rappen=item.signed_rappen,
                event_id=event_public.get(item.event_id) if item.event_id is not None else None,
                event_title=labels[item.event_id].title if item.event_id in labels else None,
            )
            for item in items
        ],
        has_more=has_more,
    )
