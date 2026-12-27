"""Schemas für Finanzbücher (FB, 1.18)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

BookName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
BookCurrency = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
BookMethod = Literal["cashbook", "double"]
BookChart = Literal["jugendverein", "verein"]


class FinanceBookCreate(BaseModel):
    name: BookName
    method: BookMethod
    # Kontenrahmen-Vorlage: Pflicht bei method=double, bei cashbook ignoriert/leer.
    chart: BookChart | None = None
    # Ohne Angabe die Organisationswährung.
    currency: BookCurrency | None = None


class FinanceBookRename(BaseModel):
    name: BookName


class FinanceBookRead(BaseModel):
    id: uuid.UUID
    name: str
    method: BookMethod
    chart: BookChart | None
    currency: str
    is_default: bool
    is_archived: bool
    created_at: datetime
    # Rückweg doppelt -> Kassenbuch (1.19): erster Tag im Kassenbuch bzw. geplante Umstellung
    cashbook_since: date | None = None
    cashbook_planned_from: date | None = None


class MethodBackBlockerRead(BaseModel):
    code: str  # receivables | fees | payables | credits | balances | future_entries
    count: int
    amount_rappen: int
    details: list[str]


class MethodBackCheckRead(BaseModel):
    book_id: uuid.UUID
    effective_from: date
    effective_label: str
    immediate: bool
    planned: bool
    allowed: bool
    blockers: list[MethodBackBlockerRead]
    closed_years: int
    open_years_before: int


class MethodBackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Pflicht-Häkchen «Ich habe verstanden» (serverseitig geprüft)
    understood: bool


# ── Methode umstellen (1.19 Finanz-Reste C3) ──────────────────────────────────


class BookMethodSwitch(BaseModel):
    """Kassenbuch -> doppelte Buchhaltung. Ohne Kontenrahmen gilt der des Buchs (falls schon gewählt)."""

    chart: BookChart | None = None


class MethodPreviewLine(BaseModel):
    account_number: str | None
    account_name: str
    debit_rappen: int
    credit_rappen: int
    currency: str


class MethodPreviewEntry(BaseModel):
    entry_date: date
    description: str
    kind: Literal["receivable", "payable"]
    document_number: str | None
    lines: list[MethodPreviewLine]


class BookMethodPreview(BaseModel):
    """Genau die Eröffnungsbuchungen, die die Umstellung schreiben würde (nichts gespeichert)."""

    book_id: uuid.UUID
    chart: BookChart
    accounts_added: int
    receivables: int
    receivables_rappen: int
    payables: int
    payables_rappen: int
    skipped: list[str]
    entries: list[MethodPreviewEntry]
