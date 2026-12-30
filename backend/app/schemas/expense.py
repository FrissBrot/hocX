"""Auslagen (1.20 K13 FU4)."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class ExpenseLineWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID | None = None
    spent_on: date
    description: str = Field(min_length=1, max_length=200)
    amount_rappen: int = Field(ge=1, le=1_000_000_000)


class ExpenseWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    project_id: uuid.UUID | None = None
    payee_iban: str | None = Field(default=None, max_length=42)
    lines: list[ExpenseLineWrite] = Field(min_length=1, max_length=50)
    lock_version: int | None = None


class ExpenseSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lock_version: int | None = None


class ExpenseAccountChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_id: uuid.UUID
    expense_account_id: uuid.UUID


class ExpenseAccountsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # anderes Buch (setzt die Konten zurück); ohne Angabe bleibt das Buch
    book_id: uuid.UUID | None = None
    lines: list[ExpenseAccountChoice] = Field(default_factory=list, max_length=50)


class ExpensePay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finance_account_id: uuid.UUID
    paid_on: date


class ExpenseOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: uuid.UUID


class ExpenseFileRead(BaseModel):
    id: uuid.UUID
    line_id: uuid.UUID | None
    name: str
    mime_type: str | None
    scan_status: str
    size_bytes: int | None = None


class ExpenseLineRead(BaseModel):
    id: uuid.UUID
    position: int
    spent_on: date
    description: str
    amount_rappen: int
    expense_account_id: uuid.UUID | None = None


class ExpenseRead(BaseModel):
    id: uuid.UUID
    status: str
    title: str
    book_id: uuid.UUID
    book_name: str
    project_id: uuid.UUID | None = None
    project_title: str | None = None
    # IBAN nur für die anfragende Person bzw. mit Kontaktdaten-Recht, sonst maskiert
    payee_iban: str | None = None
    payee_iban_masked: bool = False
    # über einen Auslagen-Link eingereicht: Kontoangabe kam ohne Login, vor der Auszahlung prüfen (FU5)
    via_link: bool = False
    via_link_issuer: str | None = None
    currency: str
    total_rappen: int
    requester_name: str | None = None
    is_mine: bool
    approval_id: uuid.UUID | None = None
    approval_revision: int | None = None
    approval_status: str | None = None
    reason: str | None = None
    submitted_at: datetime | None = None
    decided_at: datetime | None = None
    paid: bool = False
    open_rappen: int | None = None
    in_payment_order: bool = False
    supplier_invoice_number: str | None = None
    lock_version: int
    can_edit: bool
    can_submit: bool
    can_set_accounts: bool
    can_pay: bool
    lines: list[ExpenseLineRead]
    files: list[ExpenseFileRead]


class ExpenseSummary(BaseModel):
    id: uuid.UUID
    status: str
    title: str
    total_rappen: int
    currency: str
    paid: bool
    updated_at: datetime


class ExpenseList(BaseModel):
    items: list[ExpenseSummary]


class ExpenseFileUpload(BaseModel):
    created: list[ExpenseFileRead]
    rejected: list[dict]
