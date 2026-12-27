"""Finanz-Archiv (1.19 B0): Lesen alter Excel/CSV-Buchhaltungen - reine Parser-Tests ohne Datenbank.

Randfälle nach Auftrag: Tausendertrennzeichen ’ und ', Komma/Punkt, negative Beträge, leere Zeilen, Summenzeilen,
falsche Daten, mehrere Jahre; Hypothesis für den Betragsparser (Qualitätsregel Finanzen 4) mit unabhängiger Referenz.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.core.cycle_utils import cycle_bounds, get_cycle_year
from app.services import finance_archive_import as fa
from app.services.bank_import.csv_statement import CsvStatementError


def calendar_year(day: date) -> tuple[date, date, str]:
    return date(day.year, 1, 1), date(day.year, 12, 31), str(day.year)


def august_year(day: date) -> tuple[date, date, str]:
    """Abweichendes Geschäftsjahr 01.08.–31.07. (Stichtag 31.07.)."""
    start, end = cycle_bounds(get_cycle_year(day, 7, 31), 7, 31)
    return start, end, f"{start.year}/{end.year}"


def _build(headers, rows, mapping=None, **kwargs):
    kwargs.setdefault("year_of", calendar_year)
    kwargs.setdefault("source_format", "csv")
    return fa.build(headers, rows, 1, mapping, today=date(2026, 12, 27), **kwargs)


# ── Beträge ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,decimal,expected", [
    ("1’234.50", ".", 123450), ("1'234.50", ".", 123450), ("1 234.50", ".", 123450), ("1.234,50", ",", 123450),
    ("1234,5", ",", 123450), ("-45.20", ".", -4520), ("45.20-", ".", -4520), ("(45.20)", ".", -4520),
    ("CHF 12.00", ".", 1200), ("12.–", ".", 1200), ("12.-", ".", 1200), ("Fr. 7.05", ".", 705), ("0.05", ".", 5),
    ("1'000'000.00", ".", 100_000_000), ("12", ".", 1200),
])
def test_amounts_swiss_formats(raw, decimal, expected):
    assert fa.parse_amount(raw, decimal) == expected


@pytest.mark.parametrize("raw", ["", "  ", "-", "–", "—"])
def test_empty_and_dash_are_no_amount(raw):
    assert fa.parse_amount(raw, ".") is None


@pytest.mark.parametrize("raw,decimal", [("12.345", "."), ("1,2,3", "."), ("abc", "."), ("12.3.4", "."), ("--5", "."),
                                          ("1'23.00", ".")])
def test_unreadable_amounts_raise_never_round(raw, decimal):
    with pytest.raises(ValueError):
        fa.parse_amount(raw, decimal)


def test_xlsx_machine_numbers_and_float_artifacts():
    # Zahlzelle 12.30 kommt als Gleitkomma-Text; der Binär-Rest ist kein dritter Nachkommawert
    assert fa.parse_amount("12.300000000000001", ".", xlsx=True) == 1230
    assert fa.parse_amount("0.30000000000000004", ",", xlsx=True) == 30
    assert fa.parse_amount("1234.5", ",", xlsx=True) == 123450  # Maschinenformat, auch bei Dezimalkomma
    assert fa.parse_amount("-7", ".", xlsx=True) == -700
    # Zahlzelle 1.234 ist nie «Tausend»: echter dritter Nachkommawert -> unlesbar (Rohwert + Warnung)
    with pytest.raises(ValueError):
        fa.parse_amount("1.234", ",", xlsx=True)
    with pytest.raises(ValueError):
        fa.parse_amount("12.345", ".", xlsx=True)
    # Textzelle im Excel mit Schweizer Format
    assert fa.parse_amount("1'234.50", ".", xlsx=True) == 123450


def _reference_rappen(text: str) -> int:
    """Unabhängige Referenz: Formatierung rückwärts lesen über Decimal."""
    return int(Decimal(text) * 100)


@settings(max_examples=400, deadline=None)
@given(rappen=st.integers(min_value=-10**11, max_value=10**11),
       group=st.sampled_from(["", "'", "’", " "]), decimal=st.sampled_from([".", ","]),
       style=st.sampled_from(["minus", "trailing", "paren"]), currency=st.booleans())
def test_amount_parser_roundtrip_property(rappen, group, decimal, style, currency):
    """Jeder korrekt formatierte Betrag kommt auf den Rappen genau zurück (alle Trenner, Vorzeichen, Währung)."""
    whole, cents = divmod(abs(rappen), 100)
    digits = f"{whole:,}".replace(",", group if group else "")
    if decimal == "," and group == "":
        digits = f"{whole}"
    text = f"{digits}{decimal}{cents:02d}"
    if rappen < 0:
        text = {"minus": f"-{text}", "trailing": f"{text}-", "paren": f"({text})"}[style]
    if currency and not text.startswith("("):
        text = f"CHF {text}"
    assert fa.parse_amount(text, decimal) == rappen
    assert fa.parse_amount(text, decimal) == _reference_rappen(f"{'-' if rappen < 0 else ''}{whole}.{cents:02d}")


@settings(max_examples=300, deadline=None)
@given(value=st.decimals(min_value=Decimal("-99999999.99"), max_value=Decimal("99999999.99"), places=2))
def test_xlsx_float_property(value):
    """Eine Excel-Zahlzelle mit zwei Nachkommastellen, als Gleitkomma gespeichert (repr), ergibt genau die Rappen."""
    as_float = repr(float(value))
    assert fa.parse_amount(as_float, ".", xlsx=True) == int(value * 100)


@settings(max_examples=300, deadline=None)
@given(text=st.text(max_size=20))
def test_amount_parser_never_returns_wrong_type(text):
    """Beliebiger Text: entweder None, eine Ganzzahl oder ValueError - nie Float, nie andere Ausnahme."""
    try:
        result = fa.parse_amount(text, ".")
    except ValueError:
        return
    assert result is None or isinstance(result, int)


# ── Daten ───────────────────────────────────────────────────────────────────────

def test_dates_formats_and_fallbacks():
    assert fa.parse_date("31.12.2024", "dd.mm.yyyy") == date(2024, 12, 31)
    assert fa.parse_date("2024-12-31", "dd.mm.yyyy") == date(2024, 12, 31)  # ISO aus XLSX-Datumszellen
    assert fa.parse_date("2024-12-31 00:00", "dd.mm.yyyy") == date(2024, 12, 31)
    assert fa.parse_date("31.12.98", "dd.mm.yy", today=date(2026, 1, 1)) == date(1998, 12, 31)
    assert fa.parse_date("31.12.19", "dd.mm.yy", today=date(2026, 1, 1)) == date(2019, 12, 31)
    assert fa.parse_date("31.02.2024", "dd.mm.yyyy") is None
    assert fa.parse_date("1.1.1949", "dd.mm.yyyy") is None
    assert fa.parse_date("1.1.1970", "dd.mm.yyyy") == date(1970, 1, 1)
    assert fa.parse_date("45291", "dd.mm.yyyy", xlsx=True) == date(2023, 12, 31)  # Excel-Seriennummer
    assert fa.parse_date("45291", "dd.mm.yyyy") is None  # CSV: keine Seriennummer raten


# ── Zeilen ──────────────────────────────────────────────────────────────────────

HEAD = ["Datum", "Text", "Kategorie", "Einnahmen", "Ausgaben", "Saldo"]


def test_suggest_map_income_expense_and_amount():
    assert fa.suggest_map(HEAD) == {"date": "Datum", "text": "Text", "category": "Kategorie", "income": "Einnahmen",
                                    "expense": "Ausgaben", "balance": "Saldo"}
    assert fa.suggest_map(["Belegdatum", "Buchungstext", "Betrag CHF", "Konto", "Beleg Nr"]) == {
        "date": "Belegdatum", "text": "Buchungstext", "amount": "Betrag CHF", "category": "Konto", "receipt": "Beleg Nr"}


def test_rows_tolerant_with_warnings_and_kinds():
    rows = [
        ["", "Saldovortrag", "", "", "", "1'000.00"],
        ["05.01.2024", "Mitgliederbeiträge", "Beiträge", "1’200.00", "", "2'200.00"],
        [],
        ["", "", "", "", "", ""],
        ["12.01.2024", "Seile", "Material", "", "-80.50", "2'119.50"],
        ["13.01.2024", "Zelt", "Material", "", "300.00", "1'900.00"],  # Saldo stimmt nicht (1'819.50)
        ["31.02.2024", "Lagerhaus", "", "", "abc", ""],
        ["14.01.2024", "Fehlbetrag", "Diverses", "", "", ""],
        ["", "Total", "", "1'200.00", "380.50", ""],
        ["Datum", "Text", "Kategorie", "Einnahmen", "Ausgaben", "Saldo"],  # wiederholte Kopfzeile
        ["15.01.2024", "Spende", "Spenden", "50.00", "10.00", "1'940.00"],
    ]
    table = _build(HEAD, rows)
    by_text = {r.text: r for r in table.rows}
    assert len(table.rows) == 8  # leere Zeilen und Kopfzeile übersprungen, alle anderen übernommen
    assert by_text["Saldovortrag"].kind == "carry" and by_text["Saldovortrag"].warnings == ["carry_forward"]
    assert by_text["Mitgliederbeiträge"].amount_rappen == 120_000 and by_text["Mitgliederbeiträge"].warnings == []
    # Ausgabe-Spalte mit gemischtem Vorzeichen: Abgang, aber markiert (nie still umgedeutet)
    assert by_text["Seile"].amount_rappen == -8_050 and by_text["Seile"].warnings == ["expense_sign"]
    assert by_text["Zelt"].amount_rappen == -30_000 and by_text["Zelt"].warnings == ["balance_mismatch"]
    lager = by_text["Lagerhaus"]
    assert lager.entry_date is None and lager.amount_rappen is None and lager.amount_raw == "abc"
    assert set(lager.warnings) == {"date_invalid", "amount_invalid", "category_missing"}
    assert by_text["Fehlbetrag"].warnings == ["amount_missing"]
    assert by_text["Total"].kind == "sum" and by_text["Total"].warnings == ["sum_row"]
    spende = by_text["Spende"]
    assert spende.amount_rappen == 4_000 and "amount_both" in spende.warnings
    # Summen zählen nur echte Zeilen mit lesbarem Betrag (nicht Vortrag, nicht Total)
    (year,) = table.years
    assert year.label == "2024" and year.income_rappen == 120_000 + 4_000 and year.expense_rappen == 8_050 + 30_000
    # undatierte Zeilen gehören zum Jahr der benachbarten datierten Zeile
    assert all(r.year_start == date(2024, 1, 1) for r in table.rows)


def test_multiple_years_and_deviating_fiscal_year():
    rows = [["15.07.2019", "A", "X", "10.00", "", ""], ["15.08.2019", "B", "X", "", "5.00", ""],
            ["", "ohne Datum", "X", "1.00", "", ""], ["01.08.2020", "C", "X", "2.00", "", ""]]
    calendar = _build(HEAD, rows)
    assert [y.label for y in calendar.years] == ["2019", "2020"]
    august = _build(HEAD, rows, year_of=august_year)
    assert [(y.label, len(y.rows)) for y in august.years] == [("2018/2019", 1), ("2019/2020", 2), ("2020/2021", 1)]
    assert august.years[1].start == date(2019, 8, 1) and august.years[1].end == date(2020, 7, 31)


def test_forced_year_marks_dates_outside():
    rows = [["15.07.2019", "A", "X", "10.00", "", ""], ["15.01.2020", "B", "X", "5.00", "", ""]]
    table = _build(HEAD, rows, forced_year=(date(2019, 1, 1), date(2019, 12, 31), "2019"))
    assert [y.label for y in table.years] == ["2019"]
    assert table.rows[1].warnings == ["date_outside_year"] and table.rows[0].warnings == []


def test_single_amount_column_signs_and_implausible():
    head = ["Datum", "Text", "Betrag"]
    table = _build(head, [["1.3.2023", "Ein", "1'500.00"], ["2.3.2023", "Aus", "-1'500.00"],
                          ["3.3.2023", "Gross", "2'000'000.00"], ["4.3.2023", "Null", "0.00"]])
    amounts = [r.amount_rappen for r in table.rows]
    assert amounts == [150_000, -150_000, 200_000_000, 0]
    assert table.rows[2].warnings == ["amount_implausible"] and table.rows[3].warnings == ["amount_zero"]
    assert "category_missing" not in sum((r.warnings for r in table.rows), [])  # keine Kategorie zugeordnet


def test_require_complete():
    with pytest.raises(CsvStatementError) as exc:
        fa.require_complete(_build(["Datum", "Text"], [["1.1.2020", "x"]]))
    assert exc.value.code == "amount_required"
    with pytest.raises(CsvStatementError) as exc:
        fa.require_complete(_build(["Datum", "Betrag"], [["kein Datum", "5"]]))
    assert exc.value.code == "no_dates"
    fa.require_complete(_build(["Datum", "Betrag"], [["kein Datum", "5"]], forced_year=(date(2020, 1, 1), date(2020, 12, 31), "2020")))


def test_categories_case_insensitive_and_sums():
    head = ["Datum", "Kategorie", "Betrag"]
    table = _build(head, [["1.1.2020", "Material", "-10.00"], ["2.1.2020", "material", "-5.00"], ["3.1.2020", "Beiträge", "20.00"],
                          ["4.1.2020", "", "1.00"]])
    cats = {c["category"]: c for c in fa.categories(table.rows)}
    assert cats["Material"]["rows"] == 2 and cats["Material"]["expense_rappen"] == 1_500
    assert cats["Beiträge"]["income_rappen"] == 2_000


def test_options_invalid():
    with pytest.raises(CsvStatementError):
        _build(["Datum", "Betrag"], [["1.1.2020", "5"]], date_format="xx")


def test_huge_amounts_are_warnings_not_crashes():
    # Security-Review M1/N2: 1E+30 aus Excel und die Summe zweier Spalten über der Obergrenze -> Warnung, nie 500
    with pytest.raises(ValueError):
        fa.parse_amount("1E+30", ".", xlsx=True)
    with pytest.raises(ValueError):
        fa.parse_amount("1" * 40, ".", xlsx=True)
    table = _build(["Datum", "Einnahmen", "Ausgaben", "Saldo"],
                   [["1.1.2020", "-99999999999.99", "99999999999.99", ""], ["2.1.2020", "1E+30", "", "1E+40"]], source_format="xlsx")
    assert table.rows[0].amount_rappen is None and "amount_too_large" in table.rows[0].warnings
    assert "amount_too_large" in table.rows[1].warnings and "balance_invalid" in table.rows[1].warnings


def test_xlsx_text_cells_with_thousand_separator_are_not_machine_numbers():
    """Finanz-Review F1: «1.250» kann keine Excel-Zahlzelle sein (str(float) hat keine End-Null) - also Text."""
    assert fa.parse_amount("1.250", ",", xlsx=True) == 125_000
    assert fa.parse_amount("1.000", ",", xlsx=True) == 100_000
    with pytest.raises(ValueError):
        fa.parse_amount("1.250", ".", xlsx=True)  # mit Dezimalpunkt mehrdeutig: unlesbar, nie 1.25
    assert fa.parse_amount("1.25", ",", xlsx=True) == 125  # echte Zahlzelle 1.25
    assert fa.parse_amount("12,–", ".") == 1200 and fa.parse_amount("12.–", ",") == 1200


@pytest.mark.parametrize("text,kind", [
    ("Vortrag Dr. Müller Honorar", "entry"), ("Übertrag auf Sparkonto", "entry"), ("Report Druckerei", "entry"),
    ("Summe Mitgliederbeiträge März", "entry"), ("Total Reparatur", "entry"),
    ("Saldovortrag", "carry"), ("Saldo Vorjahr", "carry"), ("Saldo 1.1.", "carry"), ("Kassenbestand 31.12.", "carry"),
    ("Endsaldo", "carry"), ("Total", "sum"), ("Total Einnahmen", "sum"), ("Summe 2019", "sum"), ("Gewinn", "sum"),
    ("Mehreinnahmen", "sum"),
])
def test_sum_and_carry_detection_whole_phrase_only(text, kind):
    """Finanz-Review F3: nur ganze Stichwort-Zeilen sind Summe/Übertrag; echte Buchungen zählen."""
    table = _build(["Datum", "Text", "Betrag"], [["5.3.2019", text, "-10.00"]])
    assert table.rows[0].kind == kind


def test_future_date_flagged_and_carry_belongs_to_following_year():
    rows = [["15.12.2018", "A", "X", "10.00", "", ""], ["", "Saldovortrag", "", "", "", ""],
            ["05.01.2019", "B", "X", "5.00", "", ""], ["15.03.2091", "Tippfehler", "X", "", "5.00", ""]]
    table = _build(HEAD, rows)
    by_text = {r.text: r for r in table.rows}
    assert by_text["Saldovortrag"].year_start == date(2019, 1, 1)  # Übertrag steht am Anfang des folgenden Jahres
    assert "date_future" in by_text["Tippfehler"].warnings
    assert by_text["Saldovortrag"].flagged is False and by_text["Tippfehler"].flagged is True


def test_mixed_iso_and_dotted_dates_in_xlsx():
    table = _build(["Datum", "Betrag"], [["2019-03-01", "5"], ["01.03.2019", "6"]], source_format="xlsx")
    assert [r.entry_date for r in table.rows] == [date(2019, 3, 1), date(2019, 3, 1)]


@settings(max_examples=300, deadline=None)
@given(text=st.text(max_size=24), decimal=st.sampled_from([".", ","]))
def test_xlsx_parser_never_crashes(text, decimal):
    try:
        result = fa.parse_amount(text, decimal, xlsx=True)
    except ValueError:
        return
    assert result is None or isinstance(result, int)
