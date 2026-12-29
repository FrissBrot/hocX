"""Schemas der Verrechnung und Nachkalkulation (1.19 P8). Beträge in Rappen, Mengen in Hundertsteln, Zeit in Minuten."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

ChargeKind = Literal["material", "expense", "flat"]
ChargeUnit = Literal["piece", "meter", "kilometer", "hour", "day", "flat"]
VatCode = Annotated[str, Field(pattern=r"^[a-z0-9_]{1,32}$")]
TimesheetMode = Literal["full", "no_persons"]


class ChargeWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: ChargeKind
    charge_date: date
    description: Annotated[str, Field(min_length=1, max_length=200)]
    quantity_hundredths: Annotated[int, Field(ge=1, le=100_000_000)]
    unit: ChargeUnit
    unit_rappen: Annotated[int, Field(ge=0, le=100_000_000)]
    vat_code: VatCode | None = None
    billable: bool = True


class ChargeUpdate(ChargeWrite):
    lock_version: int | None = None


class ChargeRead(BaseModel):
    id: uuid.UUID
    kind: ChargeKind
    charge_date: date
    description: str
    quantity_hundredths: int
    unit: ChargeUnit
    unit_rappen: int
    amount_rappen: int
    vat_code: str | None
    billable: bool
    # open | draft | billed
    state: str
    invoice_id: uuid.UUID | None = None
    invoice_number: str | None = None
    lock_version: int


class CandidateEntryRead(BaseModel):
    id: uuid.UUID
    work_date: date
    activity_id: uuid.UUID
    minutes: int
    rounded_minutes: int
    rounding_unit: int
    # Person und Text nur für Freigebende des Projekts / «Alle Zeiten ansehen» (sonst None)
    person_name: str | None = None
    description: str | None = None
    selectable: bool
    # waiting | not_billable | zero | draft | billed | rejected
    reason: str | None = None
    invoice_id: uuid.UUID | None = None


class CandidateGroupRead(BaseModel):
    activity_id: uuid.UUID
    activity_name: str
    rate_rappen: int
    minutes: int
    rounded_minutes: int
    amount_rappen: int
    entry_ids: list[uuid.UUID]


class BlockedCountRead(BaseModel):
    reason: str
    entries: int
    minutes: int


class CandidatesRead(BaseModel):
    project_id: uuid.UUID
    until: date | None
    details_visible: bool
    groups: list[CandidateGroupRead]
    entries: list[CandidateEntryRead]
    blocked: list[BlockedCountRead]
    charges: list[ChargeRead]
    has_partner: bool


class BillingRequestWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entry_ids: Annotated[list[uuid.UUID], Field(max_length=5000)] = []
    charge_ids: Annotated[list[uuid.UUID], Field(max_length=1000)] = []
    book_id: uuid.UUID | None = None
    income_account_id: uuid.UUID
    vat_code: VatCode | None = None
    message: Annotated[str, Field(max_length=140)] | None = None
    draft_issue_date: date | None = None
    service_date: date | None = None
    # Standard ohne Personennamen (Security-Review P8 M2); «mit Personen» wählt die Kasse bewusst im Editor
    timesheet_mode: TimesheetMode | None = "no_persons"


class DraftCreate(BillingRequestWrite):
    preview_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class PreviewLineRead(BaseModel):
    description: str
    source: str | None
    quantity_hundredths: int
    unit_rappen: int
    amount_rappen: int
    vat_code: str | None
    vat_rate_bp: int | None
    minutes: int | None = None
    entries: int = 0
    # Ertragskonto der Zeile: «activity» = Konto der Tätigkeit, «billing» = in der Verrechnung gewählt, «other_book» =
    # gewählt, weil das Konto der Tätigkeit zu einem anderen Buch gehört (Hinweis in der Vorschau)
    income_account_id: uuid.UUID | None = None
    income_account_source: str | None = None


class PreviewRead(BaseModel):
    preview_hash: str
    recipient_name: str
    recipient_has_address: bool
    lines: list[PreviewLineRead]
    net_rappen: int
    vat_rappen: int | None
    vat_breakdown: list[dict] | None
    rounding_rappen: int
    total_rappen: int
    minutes_recorded: int
    minutes_billed: int
    rounding_unit: int


class DraftCreated(BaseModel):
    invoice_id: uuid.UUID
    total_rappen: int
    lines: int


class ActivitySummaryRead(BaseModel):
    activity_id: uuid.UUID
    activity_name: str
    minutes_recorded: int
    minutes_waiting: int
    minutes_open: int
    minutes_in_draft: int
    minutes_billed: int
    minutes_not_billable: int
    open_rappen: int
    rates_rappen: list[int]


class SummaryInvoiceRead(BaseModel):
    id: uuid.UUID
    number: str | None
    status: str
    issue_date: date | None
    total_rappen: int
    paid_rappen: int
    from_billing: bool


class SummaryRead(BaseModel):
    project_id: uuid.UUID
    budget_minutes: int | None
    minutes_recorded: int
    minutes_waiting: int
    minutes_open: int
    minutes_in_draft: int
    minutes_billed: int
    minutes_not_billable: int
    zero_entries: int
    open_time_rappen: int
    charges_open: int
    charges_open_rappen: int
    in_draft_rappen: int
    billed_rappen: int
    # Davon aus Rechnungen, die die Aufbewahrungsfrist gelöscht hat (Betrag aus der Verrechnung, E13)
    billed_retained_rappen: int = 0
    retained_lines: int = 0
    activities: list[ActivitySummaryRead]
    invoices: list[SummaryInvoiceRead]


class BillingEntryRead(BaseModel):
    id: uuid.UUID
    work_date: date
    rounded_minutes: int
    person_name: str | None = None
    description: str | None = None


class InvoiceBillingLineRead(BaseModel):
    billing_key: uuid.UUID
    source: str
    minutes: int
    released: bool
    entries: list[BillingEntryRead]
    charge_ids: list[uuid.UUID]


class InvoiceBillingRead(BaseModel):
    project_id: uuid.UUID | None
    project_number: int | None
    project_title: str | None
    timesheet_mode: str | None
    lines: list[InvoiceBillingLineRead]


class TimesheetModeWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timesheet_mode: TimesheetMode | None = None


class ReleaseResult(BaseModel):
    released: int
