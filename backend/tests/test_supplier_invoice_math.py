"""Rechenkern Lieferantenrechnungen (1.19 GP6): Golden-Werte, unabhängige Referenz, Eigenschaften (Hypothesis).

Die Referenz rechnet bewusst anders als der Produktcode: mit ``fractions.Fraction`` und ``decimal`` (ROUND_HALF_UP)
statt Ganzzahl-Formel, Verteilung über eine eigene Grösster-Rest-Schleife. Qualitätsregel Finanzen 3/4.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import supplier_invoice_math as m


# --- unabhängige Referenz -------------------------------------------------------------------------

def _ref_vat(gross: int, rate_bp: int) -> int:
    # Fraction ist exakt; Abstand zur Hälfte entscheidet (Hälfte weg von null), Decimal nur für die Rundungsregel.
    exact = Fraction(gross * rate_bp, 10_000 + rate_bp)
    floor = exact.numerator // exact.denominator
    frac = exact - floor
    return int(Decimal(floor) + (Decimal(1) if frac >= Fraction(1, 2) else Decimal(0)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _ref_allocate(total: int, weights: list[int]) -> list[int]:
    s = sum(weights)
    exact = [Fraction(total * w, s) for w in weights]
    floors = [int(e) for e in exact]
    rest = total - sum(floors)
    order = sorted(range(len(weights)), key=lambda i: (-(exact[i] - floors[i]), i))
    for i in order[:rest]:
        floors[i] += 1
    return floors


def _ref_breakdown(lines):
    rates = {}
    for i, (g, r) in enumerate(lines):
        rates.setdefault(r, []).append(i)
    vat_line = [0] * len(lines)
    total_vat = 0
    for r, idx in rates.items():
        tax = 0 if r is None else _ref_vat(sum(lines[i][0] for i in idx), r)
        total_vat += tax
        for i, share in zip(idx, _ref_allocate(tax, [lines[i][0] for i in idx])):
            vat_line[i] = share
    return total_vat, vat_line


# --- Golden-Werte (von Hand nachgerechnet) -------------------------------------------------------

@pytest.mark.parametrize("gross,rate,expected", [
    (10_810, 810, 810),    # 108.10 inkl. 8.1 % = 8.10
    (10_000, 810, 749),    # 100.00 × 810/10810 = 7.4930 -> 7.49
    (48_000, 810, 3_597),  # 480.00 × 810/10810 = 35.9667 -> 35.97
    (10_260, 260, 260),    # 102.60 inkl. 2.6 % = 2.60
    (1, 810, 0),           # 0.01 -> 0.00075 -> 0
    (14, 810, 1),          # 0.14 × 0.07493 = 0.01049 -> 0.01
    (0, 810, 0),
    (10_000, 0, 0),
])
def test_vat_included_golden(gross, rate, expected):
    assert m.vat_included_rappen(gross, rate) == expected


def test_vat_included_half_rounds_up():
    # 2 × 10000 / 20000: 1.0 exakt; konstruiere genau .5: gross × r / (10000 + r) = k + 0.5
    # r = 10000 (100 %): gross/2 -> 3/2 = 1.5 -> 2
    assert m.vat_included_rappen(3, 10_000) == 2
    assert m.vat_included_rappen(5, 10_000) == 3


def test_breakdown_golden_two_rates():
    result = m.breakdown([(30_000, 810), (18_000, 810), (5_130, 260), (2_000, None)])
    # 8.1 %: 480.00 -> 35.97, verteilt 300:180 -> 22.48 / 13.49 (Rest an die grössere Nachkommastelle)
    assert result["groups"] == [
        {"rate_bp": 810, "gross_rappen": 48_000, "net_rappen": 44_403, "vat_rappen": 3_597, "vat_computed_rappen": 3_597},
        {"rate_bp": 260, "gross_rappen": 5_130, "net_rappen": 5_000, "vat_rappen": 130, "vat_computed_rappen": 130},
        {"rate_bp": None, "gross_rappen": 2_000, "net_rappen": 2_000, "vat_rappen": 0, "vat_computed_rappen": 0},
    ]
    assert result["lines"] == [
        {"net_rappen": 30_000 - 2_248, "vat_rappen": 2_248},
        {"net_rappen": 18_000 - 1_349, "vat_rappen": 1_349},
        {"net_rappen": 5_000, "vat_rappen": 130},
        {"net_rappen": 2_000, "vat_rappen": 0},
    ]
    assert result["total_rappen"] == 55_130 and result["vat_rappen"] == 3_727 and result["net_rappen"] == 51_403


def test_breakdown_rejects_bad_input():
    with pytest.raises(ValueError):
        m.breakdown([])
    with pytest.raises(ValueError):
        m.breakdown([(0, None)])
    with pytest.raises(ValueError):
        m.breakdown([(-5, 810)])
    with pytest.raises(TypeError):
        m.breakdown([(1.5, None)])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        m.vat_included_rappen(100, 8.1)  # type: ignore[arg-type]


def test_status_for():
    assert m.status_for(100, 0) == "open"
    assert m.status_for(100, 1) == "partially_paid"
    assert m.status_for(100, 99) == "partially_paid"
    assert m.status_for(100, 100) == "paid"
    with pytest.raises(ValueError):
        m.status_for(100, 101)
    with pytest.raises(ValueError):
        m.status_for(100, -1)


def test_due_bucket():
    today = date(2026, 12, 23)
    assert m.due_bucket(date(2026, 12, 22), today) == "overdue"
    assert m.due_bucket(today, today) == "this_week"
    assert m.due_bucket(date(2026, 12, 29), today) == "this_week"
    assert m.due_bucket(date(2026, 12, 30), today) == "later"


def test_settlement_target_full_and_zero():
    parts, tax = m.settlement_target(48_000, [27_752, 16_651], 3_597)
    assert parts == [27_752, 16_651] and tax == 3_597
    assert m.settlement_target(0, [27_752, 16_651], 3_597) == ([0, 0], 0)


# --- Eigenschaften gegen die Referenz -------------------------------------------------------------

_RATES = st.one_of(st.none(), st.sampled_from([0, 260, 380, 810, 770, 250, 10_000]), st.integers(0, 10_000))
_LINES = st.lists(st.tuples(st.integers(1, 5_000_000), _RATES), min_size=1, max_size=12)


@settings(max_examples=400, deadline=None)
@given(st.integers(0, 10**10), st.integers(0, 10_000))
def test_vat_included_matches_reference(gross, rate):
    assert m.vat_included_rappen(gross, rate) == _ref_vat(gross, rate)


@settings(max_examples=300, deadline=None)
@given(_LINES)
def test_breakdown_invariants_and_reference(lines):
    result = m.breakdown(lines)
    ref_vat, ref_lines = _ref_breakdown(lines)
    assert result["vat_rappen"] == ref_vat
    assert [x["vat_rappen"] for x in result["lines"]] == ref_lines
    assert result["total_rappen"] == sum(g for g, _ in lines)
    assert result["net_rappen"] + result["vat_rappen"] == result["total_rappen"]
    for (gross, rate), line in zip(lines, result["lines"]):
        assert line["net_rappen"] + line["vat_rappen"] == gross
        assert 0 <= line["vat_rappen"] <= gross
        if rate is None:
            assert line["vat_rappen"] == 0
    for group in result["groups"]:
        member = [ln for (g, r), ln in zip(lines, result["lines"]) if r == group["rate_bp"]]
        assert sum(x["vat_rappen"] for x in member) == group["vat_rappen"]
        assert group["net_rappen"] + group["vat_rappen"] == group["gross_rappen"]


@settings(max_examples=300, deadline=None)
@given(_LINES, st.lists(st.integers(1, 100), min_size=1, max_size=8))
def test_running_settlement_ends_exact(lines, weights):
    """Fortlaufende Aufteilung: Teilzahlungen beliebig, Summe der Deltas = Sollwert, voll = genau die Rechnung."""
    result = m.breakdown(lines)
    nets = [x["net_rappen"] for x in result["lines"]]
    total = result["total_rappen"]
    cuts = _ref_allocate(total, weights)
    booked_parts, booked_tax, settled = [0] * len(nets), 0, 0
    for cut in cuts:
        settled += cut
        target_parts, target_tax = m.settlement_target(settled, nets, result["vat_rappen"])
        delta = [t - b for t, b in zip(target_parts, booked_parts)]
        delta_tax = target_tax - booked_tax
        assert sum(delta) + delta_tax == cut
        booked_parts, booked_tax = target_parts, target_tax
        assert 0 <= booked_tax <= result["vat_rappen"]
    assert booked_parts == nets and booked_tax == result["vat_rappen"]


# --- 1.19 GP6b: Vorsteuer laut Beleg, Skonto, Minderungen ---------------------------------------------------------


def test_declared_vat_within_tolerance_and_rejected_beyond():
    lines = [(10_000, 810), (5_000, 810), (3_000, None)]
    assert m.breakdown(lines)["vat_rappen"] == 1_124
    ok = m.breakdown(lines, {810: 1_126})
    assert ok["vat_rappen"] == 1_126 and ok["groups"][0]["vat_computed_rappen"] == 1_124
    assert sum(x["vat_rappen"] for x in ok["lines"]) == 1_126 and ok["net_rappen"] + 1_126 == 18_000
    assert m.vat_tolerance_rappen(2) == 5 and m.vat_tolerance_rappen(9) == 9
    for bad in (1_130, 1_118, -1):
        with pytest.raises(ValueError):
            m.breakdown(lines, {810: bad})
    with pytest.raises(ValueError):
        m.breakdown(lines, {260: 10})  # Satz ohne Zeilen


def test_discount_golden():
    assert m.discount_rappen(18_000, 200) == 360
    assert m.discount_rappen(12_345, 200) == 247   # 246.9 -> 247
    assert m.discount_rappen(12_325, 200) == 247   # 246.5 -> 247 (Hälfte auf)
    with pytest.raises(ValueError):
        m.discount_rappen(100, 2_001)


def test_reduction_split_hand_values():
    nets, vat = [9_251, 4_625, 3_000], 1_124
    parts, tax = m.reduction_split(0, 360, nets, vat)
    assert (parts, tax) == ([185, 93, 60], 22)  # von Hand: 22.48 -> 22, Rest 338 grösster Rest
    # Geldbuchung danach voll: Netto − Minderungsanteil
    assert m.effective_cashbook_target(17_640, 360, nets, vat) == ([9_066, 4_532, 2_940], 1_102)


@settings(max_examples=300, deadline=None)
@given(_LINES, st.lists(st.tuples(st.booleans(), st.integers(1, 50)), min_size=1, max_size=8))
def test_money_and_reductions_end_exact(lines, steps):
    """Zufällige Folge aus Zahlungen und Minderungen: Geld-Sollwert + kumulierte Minderungsanteile = genau die Rechnung."""
    r = m.breakdown(lines)
    nets, vat, total = [x["net_rappen"] for x in r["lines"]], r["vat_rappen"], r["total_rappen"]
    cuts = _ref_allocate(total, [w for _, w in steps])
    money = reduced = 0
    red_parts, red_vat = [0] * len(nets), 0
    for (is_money, _w), cut in zip(steps, cuts):
        if is_money:
            money += cut
        else:
            p, t = m.reduction_split(reduced, cut, nets, vat)
            red_parts = [a + b for a, b in zip(red_parts, p)]
            red_vat += t
            reduced += cut
        mp, mv = m.effective_cashbook_target(money, reduced, nets, vat)
        assert sum(mp) + mv == money
        assert sum(red_parts) + red_vat == reduced
    mp, mv = m.effective_cashbook_target(money, reduced, nets, vat)
    assert [a + b for a, b in zip(mp, red_parts)] == nets and mv + red_vat == vat
