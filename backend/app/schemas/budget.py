"""Schemas des Jahresbudgets (Budget-Kern, 1.18). Beträge immer als Ganzzahl in Rappen."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints
from app.schemas.finance import MAX_RAPPEN

BudgetKind = Literal["income", "expense"]


class BudgetLineWrite(BaseModel):
    # Budgetbetrag in Rappen, nicht negativ (Ganzzahl; nie Float).
    amount_rappen: int = Field(ge=0, le=MAX_RAPPEN)
    note: Annotated[str, StringConstraints(max_length=2000)] | None = None


class BudgetLineRead(BaseModel):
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
    # True, wenn die Zeile aus einem Finanzbeschluss stammt (1860): im manuellen Budget gesperrt.
    from_decision: bool = False
    # Anzahl Beschlüsse, die in diese Zeile summiert sind (1870): > 1 = mit Nachträgen (Nachtragskredit).
    decision_count: int = 0
    # Ein Beschluss hat hier ein ehemals manuelles Budget übernommen (Hinweis «ersetzt»).
    replaced_manual_budget: bool = False


class BudgetRead(BaseModel):
    book_id: uuid.UUID | None
    currency: str
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    has_budget: bool
    lines: list[BudgetLineRead]
    income_budget_rappen: int
    income_actual_rappen: int
    expense_budget_rappen: int
    expense_actual_rappen: int
    over_count: int
