"""Abschreibungsrechnung (1.18 Paket 4) – reiner Rechenkern: Golden-Werte + Eigenschaftstests.

Qualitätsregel Finanzen: unabhängige Nachrechnung (hier direkt auf den Eingaben), Property-Tests
(Hypothesis) mit zufälligen Werten/Nutzungsdauern/Monaten, Golden-Files mit von Hand nachgerechneten
Rappen-Werten. Invariante: die Summe aller Abschreibungen ist exakt der Anschaffungswert.
"""
from __future__ import annotations

from datetime import date

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import depreciation_math as dm


# ── Golden: von Hand nachgerechnet ──────────────────────────────────────────────


def _amounts(value, years, d, mode):
    return [p.depreciation_rappen for p in dm.plan(value, years, d, first_year_mode=mode)]


def test_golden_full_year_simple():
    # 1200.00 / 3 Jahre = 400.00 je Jahr, glatt aufteilbar.
    assert _amounts(120000, 3, date(2024, 6, 1), "full") == [40000, 40000, 40000]


def test_golden_full_year_rounding_in_last_year():
    # 1000.00 / 3 = 333.33; der Rundungsrest (1 Rappen) fällt ins letzte Jahr.
    amounts = _amounts(100000, 3, date(2024, 6, 1), "full")
    assert amounts == [33333, 33333, 33334]
    assert sum(amounts) == 100000


def test_golden_prorata_october():
    # Anschaffung Oktober: 3/12 im ersten Jahr (Monat zählt voll), Rest linear, Schlussjahr trägt den Rest.
    amounts = _amounts(100000, 3, date(2024, 10, 15), "prorata")
    assert amounts == [8333, 33333, 33333, 25001]
    assert sum(amounts) == 100000


def test_golden_prorata_december():
    # Anschaffung Dezember: 1/12 im ersten Jahr, Rest linear, Schlussjahr trägt den grossen Rest.
    amounts = _amounts(100000, 3, date(2024, 12, 20), "prorata")
    assert amounts == [2778, 33333, 33333, 30556]
    assert sum(amounts) == 100000


def test_golden_prorata_january_equals_full():
    # Anschaffung im Januar ist ein volles Jahr: anteilig == voll (kein Zusatzjahr).
    assert _amounts(100000, 3, date(2024, 1, 10), "prorata") == _amounts(100000, 3, date(2024, 1, 10), "full")


def test_golden_one_year_prorata():
    assert _amounts(100000, 1, date(2024, 10, 1), "prorata") == [25000, 75000]


def test_years_map_to_calendar_years():
    periods = dm.plan(90000, 3, date(2024, 7, 1), first_year_mode="full")
    assert [p.year for p in periods] == [2024, 2025, 2026]
    assert [p.closing_rappen for p in periods] == [60000, 30000, 0]


def test_annual_round_half_up():
    assert dm.annual_rappen(500, 2) == 250  # 2.50 -> glatt
    assert dm.annual_rappen(700, 2) == 350
    assert dm.annual_rappen(100000, 3) == 33333


def test_first_year_fraction():
    assert dm.first_year_fraction_twelfths(1) == 12
    assert dm.first_year_fraction_twelfths(12) == 1
    assert dm.first_year_fraction_twelfths(10) == 3


@pytest.mark.parametrize("value, years", [(0, 3), (-100, 3), (100, 0), (100, 101)])
def test_invalid_inputs_rejected(value, years):
    with pytest.raises(ValueError):
        dm.plan(value, years, date(2024, 1, 1), first_year_mode="full")


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        dm.plan(100, 3, date(2024, 1, 1), first_year_mode="degressive")


# ── Eigenschaftstests (Hypothesis) ───────────────────────────────────────────────


@settings(max_examples=600)
@given(
    value=st.integers(min_value=1, max_value=10_000_000),
    years=st.integers(min_value=1, max_value=100),
    month=st.integers(min_value=1, max_value=12),
    day=st.integers(min_value=1, max_value=28),
    mode=st.sampled_from(["full", "prorata"]),
)
def test_sum_equals_value_and_residual_reaches_zero(value, years, month, day, mode):
    periods = dm.plan(value, years, date(2020, month, day), first_year_mode=mode)
    # Invariante: exakte Aufteilung, Restbuchwert fällt monoton auf 0, nie negativ.
    assert sum(p.depreciation_rappen for p in periods) == value
    assert periods[-1].closing_rappen == 0
    prev = value
    for p in periods:
        assert p.depreciation_rappen >= 0
        assert p.opening_rappen == prev
        assert 0 <= p.closing_rappen <= prev
        assert p.opening_rappen - p.depreciation_rappen == p.closing_rappen
        prev = p.closing_rappen


@settings(max_examples=300)
@given(
    value=st.integers(min_value=1, max_value=10_000_000),
    years=st.integers(min_value=1, max_value=50),
    month=st.integers(min_value=1, max_value=12),
    mode=st.sampled_from(["full", "prorata"]),
)
def test_period_count_matches_mode(value, years, month, mode):
    periods = dm.plan(value, years, date(2020, month, 5), first_year_mode=mode)
    prorata = mode == "prorata" and month != 1
    assert len(periods) == years + (1 if prorata else 0)


@settings(max_examples=300)
@given(
    value=st.integers(min_value=1000, max_value=10_000_000),
    years=st.integers(min_value=2, max_value=40),
)
def test_scheduled_until_matches_plan(value, years):
    d = date(2020, 4, 1)
    periods = dm.plan(value, years, d, first_year_mode="full")
    running = 0
    for p in periods:
        running += p.depreciation_rappen
        assert dm.scheduled_until(value, years, d, first_year_mode="full", year=p.year) == running
