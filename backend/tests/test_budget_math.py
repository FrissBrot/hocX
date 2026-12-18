"""Rechenkern des Budgets (app/services/budget_math.py) - Qualitätsregel Finanzen 1.18.

Ohne Datenbank: feste Rappen-Beispiele, Eigenschaftstests (Hypothesis) gegen eine unabhängige
Referenz-Nachrechnung (hier im Test, bewusst anders geschrieben) und Typ-Grenzen (nur Ganzzahlen).
Ziel für Mutationstests: jeder nicht gleichwertige Mutant in ``remaining_rappen``/``is_over_budget``/
``usage_permille`` fällt hier auf.
"""
from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import budget_math as m

RAPPEN = st.integers(min_value=0, max_value=10**15)
SIGNED = st.integers(min_value=-(10**12), max_value=10**15)
KINDS = ("income", "expense")


# ── Unabhängige Referenz (bewusst anders formuliert als der Kern) ──────────────


def ref_over(kind: str, budget: int, actual: int) -> bool:
    if kind != "expense":
        return False
    return not (actual <= budget)


def ref_permille(budget: int, actual: int) -> int | None:
    if budget <= 0:
        return None
    if actual <= 0:
        return 0
    from decimal import Decimal, ROUND_FLOOR

    return int((Decimal(actual) * 1000 / Decimal(budget)).to_integral_value(rounding=ROUND_FLOOR))


# ── Feste Beispiele ────────────────────────────────────────────────────────────


def test_examples():
    assert m.remaining_rappen(500_00, 300_00) == 200_00
    assert m.remaining_rappen(500_00, 650_00) == -150_00
    # Aufwand über Budget -> Warnung; genau auf dem Budget -> keine Warnung.
    assert m.is_over_budget("expense", 500_00, 650_00) is True
    assert m.is_over_budget("expense", 500_00, 500_00) is False
    # Ertrag über "Budget" ist keine Warnung (mehr eingenommen ist gut).
    assert m.is_over_budget("income", 500_00, 900_00) is False
    assert m.usage_permille(500_00, 250_00) == 500
    assert m.usage_permille(0, 100_00) is None
    assert m.usage_permille(500_00, -10_00) == 0
    # Abrundung: 499/500 = 0.998 -> 998 Promille (nicht aufgerundet).
    assert m.usage_permille(500, 499) == 998


def test_rappen_only():
    with pytest.raises(TypeError):
        m.remaining_rappen(1.0, 2)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        m.is_over_budget("expense", True, 1)  # bool ist kein Betrag
    with pytest.raises(TypeError):
        m.usage_permille(1, 2.5)  # type: ignore[arg-type]


# ── Eigenschaften gegen die Referenz ───────────────────────────────────────────


@given(budget=RAPPEN, actual=SIGNED)
@settings(max_examples=300)
def test_remaining_matches_reference(budget, actual):
    assert m.remaining_rappen(budget, actual) == budget - actual


@given(kind=st.sampled_from(KINDS + ("asset",)), budget=RAPPEN, actual=SIGNED)
@settings(max_examples=300)
def test_over_matches_reference(kind, budget, actual):
    assert m.is_over_budget(kind, budget, actual) == ref_over(kind, budget, actual)


@given(budget=RAPPEN, actual=SIGNED)
@settings(max_examples=300)
def test_permille_matches_reference(budget, actual):
    assert m.usage_permille(budget, actual) == ref_permille(budget, actual)
