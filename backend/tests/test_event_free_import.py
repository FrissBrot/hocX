"""Freie Terminlisten zu einem Vorschlag deuten (1.19 I2): Kopfzeile, Spalten aus dem Inhalt, Monats-
Überschriften, fehlendes Jahr (Überschrift → eindeutiger Wochentag → Rückfrage), Jahreswechsel,
Wiederholungen (E9) und eingefügter Text (E13). Reine Rechnung, ohne Datenbank; «heute» ist fest."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import event_free_import as fi

TODAY = date(2026, 12, 23)


def _rows(proposal) -> list[tuple]:
    return [
        (row.resolved_start, row.resolved_end if row.resolved_end != row.resolved_start else None,
         row.start_time.strftime("%H:%M") if row.start_time else None, row.end_time.strftime("%H:%M") if row.end_time else None,
         row.title, row.location)
        for row in proposal.rows
    ]


def _text(text: str, **kwargs):
    return fi.interpret(fi.grid_from_text(text), source="text", today=TODAY, **kwargs)


def test_pasted_whatsapp_text_with_month_headings_and_year_in_title():
    proposal = _text(
        "Jahresprogramm 2027\n\nMärz\n14. Waldweihnacht 14–17 Uhr Pfarreiheim\nSa 20.3. Höck\n"
        "April\n3. Ostereier suchen, Wald\nDezember\n12. Chlaus\nJanuar\n9. Neujahrsapéro\n"
    )
    assert (proposal.year, proposal.year_source) == (2027, "heading")
    assert _rows(proposal) == [
        (date(2027, 3, 14), None, "14:00", "17:00", "Waldweihnacht", "Pfarreiheim"),
        (date(2027, 3, 20), None, None, None, "Höck", None),
        (date(2027, 4, 3), None, None, None, "Ostereier suchen", "Wald"),
        (date(2027, 12, 12), None, None, None, "Chlaus", None),
        # Jahreswechsel innerhalb der Liste
        (date(2028, 1, 9), None, None, None, "Neujahrsapéro", None),
    ]
    assert all(not row.uncertain for row in proposal.rows)
    assert proposal.questions == []


def test_weekday_picks_the_only_fitting_year():
    # Sa 13.3. ist 2027 ein Samstag (2026: Freitag, 2028: Montag)
    proposal = _text("Sa 13.3. Waldtag\nSo 14.3. Gottesdienst 10 Uhr")
    assert (proposal.year, proposal.year_source) == (2027, "weekday")
    assert [row.resolved_start for row in proposal.rows] == [date(2027, 3, 13), date(2027, 3, 14)]


def test_short_weekdays_follow_the_language_of_the_list():
    # «Di» in einer deutschen Liste ist Dienstag: 9.3.2027 ist ein Dienstag (2026: Montag)
    proposal = _text("Di 9.3. Probe 19 Uhr\nDo 11.3. Höck")
    assert proposal.year == 2027 and all(not row.uncertain for row in proposal.rows)
    # Ohne Hinweis auf die Sprache bleibt «di» mehrdeutig und die Zeile «unsicher»
    unclear = _text("Di 9.3. Probe\nDi 16.3. Probe")
    assert all("weekdayAmbiguous" in [n.code for n in row.uncertain] for row in unclear.rows)


def test_weekday_mismatch_marks_the_row_uncertain():
    # Ein Wochentag widerspricht: kein eindeutiges Jahr, also Rückfrage; nach der Wahl bleibt der Hinweis
    asked = _text("Sa 13.3. Waldtag\nSa 21.3. Höck\nSa 27.3. Putztag")
    assert asked.year is None and [q["kind"] for q in asked.questions] == ["year"]
    proposal = _text("Sa 13.3. Waldtag\nSa 21.3. Höck\nSa 27.3. Putztag", answers=fi.Answers(year=2027))
    uncertain = {row.title: [note.code for note in row.uncertain] for row in proposal.rows}
    assert uncertain == {"Waldtag": [], "Höck": ["weekdayMismatch"], "Putztag": []}


def test_without_weekday_the_year_is_chosen_in_the_preview():
    # Entscheid 30.12.: ohne Wochentag nie still ein Jahr annehmen, sondern in der Vorschau wählen lassen
    proposal = _text("14.3. Waldtag\n12.6. Sommerfest")
    assert (proposal.year, proposal.year_source) == (None, "question")
    assert proposal.questions == [{"kind": "year", "options": [2025, 2026, 2027], "rows": 2}]
    assert all(row.resolved_start is None and [n.code for n in row.uncertain] == ["yearOpen"] for row in proposal.rows)
    answered = _text("14.3. Waldtag\n12.6. Sommerfest", answers=fi.Answers(year=2027))
    assert [row.resolved_start for row in answered.rows] == [date(2027, 3, 14), date(2027, 6, 12)]


def test_recent_past_is_never_put_into_a_year_silently():
    proposal = _text("5.12. Chlausabend\n20.12. Weihnachtsfeier")
    assert proposal.year is None
    assert proposal.questions == [{"kind": "year", "options": [2025, 2026, 2027], "rows": 2}]
    assert all(row.resolved_start is None and [n.code for n in row.uncertain] == ["yearOpen"] for row in proposal.rows)
    answered = _text("5.12. Chlausabend\n20.12. Weihnachtsfeier", answers=fi.Answers(year=2026))
    assert [row.resolved_start for row in answered.rows] == [date(2026, 12, 5), date(2026, 12, 20)]
    assert answered.questions == []


def test_weekday_may_point_to_a_near_past_date():
    # «Sa 3.1.»: am 23.12.2026 ist nur der 3.1.2026 ein Samstag (2027: Sonntag) – der Wochentag entscheidet
    proposal = _text("Sa 3.1. Neujahrsapéro")
    assert (proposal.year, proposal.year_source) == (2026, "weekday")
    assert proposal.rows[0].resolved_start == date(2026, 1, 3)


def test_leap_day_without_near_leap_year_asks_and_never_fails():
    # 29.2. gibt es 2025–2027 nicht: Wahl zwischen dem letzten und dem nächsten Schaltjahr
    proposal = _text("29.2. Schalttag-Fest")
    assert proposal.year is None
    assert proposal.questions == [{"kind": "year", "options": [2024, 2028], "rows": 1}]
    answered = _text("29.2. Schalttag-Fest", answers=fi.Answers(year=2028))
    assert answered.rows[0].resolved_start == date(2028, 2, 29)
    # Ein Jahr ohne Schalttag macht nur die Zeile zum Fehler, nicht den Import
    wrong = _text("29.2. Schalttag-Fest\n14.3. Waldtag", answers=fi.Answers(year=2027))
    assert [row.date_error for row in wrong.rows] == ["day", None]


def test_school_year_hint_rolls_over():
    grid = [["Programm 2026/27", "", "", ""], ["", "", "", ""], ["Datum", "Anlass", "Ort", "Zeit"],
            ["Sa 15.8.", "Sommerlager Abschluss", "Wald", "ganzer Tag"], ["12.12.", "Chlaus", "pfarreiheim", "18-20"],
            ["16.1.", "Schlittelplausch", "Flumserberg", "9.00-16.00"], ["", "", "", ""]]
    proposal = fi.interpret(grid, source="file", today=TODAY, known_locations={"pfarreiheim": "Pfarreiheim"})
    assert _rows(proposal) == [
        (date(2026, 8, 15), None, None, None, "Sommerlager Abschluss", "Wald"),
        # Schreibweise der Datei; den bestehenden Ort schlägt die Vorschau vor (E10)
        (date(2026, 12, 12), None, "18:00", "20:00", "Chlaus", "pfarreiheim"),
        (date(2027, 1, 16), None, "09:00", "16:00", "Schlittelplausch", "Flumserberg"),
    ]
    assert {column["role"] for column in proposal.columns} == {"date", "title", "location", "time"}


def test_columns_from_content_without_known_headers():
    grid = [["Wann", "Wochentag", "Von", "Bis", "Programmpunkt", "Treffpunkt", "Mitnehmen"],
            ["14.3.2027", "Sa", "14:00", "17:00", "Waldtag", "Bahnhof", "Znüni"],
            ["21.3.2027", "So", "10", "12", "Brunch", "Pfarreiheim", ""]]
    proposal = fi.interpret(grid, source="file", today=TODAY)
    roles = {column["header"]: column["role"] for column in proposal.columns}
    assert roles == {"Wann": "date", "Wochentag": "weekday", "Von": "time", "Bis": "end_time", "Programmpunkt": "title",
                     "Treffpunkt": "location", "Mitnehmen": "description"}
    assert _rows(proposal) == [
        (date(2027, 3, 14), None, "14:00", "17:00", "Waldtag", "Bahnhof"),
        (date(2027, 3, 21), None, "10:00", "12:00", "Brunch", "Pfarreiheim"),
    ]
    assert proposal.rows[0].description == "Znüni"


def test_ranges_overnight_and_all_day():
    proposal = _text("Jahresprogramm 2027\n28.2.–2.3. Skilager\n12.–18.7. Sommerlager\n3.8. Disco 20–02 Uhr\n9.9. Wandertag ganzer Tag\n30.12.–2.1. Silvesterlager")
    rows = _rows(proposal)
    assert rows[0][:2] == (date(2027, 2, 28), date(2027, 3, 2))
    assert rows[1][:2] == (date(2027, 7, 12), date(2027, 7, 18))
    assert rows[2] == (date(2027, 8, 3), date(2027, 8, 4), "20:00", "02:00", "Disco", None)
    assert [note.code for note in proposal.rows[2].uncertain] == ["overnight"]
    assert rows[3] == (date(2027, 9, 9), None, None, None, "Wandertag", None)
    assert rows[4][:2] == (date(2027, 12, 30), date(2028, 1, 2))


def test_errors_stay_errors():
    proposal = _text("Jahresprogramm 2027\n31.2. Kaputt\n3/14 Fehler\n14.3. Gut")
    assert [row.date_error for row in proposal.rows] == ["day", "month", None]
    headers, cells = proposal.table()
    assert [cell[headers.index("event_date")] for cell in cells] == ["?", "?", "2027-03-14"]


def test_series_until_end_date_become_single_events():
    proposal = _text("jeden Dienstag 19–21 Uhr Probe, Aula, ab 5.1.27 bis 30.3.27")
    [series] = proposal.series
    assert (series.count, series.problem, series.weekday) == (13, None, 1)
    assert [row.resolved_start for row in proposal.rows] == [date(2027, 1, 5) + timedelta(weeks=week) for week in range(13)]
    assert {(row.series_id, row.title, row.location, row.start_time.hour, row.end_time.hour) for row in proposal.rows} == {
        (series.id, "Probe", "Aula", 19, 21)}


def test_series_without_end_asks_and_creates_nothing():
    proposal = _text("jeden Dienstag 19 Uhr Probe ab 5.1.2027")
    [series] = proposal.series
    assert series.problem == "missing_end" and proposal.rows == []
    assert proposal.questions == [{"kind": "series", "series_id": series.id, "problem": "missing_end"}]
    answered = _text("jeden Dienstag 19 Uhr Probe ab 5.1.2027", answers=fi.Answers(series={series.id: (None, date(2027, 1, 26))}))
    assert [row.resolved_start for row in answered.rows] == [date(2027, 1, 5), date(2027, 1, 12), date(2027, 1, 19), date(2027, 1, 26)]


def test_series_without_start_asks():
    proposal = _text("alle 2 Wochen Höck bis 30.6.")
    assert proposal.series[0].problem == "missing_start" and proposal.rows == []


def test_series_too_long_is_refused():
    proposal = _text("jeden Montag Training ab 4.1.2027 bis 31.12.2029")
    assert proposal.series[0].problem == "too_many" and proposal.rows == []


def test_series_with_exception_is_uncertain():
    proposal = _text("dienstags ausser Schulferien 19 Uhr Probe ab 5.1.2027 bis 19.1.2027")
    assert [note.code for row in proposal.rows for note in row.uncertain] == ["seriesException"] * 3


def test_series_date_in_its_own_column():
    grid = [["Datum", "Anlass", "Zeit"], ["ab 5.1.2027 jeden Dienstag bis 26.1.2027", "Probe", "19-21"], ["14.3.2027", "Konzert", "17"]]
    proposal = fi.interpret(grid, source="file", today=TODAY)
    assert [(row.resolved_start, row.title, row.series_id is not None) for row in proposal.rows] == [
        (date(2027, 1, 5), "Probe", True), (date(2027, 1, 12), "Probe", True), (date(2027, 1, 19), "Probe", True),
        (date(2027, 1, 26), "Probe", True), (date(2027, 3, 14), "Konzert", False)]


def test_known_location_wins_over_position():
    proposal = _text("Jahresprogramm 2027\n14.3. Waldtag, mit Eltern, Pfarreiheim", known_locations={"pfarreiheim": "Pfarreiheim"})
    row = proposal.rows[0]
    assert (row.title, row.location, row.description) == ("Waldtag", "Pfarreiheim", "mit Eltern")


def test_tab_separated_paste_is_a_table():
    proposal = _text("Datum\tAnlass\tOrt\n14.3.2027\tWaldtag\tWald\n21.3.2027\tHöck\tPfarreiheim")
    assert _rows(proposal) == [(date(2027, 3, 14), None, None, None, "Waldtag", "Wald"), (date(2027, 3, 21), None, None, None, "Höck", "Pfarreiheim")]


def test_limits():
    with pytest.raises(ValueError):
        fi.grid_from_text("x" * (fi.MAX_TEXT_CHARS + 1))
    with pytest.raises(ValueError):
        fi.grid_from_text("a\n" * (fi.MAX_TEXT_LINES + 1))


@settings(max_examples=150, deadline=None)
@given(st.integers(min_value=-330, max_value=30), st.lists(st.integers(min_value=0, max_value=330), min_size=1, max_size=12, unique=True))
def test_property_weekday_lists_recover_every_date(shift, offsets):
    """Liste in Reihenfolge, nah an heute, über weniger als ein Jahr, mit Wochentag ohne Jahr: hocX findet
    jedes Datum exakt oder fragt (der Wochentag bestimmt das Jahr unter den nahen Jahren)."""
    start = TODAY + timedelta(days=shift + offsets[0] % 40)
    days = sorted({start + timedelta(days=offset) for offset in offsets})
    days = [day for day in days if (day - days[0]).days < 330 and (day - TODAY).days <= 366]
    weekdays = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
    text = "\n".join(f"{weekdays[day.weekday()]} {day.day}.{day.month}. Anlass {index}" for index, day in enumerate(days))
    proposal = _text(text)
    if proposal.year_source == "weekday":
        for row, day in zip(proposal.rows, days):
            assert row.resolved_start == day or "weekdayAmbiguous" in [n.code for n in row.uncertain]
        assert all(code in ("dateFarAway", "weekdayAmbiguous") for row in proposal.rows for code in (n.code for n in row.uncertain))
    else:
        # «di»/«do» sind mehrdeutig (Sonntag fr/it): dann nie ein falsches Datum ohne Hinweis
        for row, day in zip(proposal.rows, days):
            assert row.resolved_start == day or row.uncertain or proposal.questions
