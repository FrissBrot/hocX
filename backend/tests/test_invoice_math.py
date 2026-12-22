"""Rechenkern der Rechnungen (F4): Aufteilung, Positionsbetrag, Status.

Unabhängige Nachrechnung (Qualitätsregel Finanzen 3): ``allocate_rappen`` wird gegen eine zweite,
bewusst anders geschriebene Referenz verglichen; Eigenschaften mit Zufallsfolgen geprüft.
"""

from __future__ import annotations

import random

import pytest

from app.services import invoice_math as m


def _reference_allocate(total: int, weights: list[int]) -> list[int]:
    """Zweite, unabhängige Umsetzung (nur für den Test): float-Anteile, dann Reste auffüllen."""
    sign = -1 if total < 0 else 1
    amount = abs(total)
    s = sum(weights)
    if s == 0:
        out = [0] * len(weights)
        out[0] = amount
        return [sign * x for x in out]
    raw = [amount * w / s for w in weights]
    floor = [int(x) for x in raw]
    rest = amount - sum(floor)
    order = sorted(range(len(weights)), key=lambda i: (-(raw[i] - floor[i]), i))
    for k in range(rest):
        floor[order[k]] += 1
    return [sign * x for x in floor]


def test_line_amount_rounding():
    assert m.line_amount_rappen(100, 1200) == 1200       # 1.00 × 12.00
    assert m.line_amount_rappen(250, 1200) == 3000       # 2.50 × 12.00
    assert m.line_amount_rappen(333, 100) == 333         # 3.33 × 1.00 = 3.33
    assert m.line_amount_rappen(150, 333) == 500         # 1.50 × 3.33 = 4.995 -> 5.00 (kaufmännisch)


def test_allocate_sum_exact_and_nonnegative():
    parts = m.allocate_rappen(10000, [1, 1, 1])
    assert sum(parts) == 10000
    assert parts == [3334, 3333, 3333]  # grösster Rest auf das erste


def test_allocate_zero_weights_all_on_first():
    assert m.allocate_rappen(500, [0, 0]) == [500, 0]


def test_allocate_matches_reference_randomised():
    rng = random.Random(20261217)
    for _ in range(2000):
        n = rng.randint(1, 6)
        weights = [rng.randint(0, 5000) for _ in range(n)]
        total = rng.randint(0, 100000)
        got = m.allocate_rappen(total, weights)
        assert sum(got) == total
        assert all(p >= 0 for p in got)
        assert got == _reference_allocate(total, weights)


def test_status_transitions():
    assert m.status_for(10000, 0, has_credit=False) == "issued"
    assert m.status_for(10000, 4000, has_credit=False) == "partially_paid"
    assert m.status_for(10000, 10000, has_credit=False) == "paid"
    assert m.status_for(10000, 10000, has_credit=True) == "credited"
    assert m.status_for(10000, 12000, has_credit=False) == "paid"  # Überzahlung bleibt bezahlt


def test_rappen_type_guard():
    with pytest.raises(TypeError):
        m.line_amount_rappen(1.5, 100)  # type: ignore[arg-type]


# --- Nachtrag 1.19 MW: Mutationstest (mutmut) auf invoice_math - Lücken der Grundfunktionen schliessen ------------

def test_line_amount_boundaries_and_negative_units():
    assert m.line_amount_rappen(0, 100) == 0               # Menge 0 rechnet (der Dienst lehnt sie vorher ab)
    assert m.line_amount_rappen(149, 1) == 1               # 1.49 Rp -> 1 (nicht aufwärts)
    assert m.line_amount_rappen(150, 1) == 2               # 1.5 Rp -> 2
    assert m.line_amount_rappen(149, -1) == -1             # Gutschrift-Position: symmetrisch
    assert m.line_amount_rappen(150, -1) == -2
    assert m.line_amount_rappen(150, -333) == -500         # -4.995 -> -5.00
    assert m.line_amount_rappen(100, -12_345) == -12_345
    with pytest.raises(ValueError):
        m.line_amount_rappen(-1, 100)


def test_invoice_total_sums_and_guards():
    assert m.invoice_total_rappen([]) == 0
    assert m.invoice_total_rappen([100, 200, -50]) == 250
    with pytest.raises(TypeError):
        m.invoice_total_rappen([100, 1.5])  # type: ignore[list-item]


def test_allocate_negative_total_and_weight_guards():
    assert m.allocate_rappen(-10_000, [1, 1, 1]) == [-3_334, -3_333, -3_333]
    assert m.allocate_rappen(-500, [0, 0]) == [-500, 0]
    assert m.allocate_rappen(0, [1, 2]) == [0, 0]
    with pytest.raises(ValueError):
        m.allocate_rappen(10, [1, -1])
    with pytest.raises(ValueError):
        m.allocate_rappen(10, [1.0, 1])  # type: ignore[list-item]
    with pytest.raises(ValueError):
        m.allocate_rappen(10, [])
    with pytest.raises(TypeError):
        m.allocate_rappen(10.0, [1])  # type: ignore[arg-type]


def test_status_for_one_rappen_settled():
    assert m.status_for(10_000, 1, has_credit=False) == "partially_paid"
    assert m.status_for(10_000, 9_999, has_credit=True) == "partially_paid"
