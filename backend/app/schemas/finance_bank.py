"""Pydantic-Schemas des Bankabgleichs und der Erinnerungen (F6, 1.18). Beträge als Rappen-Integer.

Lesemodelle werden in der Route zusammengebaut; Schreibmodelle verbieten Zusatzfelder.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

MatchMode = Literal["suggest", "auto"]
ReminderMode = Literal["suggest", "auto"]
LineStatus = Literal["new", "suggested", "matched", "booked", "ignored"]


# ── Einstellungen (zwei Schalter je Buch) ────────────────────────────────────────────────────


class BankSettingsRead(BaseModel):
    bank_match_mode: MatchMode
    reminder_mode: ReminderMode
    reminder_after_days: list[int]


class BankSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bank_match_mode: MatchMode
    reminder_mode: ReminderMode
    # Höchstens zwei Stufen, je 1..365 Tage; die zweite Stufe ist abschaltbar (nur eine Zahl).
    reminder_after_days: Annotated[list[Annotated[int, Field(ge=1, le=365)]], Field(min_length=1, max_length=2)]


# ── Import / Zeilen ──────────────────────────────────────────────────────────────────────────


class BankBucketCounts(BaseModel):
    clear: int
    review: int
    unassigned: int
    booked: int
    ignored: int


class BankImportRead(BaseModel):
    id: uuid.UUID
    format: str
    message_id: str | None
    period_from: date | None
    period_to: date | None
    line_count: int
    auto_booked_count: int
    status: str
    imported_at: datetime
    account_id: uuid.UUID | None
    account_name: str | None
    buckets: BankBucketCounts


class BankImportListRead(BaseModel):
    imports: list[BankImportRead]


class BankLineSuggestion(BaseModel):
    type: str
    confidence: str
    reason: str
    cross_book: bool = False
    invoice_id: uuid.UUID | None = None
    invoice_number: str | None = None
    open_rappen: int | None = None
    category_id: uuid.UUID | None = None
    category_name: str | None = None
    # Belastung gegen eine Lieferantenrechnung (1.19 GP6, Vorschlagstyp supplier_payment)
    supplier_invoice_id: uuid.UUID | None = None
    supplier_invoice_number: str | None = None


class BankLineRead(BaseModel):
    id: uuid.UUID
    booking_date: date | None
    value_date: date | None
    amount_rappen: int
    currency: str
    reference: str | None
    remittance: str | None
    counterparty_name: str | None
    counterparty_iban: str | None
    status: LineStatus
    bucket: str
    auto: bool
    suggestion: BankLineSuggestion | None


class BankImportDetailRead(BaseModel):
    import_: BankImportRead = Field(serialization_alias="import")
    lines: list[BankLineRead]


# ── Aktionen ─────────────────────────────────────────────────────────────────────────────────


class ConfirmLinesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=1000)]


class AssignInvoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_id: uuid.UUID


class BookSimpleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_id: uuid.UUID


class ActionResult(BaseModel):
    booked: int = 0
    skipped: int = 0
    failed: int = 0


class InvoiceCandidate(BaseModel):
    id: uuid.UUID
    number: str | None
    recipient_name: str
    open_rappen: int
    book_id: uuid.UUID | None = None


class InvoiceCandidateList(BaseModel):
    candidates: list[InvoiceCandidate]


# ── Erinnerungen ─────────────────────────────────────────────────────────────────────────────


class ReminderRead(BaseModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_number: str | None
    recipient_name: str
    amount_rappen: int
    open_rappen: int
    due_date: date | None
    level: int
    status: str
    mode: str
    created_at: datetime


class ReminderListRead(BaseModel):
    reminders: list[ReminderRead]
    pending: int


class SendRemindersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=1000)]


class SendRemindersResult(BaseModel):
    sent: int
    skipped: int


# ── CSV-/Excel-Kontoauszug mit Spaltenzuordnung (1.19 Finanz-Reste C4) ────────────────────────


class CsvPreviewRow(BaseModel):
    row_number: int
    booking_date: str | None
    value_date: str | None
    amount_rappen: int | None
    balance_rappen: int | None
    text: str
    reference: str
    counterparty: str
    errors: list[str]


class CsvPreviewRead(BaseModel):
    """Vorschau wie der Tabellen-Import (``detected_columns``/``resolved_map``/``samples`` für den gemeinsamen Dialog)."""

    detected_columns: list[str]
    resolved_map: dict[str, str]
    samples: dict[str, str]
    remembered: bool
    date_format: str
    decimal: str
    rows: list[CsvPreviewRow]
    valid_count: int
    error_count: int
    known_count: int
    # Gleiches Datum und gleicher Betrag schon auf dem Konto, aber andere Kennung (z. B. aus camt): mögliche Doppelte
    similar_count: int
    credits_rappen: int
    debits_rappen: int
    balance_check: str
    opening_rappen: int | None = None
    closing_rappen: int | None = None
