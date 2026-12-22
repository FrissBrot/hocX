"""Rechenkern der Projektrechnung (1.19 P3) - datenbankfrei, nur Ganzzahlen in Rappen.

Regeln (Bau-Prüfung Projekt-Modul 2.2/2.3, Risiko «Doppelzählung»):

* **Ist** einer Hauptbuch-Zeile zählt genau dann zum Projekt, wenn ihr *wirksames* Projekt
  (``effective_project``: Zeile vor Transaktion) das Projekt ist. Termin und Aufgabenpaket spielen für das
  Projekt-Ist keine Rolle - nie zusätzlich über den Termin (sonst Doppelzählung).
* **Budget** = Summe der Budget-Quellen, jede genau einmal: die Termin-Budgets der Termine des Projekts
  (Summen wie die Termin-Budgetrechnung, subsumierte Zeilen ausgeschlossen), Aufgabenpaket-Budgets der
  Aufgabenpakete des Projekts (sobald es diese Verknüpfung gibt) und das direkte Kostenziel am Projekt
  (``project.budget_rappen``, zählt zum Aufwand). Dieselbe Quelle zweimal ist ein Programmfehler.
* Richtung wie die Erfolgsrechnung: Ertrag Haben − Soll, Aufwand Soll − Haben
  (``accounting_math.signed_balance``); Gruppen über ``accounting_math.roll_up``.
* Abweichung = Budget − Ist (Aufwand: negativ = überschritten; Ertrag: negativ = mehr Ertrag als geplant).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.services import accounting_math
from app.services.accounting_math import check_rappen

INCOME = "income"
EXPENSE = "expense"
RESULT_KINDS = frozenset({INCOME, EXPENSE})
SOURCE_KINDS = frozenset({"event", "task_package", "direct"})


def effective_project(line_project_id: int | None, transaction_project_id: int | None) -> int | None:
    """Wirksames Projekt einer Hauptbuch-Zeile: das Journal trägt es auf der Zeile, die einfache Buchung auf
    der Transaktion (der Trigger ``hocx_ledger_line_project`` lässt nie beide zu)."""
    return line_project_id if line_project_id is not None else transaction_project_id


@dataclass(frozen=True)
class BudgetSource:
    kind: str
    key: int
    income_rappen: int
    expense_rappen: int


def combine_budgets(sources: Iterable[BudgetSource]) -> tuple[int, int]:
    """(Ertragsbudget, Aufwandbudget) des Projekts: jede Quelle genau einmal."""
    income = 0
    expense = 0
    seen: set[tuple[str, int]] = set()
    for source in sources:
        if source.kind not in SOURCE_KINDS:
            raise ValueError(f"unbekannte Budget-Quelle {source.kind!r}")
        check_rappen(source.income_rappen, source.expense_rappen)
        if source.income_rappen < 0 or source.expense_rappen < 0:
            raise ValueError("Budget nie negativ")
        marker = (source.kind, source.key)
        if marker in seen:
            raise ValueError(f"Budget-Quelle doppelt: {marker}")
        seen.add(marker)
        income += source.income_rappen
        expense += source.expense_rappen
    return income, expense


def actual_totals(leaf_dc: Mapping[int, tuple[int, int]], kinds: Mapping[int, str]) -> tuple[int, int]:
    """(Ertrag-Ist, Aufwand-Ist) aus Soll/Haben je Ertrags-/Aufwand-Blatt."""
    income = 0
    expense = 0
    for account_id, (debit, credit) in leaf_dc.items():
        kind = kinds[account_id]
        if kind == INCOME:
            income += accounting_math.signed_balance(kind, debit, credit)
        elif kind == EXPENSE:
            expense += accounting_math.signed_balance(kind, debit, credit)
        else:
            raise ValueError("nur Ertrags-/Aufwandkonten im Ist")
    return income, expense


def account_actuals(
    leaf_dc: Mapping[int, tuple[int, int]], parents: Mapping[int, int | None], kinds: Mapping[int, str]
) -> dict[int, int]:
    """Signiertes Ist je Blatt und je Gruppe (Rollup über alle Ebenen)."""
    actual = {aid: accounting_math.signed_balance(kinds[aid], d, c) for aid, (d, c) in leaf_dc.items()}
    groups = accounting_math.roll_up(parents, {aid: {"": dc} for aid, dc in leaf_dc.items()})
    for group_id, by_currency in groups.items():
        # Eine Gruppe entsteht im Rollup nur mit mindestens einem Blatt darunter; ihre Art muss bekannt sein.
        debit, credit = by_currency[""]
        actual[group_id] = accounting_math.signed_balance(kinds[group_id], debit, credit)
    return actual


def signed_line(kind: str, debit_rappen: int, credit_rappen: int) -> int:
    """Beitrag einer Zeile zum Ergebnis des Projekts (Ertrag positiv, Aufwand negativ)."""
    check_rappen(debit_rappen, credit_rappen)
    if kind not in RESULT_KINDS:
        raise ValueError("nur Ertrags-/Aufwandkonten")
    # Ertrag: Haben − Soll; Aufwand mindert das Ergebnis um Soll − Haben - beides ist Haben − Soll.
    return credit_rappen - debit_rappen


def deviation_rappen(budget_rappen: int, actual_rappen: int) -> int:
    """Budget − Ist."""
    check_rappen(budget_rappen, actual_rappen)
    return budget_rappen - actual_rappen
