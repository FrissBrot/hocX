"""Pydantic-Schemas der Lieferantenrechnungen (Kreditoren, 1.19 GP6). Beträge als Rappen-Integer; Schreibmodelle verbieten
zusätzliche Felder, die fachliche Prüfung macht ``supplier_invoice_service`` (kuratierte Codes)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ReferenceType = Literal["QRR", "SCOR", "NON"]
Status = Literal["draft", "open", "partially_paid", "paid", "cancelled"]
AmountRappen = Annotated[int, Field(ge=1, le=99_999_999_999)]
ShortText = Annotated[str, StringConstraints(max_length=200)]


class SupplierInvoiceLineWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    amount_rappen: AmountRappen
    expense_account_id: uuid.UUID
    vat_code: Annotated[str, StringConstraints(max_length=32)] | None = None
    event_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None


class SupplierInvoiceWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    partner_id: uuid.UUID
    supplier_reference: Annotated[str, StringConstraints(max_length=60)] | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    iban: Annotated[str, StringConstraints(max_length=42)] | None = None
    reference_type: ReferenceType = "NON"
    reference: Annotated[str, StringConstraints(max_length=40)] | None = None
    message: Annotated[str, StringConstraints(max_length=140)] | None = None
    note: Annotated[str, StringConstraints(max_length=2000)] | None = None
    lines: list[SupplierInvoiceLineWrite] = Field(min_length=1, max_length=100)
    lock_version: int | None = None


class SupplierInvoicePaymentWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_rappen: AmountRappen
    paid_on: date
    finance_account_id: uuid.UUID
    note: Annotated[str, StringConstraints(max_length=500)] | None = None


class SupplierInvoiceReason(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(min_length=1, max_length=500)]


class SupplierInvoiceLineRead(BaseModel):
    id: uuid.UUID
    position: int
    description: str
    amount_rappen: int
    net_rappen: int
    vat_rappen: int
    vat_code: str | None
    vat_rate_bp: int | None
    expense_account_id: uuid.UUID | None
    expense_account_label: str | None
    event_id: uuid.UUID | None
    project_id: uuid.UUID | None


class SupplierInvoicePaymentRead(BaseModel):
    id: uuid.UUID
    amount_rappen: int
    paid_on: date
    source: str
    reversed: bool
    is_reversal: bool
    note: str | None
    created_at: datetime


class SupplierInvoiceOrderRef(BaseModel):
    id: uuid.UUID
    title: str
    status: str


class SupplierInvoiceRead(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    number: str | None
    status: Status
    partner_id: uuid.UUID
    partner_name: str | None
    supplier_reference: str | None
    invoice_date: date | None
    due_date: date | None
    currency: str
    total_rappen: int
    net_rappen: int
    vat_rappen: int
    paid_rappen: int
    open_rappen: int
    vat_breakdown: list[dict] | None
    # Zahlungsangaben (Schnappschuss); bei Privatpersonen ohne Kontaktdaten-Recht leer und address_hidden = true
    address_hidden: bool
    address_protected: bool
    creditor_name: str | None
    creditor_street: str | None
    creditor_building: str | None
    creditor_postal_code: str | None
    creditor_town: str | None
    creditor_country: str | None
    creditor_iban: str | None
    partner_iban_differs: bool
    reference_type: ReferenceType
    reference: str | None
    message: str | None
    note: str | None
    approved: bool
    needs_approval: bool
    can_approve: bool
    captured_at: datetime | None
    approved_at: datetime | None
    cancelled_on: date | None
    cancel_reason: str | None
    payment_order: SupplierInvoiceOrderRef | None
    receipt_count: int
    lock_version: int
    duplicate_of: dict | None = None
    lines: list[SupplierInvoiceLineRead] = []
    payments: list[SupplierInvoicePaymentRead] = []


class SupplierInvoiceListItem(BaseModel):
    id: uuid.UUID
    number: str | None
    status: Status
    partner_id: uuid.UUID
    partner_name: str | None
    supplier_reference: str | None
    invoice_date: date | None
    due_date: date | None
    total_rappen: int
    open_rappen: int
    approved: bool
    in_payment_order: bool
    receipt_count: int


class SupplierInvoiceSummary(BaseModel):
    open_count: int
    open_rappen: int
    due_week_count: int
    due_week_rappen: int
    overdue_count: int
    overdue_rappen: int
    paid_year_count: int
    paid_year_rappen: int
    to_approve_count: int


class SupplierInvoiceListResponse(BaseModel):
    items: list[SupplierInvoiceListItem]
    summary: SupplierInvoiceSummary
    four_eyes: bool
    total: int


class SupplierInvoiceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    four_eyes: bool


class SupplierVatRate(BaseModel):
    code: str
    label: str
    rate_bp: int


class SupplierInvoiceSettingsRead(BaseModel):
    """Einstellungen fürs Formular: Vier-Augen, MWST-Pflicht und heute gültige Sätze, Methode des Buchs."""
    four_eyes: bool
    vat_enabled: bool
    vat_rates: list[SupplierVatRate]
    method: str


class SupplierInvoiceScanResult(BaseModel):
    available: bool = True
    vendor: str | None = None
    partner_id: uuid.UUID | None = None
    partner_name: str | None = None
    supplier_reference: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    amount_rappen: int | None = None
    iban: str | None = None
    reference_type: ReferenceType | None = None
    reference: str | None = None
    message: str | None = None
    from_qr: bool = False
    field_count: int = 0


class PaymentTakeoverCheck(BaseModel):
    id: uuid.UUID
    number: str | None
    partner_name: str | None
    due_date: date | None
    open_rappen: int
    issues: list[str]


class PaymentTakeoverWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    order_id: uuid.UUID | None = None
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)] | None = None
    debtor_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=70)] | None = None
    debtor_iban: Annotated[str, StringConstraints(strip_whitespace=True, min_length=15, max_length=34)] | None = None
    account_id: uuid.UUID | None = None
    execution_date: date | None = None


class PaymentTakeoverResult(BaseModel):
    order_id: uuid.UUID
    order_title: str
    added: int
    total_rappen: int
