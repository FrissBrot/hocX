"""Rechenkern der Verrechnung (1.19 P8): Golden-Fälle von Hand, Eigenschaften mit Hypothesis gegen eine unabhängige
Nachrechnung über ``Fraction``.

Mutationstest (gezielte Mutanten, 27.12.2026, je Mutant ein Lauf dieser Datei): Gruppierung nur nach Tätigkeit (ohne
Satz), Positionsbetrag +49 statt +50, Zeilenbetrag um 1 Rp verfälscht (je Eintrag statt je Zeile gerundet), offener
Betrag ohne Gruppierung, 200er-Grenze ``>=``, Fingerabdruck ohne Sortierung, Einträge mit 0 Minuten zugelassen - alle
sieben getötet.
"""
from __future__ import annotations

from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import project_billing_math as bm


def _round_half_up(value: Fraction) -> int:
    return int((value + Fraction(1, 2)) // 1)


# ── Golden ───────────────────────────────────────────────────────────────


def test_golden_quarter_hours():
    items = [bm.TimeItem(key=1, activity="montage", rate_rappen=12000, minutes=45),
             bm.TimeItem(key=2, activity="montage", rate_rappen=12000, minutes=15),
             bm.TimeItem(key=3, activity="planung", rate_rappen=14000, minutes=15),
             bm.TimeItem(key=4, activity="montage", rate_rappen=12500, minutes=30)]
    lines = bm.plan(items, [bm.ChargeItem(key=9, quantity_hundredths=2400, unit_rappen=350)], ["montage", "planung"])
    assert [(l.source, l.activity, l.quantity_hundredths, l.unit_rappen, l.amount_rappen, l.items) for l in lines] == [
        ("time", "montage", 100, 12000, 12000, [1, 2]),
        ("time", "montage", 50, 12500, 6250, [4]),
        ("time", "planung", 25, 14000, 3500, [3]),
        ("charge", None, 2400, 350, 8400, [9]),
    ]
    assert bm.lines_total_rappen(lines) == 12000 + 6250 + 3500 + 8400


def test_golden_six_minutes_single_rounding_per_line():
    # 18 + 12 = 30 min × 133.33 = 66.665 → 66.67; je Eintrag gerundet wären es 40.00 + 26.67 = 66.67 (hier gleich),
    # aber 3 × 6 min × 133.33: je Eintrag 13.33 × 3 = 39.99, je Zeile 0.30 h × 133.33 = 39.999 → 40.00
    (line,) = bm.time_lines([bm.TimeItem(key=i, activity="a", rate_rappen=13333, minutes=6) for i in range(3)])
    assert (line.quantity_hundredths, line.amount_rappen) == (30, 4000)


def test_charge_amount_and_limits():
    assert bm.charge_amount_rappen(333, 333) == 1109  # 3.33 × 3.33 = 11.0889
    assert bm.charge_amount_rappen(50, 1) == 1  # 0.5 Rp → 1 Rp (kaufmännisch)
    assert bm.charge_amount_rappen(49, 1) == 0
    for quantity, unit in ((0, 100), (100_000_001, 1), (1, -1), (1, 100_000_001)):
        with pytest.raises(ValueError):
            bm.charge_amount_rappen(quantity, unit)
    with pytest.raises(TypeError):
        bm.charge_amount_rappen(1.5, 100)  # type: ignore[arg-type]


def test_rejects_zero_minutes_and_non_exact_hours():
    with pytest.raises(ValueError):
        bm.time_lines([bm.TimeItem(key=1, activity="a", rate_rappen=100, minutes=0)])
    with pytest.raises(ValueError):
        bm.time_lines([bm.TimeItem(key=1, activity="a", rate_rappen=100, minutes=7)])


def test_line_limit():
    charges = [bm.ChargeItem(key=i, quantity_hundredths=100, unit_rappen=100) for i in range(200)]
    assert len(bm.plan([], charges)) == 200
    with pytest.raises(OverflowError):
        bm.plan([], [*charges, bm.ChargeItem(key=999, quantity_hundredths=100, unit_rappen=100)])


def test_preview_hash_stable_and_sensitive():
    base = {"entries": [("a", 15, 12000)], "account": "x"}
    assert bm.preview_hash(base) == bm.preview_hash(dict(reversed(list(base.items()))))
    assert bm.preview_hash(base) != bm.preview_hash({**base, "entries": [("a", 15, 12001)]})


# ── Eigenschaften ────────────────────────────────────────────────────────

_minutes = st.sampled_from([6, 12, 15, 18, 30, 45, 60, 90, 120, 480, 1440])
_items = st.lists(st.tuples(st.sampled_from(["a", "b", "c"]), st.integers(0, 50_000), _minutes), min_size=1, max_size=60)


@settings(max_examples=300, deadline=None)
@given(_items)
def test_lines_equal_independent_fraction_and_cover_every_item_once(rows):
    items = [bm.TimeItem(key=i, activity=a, rate_rappen=r, minutes=m) for i, (a, r, m) in enumerate(rows)]
    lines = bm.time_lines(items)
    # jede Leistung genau einmal
    covered = [key for line in lines for key in line.items]
    assert sorted(covered) == list(range(len(items)))
    # unabhängige Nachrechnung je (Tätigkeit, Satz) mit Fraction
    groups: dict[tuple, int] = {}
    for a, r, m in rows:
        groups[(a, r)] = groups.get((a, r), 0) + m
    expected = {key: _round_half_up(Fraction(m, 60) * key[1]) for key, m in groups.items()}
    assert {(l.activity, l.unit_rappen): l.amount_rappen for l in lines} == expected
    assert {(l.activity, l.unit_rappen): l.quantity_hundredths for l in lines} == {
        key: int(Fraction(m * 100, 60)) for key, m in groups.items()}
    assert bm.lines_total_rappen(lines) == sum(expected.values())
    # offener Betrag (Nachkalkulation, Sicht des Assistenten) = Summe der Zeilen
    assert bm.open_amount_rappen(rows) == sum(expected.values())


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(st.integers(1, 100_000), st.integers(0, 1_000_000)), min_size=1, max_size=50))
def test_charge_lines_independent(rows):
    lines = bm.charge_lines([bm.ChargeItem(key=i, quantity_hundredths=q, unit_rappen=u) for i, (q, u) in enumerate(rows)])
    assert [l.amount_rappen for l in lines] == [_round_half_up(Fraction(q * u, 100)) for q, u in rows]
