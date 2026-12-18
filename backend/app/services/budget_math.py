"""Rechenkern des Budgets (Budget-Kern, hocX 1.18) - reine Funktionen ohne Datenbank.

Qualitätsregel Finanzen: Geld nur als Ganzzahl in Rappen, nie Float, keine Rundung in diesem Modul
(die Beträge kommen schon in Rappen aus dem Budget bzw. dem Hauptbuch). Getrennt vom Dienst, damit
Eigenschafts- und Mutationstests den Kern ohne Datenbank prüfen (tests/test_budget_math.py).

Das Ist (``actual_rappen``) wird bereits in der **natürlichen Richtung** der Kontoart übergeben
(Ertrag = Haben − Soll, Aufwand = Soll − Haben, siehe ``accounting_math.signed_balance``). Das Budget
ist ebenfalls in natürlicher Richtung, nicht negativ.

Überschreitung (Entscheid 18.12.): Es wird **nur gewarnt**, nie blockiert. Eine Überschreitung ist
fachlich nur beim Aufwand eine Warnung (mehr ausgegeben als budgetiert). Beim Ertrag ist ein höheres
Ist kein Problem (mehr eingenommen); dort bleibt die Zeile ohne Warnung.
"""
from __future__ import annotations

from app.services.accounting_math import check_rappen

BUDGET_KINDS = frozenset({"income", "expense"})


def remaining_rappen(budget_rappen: int, actual_rappen: int) -> int:
    """Rest zum Budget (Budget − Ist). Negativ heisst: über dem Budget."""
    check_rappen(budget_rappen, actual_rappen)
    return budget_rappen - actual_rappen


def is_over_budget(kind: str, budget_rappen: int, actual_rappen: int) -> bool:
    """Deutliche Warnung nötig? Nur beim Aufwand, wenn das Ist das Budget übersteigt (Entscheid
    18.12.: warnen + Freigabe-Hinweis, nie hart blockieren)."""
    check_rappen(budget_rappen, actual_rappen)
    return kind == "expense" and actual_rappen > budget_rappen


def usage_permille(budget_rappen: int, actual_rappen: int) -> int | None:
    """Ausnutzung in Promille (Ist/Budget · 1000), ganzzahlig abgerundet. ``None`` ohne Budget (> 0),
    damit die Oberfläche keine Division durch 0 anzeigt. Promille statt Prozent, damit ohne Float
    gerechnet wird; die Oberfläche teilt für die Anzeige durch 10."""
    check_rappen(budget_rappen, actual_rappen)
    if budget_rappen <= 0:
        return None
    # Negatives Ist (z. B. Gutschrift überwiegt) zeigt 0 % Ausnutzung statt eines negativen Werts.
    if actual_rappen <= 0:
        return 0
    return (actual_rappen * 1000) // budget_rappen
