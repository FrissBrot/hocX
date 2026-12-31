"""Schemas Finanz-Archiv (1.19 B0). Beträge immer als Rappen-Ganzzahl."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class ArchiveAccountRead(BaseModel):
    id: uuid.UUID
    number: str | None
    name: str | None
    template_key: str | None = None
    kind: str


class ArchiveCategoryRead(BaseModel):
    category: str
    rows: int
    income_rappen: int
    expense_rappen: int
    suggested_account_id: uuid.UUID | None = None


class ArchiveYearPreviewRead(BaseModel):
    label: str
    start: date
    end: date
    rows: int
    warning_count: int
    income_rappen: int
    expense_rappen: int
    # Vorhandener Import dieses Jahres (wird beim Importieren ersetzt)
    existing_imported_at: datetime | None = None
    existing_rows: int | None = None
    # Für dieses Jahr gibt es schon Buchungen in der Buchhaltung (nur Hinweis, nie verschmolzen)
    has_live_bookings: bool = False


class ArchiveRowRead(BaseModel):
    row_number: int
    entry_date: date | None
    date_raw: str
    text: str
    category: str
    amount_rappen: int | None
    amount_raw: str
    balance_rappen: int | None
    balance_raw: str
    receipt: str
    kind: str
    warnings: list[str]
    year_start: date | None = None


class ArchiveYearOptionRead(BaseModel):
    label: str
    start: date
    end: date


class ArchivePreviewRead(BaseModel):
    detected_columns: list[str]
    resolved_map: dict[str, str]
    samples: dict[str, str]
    date_format: str
    decimal: str
    source_format: str
    row_count: int
    warning_count: int
    rows: list[ArchiveRowRead]
    years: list[ArchiveYearPreviewRead]
    categories: list[ArchiveCategoryRead]
    accounts: list[ArchiveAccountRead]
    # Datum ohne Jahr, das der Wochentag nicht eindeutig zuordnet: Geschäftsjahr wählen (Entscheid 30.12.2026)
    undated_rows: int = 0
    undated_options: list[ArchiveYearOptionRead] = []


class ArchiveImportPayload(BaseModel):
    """Zusatz beim Importieren (Form-Feld ``payload`` als JSON): Kategorie (Text) -> Konto (öffentliche ID) oder leer,
    und die Bestätigung, vorhandene Importe derselben Jahre zu ersetzen."""

    model_config = ConfigDict(extra="forbid")

    category_accounts: dict[str, uuid.UUID | None] = Field(default_factory=dict, max_length=2000)
    replace: bool = False


class ArchiveImportedBatchRead(BaseModel):
    id: uuid.UUID
    year_label: str
    rows: int
    warning_count: int
    replaced: bool


class ArchiveImportResult(BaseModel):
    batches: list[ArchiveImportedBatchRead]


class ArchiveBatchRead(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    book_name: str
    year_label: str
    year_start: date
    year_end: date
    source_filename: str
    source_format: str
    imported_at: datetime
    imported_by_name: str | None
    rows: int
    warning_count: int
    income_rappen: int
    expense_rappen: int
    currency: str


class ArchiveEntryRead(BaseModel):
    row_number: int
    entry_date: date | None
    date_raw: str
    text: str
    category: str
    account_id: uuid.UUID | None
    account_number: str | None = None
    account_name: str | None = None
    account_template_key: str | None = None
    amount_rappen: int | None
    amount_raw: str
    balance_rappen: int | None
    balance_raw: str
    receipt: str
    kind: str
    warnings: list[str]


class ArchiveCategoryTotalRead(BaseModel):
    category: str
    account_number: str | None = None
    account_name: str | None = None
    account_template_key: str | None = None
    rows: int
    income_rappen: int
    expense_rappen: int


class ArchiveBatchDetailRead(BaseModel):
    batch: ArchiveBatchRead
    entries: list[ArchiveEntryRead]
    categories: list[ArchiveCategoryTotalRead]


class FinanceYearPointRead(BaseModel):
    label: str
    start: date
    end: date
    income_rappen: int
    expense_rappen: int
    source: str  # ledger | archive


class FinanceYearsRead(BaseModel):
    currency: str
    book_id: uuid.UUID | None
    has_archive: bool
    years: list[FinanceYearPointRead]
