"""Projekt-/Lagerbudget je Termin (Anlass) als Kostenstelle (Paket 3, hocX 1.18).

Budget je Projekt/Lager = Termin (``event``), zusätzlich zum Jahresbudget des Budget-Kerns. Das Ist
rechnet der Dienst unabhängig aus den Hauptbuch-Zeilen dieses Anlasses (``ledger_line.event_id``),
buch-/jahr-scoped, Rappen-Ganzzahlen. Überschreitungen werden gemeldet, nie blockiert (18.12.).

Lesen mit ``finances.read``, Verwalten mit ``finances.manage`` - immer Feature ``accounting`` (voll;
bei ausgeschaltetem Buchhaltungs-Schalter blendet ``accounting_switch`` das Feature aus → 403). Termine
werden wie an der Buchung aufgelöst: nur Termine, die die Person sieht (eigener Mandant, Stufe über
``meetings.read``); so bleibt der Termin-Bezug tenant-/buch-sauber (keine Cross-Tenant-Termine). Alles
je Buch/Mandant gefiltert (RLS).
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
from app.models.entities import Event, FinanceBook, FiscalYear
from app.schemas.project_budget import (
    ProjectBudgetDetail,
    ProjectBudgetLineRead,
    ProjectBudgetLineWrite,
    ProjectBudgetOverview,
    ProjectBudgetSummary,
)
from app.services import finance_book_service, finance_event_service, project_budget_service, public_id_service
from app.services.audit_service import AuditService
from app.services.event_service import swiss_today
from app.services.project_budget_service import ProjectBudgetComparison, ProjectBudgetError, ProjectBudgetLineResult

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


def _resolve_event(db: Session, user: CurrentUser, event: uuid.UUID) -> Event:
    """Termin wie an der Buchung: nur sichtbar (eigener Mandant, Stufe). Fremde/unbekannte IDs → 404
    (kein Existenz-Orakel)."""
    resolved = finance_event_service.visible_event(db, user, event)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return resolved


def _line(result: ProjectBudgetLineResult) -> ProjectBudgetLineRead:
    return ProjectBudgetLineRead(
        line_id=result.line_public_id, account_id=result.account_public_id, number=result.number, name=result.name,
        kind=result.kind, is_group=result.is_group, parent_id=result.parent_public_id,
        budget_rappen=result.budget_rappen, actual_rappen=result.actual_rappen,
        remaining_rappen=result.remaining_rappen, over_budget=result.over_budget,
        usage_permille=result.usage_permille, subsumed=result.subsumed, note=result.note,
        lock_version=result.lock_version,
    )


# ``ev`` ist ein sichtbarer Termin: ein Event (Detail, über visible_event) oder eine EventLabel
# (Übersicht, über event_labels) - beide tragen public_id/title/event_date/event_end_date/is_cancelled
# und sind bereits durch EventReadScope gefiltert (finance_event_service).
def _detail(book: FinanceBook | None, ev, comp: ProjectBudgetComparison) -> ProjectBudgetDetail:
    return ProjectBudgetDetail(
        event_id=ev.public_id, event_title=ev.title, event_date=ev.event_date,
        event_end_date=ev.event_end_date, is_cancelled=bool(ev.is_cancelled),
        book_id=book.public_id if book else None, currency=comp.currency,
        fiscal_year_label=comp.fiscal_year_label, fiscal_year_closed=comp.fiscal_year_closed,
        has_budget=comp.budget is not None, note=comp.note, lines=[_line(line) for line in comp.lines],
        income_budget_rappen=comp.income_budget_rappen, income_actual_rappen=comp.income_actual_rappen,
        expense_budget_rappen=comp.expense_budget_rappen, expense_actual_rappen=comp.expense_actual_rappen,
        expense_remaining_rappen=comp.expense_remaining_rappen, over_count=comp.over_count,
    )


def _summary(ev, comp: ProjectBudgetComparison) -> ProjectBudgetSummary:
    return ProjectBudgetSummary(
        event_id=ev.public_id, event_title=ev.title, event_date=ev.event_date,
        event_end_date=ev.event_end_date, is_cancelled=bool(ev.is_cancelled),
        income_budget_rappen=comp.income_budget_rappen, income_actual_rappen=comp.income_actual_rappen,
        expense_budget_rappen=comp.expense_budget_rappen, expense_actual_rappen=comp.expense_actual_rappen,
        expense_remaining_rappen=comp.expense_remaining_rappen, over_count=comp.over_count,
    )


def _empty_overview(book: FinanceBook | None, currency: str) -> ProjectBudgetOverview:
    return ProjectBudgetOverview(
        book_id=book.public_id if book else None, currency=currency, fiscal_year_label=None,
        fiscal_year_closed=False, items=[], income_budget_rappen=0, income_actual_rappen=0,
        expense_budget_rappen=0, expense_actual_rappen=0, over_count=0,
    )


def _error(exc: ProjectBudgetError, status_code: int) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


# ── Lesen ────────────────────────────────────────────────────────────────────


@router.get("/finance/project-budget", response_model=ProjectBudgetOverview)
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
    comps = project_budget_service.overview(db, book_obj, year)
    # Termin-Sichtbarkeit zentral über EventReadScope: nur Termine mit Label (sichtbar) erscheinen;
    # Titel eines nicht sichtbaren Termins wird nie ausgegeben (Muster finance_event_service).
    labels = finance_event_service.event_labels(db, user, {c.event_id for c in comps})
    visible = sorted(
        ((labels[c.event_id], c) for c in comps if c.event_id in labels),
        key=lambda pair: (pair[0].event_date, pair[0].title),
    )
    return ProjectBudgetOverview(
        book_id=book_obj.public_id, currency=book_obj.currency, fiscal_year_label=year.label,
        fiscal_year_closed=year.status == "closed", items=[_summary(label, comp) for label, comp in visible],
        income_budget_rappen=sum(c.income_budget_rappen for _, c in visible),
        income_actual_rappen=sum(c.income_actual_rappen for _, c in visible),
        expense_budget_rappen=sum(c.expense_budget_rappen for _, c in visible),
        expense_actual_rappen=sum(c.expense_actual_rappen for _, c in visible),
        over_count=sum(c.over_count for _, c in visible),
    )


@router.get("/finance/project-budget/events/{event}", response_model=ProjectBudgetDetail)
def read_event_budget(
    event: uuid.UUID,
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
    event_obj = _resolve_event(db, user, event)
    return _detail(book_obj, event_obj, project_budget_service.comparison(db, book_obj, year, event_obj.id))


# ── Verwalten ──────────────────────────────────────────────────────────────────


@router.put("/finance/project-budget/events/{event}/accounts/{account}", response_model=ProjectBudgetDetail)
def set_project_budget_line(
    event: uuid.UUID,
    account: uuid.UUID,
    payload: ProjectBudgetLineWrite,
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
    event_obj = _resolve_event(db, user, event)
    try:
        budget = project_budget_service.ensure_project_budget(
            db, user.current_tenant_id, book_obj.id, year.id, event_obj.id, actor_user_id=user.user_id
        )
        line = project_budget_service.set_line(
            db, budget, account, amount_rappen=payload.amount_rappen, note=payload.note, actor_user_id=user.user_id
        )
    except ProjectBudgetError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Project budget line could not be saved") from exc
    audit.log(
        db, action="finance.project_budget_line_set", actor=user, entity_type="project_budget_line", entity_id=line.id,
        details={"book": str(book_obj.public_id), "fiscal_year": year.label, "event": str(event_obj.public_id),
                 "amount_rappen": line.amount_rappen},
        commit=False,
    )
    db.commit()
    return _detail(book_obj, event_obj, project_budget_service.comparison(db, book_obj, year, event_obj.id))


@router.delete("/finance/project-budget/events/{event}/accounts/{account}", response_model=ProjectBudgetDetail)
def delete_project_budget_line(
    event: uuid.UUID,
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
    event_obj = _resolve_event(db, user, event)
    budget = project_budget_service.get_project_budget(db, book_obj.id, year.id, event_obj.id)
    if budget is not None:
        removed = project_budget_service.remove_line(db, budget, account, actor_user_id=user.user_id)
        if removed:
            audit.log(
                db, action="finance.project_budget_line_removed", actor=user, entity_type="project_budget",
                entity_id=budget.id,
                details={"book": str(book_obj.public_id), "fiscal_year": year.label, "event": str(event_obj.public_id)},
                commit=False,
            )
            db.commit()
    return _detail(book_obj, event_obj, project_budget_service.comparison(db, book_obj, year, event_obj.id))
