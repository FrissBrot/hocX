"""Schemas der Buchhaltungs-Berichte (F3, 1.18): Bilanz, Erfolgsrechnung, Gruppe/Termin,
Konsolidierung, Liquidität, Kontenrahmen-Import. Beträge immer als Ganzzahl in Rappen."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

AccountKind = Literal["asset", "liability", "equity", "income", "expense", "clearing"]


class ReportKpisRead(BaseModel):
    """Kennzahlen der Berichtsseite (Berichte-PDF, 1.18): Kacheln oben und «Jahr abgeschlossen».
    Alle Beträge in Rappen; die Zahlen stammen aus denselben Aggregaten wie die Berichte darunter
    (``accounting_reports``), es wird hier nicht neu gerechnet (keine Doppelzählung)."""

    currency: str
    as_of: date
    fiscal_year_label: str | None
    fiscal_year_is_closed: bool
    # Aktiven am Stichtag (Bilanz des Buchs)
    assets_total_rappen: int
    # Ergebnis des Geschäftsjahres (Erfolgsrechnung) mit Vorjahr
    result_rappen: int
    prior_result_rappen: int | None
    prior_label: str | None
    # Liquidität gesamt (Geldkonten über alle Bücher der Währung, konsolidiert)
    liquidity_total_rappen: int


class ReportRowRead(BaseModel):
    account_id: uuid.UUID | None
    number: str | None
    name: str
    kind: AccountKind
    is_group: bool
    is_virtual: bool
    is_archived: bool
    amount_rappen: int
    prior_rappen: int | None = None


class ReportSectionRead(BaseModel):
    rows: list[ReportRowRead]
    total_rappen: int
    prior_total_rappen: int | None = None


class BalanceSheetRead(BaseModel):
    book_id: uuid.UUID | None
    book_name: str | None
    currency: str
    as_of: date
    fiscal_year_label: str | None
    is_closed: bool
    assets: ReportSectionRead
    liabilities: ReportSectionRead
    assets_total_rappen: int
    liabilities_total_rappen: int
    result_current_rappen: int
    carryforward_rappen: int
    clearing_rappen: int
    difference_rappen: int
    balanced: bool


class IncomeStatementRead(BaseModel):
    book_id: uuid.UUID | None
    book_name: str | None
    currency: str
    fiscal_year_label: str | None
    prior_label: str | None
    is_closed: bool
    income: ReportSectionRead
    expense: ReportSectionRead
    result_rappen: int
    prior_result_rappen: int | None


class GroupReportRead(BaseModel):
    book_id: uuid.UUID | None
    book_name: str | None
    currency: str
    fiscal_year_label: str | None
    event_id: uuid.UUID | None
    group: ReportRowRead
    rows: list[ReportRowRead]
    total_rappen: int


class BookBalanceSummaryRead(BaseModel):
    book_id: uuid.UUID
    book_name: str
    assets_rappen: int
    liabilities_rappen: int
    difference_rappen: int


class CashbookSummaryRead(BaseModel):
    book_id: uuid.UUID
    book_name: str
    income_rappen: int
    expense_rappen: int
    net_rappen: int


class ConsolidatedBalanceSheetRead(BaseModel):
    currency: str
    as_of: date
    books: list[BookBalanceSummaryRead]
    cashbooks: list[CashbookSummaryRead]
    assets_total_rappen: int
    liabilities_total_rappen: int
    difference_rappen: int
    balanced: bool
    # Eliminiertes Brutto-Volumen der Innentransfers im Kreis (Paket 5), bis zum Stichtag
    internal_transfer_rappen: int = 0


class ConsolidatedIncomeStatementRead(BaseModel):
    currency: str
    start: date
    end: date
    books: list[CashbookSummaryRead]
    cashbooks: list[CashbookSummaryRead]
    income_total_rappen: int
    expense_total_rappen: int
    result_total_rappen: int
    # Eliminiertes Brutto-Volumen der Innentransfers im Zeitraum (Paket 5)
    internal_transfer_rappen: int = 0


class BookLiquidityRead(BaseModel):
    book_id: uuid.UUID
    book_name: str
    method: Literal["cashbook", "double"]
    balance_rappen: int


class LiquidityTotalRead(BaseModel):
    currency: str
    as_of: date
    books: list[BookLiquidityRead]
    total_rappen: int


# ── Kontenrahmen-Import ──────────────────────────────────────────────────────────

ImportColumn = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]


class ChartImportColumnMap(BaseModel):
    """Zuordnung der Spalten der hochgeladenen Datei (Spaltenname → Rolle). ``opening`` ist der
    Anfangssaldo in der Anzeigewährung (Franken, als Text; serverseitig in Rappen umgerechnet)."""

    model_config = ConfigDict(extra="forbid")

    number: ImportColumn | None = None
    name: ImportColumn | None = None
    kind: ImportColumn | None = None
    group: ImportColumn | None = None
    opening: ImportColumn | None = None


class ChartImportRowPreview(BaseModel):
    number: str | None
    name: str
    kind: AccountKind | None
    group: str | None
    opening_rappen: int | None
    error: str | None = None


class ChartImportPreview(BaseModel):
    columns: list[str]
    suggested: ChartImportColumnMap
    rows: list[ChartImportRowPreview]
    valid_count: int
    error_count: int
    opening_balance_rappen: int


class ChartImportApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column_map: ChartImportColumnMap
    # Anfangssaldi als Eröffnungssatz gegen das Eröffnungskonto buchen (nur wenn Saldi vorhanden)
    book_opening: bool = True
    opening_date: date | None = None


class ChartImportResult(BaseModel):
    accounts_created: int
    opening_entry: bool
    opening_balance_rappen: int
    skipped: int
