"""Schemas der Buchhaltung F1 (1.18): Schalter, Kontenplan. Beträge immer als Ganzzahl in Rappen."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

AccountKind = Literal["asset", "liability", "equity", "income", "expense", "clearing"]
ChartKey = Literal["jugendverein", "verein"]
AccountName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
AccountNumber = Annotated[str, StringConstraints(strip_whitespace=True, max_length=9)]
AccountDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class MoneyAccountSuggestion(BaseModel):
    account_id: uuid.UUID
    finance_account_name: str
    number: str | None
    suggested_number: str | None


class AccountingSettingsRead(BaseModel):
    enabled: bool
    chart: ChartKey | None
    enabled_at: datetime | None
    # Buchungsstand des Features accounting ('full', 'read_only' oder None = nicht im Abo)
    feature: str | None
    charts: list[ChartKey]
    money_accounts: list[MoneyAccountSuggestion]


class AccountingSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    chart: ChartKey | None = None
    # Bestätigte Nummern der Geldkonten (Hauptbuchkonto-ID → Nummer), nur beim Einschalten
    money_account_numbers: dict[uuid.UUID, AccountNumber] | None = None


class AccountBalanceRead(BaseModel):
    currency: str
    debit_rappen: int
    credit_rappen: int
    balance_rappen: int


class AccountRead(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    kind: AccountKind
    number: str | None
    name: str | None
    template_key: str | None
    description: str | None
    is_group: bool
    is_system: bool
    is_archived: bool
    is_money_account: bool
    finance_account_name: str | None
    sort_index: int
    usage_count: int
    balances: list[AccountBalanceRead] = []


class AccountChartRead(BaseModel):
    fiscal_year_id: uuid.UUID | None
    start_date: date | None
    end_date: date | None
    accounts: list[AccountRead]


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: AccountKind
    name: AccountName
    number: AccountNumber | None = None
    parent_id: uuid.UUID | None = None
    is_group: bool = False
    description: AccountDescription | None = None


class AccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    number: AccountNumber | None = None
    parent_id: uuid.UUID | None = None
    description: AccountDescription | None = None
    is_archived: bool | None = None


class AccountTemplateApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template: ChartKey
