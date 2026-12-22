"""Projekt als Kostenstelle (1.19 P3): Budget/Ist/Abweichung und Buchungsliste je Projekt. Beträge in Rappen."""
from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel


class ProjectFinanceEventBudget(BaseModel):
    """Ein Termin-Budget als Quelle des Projektbudgets (Summen wie die Termin-Budgetrechnung)."""
    event_id: uuid.UUID
    # Titel nur für sichtbare Termine (finance_event_service), sonst null («Termin nicht sichtbar»)
    event_title: str | None = None
    event_date: date | None = None
    income_budget_rappen: int
    expense_budget_rappen: int
    over_count: int


class ProjectFinanceAccount(BaseModel):
    account_id: uuid.UUID
    number: str | None
    name: str | None
    kind: str
    is_group: bool
    parent_id: uuid.UUID | None
    # Summe der Budgetzeilen dieses Kontos über die Termin-Budgets (null = nicht budgetiert); die Summen oben
    # rechnen je Termin-Budget ohne subsumierte Zeilen
    budget_rappen: int | None
    actual_rappen: int


class ProjectFinances(BaseModel):
    project_id: uuid.UUID
    book_id: uuid.UUID | None
    currency: str
    fiscal_year_id: uuid.UUID | None
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    event_budgets: list[ProjectFinanceEventBudget]
    # Direktes Kostenziel am Projekt (project.budget_rappen) für die ganze Projektdauer: getrennt von den
    # Jahresbudgets, gegen den Aufwand aller Jahre dieses Buchs (nur im Buch in der Währung der Organisation)
    direct_budget_rappen: int | None
    direct_expense_actual_rappen: int = 0
    direct_remaining_rappen: int | None = None
    income_budget_rappen: int
    expense_budget_rappen: int
    result_budget_rappen: int
    income_actual_rappen: int
    expense_actual_rappen: int
    result_actual_rappen: int
    # Aufwand: Budget − Ist (negativ = überschritten); Ertrag: Ist − Budget (negativ = weniger als geplant)
    expense_remaining_rappen: int
    income_deviation_rappen: int
    line_count: int
    accounts: list[ProjectFinanceAccount]
    # Hinweise (zählen nicht zum Ist, werden nie still korrigiert): Buchungen auf Termine des Projekts ohne
    # Projekt, und Zeilen, deren Termin zu einem anderen Projekt gehört
    unassigned_line_count: int
    unassigned_result_rappen: int
    conflicting_line_count: int
    # Termin-Budgets auf Terminen, die die Person nicht sieht: in den Summen enthalten, nicht einzeln gezeigt
    hidden_event_budget_count: int = 0


class ProjectFinanceLine(BaseModel):
    entry_id: uuid.UUID
    entry_number: int | None
    entry_date: date
    source: str
    description: str
    text: str | None
    # Kassenbuch-Buchung (einfache Buchung), sonst null (Journal/Rechnung)
    transaction_id: uuid.UUID | None
    account_id: uuid.UUID
    account_number: str | None
    account_name: str | None
    kind: str
    debit_rappen: int
    credit_rappen: int
    # Beitrag zum Projektergebnis (Ertrag positiv, Aufwand negativ); Summe über alle Zeilen = Ergebnis-Ist
    signed_rappen: int
    event_id: uuid.UUID | None
    event_title: str | None = None


class ProjectFinanceLinePage(BaseModel):
    items: list[ProjectFinanceLine]
    has_more: bool
