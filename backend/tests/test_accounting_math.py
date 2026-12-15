"""Rechenkern des Kontenplans (app/services/accounting_math.py) - Qualitätsregel Finanzen 1.18.

Ohne Datenbank: Beispiele mit festen Rappen-Werten, Eigenschaftstests (Hypothesis) gegen eine
unabhängige Referenz-Nachrechnung (hier im Test, direkt auf den Rohwerten) und Typ-Grenzen
(nur Ganzzahlen). Mutationstest (mutmut 3.8.1, 15.12.2026, 75 Mutanten; Endlosschleifen fängt die
Zeitüberschreitung): alle nicht gleichwertigen Mutanten fallen hier auf. Gleichwertig und darum überlebend: ``opening_rappen > 0`` → ``>= 0`` (0 addiert nichts) und
``candidate < limit`` → ``<= limit`` in ``suggest_numbers`` (die Grenze selbst wird nie vorgeschlagen).
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import accounting_math as m

KINDS = ("asset", "liability", "equity", "income", "expense", "clearing")
RAPPEN = st.integers(min_value=0, max_value=10**15)
SIGNED_RAPPEN = st.integers(min_value=-(10**15), max_value=10**15)


# ── Referenz (bewusst anders geschrieben als der Kern) ────────────────────────


def ref_signed(kind: str, debit: int, credit: int) -> int:
    sign = {"asset": 1, "expense": 1, "liability": -1, "equity": -1, "income": -1, "clearing": -1}[kind]
    return sign * (debit - credit)


def ref_with_opening(kind: str, debit: int, credit: int, opening: int) -> tuple[int, int]:
    if kind == "income" or kind == "expense":
        return debit, credit
    return debit + max(opening, 0), credit + max(-opening, 0)


def ref_roll_up(parents: dict, leaves: dict) -> dict:
    def ancestors(account):
        chain, group = [], parents.get(account)
        while group is not None:
            chain.append(group)
            group = parents.get(group)
        return chain

    result: dict = {}
    for account, by_currency in leaves.items():
        for group in ancestors(account):
            for currency, (debit, credit) in by_currency.items():
                cell = result.setdefault(group, {}).setdefault(currency, [0, 0])
                cell[0] += debit
                cell[1] += credit
    return {group: {c: (v[0], v[1]) for c, v in cur.items()} for group, cur in result.items()}


# ── Beispiele ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("kind", "debit", "credit", "expected"),
    [
        ("asset", 1500, 200, 1300), ("expense", 1, 0, 1), ("asset", 0, 5, -5),
        ("liability", 200, 1500, 1300), ("equity", 0, 7, 7), ("income", 3, 10, 7), ("clearing", 10, 3, -7),
        ("income", 0, 0, 0),
    ],
)
def test_signed_balance_examples(kind, debit, credit, expected):
    assert m.signed_balance(kind, debit, credit) == expected


@pytest.mark.parametrize(
    ("kind", "opening", "expected"),
    [
        ("asset", 500, (600, 20)), ("asset", -500, (100, 520)), ("liability", -300, (100, 320)),
        ("clearing", 1, (101, 20)), ("equity", 0, (100, 20)),
        ("income", 999, (100, 20)), ("expense", -999, (100, 20)),
    ],
)
def test_with_opening_examples(kind, opening, expected):
    assert m.with_opening(kind, 100, 20, opening) == expected


def test_roll_up_two_levels_and_currencies():
    # 3 Aufwand (Gruppe) → 33 Pfingstlager (Gruppe) → 331, 332; 31 direkt unter 3; 9 ohne Gruppe
    parents = {3: None, 33: 3, 331: 33, 332: 33, 31: 3, 9: None}
    leaves = {331: {"CHF": (1000, 0)}, 332: {"CHF": (250, 50), "EUR": (7, 0)}, 31: {"CHF": (5, 0)}, 9: {"CHF": (1, 1)}}
    totals = m.roll_up(parents, leaves)
    assert totals == {33: {"CHF": (1250, 50), "EUR": (7, 0)}, 3: {"CHF": (1255, 50), "EUR": (7, 0)}}


def test_roll_up_stops_on_cycle():
    assert m.roll_up({1: 2, 2: 1}, {1: {"CHF": (5, 0)}}) == {2: {"CHF": (5, 0)}}
    # Zyklus oberhalb des Kontos: jede Gruppe zählt genau einmal
    assert m.roll_up({1: 2, 2: 3, 3: 2}, {1: {"CHF": (5, 1)}}) == {2: {"CHF": (5, 1)}, 3: {"CHF": (5, 1)}}


def test_suggest_numbers_skips_taken_and_reserved_and_stops_at_limit():
    assert m.suggest_numbers(4, start=111, taken={"112"}, reserved={"114"}, limit=200) == ["111", "113", "115", "116"]
    assert m.suggest_numbers(3, start=198, taken={"199"}, reserved=(), limit=200) == ["198", None, None]
    assert m.suggest_numbers(0, start=111, taken=(), reserved=(), limit=200) == []
    assert m.suggest_numbers(2, start=111, taken=(), reserved=(), limit=112) == ["111", None]


@pytest.mark.parametrize("value", [1.0, True, "5", None, Decimal("1")])
@pytest.mark.parametrize("position", [0, 1, 2])
def test_only_integer_rappen(value, position):
    """Jedes Argument einzeln: Fliesskomma, Wahrheitswert, Text, Decimal sind kein Rappen-Betrag."""
    args = [0, 0, 0]
    args[position] = value
    message = r"^Beträge nur als Ganzzahl in Rappen$"
    with pytest.raises(TypeError, match=message):
        m.with_opening("asset", *args)
    if position < 2:
        with pytest.raises(TypeError, match=message):
            m.signed_balance("asset", args[0], args[1])
        with pytest.raises(TypeError, match=message):
            m.roll_up({1: 2}, {1: {"CHF": (args[0], args[1])}})


# ── Eigenschaften gegen die Referenz ─────────────────────────────────────────


@given(st.sampled_from(KINDS), RAPPEN, RAPPEN)
def test_signed_balance_matches_reference(kind, debit, credit):
    assert m.signed_balance(kind, debit, credit) == ref_signed(kind, debit, credit)


@given(st.sampled_from(KINDS), RAPPEN, RAPPEN, SIGNED_RAPPEN)
def test_with_opening_matches_reference_and_keeps_balance(kind, debit, credit, opening):
    result = m.with_opening(kind, debit, credit, opening)
    assert result == ref_with_opening(kind, debit, credit, opening)
    assert result[0] >= 0 and result[1] >= 0
    if kind not in ("income", "expense"):
        # Bestand = Anfangsbestand + Bewegung (Soll - Haben)
        assert result[0] - result[1] == opening + debit - credit


@st.composite
def trees(draw):
    """Zufälliger Kontenplan mit höchstens zwei Gruppen-Ebenen über einem Konto."""
    tops = draw(st.lists(st.integers(1, 9), min_size=1, max_size=3, unique=True))
    parents: dict[int, int | None] = {top: None for top in tops}
    subs = []
    for index in range(draw(st.integers(0, 4))):
        sub = 100 + index
        parents[sub] = draw(st.sampled_from(tops))
        subs.append(sub)
    leaves = {}
    for index in range(draw(st.integers(1, 12))):
        leaf = 1000 + index
        parents[leaf] = draw(st.sampled_from([None, *tops, *subs]))
        leaves[leaf] = draw(st.dictionaries(st.sampled_from(["CHF", "EUR"]), st.tuples(RAPPEN, RAPPEN), min_size=1, max_size=2))
    return parents, leaves


@settings(max_examples=300)
@given(trees())
def test_roll_up_matches_reference_and_conserves_totals(tree):
    parents, leaves = tree
    totals = m.roll_up(parents, leaves)
    assert totals == ref_roll_up(parents, leaves)
    # Summe der obersten Gruppen + Konten ohne Gruppe = Summe aller Konten (je Währung, nichts geht verloren)
    for currency in ("CHF", "EUR"):
        all_leaves = sum(cur.get(currency, (0, 0))[0] - cur.get(currency, (0, 0))[1] for cur in leaves.values())
        tops = sum(
            cur.get(currency, (0, 0))[0] - cur.get(currency, (0, 0))[1]
            for group, cur in totals.items() if parents.get(group) is None
        )
        loose = sum(
            cur.get(currency, (0, 0))[0] - cur.get(currency, (0, 0))[1]
            for leaf, cur in leaves.items() if parents.get(leaf) is None
        )
        assert tops + loose == all_leaves


@given(
    st.integers(0, 10), st.integers(100, 190),
    st.sets(st.integers(100, 210).map(str), max_size=30), st.sets(st.integers(100, 210).map(str), max_size=10),
)
def test_suggest_numbers_properties(count, start, taken, reserved):
    result = m.suggest_numbers(count, start=start, taken=taken, reserved=reserved, limit=200)
    assert len(result) == count
    given_numbers = [number for number in result if number is not None]
    assert len(set(given_numbers)) == len(given_numbers)
    assert not (set(given_numbers) & (taken | reserved))
    assert all(start <= int(number) < 200 for number in given_numbers)
    assert given_numbers == sorted(given_numbers, key=int)
    # Lückenlos: jede übersprungene Nummer zwischen start und dem letzten Vorschlag ist belegt
    if given_numbers:
        skipped = {str(n) for n in range(start, int(given_numbers[-1]))} - set(given_numbers)
        assert skipped <= taken | reserved
    # None erst, wenn bis zur Grenze nichts mehr frei ist
    if None in result:
        free = {str(n) for n in range(start, 200)} - taken - reserved - set(given_numbers)
        assert not free
