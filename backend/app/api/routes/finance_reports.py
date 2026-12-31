"""Buchhaltungs-Berichte (F3, hocX 1.18): Bilanz, Erfolgsrechnung, Auswertung je Gruppe/Termin,
Konsolidierung über mehrere Bücher, Liquidität gesamt, Kontenrahmen-Import und Banana-Export.

- ``GET /finance/reports/balance-sheet``: Bilanz zum Stichtag (``date``, Standard heute), je Buch.
- ``GET /finance/reports/income-statement``: Erfolgsrechnung je Geschäftsjahr (``fiscal_year``).
- ``GET /finance/reports/group/{account_id}``: Auswertung einer Gruppe (optional je Termin ``event``).
- ``GET /finance/reports/consolidated/balance-sheet``: konsolidierte Bilanz über alle ``double``-Bücher
  einer Währung (keine testierte Rechnung; ``cashbook``-Bücher als E/A-Summe daneben).
- ``GET /finance/reports/consolidated/income-statement``: konsolidierte ER im Zeitraum (``from``/``to``).
- ``GET /finance/reports/liquidity``: Liquidität gesamt (Geldkonten über alle Bücher einer Währung).
- ``POST /finance/import/chart`` / ``/apply``: Kontenrahmen aus CSV/XLSX (Vorschau, dann übernehmen).
- ``POST /finance/export/banana``: Buchungen als Banana-CSV, verschlüsselt (§4.4, «vertraulich»).

Lesen mit ``finances.read``, Import/Übernehmen mit ``finances.manage`` - immer Feature ``accounting``
(voll; bei ausgeschaltetem Buchhaltungs-Schalter blendet ``accounting_switch`` das Feature aus → 403).
Buch-gescopte Wege nutzen ``?book=`` wie der übrige Finanzteil (FB/1730); die konsolidierten Wege sind
mandantenweit über die Bücher.
"""
from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.offload import run_coroutine_in_thread
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.core.storage import _content_disposition
from app.models.entities import Event, FinanceBook, FiscalYear, LedgerAccount, Tenant
from app.schemas.accounting_reports import (
    BalanceSheetRead,
    BookBalanceSummaryRead,
    BookLiquidityRead,
    CashbookSummaryRead,
    ChartImportApply,
    ChartImportColumnMap,
    ChartImportPreview,
    ChartImportResult,
    ChartImportRowPreview,
    ConsolidatedBalanceSheetRead,
    ConsolidatedIncomeStatementRead,
    GroupReportRead,
    IncomeStatementRead,
    LiquidityTotalRead,
    ReportKpisRead,
    ReportRowRead,
    ReportSectionRead,
)
from app.services import accounting_export, accounting_import, accounting_reports, finance_book_service, public_id_service, tabular_import
from app.services.audit_service import AuditService
from app.services.data_export import archive
from app.services.event_service import swiss_today
from app.services.ledger_service import LedgerError
from app.services.tabular_import import MAX_TABULAR_IMPORT_BYTES, TabularImportError

router = APIRouter()
audit = AuditService()


# ── Auflösung ────────────────────────────────────────────────────────────────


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


def _tenant_currency(db: Session, tenant_id: int) -> str:
    return db.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id)) or "CHF"


def _read_access(user: CurrentUser) -> None:
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)


# ── Umwandlung in Schemas ──────────────────────────────────────────────────────


def _row(row: accounting_reports.ReportRow) -> ReportRowRead:
    return ReportRowRead(
        account_id=row.public_id, number=row.number, name=row.name, kind=row.kind, is_group=row.is_group,
        is_virtual=row.is_virtual, is_archived=row.is_archived, amount_rappen=row.amount_rappen,
        prior_rappen=row.prior_rappen,
    )


def _section(section: accounting_reports.ReportSection) -> ReportSectionRead:
    return ReportSectionRead(
        rows=[_row(r) for r in section.rows], total_rappen=section.total_rappen,
        prior_total_rappen=section.prior_total_rappen,
    )


# ── Bilanz ──────────────────────────────────────────────────────────────────────


@router.get("/finance/reports/balance-sheet", response_model=BalanceSheetRead)
def balance_sheet(
    date_: Annotated[date | None, Query(alias="date")] = None,
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    _read_access(user)
    as_of = date_ or swiss_today()
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    if book_obj is None:
        empty = ReportSectionRead(rows=[], total_rappen=0)
        return BalanceSheetRead(
            book_id=None, book_name=None, currency=_tenant_currency(db, user.current_tenant_id), as_of=as_of,
            fiscal_year_label=None, is_closed=False, assets=empty, liabilities=empty,
            assets_total_rappen=0, liabilities_total_rappen=0, result_current_rappen=0, carryforward_rappen=0,
            clearing_rappen=0, difference_rappen=0, balanced=True,
        )
    sheet = accounting_reports.balance_sheet(db, book_obj, as_of=as_of)
    return BalanceSheetRead(
        book_id=book_obj.public_id, book_name=book_obj.name, currency=sheet.currency, as_of=sheet.as_of,
        fiscal_year_label=sheet.fiscal_year_label, is_closed=sheet.is_closed,
        assets=_section(sheet.assets), liabilities=_section(sheet.liabilities),
        assets_total_rappen=sheet.assets_total_rappen, liabilities_total_rappen=sheet.liabilities_total_rappen,
        result_current_rappen=sheet.result_current_rappen, carryforward_rappen=sheet.carryforward_rappen,
        clearing_rappen=sheet.clearing_rappen, difference_rappen=sheet.difference_rappen, balanced=sheet.balanced,
    )


@router.get("/finance/reports/income-statement", response_model=IncomeStatementRead)
def income_statement(
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    _read_access(user)
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    empty = ReportSectionRead(rows=[], total_rappen=0, prior_total_rappen=None)
    if book_obj is None:
        return IncomeStatementRead(
            book_id=None, book_name=None, currency=_tenant_currency(db, user.current_tenant_id),
            fiscal_year_label=None, prior_label=None, is_closed=False, income=empty, expense=empty,
            result_rappen=0, prior_result_rappen=None,
        )
    year = _resolve_year(db, book_obj.id, fiscal_year, user.current_tenant_id)
    if year is None:
        return IncomeStatementRead(
            book_id=book_obj.public_id, book_name=book_obj.name, currency=book_obj.currency,
            fiscal_year_label=None, prior_label=None, is_closed=False, income=empty, expense=empty,
            result_rappen=0, prior_result_rappen=None,
        )
    report = accounting_reports.income_statement(db, book_obj, year=year)
    return IncomeStatementRead(
        book_id=book_obj.public_id, book_name=book_obj.name, currency=report.currency,
        fiscal_year_label=report.fiscal_year_label, prior_label=report.prior_label, is_closed=report.is_closed,
        income=_section(report.income), expense=_section(report.expense),
        result_rappen=report.result_rappen, prior_result_rappen=report.prior_result_rappen,
    )


@router.get("/finance/reports/group/{account_id}", response_model=GroupReportRead)
def group_report(
    account_id: uuid.UUID,
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    event: Annotated[uuid.UUID | None, Query()] = None,
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    _read_access(user)
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    if book_obj is None:
        raise HTTPException(status_code=404, detail="Book not found")
    group = public_id_service.get_by_public_id(db, LedgerAccount, account_id, tenant_id=user.current_tenant_id)
    if group is None or group.book_id != book_obj.id or not group.is_group:
        raise HTTPException(status_code=404, detail="Group not found")
    year = _resolve_year(db, book_obj.id, fiscal_year, user.current_tenant_id)
    if year is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    event_internal: int | None = None
    if event is not None:
        event_internal = public_id_service.resolve_internal_id(db, Event, event, tenant_id=user.current_tenant_id)
        if event_internal is None:
            raise HTTPException(status_code=404, detail="Event not found")
    report = accounting_reports.group_report(
        db, book_obj, group=group, year=year, event_internal_id=event_internal, event_public_id=event,
    )
    return GroupReportRead(
        book_id=book_obj.public_id, book_name=book_obj.name, currency=report.currency,
        fiscal_year_label=report.fiscal_year_label, event_id=report.event_id,
        group=_row(report.group), rows=[_row(r) for r in report.rows], total_rappen=report.total_rappen,
    )


# ── Konsolidierung / Liquidität ──────────────────────────────────────────────────


@router.get("/finance/reports/consolidated/balance-sheet", response_model=ConsolidatedBalanceSheetRead)
def consolidated_balance_sheet(
    date_: Annotated[date | None, Query(alias="date")] = None,
    currency: Annotated[str | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    _read_access(user)
    as_of = date_ or swiss_today()
    cur = (currency or _tenant_currency(db, user.current_tenant_id)).upper()
    report = accounting_reports.consolidated_balance_sheet(db, user.current_tenant_id, currency=cur, as_of=as_of)
    books = [
        BookBalanceSummaryRead(
            book_id=_book_public(db, b.book_id), book_name=b.book_name,
            assets_rappen=b.assets_rappen, liabilities_rappen=b.liabilities_rappen, difference_rappen=b.difference_rappen,
        )
        for b in report.books
    ]
    return ConsolidatedBalanceSheetRead(
        currency=report.currency, as_of=report.as_of, books=books,
        cashbooks=[_cashbook(db, c) for c in report.cashbooks],
        assets_total_rappen=report.assets_total_rappen, liabilities_total_rappen=report.liabilities_total_rappen,
        difference_rappen=report.difference_rappen, balanced=report.balanced,
        internal_transfer_rappen=report.internal_transfer_rappen,
    )


@router.get("/finance/reports/consolidated/income-statement", response_model=ConsolidatedIncomeStatementRead)
def consolidated_income_statement(
    start: Annotated[date, Query(alias="from")],
    end: Annotated[date, Query(alias="to")],
    currency: Annotated[str | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    _read_access(user)
    if end < start:
        raise HTTPException(status_code=422, detail="to before from")
    cur = (currency or _tenant_currency(db, user.current_tenant_id)).upper()
    report = accounting_reports.consolidated_income_statement(db, user.current_tenant_id, currency=cur, start=start, end=end)
    return ConsolidatedIncomeStatementRead(
        currency=report.currency, start=report.start, end=report.end,
        books=[_cashbook(db, c) for c in report.books], cashbooks=[_cashbook(db, c) for c in report.cashbooks],
        income_total_rappen=report.income_total_rappen, expense_total_rappen=report.expense_total_rappen,
        result_total_rappen=report.result_total_rappen, internal_transfer_rappen=report.internal_transfer_rappen,
    )


@router.get("/finance/reports/liquidity", response_model=LiquidityTotalRead)
def liquidity(
    date_: Annotated[date | None, Query(alias="date")] = None,
    currency: Annotated[str | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    _read_access(user)
    as_of = date_ or swiss_today()
    cur = (currency or _tenant_currency(db, user.current_tenant_id)).upper()
    report = accounting_reports.liquidity_total(db, user.current_tenant_id, currency=cur, as_of=as_of)
    return LiquidityTotalRead(
        currency=report.currency, as_of=report.as_of,
        books=[
            BookLiquidityRead(book_id=_book_public(db, b.book_id), book_name=b.book_name, method=b.method, balance_rappen=b.balance_rappen)
            for b in report.books
        ],
        total_rappen=report.total_rappen,
    )


@router.get("/finance/reports/kpis", response_model=ReportKpisRead)
def report_kpis(
    date_: Annotated[date | None, Query(alias="date")] = None,
    fiscal_year: Annotated[uuid.UUID | None, Query()] = None,
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Kennzahlen oben auf der Berichtsseite (Berichte-PDF, 1.18): Aktiven am Stichtag, Ergebnis des
    Geschäftsjahres (mit Vorjahr) und Liquidität gesamt. Die Werte kommen aus denselben geprüften
    Aggregaten wie die Berichte (``accounting_reports``); dieser Weg rechnet nichts neu nach."""
    _read_access(user)
    as_of = date_ or swiss_today()
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    if book_obj is None:
        tenant_currency = _tenant_currency(db, user.current_tenant_id).upper()
        liquidity = accounting_reports.liquidity_total(db, user.current_tenant_id, currency=tenant_currency, as_of=as_of)
        return ReportKpisRead(
            currency=tenant_currency, as_of=as_of, fiscal_year_label=None, fiscal_year_is_closed=False,
            assets_total_rappen=0, result_rappen=0, prior_result_rappen=None, prior_label=None,
            liquidity_total_rappen=liquidity.total_rappen,
        )
    sheet = accounting_reports.balance_sheet(db, book_obj, as_of=as_of)
    # Alle drei Kacheln in der Währung des Buchs (Aktiven/Ergebnis kommen aus der Bilanz/ER des Buchs);
    # die Liquidität summiert die Geldkonten derselben Währung. .upper() wie die übrigen Report-Wege.
    liquidity = accounting_reports.liquidity_total(db, user.current_tenant_id, currency=sheet.currency.upper(), as_of=as_of)
    year = _resolve_year(db, book_obj.id, fiscal_year, user.current_tenant_id)
    income = accounting_reports.income_statement(db, book_obj, year=year) if year is not None else None
    return ReportKpisRead(
        currency=sheet.currency, as_of=as_of,
        fiscal_year_label=year.label if year is not None else sheet.fiscal_year_label,
        fiscal_year_is_closed=(year.status == "closed") if year is not None else sheet.is_closed,
        assets_total_rappen=sheet.assets_total_rappen,
        result_rappen=income.result_rappen if income is not None else sheet.result_current_rappen,
        prior_result_rappen=income.prior_result_rappen if income is not None else None,
        prior_label=income.prior_label if income is not None else None,
        liquidity_total_rappen=liquidity.total_rappen,
    )


def _book_public(db: Session, book_id: int) -> uuid.UUID:
    return db.scalar(select(FinanceBook.public_id).where(FinanceBook.id == book_id))


def _cashbook(db: Session, summary: accounting_reports.CashbookSummary) -> CashbookSummaryRead:
    return CashbookSummaryRead(
        book_id=_book_public(db, summary.book_id), book_name=summary.book_name,
        income_rappen=summary.income_rappen, expense_rappen=summary.expense_rappen, net_rappen=summary.net_rappen,
    )


# ── Kontenrahmen-Import ──────────────────────────────────────────────────────────


def _import_exc(exc: Exception) -> HTTPException:
    if isinstance(exc, TabularImportError):
        return HTTPException(status_code=422, detail={"code": "import_failed", "message": str(exc)})
    if isinstance(exc, LedgerError):
        return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})
    return HTTPException(status_code=400, detail="Import failed")


def _parse_map(raw: str | None) -> dict[str, str | None]:
    if not raw:
        return {}
    try:
        return ChartImportColumnMap.model_validate_json(raw).model_dump()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid column map") from exc


@router.post("/finance/import/chart", response_model=ChartImportPreview)
async def import_chart_preview(
    file: Annotated[UploadFile, File()],
    column_map: Annotated[str | None, Form()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    # Vorschau liest nur die Datei und rechnet, ohne ein Buch zu berühren; das Buch kommt erst beim
    # Übernehmen (``/apply``) ins Spiel.
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    mapping = _parse_map(column_map)
    return await run_coroutine_in_thread(_import_preview_impl, file=file, mapping=mapping, db=db, user=user)


async def _import_preview_impl(*, file: UploadFile, mapping, db: Session, user: CurrentUser) -> ChartImportPreview:  # loop-ok: nur über run_coroutine_in_thread
    tabular_import.prepare_import(db, user)
    try:
        raw = await tabular_import.read_upload_limited(file, MAX_TABULAR_IMPORT_BYTES)
        if raw is None:
            raise TabularImportError("Datei leer oder zu gross")
        table = tabular_import.parse_tabular(raw, file.filename)
        result = accounting_import.preview(table, mapping)
    except (TabularImportError, LedgerError) as exc:
        raise _import_exc(exc) from exc
    return ChartImportPreview(
        columns=result.columns, suggested=ChartImportColumnMap(**result.suggested),
        rows=[
            ChartImportRowPreview(
                number=r.number, name=r.name, kind=r.kind, group=r.group, opening_rappen=r.opening_rappen, error=r.error
            )
            for r in result.rows
        ],
        valid_count=result.valid_count, error_count=result.error_count, opening_balance_rappen=result.opening_balance_rappen,
    )


@router.post("/finance/import/chart/apply", response_model=ChartImportResult)
async def import_chart_apply(
    file: Annotated[UploadFile, File()],
    payload: Annotated[str, Form()],
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    try:
        apply = ChartImportApply.model_validate_json(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid payload") from exc
    return await run_coroutine_in_thread(_import_apply_impl, file=file, apply=apply, book=book, db=db, user=user)


async def _import_apply_impl(*, file: UploadFile, apply: ChartImportApply, book, db: Session, user: CurrentUser) -> ChartImportResult:  # loop-ok: nur über run_coroutine_in_thread
    book_obj = _resolve_book(db, user.current_tenant_id, book) or finance_book_service.ensure_default(db, user.current_tenant_id)
    tabular_import.prepare_import(db, user)
    try:
        raw = await tabular_import.read_upload_limited(file, MAX_TABULAR_IMPORT_BYTES)
        if raw is None:
            raise TabularImportError("Datei leer oder zu gross")
        table = tabular_import.parse_tabular(raw, file.filename)
        result = accounting_import.apply(
            db, user.current_tenant_id, book_obj, table, apply.column_map.model_dump(),
            book_opening=apply.book_opening, opening_date=apply.opening_date, actor_user_id=user.user_id,
        )
    except (TabularImportError, LedgerError) as exc:
        db.rollback()
        raise _import_exc(exc) from exc
    audit.log(
        db, action="finance.chart_imported", actor=user, entity_type="finance_book", entity_id=book_obj.id,
        details={"accounts_created": result.accounts_created, "opening_entry": result.opening_entry, "skipped": result.skipped},
        commit=False,
    )
    db.commit()
    return ChartImportResult(
        accounts_created=result.accounts_created, opening_entry=result.opening_entry,
        opening_balance_rappen=result.opening_balance_rappen, skipped=result.skipped,
    )


# ── Banana-Export (verschlüsselt, §4.4) ──────────────────────────────────────────


@router.post("/finance/export/banana")
def export_banana(
    fiscal_year: Annotated[uuid.UUID, Form()],
    password: Annotated[str, Form(min_length=12, max_length=200)],
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Banana-CSV des Geschäftsjahres als AES-ZIP (Passwort im Body, nie in der URL). «vertraulich»
    wie das Kassenbuch; protokolliert ohne Inhalt."""
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    book_obj = _resolve_book(db, user.current_tenant_id, book)
    if book_obj is None:
        raise HTTPException(status_code=404, detail="Book not found")
    year = public_id_service.get_by_public_id(db, FiscalYear, fiscal_year, tenant_id=user.current_tenant_id)
    if year is None or year.book_id != book_obj.id:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    csv_text = accounting_export.banana_csv(db, book_obj, year)
    try:
        zip_bytes = archive.encrypt_single(f"banana-{year.label}.csv", csv_text.encode("utf-8"), password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "password_too_short", "message": str(exc)}) from exc
    audit.log(
        db, action="finance.banana_exported", actor=user, entity_type="finance_book", entity_id=book_obj.id,
        details={"fiscal_year": year.label, "encrypted": True}, commit=True,
    )
    filename = f"banana-{archive.safe_name(book_obj.name)}-{year.label}.zip"
    return Response(
        content=zip_bytes, media_type="application/zip",
        # Buchname darf Zeichen ausserhalb von Latin-1 enthalten (€, Emoji): ASCII-Name + filename*
        headers=_content_disposition(filename, True),
    )
