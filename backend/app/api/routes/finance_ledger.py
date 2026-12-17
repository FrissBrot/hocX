"""Hauptbuch-Routen (hocX 1.13): Kategorien, Geschäftsjahre, Salden.

Lesen mit ``finances.read`` (auch im Nur-Lesen-Abo), ändern mit ``finances.manage`` (Feature
``finance`` voll, siehe ``require_permission``). Wiedereröffnen eines abgeschlossenen
Geschäftsjahres verlangt zusätzlich ``history.edit`` und eine Begründung (Audit).
"""

from __future__ import annotations

import uuid
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.services import finance_confirm
from app.models.entities import FiscalYear, Tenant
from app.schemas.finance import (
    FiscalYearRangeUpdate,
    FiscalYearRead,
    FiscalYearReopen,
    LedgerBalanceRow,
    LedgerBalances,
    LedgerCurrencySection,
    LedgerCategoryCreate,
    LedgerCategoryRead,
    LedgerCategoryUpdate,
    LedgerTemplateApply,
)
from app.services import finance_book_service, fiscal_year_service, ledger_service, public_id_service
from app.services.audit_service import AuditService
from app.services.event_service import swiss_today

SWISS_TZ = ZoneInfo("Europe/Zurich")

router = APIRouter()
audit = AuditService()


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _ledger_error(exc: ledger_service.LedgerError, status_code: int = 409) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _fiscal_error(exc: fiscal_year_service.FiscalYearError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": exc.code, "message": str(exc)})


# ── Kategorien ────────────────────────────────────────────────────────────────


def _category_read(account, usage_count: int = 0) -> LedgerCategoryRead:
    return LedgerCategoryRead(
        id=account.public_id, kind=account.kind, number=account.number, name=account.name,
        template_key=account.template_key, is_system=account.is_system, is_archived=account.is_archived,
        usage_count=usage_count,
    )


@router.get("/finance/categories", response_model=list[LedgerCategoryRead])
def list_categories(
    book: Annotated[uuid.UUID | None, Query(default=None)] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    require_permission(user, P.FINANCES_READ)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    rows = ledger_service.list_categories(db, book_id) if book_id else []
    if not rows:
        # Organisation ohne Buchungen: Vorlage «minimal» ist trotzdem sofort da (kein Schreiben im
        # GET für Nur-Leser: die Liste entsteht beim ersten Schreibzugriff ohnehin). Nur hier (Person
        # mit finances.manage + vollem Feature) legen wir das Standard-Buch bei Bedarf lazy an.
        if user.can(P.FINANCES_MANAGE) and user.has_feature(F.FINANCE, write=True):
            book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
            ledger_service.ensure_chart(db, book_id)
            db.commit()
            rows = ledger_service.list_categories(db, book_id)
    return [_category_read(row.account, row.usage_count) for row in rows]


@router.post("/finance/categories", response_model=LedgerCategoryRead, status_code=status.HTTP_201_CREATED)
def create_category(
    payload: LedgerCategoryCreate, book: Annotated[uuid.UUID | None, Query(default=None)] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        account = ledger_service.create_category(db, user.current_tenant_id, book_id, name=payload.name, kind=payload.kind, number=payload.number)
        db.commit()
    except ledger_service.LedgerError as exc:
        # Kuratiert und vor jeder Änderung geprüft: nichts zurückzurollen (Session endet ohne Commit)
        raise _ledger_error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Category could not be created") from exc
    audit.log(
        db, action="finance_category.created", actor=user, entity_type="ledger_account", entity_id=account.id,
        details={"name": account.name, "kind": account.kind, "number": account.number},
    )
    return _category_read(account)


@router.patch("/finance/categories/{category_id}", response_model=LedgerCategoryRead)
def update_category(
    category_id: uuid.UUID, payload: LedgerCategoryUpdate, book: Annotated[uuid.UUID | None, Query(default=None)] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    account = ledger_service.get_category(db, user.current_tenant_id, book_id, category_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Category not found")
    try:
        ledger_service.update_category(
            db, account, fields=set(payload.model_fields_set), name=payload.name, number=payload.number, is_archived=payload.is_archived
        )
        db.commit()
    except ledger_service.LedgerError as exc:
        # Kuratiert und vor jeder Änderung geprüft: nichts zurückzurollen (Session endet ohne Commit)
        raise _ledger_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Category could not be updated") from exc
    audit.log(
        db, action="finance_category.updated", actor=user, entity_type="ledger_account", entity_id=account.id,
        details={"fields": sorted(payload.model_fields_set)},
    )
    return _category_read(account)


@router.delete("/finance/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category(
    category_id: uuid.UUID, book: Annotated[uuid.UUID | None, Query(default=None)] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    account = ledger_service.get_category(db, user.current_tenant_id, book_id, category_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Category not found")
    account_id = account.id
    try:
        ledger_service.delete_category(db, account)
        db.commit()
    except ledger_service.LedgerError as exc:
        # Kuratiert und vor jeder Änderung geprüft: nichts zurückzurollen (Session endet ohne Commit)
        raise _ledger_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Category could not be deleted") from exc
    audit.log(db, action="finance_category.deleted", actor=user, entity_type="ledger_account", entity_id=account_id)


@router.post("/finance/categories/apply-template", response_model=list[LedgerCategoryRead])
def apply_category_template(
    payload: LedgerTemplateApply, book: Annotated[uuid.UUID | None, Query(default=None)] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Ergänzt die Kategorien einer Vorlage, die noch fehlen (bestehende bleiben unverändert)."""
    require_permission(user, P.FINANCES_MANAGE)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        added = ledger_service.apply_template(db, book_id, payload.template)
        db.commit()
    except ledger_service.LedgerError as exc:
        # Kuratiert und vor jeder Änderung geprüft: nichts zurückzurollen (Session endet ohne Commit)
        raise _ledger_error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template could not be applied") from exc
    audit.log(
        db, action="finance_category.template_applied", actor=user, entity_type="tenant", entity_id=user.current_tenant_id,
        details={"template": payload.template, "added": added},
    )
    return [_category_read(row.account, row.usage_count) for row in ledger_service.list_categories(db, book_id)]


# ── Geschäftsjahre ────────────────────────────────────────────────────────────


def _year_reads(years: list[FiscalYear]) -> list[FiscalYearRead]:
    today = swiss_today()
    ascending = sorted(years, key=lambda y: y.start_date)
    # Abschliessbar: das älteste offene Jahr, sofern es schon begonnen hat (auch vorzeitig, vor
    # seinem letzten Tag - die Oberfläche bestätigt das mit einem Hinweis)
    closable: set[int] = set()
    for year in ascending:
        if year.status == "open":
            if year.start_date <= today:
                closable.add(year.id)
            break
    # Beginn/Ende korrigierbar: offen und angenommen, Vorjahr (falls vorhanden) offen
    editable: set[int] = set()
    for index, year in enumerate(ascending):
        previous = ascending[index - 1] if index > 0 else None
        if year.status == "open" and year.assumed and (previous is None or previous.status == "open"):
            editable.add(year.id)
    return [
        FiscalYearRead(
            id=year.public_id, label=year.label, start_date=year.start_date, end_date=year.end_date, status=year.status,
            closed_at=year.closed_at, reopened_at=year.reopened_at, reopen_reason=year.reopen_reason,
            is_current=year.start_date <= today <= year.end_date, can_close=year.id in closable,
            assumed=year.assumed, can_edit_range=year.id in editable,
            closed_early=bool(
                year.status == "closed" and year.closed_at is not None
                and year.closed_at.astimezone(SWISS_TZ).date() <= year.end_date
            ),
        )
        for year in years
    ]


@router.get("/finance/fiscal-years", response_model=list[FiscalYearRead])
def list_fiscal_years(
    book: Annotated[uuid.UUID | None, Query(default=None)] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    """Geschäftsjahre eines Buchs (neueste zuerst). Für Personen mit finances.manage werden fehlende
    Jahre bis heute und zurück bis zur ältesten Buchung als feste Einträge angelegt (idempotent, mit
    dem aktuellen Stichtag; Bestandsführung wie die Kategorien-Vorlage, kein fachlicher Schreibvorgang)."""
    require_permission(user, P.FINANCES_READ)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)
    if not (user.can(P.FINANCES_MANAGE) and user.has_feature(F.FINANCE, write=True)):
        # Lesende (auch im Nur-Lesen-Abo) sehen die bestehenden Einträge; angelegt werden fehlende
        # Jahre nur für Personen, die die Finanzen ohnehin ändern dürfen (kein Schreiben für Leser).
        return _year_reads(fiscal_year_service.list_years(db, book_id)) if book_id else []
    # Schreibberechtigte: Standard-Buch bei Bedarf lazy anlegen, dann fehlende Jahre ergänzen.
    book_id = _resolve_book_id(db, tenant_id, book, create=True)
    try:
        created = fiscal_year_service.ensure_years(
            db, tenant_id, book_id, upto=swiss_today(), since=fiscal_year_service.earliest_booking_date(db, book_id)
        )
        if created:
            db.commit()
    except fiscal_year_service.FiscalYearError as exc:
        # Kuratiert und vor jeder Änderung geprüft: nichts zurückzurollen (Session endet ohne Commit)
        raise _fiscal_error(exc) from exc
    return _year_reads(fiscal_year_service.list_years(db, book_id))


def _require_close(user: CurrentUser) -> None:
    """Abschliessen/Wiedereröffnen: mit eingeschalteter Buchhaltung eigenes Recht finances.close (MFA,
    ab Werk nur Admin), sonst finances.manage wie seit 1.13."""
    # Nur-Lesen-Abo der Buchhaltung: wie ohne Buchhaltung (sonst könnte niemand mehr abschliessen)
    if user.has_feature(F.ACCOUNTING, write=True):
        require_permission(user, P.FINANCES_CLOSE)
    else:
        require_permission(user, P.FINANCES_MANAGE)


def _year_or_404(db: Session, user: CurrentUser, fiscal_year_id: uuid.UUID) -> FiscalYear:
    year = public_id_service.get_by_public_id(db, FiscalYear, fiscal_year_id, tenant_id=user.current_tenant_id)
    if year is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    return year


@router.post("/finance/fiscal-years/{fiscal_year_id}/close", response_model=FiscalYearRead)
def close_fiscal_year(fiscal_year_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Geschäftsjahr abschliessen: danach sind seine Buchungen unveränderlich (nur noch Storno).
    Mit Buchhaltung (Feature accounting, Schalter an, 1.18) braucht es «Geschäftsjahr abschliessen»
    (finances.close, MFA), sonst wie bisher finances.manage."""
    _require_close(user)
    year = _year_or_404(db, user, fiscal_year_id)
    book_id = year.book_id
    try:
        closed = fiscal_year_service.close_year(db, user.current_tenant_id, book_id, year.public_id, actor_user_id=user.user_id, today=swiss_today())
        db.commit()
    except fiscal_year_service.FiscalYearError as exc:
        # Kuratiert und vor jeder Änderung geprüft: nichts zurückzurollen (Session endet ohne Commit)
        raise _fiscal_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Fiscal year could not be closed") from exc
    if closed is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    audit.log(
        db, action="fiscal_year.closed", actor=user, entity_type="fiscal_year", entity_id=closed.id,
        details={
            "label": closed.label, "start_date": closed.start_date.isoformat(), "end_date": closed.end_date.isoformat(),
            "early": closed.end_date >= swiss_today(), "accounts_frozen": len(closed.account_snapshot or []),
        },
    )
    return next(read for read in _year_reads(fiscal_year_service.list_years(db, book_id)) if read.id == closed.public_id)


@router.post("/finance/fiscal-years/{fiscal_year_id}/reopen", response_model=FiscalYearRead)
def reopen_fiscal_year(
    fiscal_year_id: uuid.UUID, payload: FiscalYearReopen, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    """Abgeschlossenes Geschäftsjahr wiedereröffnen: «Abgeschlossene Daten ändern» (history.edit)
    plus finances.manage (mit Buchhaltung: finances.close), Pflicht-Begründung, Audit."""
    _require_close(user)
    require_permission(user, P.HISTORY_EDIT)
    finance_confirm.require_confirmation(user, "finance.fiscal_year_reopen")
    year = _year_or_404(db, user, fiscal_year_id)
    book_id = year.book_id
    try:
        reopened = fiscal_year_service.reopen_year(
            db, user.current_tenant_id, book_id, year.public_id, actor_user_id=user.user_id, reason=payload.reason
        )
        db.commit()
    except fiscal_year_service.FiscalYearError as exc:
        # Kuratiert und vor jeder Änderung geprüft: nichts zurückzurollen (Session endet ohne Commit)
        raise _fiscal_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Fiscal year could not be reopened") from exc
    if reopened is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    audit.log(
        db, action="fiscal_year.reopened", actor=user, entity_type="fiscal_year", entity_id=reopened.id,
        details={"label": reopened.label, "reason": payload.reason},
    )
    return next(read for read in _year_reads(fiscal_year_service.list_years(db, book_id)) if read.id == reopened.public_id)


@router.patch("/finance/fiscal-years/{fiscal_year_id}", response_model=FiscalYearRead)
def update_fiscal_year_range(
    fiscal_year_id: uuid.UUID, payload: FiscalYearRangeUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    """Beginn/Ende eines offenen, angenommenen (rückwirkend angelegten) Geschäftsjahres korrigieren;
    Nachbarjahre ziehen mit. Abgeschlossene Jahre bleiben unberührt (finances.manage, Audit)."""
    require_permission(user, P.FINANCES_MANAGE)
    year = _year_or_404(db, user, fiscal_year_id)
    book_id = year.book_id
    try:
        result = fiscal_year_service.update_year_range(
            db, user.current_tenant_id, book_id, year.public_id, start=payload.start_date, end=payload.end_date
        )
        db.commit()
    except fiscal_year_service.FiscalYearError as exc:
        # Kuratiert und vor jeder Änderung geprüft: nichts zurückzurollen (Session endet ohne Commit)
        raise _fiscal_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Fiscal year could not be updated") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    updated, before = result
    audit.log(
        db, action="fiscal_year.range_updated", actor=user, entity_type="fiscal_year", entity_id=updated.id,
        details={"label": updated.label, "before": before, "start_date": updated.start_date.isoformat(), "end_date": updated.end_date.isoformat()},
    )
    return next(read for read in _year_reads(fiscal_year_service.list_years(db, book_id)) if read.id == updated.public_id)


# ── Salden ────────────────────────────────────────────────────────────────────


@router.get("/finance/ledger/balances", response_model=LedgerBalances)
def ledger_balances(
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    book: Annotated[uuid.UUID | None, Query(default=None)] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Soll/Haben je Konto (in Rappen) für ein Geschäftsjahr bzw. ohne Angabe für die ganze
    Historie: Einnahmen und Ausgaben je Kategorie, Bestand der Geldkonten. Summen nur in der
    Organisationswährung; Konten anderer Währungen je eigener Abschnitt (keine Umrechnung).
    Abgeschlossene Jahre zeigen Nummer und Name aus dem Abschluss-Schnappschuss."""
    require_permission(user, P.FINANCES_READ)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)
    start = end = None
    year_public_id = None
    frozen: dict[int, dict] = {}
    if fiscal_year_id is not None:
        year = _year_or_404(db, user, fiscal_year_id)
        if year.book_id != book_id:
            raise HTTPException(status_code=404, detail="Fiscal year not found")
        start, end, year_public_id = year.start_date, year.end_date, year.public_id
        if year.status == "closed" and year.account_snapshot:
            frozen = {int(item["account_id"]): item for item in year.account_snapshot if isinstance(item, dict) and "account_id" in item}
    org_currency = db.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id)) or "CHF"
    rows = ledger_service.balances(db, book_id, start=start, end=end)

    def to_read(row: ledger_service.BalanceRow) -> LedgerBalanceRow:
        snap = frozen.get(row.account.id)
        if snap is not None:
            number, name, template_key = snap.get("number"), snap.get("name"), snap.get("template_key")
            finance_name = snap.get("finance_account_name") if row.account.finance_account_id is not None else None
        else:
            number, name, template_key, finance_name = row.account.number, row.account.name, row.account.template_key, row.finance_account_name
        return LedgerBalanceRow(
            account_id=row.account.public_id, kind=row.account.kind, number=number, name=name, template_key=template_key,
            finance_account_name=finance_name, debit_rappen=row.debit_rappen, credit_rappen=row.credit_rappen,
            balance_rappen=row.balance_rappen, opening_rappen=row.opening_rappen, currency=row.currency or org_currency,
        )

    def visible(row: ledger_service.BalanceRow) -> bool:
        return bool(row.debit_rappen or row.credit_rappen or row.opening_rappen or row.account.finance_account_id is not None)

    def totals(group: list[ledger_service.BalanceRow]) -> dict:
        income = sum(row.balance_rappen for row in group if row.account.kind == "income")
        expense = sum(row.balance_rappen for row in group if row.account.kind == "expense")
        return {
            "total_debit_rappen": sum(row.debit_rappen for row in group),
            "total_credit_rappen": sum(row.credit_rappen for row in group),
            "income_rappen": income, "expense_rappen": expense, "result_rappen": income - expense,
        }

    # Zeilen ohne Bewegung und ohne Währung (Kategorien ohne Buchungen) zählen zur Organisationswährung
    main = [row for row in rows if (row.currency or org_currency) == org_currency]
    others: dict[str, list[ledger_service.BalanceRow]] = {}
    for row in rows:
        if (row.currency or org_currency) != org_currency:
            others.setdefault(row.currency, []).append(row)
    return LedgerBalances(
        fiscal_year_id=year_public_id, start_date=start, end_date=end, currency=org_currency,
        rows=[to_read(row) for row in main if visible(row)],
        **totals(main),
        foreign=[
            LedgerCurrencySection(currency=currency, rows=[to_read(row) for row in group if visible(row)], **totals(group))
            for currency, group in sorted(others.items())
        ],
        names_frozen=bool(frozen),
    )
