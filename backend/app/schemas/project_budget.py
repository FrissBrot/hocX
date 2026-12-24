"""Schemas des Projekt-/Lagerbudgets je Termin (Anlass) (Paket 3, 1.18). Beträge immer als Ganzzahl
in Rappen; das Ist rechnet der Dienst unabhängig aus den Hauptbuch-Zeilen des Anlasses."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints
from app.schemas.finance import MAX_RAPPEN

BudgetKind = Literal["income", "expense"]


class ProjectBudgetLineWrite(BaseModel):
    # Budgetbetrag in Rappen, nicht negativ (Ganzzahl; nie Float).
    amount_rappen: int = Field(ge=0, le=MAX_RAPPEN)
    note: Annotated[str, StringConstraints(max_length=2000)] | None = None


class ProjectBudgetLineRead(BaseModel):
    line_id: uuid.UUID
    account_id: uuid.UUID
    number: str | None
    name: str | None
    kind: BudgetKind
    is_group: bool
    parent_id: uuid.UUID | None
    budget_rappen: int
    actual_rappen: int
    remaining_rappen: int
    over_budget: bool
    # Ausnutzung in Promille (Ist/Budget · 1000); None ohne Budget > 0.
    usage_permille: int | None
    # True, wenn ein übergeordnetes Konto ebenfalls budgetiert ist (zählt nicht in die Summen).
    subsumed: bool
    note: str | None
    lock_version: int


class ProjectBudgetDetail(BaseModel):
    """Projekt-/Lagerbudget eines Termins mit Zeilen (Detailansicht)."""

    event_id: uuid.UUID
    event_title: str
    event_date: date
    event_end_date: date | None
    is_cancelled: bool
    book_id: uuid.UUID | None
    currency: str
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    has_budget: bool
    note: str | None
    lines: list[ProjectBudgetLineRead]
    income_budget_rappen: int
    income_actual_rappen: int
    expense_budget_rappen: int
    expense_actual_rappen: int
    # Rest zum Aufwandbudget (Budget − Ist); negativ = über dem Budget.
    expense_remaining_rappen: int
    over_count: int


class ProjectBudgetSummary(BaseModel):
    """Eine Zeile je Termin in der Übersicht (Soll/Ist/Rest je Termin)."""

    event_id: uuid.UUID
    event_title: str
    event_date: date
    event_end_date: date | None
    is_cancelled: bool
    income_budget_rappen: int
    income_actual_rappen: int
    expense_budget_rappen: int
    expense_actual_rappen: int
    # Rest zum Aufwandbudget (Budget − Ist); negativ = über dem Budget.
    expense_remaining_rappen: int
    over_count: int


class ProjectBudgetOverview(BaseModel):
    """Projekt-/Lagerbudgets eines Buchs und Geschäftsjahres, eine Zeile je Termin."""

    book_id: uuid.UUID | None
    currency: str
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    items: list[ProjectBudgetSummary]
    income_budget_rappen: int
    income_actual_rappen: int
    expense_budget_rappen: int
    expense_actual_rappen: int
    over_count: int
