"""Schemas des Aufgabenpaket-Budgets je Aufgabenpaket (Kostenstelle) (Paket 3b, 1.18). Beträge immer
als Ganzzahl in Rappen; das Ist rechnet der Dienst unabhängig aus den Hauptbuch-Zeilen des
Aufgabenpakets. Spiegelt die Schemas des Projekt-/Lagerbudgets (project_budget.py), nur mit dem
Aufgabenpaket (Name) statt dem Termin (Titel/Datum)."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints
from app.schemas.finance import MAX_RAPPEN

BudgetKind = Literal["income", "expense"]


class TaskPackageBudgetLineWrite(BaseModel):
    # Budgetbetrag in Rappen, nicht negativ und höchstens 999 999 999.99 (wie Rechnungen; Ganzzahl, nie Float).
    amount_rappen: int = Field(ge=0, le=MAX_RAPPEN)
    note: Annotated[str, StringConstraints(max_length=2000)] | None = None


class TaskPackageBudgetLineRead(BaseModel):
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


class TaskPackageBudgetDetail(BaseModel):
    """Aufgabenpaket-Budget eines Aufgabenpakets mit Zeilen (Detailansicht)."""

    task_package_id: uuid.UUID
    task_package_name: str
    is_active: bool
    book_id: uuid.UUID | None
    currency: str
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    has_budget: bool
    note: str | None
    lines: list[TaskPackageBudgetLineRead]
    income_budget_rappen: int
    income_actual_rappen: int
    expense_budget_rappen: int
    expense_actual_rappen: int
    # Rest zum Aufwandbudget (Budget − Ist); negativ = über dem Budget.
    expense_remaining_rappen: int
    over_count: int


class TaskPackageBudgetSummary(BaseModel):
    """Eine Zeile je Aufgabenpaket in der Übersicht (Soll/Ist/Rest je Aufgabenpaket)."""

    task_package_id: uuid.UUID
    task_package_name: str
    is_active: bool
    income_budget_rappen: int
    income_actual_rappen: int
    expense_budget_rappen: int
    expense_actual_rappen: int
    # Rest zum Aufwandbudget (Budget − Ist); negativ = über dem Budget.
    expense_remaining_rappen: int
    over_count: int


class TaskPackageBudgetOverview(BaseModel):
    """Aufgabenpaket-Budgets eines Buchs und Geschäftsjahres, eine Zeile je Aufgabenpaket."""

    book_id: uuid.UUID | None
    currency: str
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    items: list[TaskPackageBudgetSummary]
    income_budget_rappen: int
    income_actual_rappen: int
    expense_budget_rappen: int
    expense_actual_rappen: int
    over_count: int
