"""Gemeinsame Jahresregel für Daten ohne Jahr (app/year_guess.py, Entscheid 30.12.2026).

Wochentag eindeutig zu einem nahen Jahr → dieses Jahr; sonst Wahl in der Vorschau. Nie still ins
Vorjahr, nie ein Fehler."""
from __future__ import annotations

from datetime import date, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from app import year_guess as yg

REF = date(2026, 12, 30)
SAT, SUN, FRI = 5, 6, 4


def test_weekday_picks_the_only_near_year():
    # 3.1.2026 ist ein Samstag, 3.1.2027 ein Sonntag
    assert yg.guess_year(3, 1, reference=REF, weekdays={SAT}) == yg.YearGuess(2026, "weekday", (2025, 2026, 2027))
    assert yg.guess_year(3, 1, reference=REF, weekdays={SUN}).year == 2027


def test_without_weekday_always_asks():
    guess = yg.guess_year(14, 3, reference=REF)
    assert guess.needs_choice and guess.reason == "no_weekday" and guess.options == (2025, 2026, 2027)


def test_weekday_fitting_no_near_year_asks_instead_of_taking_a_far_year():
    # Fr 3.1.: passt zu 2025 (fast zwei Jahre zurück), aber zu keinem nahen Jahr
    guess = yg.guess_year(3, 1, reference=REF, weekdays={FRI})
    assert guess.year is None and guess.reason == "weekday_unclear" and 2025 in guess.options


def test_leap_day_without_near_leap_year():
    guess = yg.guess_year(29, 2, reference=REF)
    assert guess == yg.YearGuess(None, "leap_day", (2024, 2028))
    # Mit Wochentag ebenso: es gibt kein nahes Jahr mit 29.2.
    assert yg.guess_year(29, 2, reference=REF, weekdays={3}).reason == "leap_day"
    # Nahes Schaltjahr mit passendem Wochentag: 29.2.2028 ist ein Dienstag
    assert yg.guess_year(29, 2, reference=date(2027, 12, 1), weekdays={1}).year == 2028
    assert yg.year_options(29, 2, date(2027, 12, 1)) == (2028,)


def test_base_year_for_several_dates():
    items = [(3, 1, {SAT}), (10, 1, {SAT}), (14, 3, set())]
    assert yg.guess_base_year(items, reference=REF).year == 2026
    assert yg.guess_base_year([(14, 3, set())], reference=REF).needs_choice
    # Widersprüchliche Wochentage: fragen
    assert yg.guess_base_year([(3, 1, {SAT}), (4, 1, {SAT})], reference=REF).reason == "weekday_unclear"
    assert yg.guess_base_year([], reference=REF).needs_choice


@settings(max_examples=200, deadline=None)
@given(st.integers(min_value=-366, max_value=366), st.dates(min_value=date(2001, 1, 1), max_value=date(2098, 12, 31)))
def test_property_never_wrong_never_far(offset, reference):
    """Ein nahes Datum mit seinem Wochentag wird genau getroffen oder erfragt – nie ein anderes Jahr,
    und ein gewähltes Jahr liegt immer nah am Bezugsdatum."""
    day = reference + timedelta(days=offset)
    guess = yg.guess_year(day.day, day.month, reference=reference, weekdays={day.weekday()})
    if guess.year is not None:
        assert guess.year == day.year
        assert abs((date(guess.year, day.month, day.day) - reference).days) <= yg.NEAR_DAYS
    else:
        assert guess.options
    assert yg.guess_year(day.day, day.month, reference=reference).year is None
