"""MWST-Nachgang (1.19 MW2): Rechenkern Rundung des Zahlbetrags, Aufteilung mit Rundung, Gutschrift je Satz.

Qualitätsregel Finanzen 3/4: jede Funktion gegen eine zweite, unabhängig geschriebene Referenz mit ``decimal.Decimal``
(Quantisierung auf 0.05 mit ROUND_HALF_UP, Verhältnisse exakt als ``Fraction``) und Eigenschaftstests (Hypothesis)
über zufällige Rechnungen, Teilzahlungsfolgen und Gutschriften. Golden-Werte von Hand nachgerechnet.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import invoice_math as m


# --- unabhängige Referenzen ------------------------------------------------------------------------

def ref_round_to_5(gross_rappen: int) -> int:
    """Zahlbetrag in Franken auf 0.05 kaufmännisch (Decimal), zurück in Rappen."""
    chf = Decimal(gross_rappen) / Decimal(100)
    rounded = (chf / Decimal("0.05")).quantize(Decimal(1), rounding=ROUND_HALF_UP) * Decimal("0.05")
    return int((rounded * 100).to_integral_value())


def ref_half_up(value: Fraction) -> int:
    """Kaufmännisch runden (Hälfte weg von null) über Decimal."""
    d = Decimal(value.numerator) / Decimal(value.denominator)
    return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def ref_vat(net: int, rate_bp: int, step: int) -> int:
    chf = Decimal(net) * Decimal(rate_bp) / Decimal(10_000) / Decimal(100)
    q = Decimal(step) / Decimal(100)
    return int(((chf / q).quantize(Decimal(1), rounding=ROUND_HALF_UP) * q * 100).to_integral_value())


# --- Rundung des Zahlbetrags -----------------------------------------------------------------------

@pytest.mark.parametrize(("gross", "rounding", "payable"), [
    (0, 0, 0), (1, -1, 0), (2, -2, 0), (3, 2, 5), (4, 1, 5), (5, 0, 5),
    (328_625, 0, 328_625),        # Brief Nr. 82: 3'040.00 + 246.25
    (48_523, 2, 48_525),          # 485.23 -> 485.25
    (23_092, -2, 23_090),         # Golden PDF: 230.92 -> 230.90
    (10_811, -1, 10_810), (12_499, 1, 12_500), (99_999_997, -2, 99_999_995),
])
def test_payable_rounding_golden(gross, rounding, payable):
    assert m.payable_rounding_rappen(gross) == rounding
    assert gross + rounding == payable == ref_round_to_5(gross)


@given(st.integers(min_value=0, max_value=10**12))
def test_payable_rounding_matches_decimal_reference(gross):
    r = m.payable_rounding_rappen(gross)
    assert -2 <= r <= 2
    assert (gross + r) % 5 == 0
    assert gross + r == ref_round_to_5(gross)


def test_payable_rounding_rejects_bad_input():
    with pytest.raises(TypeError):
        m.payable_rounding_rappen(1.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        m.payable_rounding_rappen(-1)


# --- Aufteilung mit Rundung (Zahlung im Kassenbuch, Gutschrift, Storno) ------------------------------

def _invoice(nets: list[int], rates: list[int | None], step: int):
    pairs = list(zip(nets, rates))
    summary = m.vat_breakdown(pairs, step)
    rounding = m.payable_rounding_rappen(summary["total_rappen"])
    return summary, rounding, summary["total_rappen"] + rounding


def test_split_settlement_golden_hand_calculated():
    # Netto 100.00 (8.1 %) -> Steuer 8.10, Brutto 108.10, Zahlbetrag 108.10 (Rundung 0)
    parts, tax, rnd = m.split_settlement(10_810, [10_000], 810, 0)
    assert (parts, tax, rnd) == ([10_000], 810, 0)
    # Netto 12.34 (8.1 %) -> Steuer 1.00, Brutto 13.34 -> Zahlbetrag 13.35 (+0.01)
    parts, tax, rnd = m.split_settlement(1_335, [1_234], 100, 1)
    assert (parts, tax, rnd) == ([1_234], 100, 1)
    # Hälfte: 6.67 von 13.35 -> Steuer round(667*100/1335)=round(49.96)=50, Rundung round(0.4996)=0, Ertrag 617
    parts, tax, rnd = m.split_settlement(667, [1_234], 100, 1)
    assert (parts, tax, rnd) == ([617], 50, 0)
    # Rest 6.68: Steuer 50, Rundung 1, Ertrag 617 -> zusammen exakt die Rechnung
    parts, tax, rnd = m.split_settlement(668, [1_234], 100, 1, settled_before_rappen=667)
    assert (parts, tax, rnd) == ([617], 50, 1)
    # Abrundung: Netto 10.00 + 0.81 = 10.81 -> 10.80 (−0.01)
    parts, tax, rnd = m.split_settlement(1_080, [1_000], 81, -1)
    assert (parts, tax, rnd) == ([1_000], 81, -1)


@settings(max_examples=300, deadline=None)
@given(
    lines=st.lists(st.tuples(st.integers(min_value=0, max_value=5_000_000), st.sampled_from([810, 260, 380, 0, None])),
                   min_size=1, max_size=6),
    step=st.sampled_from([1, 5]),
    cuts=st.lists(st.floats(min_value=0.0, max_value=1.0, allow_nan=False), min_size=0, max_size=6),
)
def test_split_settlement_property_sequences(lines, step, cuts):
    nets = [n for n, _ in lines]
    rates = [r for _, r in lines]
    summary, rounding, total = _invoice(nets, rates, step)
    if total <= 0:
        return
    # Aufteilung je «Ertragskonto» = je Position (Gewichte = Netto)
    points = sorted({int(total * c) for c in cuts} | {total})
    before = 0
    sum_parts = [0] * len(nets)
    sum_tax = 0
    sum_rnd = 0
    for point in points:
        amount = point - before
        if amount <= 0:
            continue
        parts, tax, rnd = m.split_settlement(amount, nets, summary["vat_rappen"], rounding, settled_before_rappen=before)
        assert sum(parts) + tax + rnd == amount  # Summe exakt
        before = point
        sum_parts = [a + b for a, b in zip(sum_parts, parts)]
        sum_tax += tax
        sum_rnd += rnd
        # kumuliert innerhalb eines halben Rappens am exakten Verhältnis (unabhängig nachgerechnet)
        assert abs(Fraction(sum_tax) - Fraction(before * summary["vat_rappen"], total)) <= Fraction(1, 2)
        assert sum_tax == ref_half_up(Fraction(before * summary["vat_rappen"], total))
        assert abs(sum_rnd) <= abs(rounding)
    # voll beglichen = exakt die Rechnung
    assert sum_parts == nets
    assert sum_tax == summary["vat_rappen"]
    assert sum_rnd == rounding


def test_split_with_vat_unchanged_without_rounding():
    """Rückwärtskompatibel: split_with_vat = split_settlement mit Rundung 0 (Rechnungen vor 2060)."""
    for amount, before in ((1_000, 0), (5_427, 0), (1_809, 1_809), (1_809, 3_618)):
        assert m.split_with_vat(amount, [5_000], 427, settled_before_rappen=before) == \
            m.split_settlement(amount, [5_000], 427, 0, settled_before_rappen=before)[:2]


# --- Gutschrift je Satz (MWST-Auswertung) --------------------------------------------------------

def test_split_credit_by_rate_golden():
    # 120.00 (8.1 %) + 49.90 (2.6 %) + 50.00 ohne -> Steuer 9.72 + 1.30, Brutto 230.92, Zahlbetrag 230.90 (−0.02)
    summary, rounding, total = _invoice([12_000, 4_990, 5_000], [810, 260, None], 1)
    assert (summary["vat_rappen"], rounding, total) == (1_102, -2, 23_090)
    groups, rnd = m.split_credit_by_rate(total, summary["groups"], rounding)
    assert groups == summary["groups"] and rnd == -2  # voll = exakt die Aufstellung
    # Hälfte 115.45: Steuer round(11545*1102/23090)=round(551)=551, Rundung round(−1)=−1, Netto 11545−551+1=10995
    groups, rnd = m.split_credit_by_rate(11_545, summary["groups"], rounding)
    assert rnd == -1
    assert sum(g["vat_rappen"] for g in groups) == 551
    assert sum(g["net_rappen"] for g in groups) == 10_995
    # Netto je Satz grösster Rest über 12000/4990/5000 (Summe 21990): 10995×12000/21990=6000, ×4990=2495, ×5000=2500
    assert [g["net_rappen"] for g in groups] == [6_000, 2_495, 2_500]
    # Steuer je Satz über 972/130: 551×972/1102 = 486.0, ×130 = 65.0
    assert [g["vat_rappen"] for g in groups] == [486, 65, 0]


@settings(max_examples=300, deadline=None)
@given(
    lines=st.lists(st.tuples(st.integers(min_value=0, max_value=2_000_000), st.sampled_from([810, 260, 380, 0, None])),
                   min_size=1, max_size=6),
    step=st.sampled_from([1, 5]),
    cuts=st.lists(st.floats(min_value=0.0, max_value=1.0, allow_nan=False), min_size=0, max_size=5),
)
def test_split_credit_by_rate_property(lines, step, cuts):
    nets = [n for n, _ in lines]
    rates = [r for _, r in lines]
    summary, rounding, total = _invoice(nets, rates, step)
    if total <= 0:
        return
    weights = [sum(n for n, r in lines if r == g["rate_bp"]) for g in summary["groups"]]
    points = sorted({int(total * c) for c in cuts} | {total})
    before = 0
    acc = [[0, 0] for _ in summary["groups"]]
    for point in points:
        amount = point - before
        if amount <= 0:
            continue
        groups, rnd = m.split_credit_by_rate(amount, summary["groups"], rounding, credited_before_rappen=before)
        assert [g["rate_bp"] for g in groups] == [g["rate_bp"] for g in summary["groups"]]
        assert sum(g["net_rappen"] + g["vat_rappen"] for g in groups) + rnd == amount
        # Steuer gesamt = Steueranteil der Buchung (split_settlement, gleiche Formel)
        _parts, tax, rnd_booked = m.split_settlement(amount, weights, summary["vat_rappen"], rounding,
                                                     settled_before_rappen=before)
        assert sum(g["vat_rappen"] for g in groups) == tax and rnd == rnd_booked
        for i, g in enumerate(groups):
            acc[i][0] += g["net_rappen"]
            acc[i][1] += g["vat_rappen"]
        before = point
    assert [{"rate_bp": g["rate_bp"], "net_rappen": a[0], "vat_rappen": a[1]} for g, a in zip(summary["groups"], acc)] \
        == summary["groups"]


@given(st.integers(min_value=0, max_value=10**9), st.sampled_from([810, 260, 380, 0]), st.sampled_from([1, 5]))
def test_vat_amount_still_matches_decimal_reference(net, rate, step):
    """Die Steuer je Satz bleibt unverändert (Entscheid: Steuerrundung 1 Rp., 5 Rp. je Buch wählbar)."""
    assert m.vat_amount_rappen(net, rate, step) == ref_vat(net, rate, step)
