"""Antwort-Schemas der Finanz-Diagramme (FD, 1.18). Alle Beträge in Rappen (Ganzzahl); nur Aggregate,
nie Personendaten."""
from __future__ import annotations

import uuid

from pydantic import BaseModel


class BookRefRead(BaseModel):
    id: uuid.UUID
    name: str
    method: str
    is_default: bool


class GroupRefRead(BaseModel):
    id: uuid.UUID
    number: str | None = None
    name: str
    kind: str
    depth: int


class GroupPointRead(BaseModel):
    name: str
    number: str | None = None
    current_rappen: int
    prior_rappen: int


class GroupYearRead(BaseModel):
    current_label: str | None = None
    prior_label: str | None = None
    income: list[GroupPointRead] = []
    expense: list[GroupPointRead] = []


class MonthTrendPointRead(BaseModel):
    month: str
    current_net_rappen: int
    prior_net_rappen: int | None = None


class ProjectionRead(BaseModel):
    fiscal_year_label: str | None = None
    income_to_date_rappen: int
    expense_to_date_rappen: int
    result_to_date_rappen: int
    income_projected_rappen: int
    expense_projected_rappen: int
    result_projected_rappen: int
    elapsed_days: int
    total_days: int


class OpenItemsPointRead(BaseModel):
    month: str
    overdue_rappen: int
    open_rappen: int


class AccountBalancePointRead(BaseModel):
    account_name: str
    book_name: str | None = None
    balance_rappen: int


class FinanceChartsRead(BaseModel):
    currency: str
    consolidated: bool
    book_id: uuid.UUID | None = None
    book_name: str | None = None
    books: list[BookRefRead] = []
    group_year: GroupYearRead
    month_trend: list[MonthTrendPointRead] = []
    projection: ProjectionRead | None = None
    open_items: list[OpenItemsPointRead] = []
    account_balances: list[AccountBalancePointRead] = []
    # Filter (nur Einzelbuch): verfügbare Gruppen, aktive Gruppe/Zeitraum.
    groups: list[GroupRefRead] = []
    group_id: uuid.UUID | None = None
    period: str = "full"
