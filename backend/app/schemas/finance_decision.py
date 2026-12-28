"""Schemas des Finanzbeschlusses (1860, Finanz-Grossausbau Paket 2). Beträge immer als Ganzzahl in
Rappen (nie Float)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints
from app.schemas.finance import MAX_RAPPEN

DecisionStatus = Literal["draft", "decided"]
DecisionKind = Literal["income", "expense"]

Title = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Note = Annotated[str, StringConstraints(max_length=2000)]


class FinanceDecisionCreate(BaseModel):
    # Protokoll-Element, zu dem der Beschluss gehört (genau einer je Element).
    element_id: uuid.UUID
    # Buch/Jahr wie der übrige Finanzteil (None = Standardbuch bzw. laufendes Jahr).
    book: uuid.UUID | None = None
    fiscal_year: uuid.UUID | None = None
    # Budgetiertes Ertrags-/Aufwandkonto oder -Gruppe.
    account_id: uuid.UUID
    title: Title
    amount_rappen: int = Field(ge=0, le=MAX_RAPPEN)
    note: Note | None = None


class FinanceDecisionUpdate(BaseModel):
    account_id: uuid.UUID | None = None
    title: Title | None = None
    amount_rappen: int | None = Field(default=None, ge=0, le=MAX_RAPPEN)
    note: Note | None = None
    expected_lock_version: int | None = None


class FinanceDecisionSupplement(BaseModel):
    """Ein Beschluss in der Nachtrags-Liste eines Kontos (Verlauf). Betrag in Rappen (Ganzzahl)."""

    id: uuid.UUID
    title: str
    amount_rappen: int
    status: DecisionStatus
    decided_at: datetime | None
    is_current: bool


class FinanceDecisionRead(BaseModel):
    id: uuid.UUID
    element_id: uuid.UUID
    status: DecisionStatus
    decided_at: datetime | None
    editable: bool
    title: str
    note: str | None
    # Eigener Betrag dieses Beschlusses.
    amount_rappen: int
    # Budgetiertes Konto und sein Ist im Geschäftsjahr (unabhängig aus dem Hauptbuch gerechnet).
    account_id: uuid.UUID
    account_number: str | None
    account_name: str | None
    account_kind: DecisionKind
    account_is_group: bool
    book_id: uuid.UUID | None
    currency: str
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    # Beschlossenes Gesamtbudget des Kontos = Summe aller Beschlüsse (Nachtragskredit). Ist/Rest/
    # Ausnutzung/Überschreitung beziehen sich auf diese Gesamtsumme.
    budget_total_rappen: int
    actual_rappen: int
    remaining_rappen: int
    over_budget: bool
    # Ausnutzung in Promille (Ist/Budget · 1000); None ohne beschlossenen Betrag > 0.
    usage_permille: int | None
    # Dieser Beschluss hat beim Anlegen ein manuelles Budget übernommen (Hinweis «ersetzt»).
    replaced_manual_budget: bool
    # Alle Beschlüsse desselben Kontos (Nachträge) in Anlagereihenfolge, inkl. diesem.
    supplements: list[FinanceDecisionSupplement]
    lock_version: int
