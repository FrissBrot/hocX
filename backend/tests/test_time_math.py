"""Rechenkern der Zeiterfassung (1.19 P6, ``services/time_math.py``) - ohne Datenbank.

Qualitätsregel Finanzen für Minuten × Satz: feste Golden-Beispiele (von Hand nachgerechnet), Eigenschaftstests
(Hypothesis) gegen eine **unabhängige Nachrechnung mit ``fractions.Fraction``** (bewusst anders formuliert:
exakter Bruch, dann Rundung über ``Fraction`` statt Ganzzahl-Arithmetik), Gleichheit mit dem Rechnungs-Kern
(``invoice_math.line_amount_rappen`` - P8 erzeugt genau diese Zeile), Typ- und Bereichsgrenzen.

Mutationstest (gezielte Mutanten, 22.12.2026, je Mutant Lauf dieser Datei): 16 Mutanten in ``round_minutes``
(``>=`` → ``>``, ``2 * rest`` → ``rest``, ``+ 1`` → ``+ 0``, ``up``: ``rest > 0`` → ``rest >= 0``, Einheiten-/Bereichsprüfung),
``amount_rappen`` (``+ 30`` → ``+ 29``/``+ 31``/``+ 0``, ``// 60`` → ``// 61``, Vorzeichenprüfung), ``hours_hundredths``
(``% 3``-Prüfung, ``* 5 // 3`` → ``* 100 // 60`` gleichwertig - siehe unten) und ``summarize`` (Position ohne Satz im
Schlüssel, nicht verrechenbare Minuten im Betrag, Betrag je Eintrag statt je Position). Alle getötet ausser dem
gleichwertigen ``minutes * 5 // 3`` ↔ ``minutes * 100 // 60`` (bei durch 3 teilbaren Minuten identisch).
"""
from __future__ import annotations

from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import invoice_math
from app.services import time_math as m

UNITS = st.sampled_from(m.ROUNDING_UNITS)
MINUTES = st.integers(min_value=1, max_value=m.MAX_ENTRY_MINUTES)
RATES = st.integers(min_value=0, max_value=m.MAX_RATE_RAPPEN)


# ── Unabhängige Referenz (Fraction, bewusst anders formuliert) ─────────────


def ref_half_up(value: Fraction) -> int:
    """Kaufmännisch (0.5 auf) für nicht negative Brüche, über floor(x + 1/2)."""
    assert value >= 0
    shifted = value + Fraction(1, 2)
    return shifted.numerator // shifted.denominator


def ref_round_minutes(minutes: int, unit: int, mode: str) -> int:
    quarters = Fraction(minutes, unit)
    if mode == "half_up":
        steps = ref_half_up(quarters)
    elif mode == "up":
        steps = -((-quarters.numerator) // quarters.denominator)
    else:
        steps = quarters.numerator // quarters.denominator
    return steps * unit


def ref_amount(minutes: int, rate: int) -> int:
    return ref_half_up(Fraction(rate) * Fraction(minutes, 60))


def ref_summary(rows: list[m.Row], group_by: str) -> tuple[dict, int]:
    """Gruppenbetrag = Summe der kaufmännisch gerundeten Positionen. Die Position ist hier ausdrücklich nach der
    Regel gebildet (Rechnungszeile = Projekt × Tätigkeit × Satz; bei Personen zusätzlich die Person), nicht aus
    dem Gruppenschlüssel des Kerns."""
    exact: dict[tuple, Fraction] = {}
    for row in rows:
        if not row.billable:
            continue
        key = (getattr(row, group_by), row.project, row.activity, row.rate_rappen) if group_by == "person" \
            else (getattr(row, group_by), (row.project, row.activity, row.rate_rappen))
        exact[key] = exact.get(key, Fraction(0)) + Fraction(row.minutes * row.rate_rappen, 60)
    groups: dict = {}
    for (group, *_rest), value in exact.items():
        groups[group] = groups.get(group, 0) + ref_half_up(value)
    return groups, sum(groups.values())


# ── Golden-Beispiele (von Hand) ──────────────────────────────────────────


@pytest.mark.parametrize(("minutes", "unit", "expected"), [
    (1, 15, 0), (7, 15, 0), (8, 15, 15), (15, 15, 15), (22, 15, 15), (23, 15, 30), (37, 15, 30), (38, 15, 45),
    (52, 15, 45), (53, 15, 60), (90, 15, 90), (1440, 15, 1440), (1433, 15, 1440),
    (2, 6, 0), (3, 6, 6), (8, 6, 6), (9, 6, 12), (59, 6, 60), (1439, 6, 1440),
])
def test_golden_rounding_half_up(minutes, unit, expected):
    assert m.round_minutes(minutes, unit) == expected
    assert m.ROUNDING_MODE == "half_up"  # Standard der offenen Nutzerfrage


@pytest.mark.parametrize(("minutes", "unit", "mode", "expected"), [
    (1, 15, "up", 15), (15, 15, "up", 15), (16, 15, "up", 30), (14, 15, "down", 0), (29, 15, "down", 15), (7, 6, "up", 12),
])
def test_golden_rounding_other_modes(minutes, unit, mode, expected):
    assert m.round_minutes(minutes, unit, mode) == expected


@pytest.mark.parametrize(("minutes", "rate", "expected"), [
    (60, 12000, 12000),     # 1 h × 120.00 = 120.00
    (15, 12000, 3000),      # ¼ h × 120.00 = 30.00
    (15, 1001, 250),        # 250.25 Rp → 250
    (15, 1002, 251),        # 250.50 Rp → 251 (0.5 auf)
    (45, 9999, 7499),       # 7499.25 → 7499
    (90, 8550, 12825),      # 1.5 h × 85.50 = 128.25
    (6, 9500, 950),         # 0.1 h × 95.00
    (6, 1005, 101),         # 100.5 → 101
    (0, 12000, 0),
    (1440, m.MAX_RATE_RAPPEN, 24 * m.MAX_RATE_RAPPEN),
])
def test_golden_amounts(minutes, rate, expected):
    assert m.amount_rappen(minutes, rate) == expected


def test_golden_summary_project_and_person():
    """Vier Viertelstunden zu 10.01 je Person getrennt: Projektsicht 1 h × 10.01 = 10.01; Personensicht je
    2 × ¼ h = 5.005 → 5.01, Summe 10.02 (dokumentierte Abweichung ≤ ½ Rp je Position)."""
    rows = [m.Row(project="P1", activity="A", person=person, minutes=15, rate_rappen=1001, billable=True)
            for person in ("anna", "anna", "beat", "beat")]
    rows.append(m.Row(project="P1", activity="A", person="anna", minutes=30, rate_rappen=1001, billable=False))
    project = m.summarize(rows, "project")
    assert (project.minutes, project.billable_minutes, project.amount_rappen, project.entries) == (90, 60, 1001, 5)
    person = m.summarize(rows, "person")
    assert [(g.key, g.minutes, g.amount_rappen) for g in person.groups] == [("anna", 60, 501), ("beat", 30, 501)]
    assert person.amount_rappen == 1002
    activity = m.summarize(rows, "activity")
    assert activity.amount_rappen == project.amount_rappen


def test_golden_two_rates_are_two_positions():
    """Satzwechsel innerhalb einer Tätigkeit: zwei Positionen (wie zwei Rechnungszeilen)."""
    rows = [m.Row("P", "A", "x", 15, 1001, True), m.Row("P", "A", "x", 15, 1002, True)]
    assert m.summarize(rows, "project").amount_rappen == 250 + 251


# ── Grenzen und Typen ────────────────────────────────────────────────────


@pytest.mark.parametrize("call", [
    lambda: m.round_minutes(0, 15), lambda: m.round_minutes(1441, 15), lambda: m.round_minutes(10, 10),
    lambda: m.round_minutes(10, 15, "banker"), lambda: m.amount_rappen(-1, 100), lambda: m.amount_rappen(1, -100),
    lambda: m.hours_hundredths(10), lambda: m.hours_hundredths(-3), lambda: m.summarize([], "day"),
    lambda: m.summarize([m.Row("P", "A", "x", -15, 100, True)], "project"),
])
def test_rejects_out_of_range(call):
    with pytest.raises(ValueError):
        call()


@pytest.mark.parametrize("call", [
    lambda: m.round_minutes(15.0, 15), lambda: m.round_minutes(True, 15), lambda: m.amount_rappen(15, 100.0),
    lambda: m.hours_hundredths(15.0), lambda: m.summarize([m.Row("P", "A", "x", 15, 1.5, True)], "project"),
])
def test_only_integers(call):
    with pytest.raises(TypeError):
        call()


def test_hours_hundredths():
    assert [m.hours_hundredths(value) for value in (0, 6, 15, 30, 45, 60, 90, 1440)] == [0, 10, 25, 50, 75, 100, 150, 2400]


# ── Eigenschaften gegen die Referenz ─────────────────────────────────────


@settings(max_examples=600, deadline=None)
@given(MINUTES, UNITS, st.sampled_from(m.ROUNDING_MODES))
def test_rounding_matches_reference(minutes, unit, mode):
    rounded = m.round_minutes(minutes, unit, mode)
    assert rounded == ref_round_minutes(minutes, unit, mode)
    # Invarianten der DB-CHECK ck_time_entry_rounding
    assert rounded % unit == 0 and abs(rounded - minutes) < unit and 0 <= rounded <= 1440
    if mode == "half_up":
        assert 2 * abs(rounded - minutes) <= unit


@settings(max_examples=600, deadline=None)
@given(st.integers(min_value=0, max_value=10 * m.MAX_ENTRY_MINUTES), RATES)
def test_amount_matches_reference_and_invoice_line(minutes, rate):
    amount = m.amount_rappen(minutes, rate)
    assert amount == ref_amount(minutes, rate)
    assert abs(Fraction(amount) - Fraction(minutes * rate, 60)) <= Fraction(1, 2)
    if minutes % 3 == 0:
        # Identisch mit der Rechnungszeile «Stunden (Hundertstel) × Satz» (invoice_math, P8)
        assert amount == invoice_math.line_amount_rappen(m.hours_hundredths(minutes), rate)


@settings(max_examples=300, deadline=None)
@given(MINUTES, UNITS, RATES)
def test_rounded_entry_always_has_exact_invoice_quantity(minutes, unit, rate):
    rounded = m.round_minutes(minutes, unit)
    hundredths = m.hours_hundredths(rounded)  # nie ein Fehler: gerundete Minuten sind durch 3 teilbar
    assert Fraction(hundredths, 100) == Fraction(rounded, 60)
    assert m.amount_rappen(rounded, rate) == invoice_math.line_amount_rappen(hundredths, rate)


ROWS = st.lists(
    st.builds(m.Row, project=st.sampled_from(["P1", "P2", "P3"]), activity=st.sampled_from(["A", "B"]),
              person=st.sampled_from(["anna", "beat", "carla"]),
              minutes=st.one_of(st.integers(min_value=0, max_value=96).map(lambda q: q * 15),
                                st.integers(min_value=0, max_value=240).map(lambda q: q * 6)),
              rate_rappen=st.one_of(st.sampled_from([0, 1, 1001, 1002, 8550, 9999, 12000, m.MAX_RATE_RAPPEN]), RATES),
              billable=st.booleans()),
    max_size=40,
)


@settings(max_examples=400, deadline=None)
@given(ROWS, st.sampled_from(m.GROUP_BY))
def test_summary_matches_reference(rows, group_by):
    summary = m.summarize(rows, group_by)
    groups, total = ref_summary(rows, group_by)
    # Jede Gruppe (auch mit Betrag 0) gegen die Referenz; Gruppen ohne verrechenbare Zeile haben 0
    assert {group.key: group.amount_rappen for group in summary.groups} == {
        key: groups.get(key, 0) for key in dict.fromkeys(getattr(row, group_by) for row in rows)}
    assert summary.amount_rappen == total == sum(group.amount_rappen for group in summary.groups)
    assert summary.minutes == sum(row.minutes for row in rows)
    assert summary.billable_minutes == sum(row.minutes for row in rows if row.billable)
    assert summary.entries == len(rows)
    # Gruppen in Reihenfolge des ersten Auftretens, jede genau einmal
    expected_order = list(dict.fromkeys(getattr(row, group_by) for row in rows))
    assert [group.key for group in summary.groups] == expected_order


@settings(max_examples=300, deadline=None)
@given(ROWS)
def test_project_and_activity_views_agree_and_person_view_is_bounded(rows):
    project = m.summarize(rows, "project")
    activity = m.summarize(rows, "activity")
    person = m.summarize(rows, "person")
    assert project.amount_rappen == activity.amount_rappen
    exact = sum((Fraction(row.minutes * row.rate_rappen, 60) for row in rows if row.billable), Fraction(0))
    positions = {(row.project, row.activity, row.rate_rappen) for row in rows if row.billable}
    person_positions = {(row.person, row.project, row.activity, row.rate_rappen) for row in rows if row.billable}
    assert abs(project.amount_rappen - exact) <= Fraction(len(positions), 2)
    assert abs(person.amount_rappen - exact) <= Fraction(len(person_positions), 2)


@settings(max_examples=200, deadline=None)
@given(ROWS, st.randoms(use_true_random=False))
def test_summary_independent_of_order(rows, rnd):
    shuffled = list(rows)
    rnd.shuffle(shuffled)
    for group_by in m.GROUP_BY:
        a = m.summarize(rows, group_by)
        b = m.summarize(shuffled, group_by)
        assert {g.key: (g.minutes, g.amount_rappen) for g in a.groups} == {g.key: (g.minutes, g.amount_rappen) for g in b.groups}
