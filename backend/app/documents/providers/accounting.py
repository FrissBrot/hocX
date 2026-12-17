"""Buchhaltungs-Berichte als Dokument-Blöcke (F3, 1.18): Bilanz und Erfolgsrechnung eines Buchs für
die Jahresrechnung-PDF.

Setzt Leserecht «Finanzen» UND das Feature «accounting» voraus (Katalog: access="accounting"; die
Prüfung liegt zentral in ``BuildContext.require``). Die Zahlen kommen aus ``accounting_reports``
(Rappen-Integer); dieser Provider formt nur die Tabelle, er rechnet nicht."""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from app.documents.catalog import BalanceSheetParams, BlockSpec, IncomeStatementParams
from app.documents.context import BuildContext, format_amount
from app.documents.model import BalanceSheetBlock, Cell, IncomeStatementBlock, TableColumn, TableData, TableGroup, TableRow
from app.documents.providers.common import amount_cell, col, spec_fields, text_cell
from app.models import FiscalYear
from app.services import accounting_reports, finance_book_service

# Virtuelle Eigenkapital-Zeilen der Bilanz → Textschlüssel (documentPdf)
_VIRTUAL_LABEL = {"result": "label.annualResult", "carryforward": "label.carryforward", "clearing_open": "label.clearingOpen"}


def _resolve_book(ctx: BuildContext, book_id):
    try:
        return finance_book_service.resolve_book(ctx.db, ctx.tenant_id, book_id)
    except finance_book_service.BookError:
        return None


def _money(rappen: int, currency: str) -> str:
    return f"{format_amount(Decimal(rappen) / Decimal(100))} {currency}".strip()


def _label_cell(row) -> Cell:
    if row.is_virtual:
        return Cell(k="text", v="", note_key=_VIRTUAL_LABEL.get(row.name, "label.subtotal"))
    prefix = f"{row.number} " if row.number else ""
    return text_cell(f"{prefix}{row.name}")


def _section_group(label_key: str, section, currency: str, *, with_prior: bool) -> TableGroup:
    rows: list[TableRow] = []
    for row in section.rows:
        cells = [_label_cell(row), amount_cell(_money(row.amount_rappen, currency))]
        if with_prior:
            cells.append(amount_cell(_money(row.prior_rappen, currency) if row.prior_rappen is not None else ""))
        rows.append(TableRow(cells=cells, strong=row.is_group))
    subtotal = [Cell(k="text", v="", note_key="label.subtotal"), amount_cell(_money(section.total_rappen, currency))]
    if with_prior:
        subtotal.append(amount_cell(_money(section.prior_total_rappen, currency) if section.prior_total_rappen is not None else ""))
    group = TableGroup(label=None, label_key=label_key, rows=rows)
    group.subtotal = subtotal
    return group


def provide_balance_sheet(ctx: BuildContext, spec: BlockSpec, params: BalanceSheetParams):
    book = _resolve_book(ctx, params.book_id)
    if book is None:
        return [BalanceSheetBlock(**spec_fields(spec), table=TableData(columns=[col("account", "col.account")]))]
    as_of = params.as_of or ctx.today
    sheet = accounting_reports.balance_sheet(ctx.db, book, as_of=as_of)
    currency = sheet.currency
    columns = [col("account", "col.account", width="fill"), col("amount", "col.amount", align="right")]
    groups = [
        _section_group("label.assets", sheet.assets, currency, with_prior=False),
        _section_group("label.liabilities", sheet.liabilities, currency, with_prior=False),
    ]
    # Kontrollzeile Aktiven = Passiven (muss 0 sein)
    totals = [Cell(k="text", v="", note_key="label.balanceCheck"), amount_cell(_money(sheet.difference_rappen, currency))]
    title = spec.title if spec.title is not None else None
    return [BalanceSheetBlock(**spec_fields(spec, title=title), table=TableData(columns=columns, groups=groups, totals=totals))]


def _resolve_year(ctx: BuildContext, book, fiscal_year_id) -> FiscalYear | None:
    if fiscal_year_id is not None:
        year = ctx.db.scalar(select(FiscalYear).where(FiscalYear.public_id == fiscal_year_id, FiscalYear.book_id == book.id))
        if year is not None:
            return year
    today = ctx.today
    return ctx.db.scalar(
        select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= today, FiscalYear.end_date >= today)
        .order_by(FiscalYear.start_date.desc())
    ) or ctx.db.scalar(
        select(FiscalYear).where(FiscalYear.book_id == book.id).order_by(FiscalYear.start_date.desc())
    )


def provide_income_statement(ctx: BuildContext, spec: BlockSpec, params: IncomeStatementParams):
    book = _resolve_book(ctx, params.book_id)
    empty = TableData(columns=[col("account", "col.account")])
    if book is None:
        return [IncomeStatementBlock(**spec_fields(spec), table=empty)]
    year = _resolve_year(ctx, book, params.fiscal_year_id)
    if year is None:
        return [IncomeStatementBlock(**spec_fields(spec), table=empty)]
    report = accounting_reports.income_statement(ctx.db, book, year=year)
    currency = report.currency
    with_prior = report.prior_label is not None
    columns: list[TableColumn] = [col("account", "col.account", width="fill"), col("amount", "col.amount", align="right")]
    if with_prior:
        columns.append(col("prior", "col.priorYear", align="right"))
    groups = [
        _section_group("label.income", report.income, currency, with_prior=with_prior),
        _section_group("label.expense", report.expense, currency, with_prior=with_prior),
    ]
    totals = [Cell(k="text", v="", note_key="label.result"), amount_cell(_money(report.result_rappen, currency))]
    if with_prior:
        totals.append(amount_cell(_money(report.prior_result_rappen, currency) if report.prior_result_rappen is not None else ""))
    return [IncomeStatementBlock(**spec_fields(spec), table=TableData(columns=columns, groups=groups, totals=totals))]
