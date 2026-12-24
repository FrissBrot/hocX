"""Datums-, Zeit- und Wiederholungsdeutung für freie Terminlisten (1.19 I2). Null-Toleranz: jedes
gedeutete Datum ist genau richtig oder die Zelle ist «Fehler»/«nicht erkannt» - nie ein anderes Datum.

Golden-Tests mit echten Schreibweisen aus Jahresprogrammen (de/fr/it/en) und Hypothesis-Eigenschaften
für alle Kalendertage 1990-2099."""
from __future__ import annotations

from datetime import date, time, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import event_free_parse as fp

P = fp.PartialDate

# ── Golden: Datum ────────────────────────────────────────────────────────────────────────────

GOLDEN_DATES = [
    # (Eingabe, Beginn (Tag, Monat, Jahr|None), Ende oder None, Wochentage)
    ("14.03.2027", (14, 3, 2027), None, set()),
    ("14.3.2027", (14, 3, 2027), None, set()),
    ("14.3.27", (14, 3, 2027), None, set()),
    ("1.1.30", (1, 1, 2030), None, set()),
    ("14/03/2027", (14, 3, 2027), None, set()),
    ("14-03-2027", (14, 3, 2027), None, set()),
    ("2027-03-14", (14, 3, 2027), None, set()),
    ("2027-3-4", (4, 3, 2027), None, set()),
    ("14.3.", (14, 3, None), None, set()),
    ("14.03.", (14, 3, None), None, set()),
    ("Sa 14.3.", (14, 3, None), None, {5}),
    ("Sa, 14.3.", (14, 3, None), None, {5}),
    ("Sa. 14.03.", (14, 3, None), None, {5}),
    ("Samstag, 14. März", (14, 3, None), None, {5}),
    ("Samstag 14. März 2026", (14, 3, 2026), None, {5}),
    ("14. März", (14, 3, None), None, set()),
    ("14. Mrz", (14, 3, None), None, set()),
    ("14. Mär.", (14, 3, None), None, set()),
    ("14. Maerz 2027", (14, 3, 2027), None, set()),
    ("3. Okt.", (3, 10, None), None, set()),
    ("24. Dez", (24, 12, None), None, set()),
    ("1. Jänner", (1, 1, None), None, set()),
    ("14 mars", (14, 3, None), None, set()),
    ("1er mars 2027", (1, 3, 2027), None, set()),
    ("sam. 14 mars", (14, 3, None), None, {5}),
    ("samedi 14 mars 2026", (14, 3, 2026), None, {5}),
    ("14 févr.", (14, 2, None), None, set()),
    ("15 août", (15, 8, None), None, set()),
    ("14 marzo", (14, 3, None), None, set()),
    ("sabato 14 marzo", (14, 3, None), None, {5}),
    ("1° maggio", (1, 5, None), None, set()),
    ("25 dic. 2027", (25, 12, 2027), None, set()),
    ("14th March", (14, 3, None), None, set()),
    ("March 14, 2027", (14, 3, 2027), None, set()),
    ("Saturday, March 14", (14, 3, None), None, {5}),
    ("Sun 15 Mar 2026", (15, 3, 2026), None, {6}),
    # Zeiträume
    ("14.–16.3.2027", (14, 3, 2027), (16, 3, 2027), set()),
    ("14.-16.3.", (14, 3, None), (16, 3, None), set()),
    ("14./15.3.", (14, 3, None), (15, 3, None), set()),
    ("28.2.–2.3.", (28, 2, None), (2, 3, None), set()),
    ("12.07. bis 18.07.", (12, 7, None), (18, 7, None), set()),
    ("12.07.2026 – 18.07.2026", (12, 7, 2026), (18, 7, 2026), set()),
    ("14. bis 16. März", (14, 3, None), (16, 3, None), set()),
    ("14.–16. März 2027", (14, 3, 2027), (16, 3, 2027), set()),
    ("14 au 16 mars", (14, 3, None), (16, 3, None), set()),
    ("30.12.–2.1.", (30, 12, None), (2, 1, None), set()),
    ("30.12.2026–2.1.2027", (30, 12, 2026), (2, 1, 2027), set()),
    ("30.12.–2.1.2027", (30, 12, 2026), (2, 1, 2027), set()),
    ("Fr 14.–So 16.3.", (14, 3, None), (16, 3, None), {4}),
    ("2027-07-12 - 2027-07-18", (12, 7, 2027), (18, 7, 2027), set()),
    # Datum mitten in einer Zeile
    ("Waldweihnacht am Sa 19.12.", (19, 12, None), None, {5}),
]


@pytest.mark.parametrize(("text", "start", "end", "weekdays"), GOLDEN_DATES)
def test_golden_dates(text, start, end, weekdays):
    span = fp.find_date(text)
    assert span is not None, text
    assert (span.start.day, span.start.month, span.start.year) == start, text
    assert ((span.end.day, span.end.month, span.end.year) if span.end else None) == end, text
    assert set(span.start.weekdays) == weekdays, text


@pytest.mark.parametrize("text", [
    "31.2.", "30.02.2027", "29.2.2027", "14.13.", "14.13.2027", "3/14", "3/14/2027", "12/31/2026",
    "32.1.", "0.3.", "14.0.", "16.–14.3.", "31. Juni", "31 avril",
])
def test_impossible_dates_are_errors_never_reinterpreted(text):
    with pytest.raises(fp.DateError):
        fp.find_date(text)


@pytest.mark.parametrize("text", [
    "Probe 14.30-17.30", "12.30", "um 12.30 Uhr", "14-16.30 Uhr", "Osterbasteln 14-16.30", "18.30 h", "Gruppe 3", "Jahresprogramm 2027", "Waldweihnacht", "", "2026/27",
    "Tel. 079 123 45 67", "Raum 3.14",
])
def test_no_date_where_there_is_none(text):
    assert fp.find_date(text) is None


def test_29_february_without_year_is_allowed_but_not_in_a_common_year():
    span = fp.find_date("29.2.")
    assert span.start.resolve(2028) == date(2028, 2, 29)
    assert span.start.resolve(2027) is None


def test_day_before_month_never_american():
    span = fp.find_date("03/04/2027")
    assert (span.start.day, span.start.month) == (3, 4)


def test_short_date_without_trailing_dot_is_flagged_ambiguous():
    assert fp.find_date("Fr 14.3").ambiguous is True
    assert fp.find_date("Fr 14.3.").ambiguous is False


def test_two_letter_weekdays_of_several_languages_allow_both():
    # «di» = Dienstag (de) oder dimanche (fr); «do» = Donnerstag (de) oder domenica (it)
    assert set(fp.find_date("Di 6.1.").start.weekdays) == {1, 6}
    assert set(fp.find_date("Do 8.1.").start.weekdays) == {3, 6}


@pytest.mark.parametrize(("text", "expected"), [
    ("14.", (14, frozenset())), ("Sa 14.", (14, frozenset({5}))), ("14", (14, frozenset())), ("3. Waldtag", (3, frozenset())),
])
def test_day_only_under_month_heading(text, expected):
    assert fp.parse_day_only(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("März", (3, None)), ("März 2027", (3, 2027)), ("MÄRZ:", (3, None)), ("mars 2027", (3, 2027)), ("Marzo", (3, None)),
    ("September", (9, None)), ("03/2027", (3, 2027)), ("Waldtag", None), ("14. März", None),
])
def test_month_headings(text, expected):
    assert fp.parse_month_heading(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("Jahresprogramm 2027", [2027]), ("Programm 2026/27", [2026, 2027]), ("Semester 2026/2027", [2026, 2027]),
    ("termine-2027.xlsx", [2027]), ("Liste", []),
])
def test_year_hints(text, expected):
    assert fp.year_hints(text) == expected


# ── Golden: Uhrzeit ──────────────────────────────────────────────────────────────────────────

GOLDEN_TIMES = [
    ("14–17 Uhr", time(14), time(17), False),
    ("14-17 Uhr", time(14), time(17), False),
    ("14.00-17.00", time(14), time(17), False),
    ("14:00 – 17:30", time(14), time(17, 30), False),
    ("19:30 – 22 h", time(19, 30), time(22), False),
    ("19.30 bis 22.00 Uhr", time(19, 30), time(22), False),
    ("von 9 bis 12 Uhr", time(9), time(12), False),
    ("ab 19 Uhr", time(19), None, False),
    ("19 Uhr", time(19), None, False),
    ("19h30", time(19, 30), None, False),
    ("um 7.15 Uhr", time(7, 15), None, False),
    ("14:00", time(14), None, False),
    ("dès 19h", time(19), None, False),
    ("de 14h à 17h", time(14), time(17), False),
    ("14h-17h", time(14), time(17), False),
    ("dalle 14 alle 17", time(14), time(17), False),
    ("ore 20.30", time(20, 30), None, False),
    ("2-5pm", time(14), time(17), False),
    ("7pm", time(19), None, False),
    ("9:30 am", time(9, 30), None, False),
    ("20–02 Uhr", time(20), time(2), True),
    ("22:00-01:30", time(22), time(1, 30), True),
    ("bis 17 Uhr", None, time(17), False),
    ("24:00", time(0), None, False),
]


@pytest.mark.parametrize(("text", "start", "end", "overnight"), GOLDEN_TIMES)
def test_golden_times(text, start, end, overnight):
    span = fp.find_time(text)
    assert span is not None and not span.all_day, text
    assert (span.start, span.end, span.overnight) == (start, end, overnight), text


@pytest.mark.parametrize("text", ["ganzer Tag", "ganztags", "Ganztägig", "toute la journée", "tutto il giorno", "all day", "All-Day"])
def test_all_day(text):
    assert fp.find_time(text).all_day is True


@pytest.mark.parametrize("text", ["Gruppe 3", "Waldtag 14", "25 Personen", "Raum 12", "25:00 Uhr", "14:75"])
def test_no_time_in_free_text(text):
    span = fp.find_time(text)
    assert span is None or (span.start is None and span.end is None and not span.all_day)


def test_bare_numbers_are_times_only_in_a_time_column():
    assert fp.find_time("14") is None
    assert fp.find_time("14", column=True).start == time(14)
    assert (fp.find_time("14-17", column=True).start, fp.find_time("14-17", column=True).end) == (time(14), time(17))


# ── Golden: Wiederholung ─────────────────────────────────────────────────────────────────────

GOLDEN_RULES = [
    ("jeden Dienstag", 1, 1, None),
    ("jeden Di", 1, 1, None),
    ("jeden Do 19 Uhr", 3, 1, None),
    ("jeweils dienstags", 1, 1, None),
    ("dienstags", 1, 1, None),
    ("jede Woche am Mittwoch", 2, 1, None),
    ("wöchentlich", None, 1, None),
    ("alle 2 Wochen", None, 2, None),
    ("alle zwei Wochen am Freitag", 4, 2, None),
    ("jeden zweiten Montag", 0, 2, None),
    ("14-täglich am Donnerstag", 3, 2, None),
    ("vierzehntäglich", None, 2, None),
    ("jeden ersten Montag im Monat", 0, 0, 1),
    ("jeden letzten Freitag im Monat", 4, 0, -1),
    ("chaque mardi", 1, 1, None),
    ("tous les mardis", 1, 1, None),
    ("toutes les 2 semaines", None, 2, None),
    ("le premier lundi du mois", 0, 0, 1),
    ("ogni martedì", 1, 1, None),
    ("tutti i martedì", 1, 1, None),
    ("ogni 2 settimane", None, 2, None),
    ("il primo lunedì del mese", 0, 0, 1),
    ("every Tuesday", 1, 1, None),
    ("every other week", None, 2, None),
    ("every 2 weeks on Friday", 4, 2, None),
    ("biweekly", None, 2, None),
    ("every first Monday of the month", 0, 0, 1),
]


@pytest.mark.parametrize(("text", "weekday", "interval", "nth"), GOLDEN_RULES)
def test_golden_recurrence_rules(text, weekday, interval, nth):
    rule = fp.find_recurrence(text)
    assert rule is not None, text
    assert (rule.weekday, rule.interval_weeks, rule.nth) == (weekday, interval, nth), text


@pytest.mark.parametrize(("text", "start", "end"), [
    ("jeden Dienstag bis 30.6.", None, (30, 6, None)),
    ("jeden Di ab 6.1. bis 30.6.", (6, 1, None), (30, 6, None)),
    ("jeden Dienstag vom 5.1.2027 bis 29.6.2027", (5, 1, 2027), (29, 6, 2027)),
    ("chaque mardi jusqu'au 30 juin", None, (30, 6, None)),
    ("ogni martedì fino al 30.6.", None, (30, 6, None)),
    ("every Tuesday until 30 June 2027", None, (30, 6, 2027)),
    ("alle 2 Wochen ab 8. Januar", (8, 1, None), None),
])
def test_recurrence_bounds(text, start, end):
    rule = fp.find_recurrence(text)
    assert ((rule.start.day, rule.start.month, rule.start.year) if rule.start else None) == start
    assert ((rule.end.day, rule.end.month, rule.end.year) if rule.end else None) == end


@pytest.mark.parametrize("text", ["Waldweihnacht", "Sa 14.3. Höck", "jede Menge Spass", "alle Kinder willkommen", "Wochenende"])
def test_no_recurrence_in_ordinary_lines(text):
    assert fp.find_recurrence(text) is None


def test_exception_marks_the_rule():
    assert fp.find_recurrence("jeden Dienstag ausser in den Schulferien").has_exception is True


def test_expand_weekly_and_biweekly_and_monthly():
    weekly = fp.Recurrence(weekday=1)
    assert fp.expand(weekly, date(2027, 1, 1), date(2027, 1, 31)) == [date(2027, 1, 5), date(2027, 1, 12), date(2027, 1, 19), date(2027, 1, 26)]
    biweekly = fp.Recurrence(weekday=4, interval_weeks=2)
    assert fp.expand(biweekly, date(2027, 1, 1), date(2027, 2, 1)) == [date(2027, 1, 1), date(2027, 1, 15), date(2027, 1, 29)]
    first_monday = fp.Recurrence(weekday=0, interval_weeks=0, nth=1)
    assert fp.expand(first_monday, date(2027, 1, 1), date(2027, 4, 30)) == [date(2027, 1, 4), date(2027, 2, 1), date(2027, 3, 1), date(2027, 4, 5)]
    last_friday = fp.Recurrence(weekday=4, interval_weeks=0, nth=-1)
    assert fp.expand(last_friday, date(2027, 1, 1), date(2027, 2, 28)) == [date(2027, 1, 29), date(2027, 2, 26)]
    # Über die Sommerzeit-Umstellung (28.3.2027) hinweg bleibt jeder Termin ein Kalendertag am Dienstag
    across_dst = fp.expand(weekly, date(2027, 3, 20), date(2027, 4, 10))
    assert across_dst == [date(2027, 3, 23), date(2027, 3, 30), date(2027, 4, 6)]


def test_expand_is_capped():
    assert len(fp.expand(fp.Recurrence(weekday=0), date(2027, 1, 1), date(2030, 1, 1))) == fp.MAX_SERIES_OCCURRENCES + 1


# ── Zeilen zerlegen ──────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("text", "texts", "start", "end"), [
    ("Sa 14.3. Waldweihnacht 14–17 Uhr Pfarreiheim", ["Waldweihnacht", "Pfarreiheim"], time(14), time(17)),
    ("14.3. – Höck – Pfarreiheim", ["Höck", "Pfarreiheim"], None, None),
    ("Straßenfest Sa 14.3. Großmünster", ["Straßenfest", "Großmünster"], None, None),
    ("Probe 14.30-17.30 Aula", ["Probe", "Aula"], time(14, 30), time(17, 30)),
    ("27. Osterbasteln 14-16.30 Uhr, Schulhaus", ["27. Osterbasteln", "Schulhaus"], time(14), time(16, 30)),
    ("19.12. | Chlaus | 18 Uhr | Pfarreiheim", ["Chlaus", "Pfarreiheim"], time(18), None),
    ("jeden Dienstag 19–21 Uhr Probe, Aula, bis 30.6.", ["Probe", "Aula"], time(19), time(21)),
])
def test_split_line_keeps_original_spelling(text, texts, start, end):
    parts = fp.split_line(text)
    assert parts.texts == texts
    assert ((parts.time.start, parts.time.end) if parts.time else (None, None)) == (start, end)


# ── Eigenschaften (Hypothesis) ───────────────────────────────────────────────────────────────

_DAYS = st.dates(min_value=date(1990, 1, 1), max_value=date(2099, 12, 31))
_DE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
_IT = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]
_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
_WD_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
_WD_SHORT_FR = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]


def _formats(day: date) -> list[str]:
    d, m, y = day.day, day.month, day.year
    result = [
        f"{d:02d}.{m:02d}.{y}", f"{d}.{m}.{y}", f"{d}/{m}/{y}", f"{d:02d}-{m:02d}-{y}", day.isoformat(),
        f"{d}. {_DE[m - 1]} {y}", f"{d} {_FR[m - 1]} {y}", f"{d} {_IT[m - 1]} {y}", f"{_EN[m - 1]} {d}, {y}",
        f"{_WD_DE[day.weekday()]}, {d}. {_DE[m - 1]} {y}", f"{_WD_SHORT_FR[day.weekday()]} {d} {_FR[m - 1]} {y}",
    ]
    if 2000 <= y <= 2099:
        result.append(f"{d}.{m}.{y % 100:02d}")
    return result


@settings(max_examples=400, deadline=None)
@given(_DAYS)
def test_property_every_written_form_gives_exactly_that_day(day):
    for text in _formats(day):
        span = fp.find_date(text)
        assert span is not None and span.end is None, text
        assert span.start.resolve(0) == day, text
        if span.start.weekdays:
            assert day.weekday() in span.start.weekdays, text


@settings(max_examples=300, deadline=None)
@given(_DAYS)
def test_property_never_american(day):
    """MM/TT/JJJJ mit Tag > 12 ist in Schweizer Lesart unmöglich: Fehler, nie der Tag."""
    if day.day <= 12:
        span = fp.find_date(f"{day.month}/{day.day}/{day.year}")
        assert (span.start.day, span.start.month) == (day.month, day.day)
    else:
        with pytest.raises(fp.DateError):
            fp.find_date(f"{day.month}/{day.day}/{day.year}")


@settings(max_examples=300, deadline=None)
@given(_DAYS, st.integers(min_value=0, max_value=40))
def test_property_ranges(start, length):
    end = start + timedelta(days=length)
    for text in (f"{start.day}.{start.month}.{start.year} – {end.day}.{end.month}.{end.year}", f"{start.isoformat()} - {end.isoformat()}"):
        span = fp.find_date(text)
        assert (span.start.resolve(0), span.end.resolve(0)) == (start, end), text
    if start.year == end.year and start.month == end.month and start.day < end.day:
        span = fp.find_date(f"{start.day}.–{end.day}.{end.month}.{end.year}")
        assert (span.start.resolve(0), span.end.resolve(0)) == (start, end)


@settings(max_examples=400, deadline=None)
@given(st.integers(min_value=0, max_value=23), st.integers(min_value=0, max_value=59), st.integers(min_value=0, max_value=23), st.integers(min_value=0, max_value=59))
def test_property_times(h1, m1, h2, m2):
    start, end = time(h1, m1), time(h2, m2)
    for text in (f"{h1:02d}:{m1:02d}", f"{h1}.{m1:02d} Uhr", f"{h1}h{m1:02d}"):
        assert fp.find_time(text).start == start, text
    span = fp.find_time(f"{h1}:{m1:02d} – {h2}:{m2:02d} Uhr")
    assert (span.start, span.end, span.overnight) == (start, end, end < start)


@settings(max_examples=300, deadline=None)
@given(_DAYS, st.integers(min_value=0, max_value=6), st.integers(min_value=1, max_value=4), st.integers(min_value=0, max_value=300))
def test_property_expand(start, weekday, interval, length):
    end = start + timedelta(days=length)
    days = fp.expand(fp.Recurrence(weekday=weekday, interval_weeks=interval), start, end)
    assert all(start <= day <= end and day.weekday() == weekday for day in days)
    assert all((later - earlier).days == 7 * interval for earlier, later in zip(days, days[1:]))
    expected = 0
    first = start + timedelta(days=(weekday - start.weekday()) % 7)
    if first <= end:
        expected = (end - first).days // (7 * interval) + 1
    assert len(days) == min(expected, fp.MAX_SERIES_OCCURRENCES + 1)
