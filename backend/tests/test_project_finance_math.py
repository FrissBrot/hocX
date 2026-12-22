"""Rechenkern der Projektrechnung (app/services/project_finance_math.py, 1.19 P3) - ohne Datenbank.

Feste Rappen-Beispiele, Eigenschaftstests (Hypothesis) gegen eine unabhängige Referenz direkt auf den Rohwerten,
Typ-Grenzen (nur Ganzzahlen) und die Regel «jede Budget-Quelle genau einmal». Mutationstest (mutmut 3.8.1, 22.12.2026): alle nicht gleichwertigen Mutanten fallen hier auf. Gleichwertig und darum
überlebend: ``signed_balance(kind, …)`` → ``signed_balance(None, …)`` beim Ertrag (None ist nicht soll-normal, also
Haben − Soll wie beim Ertrag).
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import project_finance_math as m
from app.services.project_finance_math import BudgetSource


def test_effective_project_line_before_transaction():
    assert m.effective_project(7, 9) == 7
    assert m.effective_project(None, 9) == 9
    assert m.effective_project(7, None) == 7
    assert m.effective_project(None, None) is None
    assert m.effective_project(0, 9) == 0  # 0 ist eine ID, kein «leer»


def test_combine_budgets_examples():
    assert m.combine_budgets([]) == (0, 0)
    sources = [BudgetSource("event", 1, 150_000, 100_000), BudgetSource("event", 2, 0, 30_000), BudgetSource("direct", 1, 0, 10_000),
               BudgetSource("task_package", 1, 5, 7)]
    assert m.combine_budgets(sources) == (150_005, 140_007)
    # Gleiche Nummer, andere Art: verschiedene Quellen
    assert m.combine_budgets([BudgetSource("event", 1, 1, 1), BudgetSource("direct", 1, 1, 1)]) == (2, 2)


def test_combine_budgets_rejects_double_source_negative_and_unknown():
    with pytest.raises(ValueError, match="doppelt"):
        m.combine_budgets([BudgetSource("event", 3, 1, 0), BudgetSource("event", 3, 1, 0)])
    with pytest.raises(ValueError, match="^Budget nie negativ$"):
        m.combine_budgets([BudgetSource("event", 1, -1, 0)])
    with pytest.raises(ValueError, match="^Budget nie negativ$"):
        m.combine_budgets([BudgetSource("event", 1, 0, -1)])
    with pytest.raises(ValueError, match="unbekannte"):
        m.combine_budgets([BudgetSource("termin", 1, 0, 0)])
    with pytest.raises(TypeError):
        m.combine_budgets([BudgetSource("event", 1, 1.0, 0)])  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        m.combine_budgets([BudgetSource("event", 1, 0, Decimal(1))])  # type: ignore[arg-type]
    # Null ist erlaubt
    assert m.combine_budgets([BudgetSource("event", 1, 0, 0)]) == (0, 0)


def test_actual_totals_examples():
    kinds = {1: "income", 2: "expense", 3: "expense"}
    leaf = {1: (500, 120_500), 2: (80_000, 0), 3: (1_025, 13_075)}
    # Ertrag Haben − Soll, Aufwand Soll − Haben
    assert m.actual_totals(leaf, kinds) == (120_000, 80_000 - 12_050)
    with pytest.raises(ValueError, match="^nur Ertrags-/Aufwandkonten im Ist$"):
        m.actual_totals({9: (1, 0)}, {9: "asset"})
    with pytest.raises(TypeError):
        m.actual_totals({1: (1.0, 0)}, kinds)  # type: ignore[dict-item]


def test_account_actuals_rollup_examples():
    kinds = {10: "expense", 11: "expense", 12: "expense", 20: "income", 21: "income", 30: "expense"}
    parents = {10: None, 11: 10, 12: 10, 20: None, 21: 20, 30: 10}
    # 30 ist Untergruppe von 10, 12 Blatt unter 10
    parents[12] = 30
    leaf = {11: (1_000, 0), 12: (300, 50), 21: (0, 7_000)}
    actual = m.account_actuals(leaf, parents, kinds)
    assert actual == {11: 1_000, 12: 250, 21: 7_000, 30: 250, 10: 1_250, 20: 7_000}
    # Art der Gruppe unbekannt: Programmfehler, kein stiller Standard
    with pytest.raises(KeyError):
        m.account_actuals({11: (1, 0)}, {11: 99}, {11: "expense"})


def test_signed_line_and_deviation():
    assert m.signed_line("income", 100, 350) == 250
    assert m.signed_line("expense", 350, 100) == -250
    assert m.signed_line("expense", 0, 40) == 40  # Rückerstattung erhöht das Ergebnis
    with pytest.raises(ValueError, match="^nur Ertrags-/Aufwandkonten$"):
        m.signed_line("asset", 1, 0)
    with pytest.raises(TypeError):
        m.signed_line("income", True, 0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        m.signed_line("income", 0, 1.5)  # type: ignore[arg-type]
    assert m.deviation_rappen(1_000, 735) == 265
    assert m.deviation_rappen(1_000, 1_735) == -735
    with pytest.raises(TypeError):
        m.deviation_rappen(1.5, 0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        m.deviation_rappen(0, 1.5)  # type: ignore[arg-type]


amounts = st.integers(min_value=0, max_value=10**12)
leaves = st.dictionaries(st.integers(1, 40), st.tuples(amounts, amounts, st.sampled_from(["income", "expense"])), max_size=25)


@settings(max_examples=300, deadline=None)
@given(leaves=leaves)
def test_actual_totals_match_reference_and_lines(leaves):
    kinds = {aid: kind for aid, (_d, _c, kind) in leaves.items()}
    leaf = {aid: (d, c) for aid, (d, c, _k) in leaves.items()}
    income, expense = m.actual_totals(leaf, kinds)
    ref_income = sum(c - d for d, c, k in leaves.values() if k == "income")
    ref_expense = sum(d - c for d, c, k in leaves.values() if k == "expense")
    assert (income, expense) == (ref_income, ref_expense)
    # Summe der Zeilenbeiträge = Ergebnis
    assert sum(m.signed_line(k, d, c) for d, c, k in leaves.values()) == income - expense


@settings(max_examples=300, deadline=None)
@given(sources=st.lists(st.tuples(st.sampled_from(sorted(m.SOURCE_KINDS)), st.integers(1, 30), amounts, amounts), max_size=30))
def test_combine_budgets_each_source_once(sources):
    unique: dict = {}
    for kind, key, income, expense in sources:
        unique.setdefault((kind, key), (income, expense))
    objects = [BudgetSource(kind, key, income, expense) for (kind, key), (income, expense) in unique.items()]
    assert m.combine_budgets(objects) == (sum(v[0] for v in unique.values()), sum(v[1] for v in unique.values()))
    if len(unique) < len(sources):
        with pytest.raises(ValueError):
            m.combine_budgets([BudgetSource(*row) for row in sources])


@settings(max_examples=200, deadline=None)
@given(leaves=leaves, parent_of=st.dictionaries(st.integers(1, 40), st.integers(41, 45), max_size=40))
def test_account_actuals_groups_are_sums_of_children(leaves, parent_of):
    kinds = {aid: kind for aid, (_d, _c, kind) in leaves.items()}
    for group in range(41, 46):
        kinds[group] = "expense"
    leaf = {aid: (d, c) for aid, (d, c, _k) in leaves.items()}
    parents = {aid: parent_of.get(aid) for aid in leaf}
    actual = m.account_actuals(leaf, parents, kinds)
    for aid, (d, c) in leaf.items():
        assert actual[aid] == ((c - d) if kinds[aid] == "income" else (d - c))
    for group in range(41, 46):
        children = [aid for aid in leaf if parents.get(aid) == group]
        if children:
            debit = sum(leaf[a][0] for a in children)
            credit = sum(leaf[a][1] for a in children)
            assert actual[group] == debit - credit
        else:
            assert group not in actual
