"""Rechenkern MWST-Ausweis (1.19 MW, ``invoice_math``) - ohne Datenbank.

Qualitätsregel Finanzen: feste Rappen-Beispiele (Golden ``tests/golden/invoice_vat_estv.json``, Schweizer Sätze laut
ESTV seit 1.1.2024: 8.1 / 2.6 / 3.8 %), unabhängige Referenz mit ``fractions.Fraction`` (anders geschrieben als der
Produktcode: exakter Bruch, Rundung über ``Fraction``-Vergleich), Eigenschaftstests (Hypothesis) über gemischte Sätze,
Schritte 1/5 Rappen, Aufteilung von Teilzahlungen/Gutschriften, Prüfziffer der UID (eCH-0097).
Mutationstest (mutmut 3, 22.12.2026, ``invoice_math`` ganz, zusammen mit ``test_invoice_math.py``): 271 Mutanten fallen auf;
überlebend sind nur Fehlermeldungstexte (56) und gleichwertige Mutanten (9): ``>= 0`` → ``> 0``/``>= 1`` bzw. ``< 0`` →
``<= 0``/``< 1`` bei Ganzzahl 0 (Ergebnis 0 = −0), ``digits[:8]`` → ``digits[:9]`` (zip kürzt auf 8 Gewichte),
``check == 10`` → ``check == 11`` (11 kommt nach der Abbildung auf 0 nie vor, 10 trifft keine Ziffer) und
``_vat_share_rappen`` bei Brutto 0 → 1 (vorher und nachher gleich, die Differenz bleibt 0).
"""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import invoice_math as m

GOLDEN = Path(__file__).parent / "golden" / "invoice_vat_estv.json"


# --- unabhängige Referenz ----------------------------------------------------------------------

def _ref_round_half_away(value: Fraction) -> int:
    """Kaufmännisch runden (Hälfte weg von null) über Bruchvergleich - ohne Ganzzahl-Trick des Produktcodes."""
    sign = -1 if value < 0 else 1
    magnitude = abs(value)
    floor = magnitude.numerator // magnitude.denominator
    if magnitude - floor >= Fraction(1, 2):
        floor += 1
    return sign * floor


def _ref_vat(net: int, rate_bp: int, step: int) -> int:
    exact = Fraction(net) * Fraction(rate_bp, 10_000)  # Rappen, exakt
    return _ref_round_half_away(exact / step) * step


def _ref_breakdown(lines: list[tuple[int, int | None]], step: int) -> dict:
    rates = sorted({r for _, r in lines if r is not None}, reverse=True)
    groups = []
    for rate in rates:
        net = sum(n for n, r in lines if r == rate)
        groups.append({"rate_bp": rate, "net_rappen": net, "vat_rappen": _ref_vat(net, rate, step)})
    if any(r is None for _, r in lines):
        groups.append({"rate_bp": None, "net_rappen": sum(n for n, r in lines if r is None), "vat_rappen": 0})
    net = sum(n for n, _ in lines)
    vat = sum(g["vat_rappen"] for g in groups)
    return {"groups": groups, "net_rappen": net, "vat_rappen": vat, "total_rappen": net + vat}


# --- feste Beispiele / Golden ------------------------------------------------------------------

def test_vat_examples_one_rappen():
    assert m.vat_amount_rappen(10_000, 810) == 810        # 100.00 × 8.1 % = 8.10
    assert m.vat_amount_rappen(4_990, 260) == 130         # 49.90 × 2.6 % = 1.2974 -> 1.30
    assert m.vat_amount_rappen(1_234, 810) == 100         # 12.34 × 8.1 % = 0.99954 -> 1.00
    assert m.vat_amount_rappen(24_500, 380) == 931        # 245.00 × 3.8 % = 9.31
    assert m.vat_amount_rappen(0, 810) == 0
    assert m.vat_amount_rappen(12_345, 0) == 0


def test_vat_half_rounds_up_exactly_at_boundary():
    # 0.5 Rappen genau: 50 Rp × 1 % = 0.5 Rp -> 1 Rp; 49 Rp × 1 % = 0.49 -> 0
    assert m.vat_amount_rappen(50, 100) == 1
    assert m.vat_amount_rappen(49, 100) == 0
    # Schritt 5: 2.5 Rp -> 5 Rp, 2.49 Rp -> 0
    assert m.vat_amount_rappen(250, 100, 5) == 5
    assert m.vat_amount_rappen(249, 100, 5) == 0
    # 7.5 Rp -> 10, 12.5 -> 15 (immer aufwärts, kein Banker-Rounding)
    assert m.vat_amount_rappen(750, 100, 5) == 10
    assert m.vat_amount_rappen(1_250, 100, 5) == 15


def test_vat_negative_symmetric():
    assert m.vat_amount_rappen(-50, 100) == -1
    assert m.vat_amount_rappen(-250, 100, 5) == -5


def test_vat_type_and_range_guards():
    with pytest.raises(TypeError):
        m.vat_amount_rappen(100.0, 810)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        m.vat_amount_rappen(100, 8.1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        m.vat_amount_rappen(100, 810, 2)
    with pytest.raises(ValueError):
        m.vat_amount_rappen(100, -1)
    with pytest.raises(ValueError):
        m.vat_amount_rappen(100, 10_001)
    assert m.vat_amount_rappen(100, 10_000) == 100


def test_golden_estv_examples():
    """Golden-File: von Hand nachgerechnete Rechnungen mit den ESTV-Sätzen (8.1 / 2.6 / 3.8 %), Schritt 1 und 5."""
    cases = json.loads(GOLDEN.read_text(encoding="utf-8"))["cases"]
    assert len(cases) >= 6
    for case in cases:
        lines = [(int(n), (int(r) if r is not None else None)) for n, r in case["lines"]]
        got = m.vat_breakdown(lines, case["step"])
        assert got == case["expected"], case["name"]
        assert got == _ref_breakdown(lines, case["step"]), case["name"]


def test_breakdown_order_and_without_vat_group():
    got = m.vat_breakdown([(1_000, None), (2_000, 260), (3_000, 810), (500, 260)])
    assert [g["rate_bp"] for g in got["groups"]] == [810, 260, None]
    assert got["groups"][1] == {"rate_bp": 260, "net_rappen": 2_500, "vat_rappen": 65}
    assert got["groups"][2] == {"rate_bp": None, "net_rappen": 1_000, "vat_rappen": 0}
    assert got["net_rappen"] == 6_500 and got["vat_rappen"] == 243 + 65 and got["total_rappen"] == 6_808


def test_tax_on_total_not_per_line():
    # Drei Positionen à 0.10 zu 8.1 %: je Position 0.0081 -> 0; auf das Total 0.30 × 8.1 % = 0.0243 -> 0.02
    got = m.vat_breakdown([(10, 810), (10, 810), (10, 810)])
    assert got["vat_rappen"] == 2


def test_breakdown_rejects_negative_net_and_float():
    with pytest.raises(ValueError):
        m.vat_breakdown([(-1, 810)])
    with pytest.raises(TypeError):
        m.vat_breakdown([(1.5, 810)])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        m.vat_breakdown([(100, 8.1)])  # type: ignore[list-item]


def test_split_with_vat_exact_full_amount():
    # Voller Betrag = exakt die Ausstellungs-Beträge (Storno/volle Gutschrift/volle Zahlung im Kassenbuch)
    parts, vat = m.split_with_vat(110_810, [100_000, 2_000], 8_810)
    assert parts == [100_000, 2_000] and vat == 8_810


def test_split_with_vat_partial_example_and_guards():
    with pytest.raises(TypeError):
        m.split_with_vat(1.0, [100], 8)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        m.split_with_vat(100, [100], 8, settled_before_rappen=1.5)  # type: ignore[arg-type]
    assert m.split_with_vat(0, [0], 0) == ([0], 0)
    for args, before in (((100, [100], 8), 9), ((-1, [100], 8), 0), ((1, [100], -8), 0), ((1, [100], 8), -1)):
        with pytest.raises(ValueError):
            m.split_with_vat(*args, settled_before_rappen=before)  # über Brutto, negativ
    # 1081.00 brutto (1000 netto + 81 MWST), Teilzahlung 540.50 -> 500.00 netto + 40.50 MWST
    parts, vat = m.split_with_vat(54_050, [100_000], 8_100)
    assert parts == [50_000] and vat == 4_050


def test_uid_check_digit():
    assert m.uid_check_digit_ok("123456788")          # bekanntes Testbeispiel CHE-123.456.788
    assert not m.uid_check_digit_ok("123456789")
    assert not m.uid_check_digit_ok("12345678")
    assert not m.uid_check_digit_ok("12345678x")


def _ref_uid_ok(digits: str) -> bool:
    weights = [5, 4, 3, 2, 7, 6, 5, 4]
    s = sum(int(d) * w for d, w in zip(digits, weights))
    r = (11 - s % 11) % 11
    return r != 10 and r == int(digits[8])


@given(st.text(alphabet="0123456789", min_size=9, max_size=9))
@settings(max_examples=500, deadline=None)
def test_uid_matches_reference(digits):
    assert m.uid_check_digit_ok(digits) == _ref_uid_ok(digits)


# --- Eigenschaften -----------------------------------------------------------------------------

_RATES = st.sampled_from([None, 0, 260, 380, 810, 770, 250, 1, 9_999, 10_000])
_LINES = st.lists(st.tuples(st.integers(min_value=0, max_value=50_000_000), _RATES), min_size=1, max_size=12)


@given(st.integers(min_value=-10**12, max_value=10**12), st.integers(min_value=0, max_value=10_000), st.sampled_from([1, 5]))
@settings(max_examples=3000, deadline=None)
def test_vat_matches_fraction_reference(net, rate, step):
    got = m.vat_amount_rappen(net, rate, step)
    assert got == _ref_vat(net, rate, step)
    assert got % step == 0
    # Abstand zur exakten Steuer höchstens ein halber Schritt
    assert abs(Fraction(got) - Fraction(net * rate, 10_000)) <= Fraction(step, 2)


@given(_LINES, st.sampled_from([1, 5]))
@settings(max_examples=1500, deadline=None)
def test_breakdown_invariants(lines, step):
    got = m.vat_breakdown(lines, step)
    assert got == _ref_breakdown(lines, step)
    assert got["net_rappen"] == sum(n for n, _ in lines)
    assert got["total_rappen"] == got["net_rappen"] + got["vat_rappen"]
    assert sum(g["net_rappen"] for g in got["groups"]) == got["net_rappen"]
    assert sum(g["vat_rappen"] for g in got["groups"]) == got["vat_rappen"]
    rates = [g["rate_bp"] for g in got["groups"]]
    assert len(rates) == len(set(rates))
    assert all(g["vat_rappen"] == 0 for g in got["groups"] if g["rate_bp"] is None)


def _ref_split_cumulative(before: int, amount: int, nets: list[int], vat: int) -> tuple[list[int], int]:
    """Unabhängige Referenz der kumulierten Aufteilung: Steuer = runde(S × Steuer / Brutto), Rest grösster Rest."""
    def at(total: int) -> tuple[list[int], int]:
        gross = sum(nets) + vat
        tax = _ref_round_half_away(Fraction(total * vat, gross)) if gross else 0
        rest = total - tax
        weight = sum(nets)
        if weight == 0:
            return [rest] + [0] * (len(nets) - 1), tax
        raw = [Fraction(rest * w, weight) for w in nets]
        floor = [x.numerator // x.denominator for x in raw]
        order = sorted(range(len(nets)), key=lambda i: (-(raw[i] - floor[i]), i))
        for k in range(rest - sum(floor)):
            floor[order[k]] += 1
        return floor, tax
    a, ta = at(before + amount)
    b, tb = at(before)
    return [x - y for x, y in zip(a, b)], ta - tb


@given(st.lists(st.integers(min_value=0, max_value=10_000_000), min_size=1, max_size=6),
       st.integers(min_value=0, max_value=2_000_000), st.data())
@settings(max_examples=1500, deadline=None)
def test_split_with_vat_properties(nets, vat, data):
    gross = sum(nets) + vat
    amount = data.draw(st.integers(min_value=0, max_value=gross))
    parts, vat_part = m.split_with_vat(amount, nets, vat)
    assert (parts, vat_part) == _ref_split_cumulative(0, amount, nets, vat)
    assert sum(parts) + vat_part == amount
    assert all(p >= 0 for p in parts) and 0 <= vat_part <= vat
    if gross:
        assert abs(Fraction(vat_part) - Fraction(amount * vat, gross)) <= Fraction(1, 2)
        for weight, part in zip(nets, parts):
            assert abs(Fraction(part) - Fraction(amount * weight, gross)) < 2
    if amount == gross:
        assert parts == nets and vat_part == vat


@given(st.lists(st.integers(min_value=0, max_value=1_000_000), min_size=1, max_size=4),
       st.integers(min_value=0, max_value=200_000), st.lists(st.integers(min_value=1, max_value=500_000), min_size=1, max_size=8))
@settings(max_examples=1500, deadline=None)
def test_partial_settlements_cumulative_never_drift(nets, vat, amounts):
    """Folge von Teilzahlungen/Gutschriften (kumuliert aufgeteilt): Steuer-Anteile nie negativ, Summe nie über der
    Rechnungssteuer, jederzeit höchstens ½ Rp vom exakten Verhältnis; voll beglichen = exakt Ausstellung."""
    gross = sum(nets) + vat
    settled = 0
    tax_total = 0
    income = [0] * len(nets)
    for raw in [*amounts, gross]:  # zuletzt der Rest
        amount = min(raw, gross - settled)
        if amount <= 0:
            continue
        parts, vat_part = m.split_with_vat(amount, nets, vat, settled_before_rappen=settled)
        assert (parts, vat_part) == _ref_split_cumulative(settled, amount, nets, vat)
        assert sum(parts) + vat_part == amount and vat_part >= 0
        settled += amount
        tax_total += vat_part
        income = [a + b for a, b in zip(income, parts)]
        assert tax_total <= vat
        if gross:
            assert abs(Fraction(tax_total) - Fraction(settled * vat, gross)) <= Fraction(1, 2)
    assert settled == gross and tax_total == vat and income == nets


def test_split_review_example_three_credits():
    # Befund unabhängige Prüfung: netto 50.20, MWST 4.07, drei Teile à 18.09 -> zusammen genau 4.07 / 50.20
    nets, vat = [5_020], 407
    settled, tax, net = 0, 0, 0
    for _ in range(3):
        parts, vat_part = m.split_with_vat(1_809, nets, vat, settled_before_rappen=settled)
        settled += 1_809
        tax += vat_part
        net += sum(parts)
    assert (settled, tax, net) == (5_427, 407, 5_020)
