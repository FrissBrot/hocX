"""Pydantic-Schemas des Bankabgleichs und der Erinnerungen (F6, 1.18). Beträge als Rappen-Integer.

Lesemodelle werden in der Route zusammengebaut; Schreibmodelle verbieten Zusatzfelder.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import StringConstraints, BaseModel, ConfigDict, Field

MatchMode = Literal["suggest", "auto"]
ReminderMode = Literal["suggest", "auto"]
LineStatus = Literal["new", "suggested", "matched", "booked", "ignored"]


# ── Einstellungen (zwei Schalter je Buch) ────────────────────────────────────────────────────


class BankSettingsRead(BaseModel):
    bank_match_mode: MatchMode
    reminder_mode: ReminderMode
    reminder_after_days: list[int]
    # 1.19 M-a: Frist je Mahnung (Tage)
    reminder_deadline_days: int = 10
    # 1.19 M2: Gebühr je Stufe in Rappen (Index 0 = Stufe 1), leer = keine
    reminder_fees_rappen: list[int] = []
    # 1.19 Ü4: Überzahlung bis zu diesem Betrag automatisch als Einnahme (0 = aus)
    overpayment_threshold_rappen: int = 0


class BankSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bank_match_mode: MatchMode
    reminder_mode: ReminderMode
    # 1 bis 3 Stufen (1.19 M-a, Entscheid M1), je 1..365 Tage nach Fälligkeit.
    reminder_after_days: Annotated[list[Annotated[int, Field(ge=1, le=365)]], Field(min_length=1, max_length=3)]
    reminder_deadline_days: Annotated[int, Field(ge=5, le=60)] = 10
    # 1.19 M2 (Entscheid M2 B): optionale feste Gebühr je Stufe, 0 bis CHF 1000, höchstens so viele wie Stufen
    reminder_fees_rappen: Annotated[list[Annotated[int, Field(ge=0, le=100_000, multiple_of=5)]], Field(max_length=3)] = []
    overpayment_threshold_rappen: Annotated[int, Field(ge=0, le=10_000)] = 0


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
    # Überzahlung (1.19 Ü1/Ü4): Vorschlag für den Rest (credit | keep)
    overpayment_default: str | None = None
    # Buchübergreifend (1.19 C2, Design Nr. 90): Buch der Rechnung (Zahlung dort gebucht, Umbuchung automatisch)
    invoice_book_id: uuid.UUID | None = None
    invoice_book_name: str | None = None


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


OverpaymentChoice = Literal["credit", "refund", "keep"]


class ConfirmLinesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=1000)]
    # 1.19 Ü1: Wahl für einen Überzahlungs-Rest (ohne Angabe: Schwelle des Buchs bzw. Guthaben)
    overpayment: OverpaymentChoice | None = None
    refund_order_id: uuid.UUID | None = None


class AssignInvoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_id: uuid.UUID
    overpayment: OverpaymentChoice | None = None
    refund_order_id: uuid.UUID | None = None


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
    # reminder | dunning_first | dunning_last (Bezeichnung je Anzahl Stufen des Buchs, 1.19 M-a)
    kind: str = "reminder"
    status: str
    mode: str
    created_at: datetime
    due_on: date | None = None
    # Mahnsperre gilt inzwischen (Rechnung oder Zahler): Vorschlag wird beim Versand übersprungen
    blocked: bool = False
    # Mahngebühr dieser Stufe, die beim Versand belastet wird (1.19 M2; in open_rappen schon enthalten), 0 = keine
    fee_rappen: int = 0
    # Grund der geltenden Mahnsperre (Tooltip «gesperrt», 1.19 Design Nr. 111), sonst None
    block_reason: str | None = None
    # Empfänger mit E-Mail im Snapshot; ohne geht die Erinnerung per Post («Briefe drucken»)
    has_email: bool = True


class ReminderListRead(BaseModel):
    reminders: list[ReminderRead]
    pending: int


class SendRemindersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=1000)]


class SkippedReminderRead(BaseModel):
    invoice_number: str | None
    recipient_name: str
    # blocked | no_email | closed | fee_failed | not_found
    reason: str


class SendRemindersResult(BaseModel):
    sent: int
    skipped: int
    # Je übersprungenem Vorschlag Empfänger und Grund (1.19 Design Nr. 111: «Übersprungen: … (Mahnsperre)»)
    skipped_items: list[SkippedReminderRead] = Field(default_factory=list)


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
    # Datum ohne Jahr, Wochentag ergibt kein eindeutiges nahes Jahr: Vorschau fragt (Entscheid 30.12.2026)
    undated_rows: int = 0
    undated_options: list[int] = []


class ReminderBlockWrite(BaseModel):
    """Mahnsperre (1.19 M-a, Entscheid M6): Grund Pflicht, optional bis und mit Datum."""

    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    until: date | None = None


class ReminderBlockRead(BaseModel):
    reason: str | None
    until: date | None
