"""Daten ohne Jahr im Finanz-Archiv- und CSV-Bankimport (Entscheid Nutzer 30.12.2026, gemeinsame Regel ``app.year_guess``).

Wochentag ergibt eindeutig ein nahes Jahr → dieses Jahr; sonst wählt die Person das (Geschäfts-)Jahr in der Vorschau.
Nie still ins Vorjahr, nie Abbruch beim Lesen; ohne Wahl ist nur das Übernehmen gesperrt (``year_required``).
Dazu: eine Datei füllt mehrere Archivjahre, auch bei abweichendem Vereinsjahr (Aufteilung je Jahr, Summen unabhängig
nachgerechnet).
"""
from __future__ import annotations

from datetime import date

import pytest

from app.core.cycle_utils import cycle_bounds, get_cycle_year
from app.services import finance_archive_import as fa
from app.services.bank_import import csv_statement as cs
from app.services.bank_import.csv_statement import CsvStatementError

TODAY = date(2026, 12, 30)
HEAD = ["Datum", "Text", "Betrag"]


def calendar_year(day: date) -> tuple[date, date, str]:
    return date(day.year, 1, 1), date(day.year, 12, 31), str(day.year)


def july_year(day: date) -> tuple[date, date, str]:
    """Vereinsjahr 01.07.–30.06. (Stichtag 30.06.)."""
    start, end = cycle_bounds(get_cycle_year(day, 6, 30), 6, 30)
    return start, end, f"{start.year}/{end.year}"


def _archive(rows, **kwargs):
    kwargs.setdefault("year_of", calendar_year)
    return fa.build(HEAD, rows, 1, None, source_format="csv", today=TODAY, **kwargs)


# ── Zelle lesen ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("3.1.", (3, 1, frozenset())), ("03.01", (3, 1, frozenset())), ("Sa 3.1.", (3, 1, frozenset({5}))),
    ("Sa, 03.01.", (3, 1, frozenset({5}))), ("samedi 3.1.", (3, 1, frozenset({5}))), ("29.2.", (29, 2, frozenset())),
    ("3/1", (3, 1, frozenset())),
])
def test_parse_day_month(raw, expected):
    parsed = cs.parse_day_month(raw, "dd.mm.yyyy")
    assert (parsed.day, parsed.month, parsed.weekdays) == expected


@pytest.mark.parametrize("raw", ["30.2.", "3.13.", "Total 3.1.", "3.1.24", "", "ca. 3.1."])
def test_parse_day_month_rejects(raw):
    assert cs.parse_day_month(raw, "dd.mm.yyyy") is None


def test_month_first_format_never_reads_day_month():
    assert cs.parse_day_month("3/1", "mm/dd/yyyy") is None


# ── Archiv ───────────────────────────────────────────────────────────────────────

def test_archive_weekday_picks_near_year_without_question():
    # 3.1.2026 ist ein Samstag, 3.1.2027 ein Sonntag (heute 30.12.2026)
    table = _archive([["Sa 3.1.", "Beitrag", "10.00"], ["So 3.1.", "Spende", "5.00"]])
    assert [r.entry_date for r in table.rows] == [date(2026, 1, 3), date(2027, 1, 3)]
    assert table.rows[0].warnings == ["year_from_weekday"] and not table.rows[0].flagged
    # Jahr aus dem Wochentag kann in der Zukunft liegen: wie jedes Datum markiert, nie still ins Vorjahr verschoben
    assert table.rows[1].warnings == ["year_from_weekday", "date_future"]
    assert table.undated_rows == 0
    assert [(y.label, len(y.rows)) for y in table.years] == [("2026", 1), ("2027", 1)]
    fa.require_complete(table)


def test_archive_without_weekday_asks_and_never_takes_neighbour_year():
    table = _archive([["15.12.2026", "Miete", "-200.00"], ["3.1.", "Porto", "-12.00"]])
    porto = table.rows[1]
    assert porto.entry_date is None and porto.year_start is None and porto.warnings == ["year_missing"] and porto.flagged
    assert table.undated_rows == 1
    assert [(y.label, len(y.rows)) for y in table.years] == [("2026", 1)]  # nicht still ins Vorjahr gelegt
    with pytest.raises(CsvStatementError) as caught:
        fa.require_complete(table)
    assert caught.value.code == "year_required"


def test_archive_chosen_fiscal_year_places_dates_inside_it():
    # Vereinsjahr 01.07.–30.06.: «15.12.» und «3.1.» ohne Jahr liegen im gewählten Jahr 2019/2020 richtig
    rows = [["15.12.", "Lager", "-300.00"], ["3.1.", "Beitrag", "80.00"], ["29.2.", "Schalttag", "1.00"]]
    window = (date(2019, 7, 1), date(2020, 6, 30), "2019/2020")
    table = _archive(rows, year_of=july_year, undated_year=window)
    assert [r.entry_date for r in table.rows] == [date(2019, 12, 15), date(2020, 1, 3), date(2020, 2, 29)]
    assert all(r.warnings == [] for r in table.rows)
    assert table.undated_rows == 3  # die Wahl bleibt in der Vorschau sichtbar
    (year,) = table.years
    assert year.label == "2019/2020" and year.income_rappen == 8_000 + 100 and year.expense_rappen == 30_000
    fa.require_complete(table)


def test_archive_leap_day_in_chosen_year_without_leap_day_stays_raw():
    table = _archive([["29.2.", "Schalttag", "1.00"]], undated_year=(date(2025, 1, 1), date(2025, 12, 31), "2025"))
    row = table.rows[0]
    assert row.entry_date is None and row.date_raw == "29.2." and row.warnings == ["date_invalid"]


def test_archive_weekday_uses_dates_of_the_file_as_reference():
    # Altes Kassenbuch 2019: «Do 3.1.» passt zu 2019 (Nachbarzeile 28.12.2018), nicht zu einem Jahr um heute
    table = _archive([["28.12.2018", "Vortrag Kasse A", "1.00"], ["Do 3.1.", "Beitrag", "10.00"]])
    assert table.rows[1].entry_date == date(2019, 1, 3) and table.rows[1].warnings == ["year_from_weekday"]


def test_archive_file_fills_several_fiscal_years_split_by_date():
    """Entscheid 1: jede Zeile ins Vereinsjahr ihres Datums, eine Datei füllt mehrere Jahre (abweichendes Jahr)."""
    rows = [["30.06.2024", "A", "100.00"], ["01.07.2024", "B", "-40.00"], ["31.12.2024", "C", "25.50"],
            ["01.01.2025", "D", "-0.50"], ["30.06.2025", "E", "7.00"], ["01.07.2025", "F", "-3.00"]]
    table = _archive(rows, year_of=july_year)
    split = [(y.label, [r.text for r in y.rows], y.income_rappen, y.expense_rappen) for y in table.years]
    assert split == [
        ("2023/2024", ["A"], 10_000, 0),
        ("2024/2025", ["B", "C", "D", "E"], 2_550 + 700, 4_000 + 50),
        ("2025/2026", ["F"], 0, 300),
    ]
    # Unabhängig nachgerechnet: Summe aller Jahre = Summe aller Zeilen (Rappen, ohne Parser)
    total = sum(round(float(r[2]) * 100) for r in rows)
    assert sum(y.income_rappen - y.expense_rappen for y in table.years) == total == 10_000 - 4_000 + 2_550 - 50 + 700 - 300


# ── CSV-Bankimport ───────────────────────────────────────────────────────────────

BANK_HEAD = ["Buchungsdatum", "Text", "Betrag"]


def _bank(rows, **kwargs):
    return cs.build(BANK_HEAD, rows, 1, None, today=TODAY, **kwargs)


def test_bank_weekday_resolves_and_plain_day_month_asks():
    statement = _bank([["Sa 3.1.", "Gutschrift", "80.00"], ["4.1.", "Porto", "-12.00"]])
    assert statement.rows[0].booking_date == "2026-01-03" and statement.rows[0].errors == []
    assert statement.rows[1].booking_date is None and statement.rows[1].errors == ["year_missing"]
    assert statement.undated_rows == 1 and statement.undated_options == (2025, 2026, 2027)
    with pytest.raises(CsvStatementError) as caught:
        cs.require_complete(statement)
    assert caught.value.code == "year_required"


def test_bank_chosen_year_and_leap_day():
    statement = _bank([["4.1.", "Porto", "-12.00"], ["29.2.", "Spende", "5.00"]], undated_year=2028)
    assert [r.booking_date for r in statement.rows] == ["2028-01-04", "2028-02-29"]
    cs.require_complete(statement)
    leap = _bank([["29.2.", "Spende", "5.00"]])
    assert leap.rows[0].errors == ["year_missing"] and leap.undated_options == (2024, 2028)
    wrong = _bank([["29.2.", "Spende", "5.00"]], undated_year=2026)
    assert wrong.rows[0].errors == ["date_invalid"]


def test_bank_full_dates_unchanged():
    statement = _bank([["03.01.2026", "Gutschrift", "80.00"]])
    assert statement.rows[0].booking_date == "2026-01-03" and statement.undated_rows == 0 and statement.undated_options == ()
