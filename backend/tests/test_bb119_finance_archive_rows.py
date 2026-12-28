"""Bug-Bounty 1.19 (Finanzen, Archiv B0): Summen-/Übertragszeilen und Datumsformat - Nachrechnung von Hand.

* Stichwort «Total» in der Datums- bzw. Belegspalte (Text leer): Summenzeile, zählt nicht.
* Monats-, Seiten- und Währungstotale («Total Januar», «Übertrag Seite 2», «Total CHF», «Monatstotal»): zählen nicht.
* Format TT.MM.JJ erkannt, eine Zeile mit vierstelligem Jahr («02.01.2020») ist eindeutig lesbar.
"""
from __future__ import annotations

from datetime import date

import pytest

from app.services import finance_archive_import as fa
from tests.test_finance_archive_import import _build


def test_total_keyword_in_date_column_is_sum_row():
    t = _build(["Datum", "Text", "Einnahmen", "Ausgaben", "Saldo"], [
        ["", "Saldovortrag", "", "", "1000.00"],
        ["15.09.2019", "Beitrag", "500.00", "", "1500.00"],
        ["20.09.2019", "Miete", "", "200.00", "1300.00"],
        ["Total", "", "500.00", "200.00", ""],
    ])
    assert t.rows[-1].kind == "sum"
    [year] = t.years
    assert (year.income_rappen, year.expense_rappen) == (50_000, 20_000)


def test_total_keyword_in_receipt_column_is_sum_row():
    t = _build(["Datum", "Beleg", "Text", "Betrag"], [
        ["15.09.2019", "1", "Beitrag", "500.00"],
        ["", "Total", "", "500.00"],
    ])
    assert t.rows[-1].kind == "sum"
    assert t.years[0].income_rappen == 50_000


@pytest.mark.parametrize("text,kind", [
    ("Total Januar", "sum"), ("Total September 2019", "sum"), ("Total CHF", "sum"), ("Total Q1", "sum"),
    ("Zwischentotal Januar", "sum"), ("Total Seite 1", "sum"), ("Monatstotal", "sum"), ("Übertrag Seite 2", "carry"),
    ("Total Reparatur", "entry"), ("Summe Mitgliederbeiträge März", "entry"),
])
def test_month_page_currency_totals(text, kind):
    t = _build(["Datum", "Text", "Betrag"], [["31.01.2019", text, "70.00"]])
    assert t.rows[0].kind == kind


def test_month_totals_not_counted():
    t = _build(["Datum", "Text", "Betrag"], [
        ["10.01.2019", "Beitrag A", "100.00"],
        ["20.01.2019", "Material", "-30.00"],
        ["31.01.2019", "Total Januar", "70.00"],
        ["", "Übertrag Seite 2", "70.00"],
        ["05.02.2019", "Beitrag B", "50.00"],
        ["", "Total CHF", "120.00"],
    ])
    [year] = t.years
    assert (year.income_rappen, year.expense_rappen) == (15_000, 3_000)


def test_two_digit_format_reads_four_digit_year():
    assert fa.parse_date("02.01.2020", "dd.mm.yy", today=date(2026, 12, 27)) == date(2020, 1, 2)
    t = _build(["Datum", "Text", "Betrag"], [
        ["28.12.19", "A", "100.00"], ["30.12.19", "B", "-30.00"], ["02.01.2020", "C", "70.00"], ["05.01.20", "D", "10.00"],
    ])
    by_label = {y.label: (y.income_rappen, y.expense_rappen) for y in t.years}
    assert by_label == {"2019": (10_000, 3_000), "2020": (8_000, 0)}
