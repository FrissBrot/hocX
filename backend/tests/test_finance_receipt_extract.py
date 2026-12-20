"""Golden-/Property-Tests der Beleg-Feld-Heuristik (hocX 1.18, Paket 8).

Qualitätsregel Finanzen: die Vorbefüllung darf nie einen falschen Betrag erfinden. Rappen sind
Ganzzahlen; bei Unsicherheit bleibt ein Feld leer. Reiner Text -> keine Tesseract-Abhängigkeit.
"""
from __future__ import annotations

import datetime

import pytest

from app.services.finance_receipt_extract import (
    extract_amount_rappen,
    extract_date,
    extract_fields,
    extract_vendor,
)

TODAY = datetime.date(2026, 12, 19)

MIGROS = """MIGROS
Filiale Bern Marktgasse
Datum 15.12.2026  11:42
Brot          3.20
Milch 1L      1.85
Kaffee        8.50
Zwischensumme 13.55
TOTAL CHF    13.55
Bar          20.00
Rückgeld      6.45
"""

RESTO = """Restaurant Sternen
Hauptstrasse 12, 3000 Bern
Rechnung Nr. 4521
2 x Menü         44.00
1 Getränk         5.50
Total            49.50
Bezahlt am 03.11.2026
"""


def test_total_near_keyword_wins_over_larger_cash_amount():
    # «Bar 20.00» ist grösser als das Total, steht aber nicht auf einer Total-Zeile.
    assert extract_amount_rappen(MIGROS) == 1355


def test_amount_is_rappen_integer_with_thousands_separator():
    assert extract_amount_rappen("Total CHF 1'299.00") == 129_900
    assert extract_amount_rappen("Totalbetrag 2’500.50") == 250_050  # rechtes Apostroph
    assert extract_amount_rappen("Total 1'000.00") == 100_000


def test_plain_space_is_not_a_thousands_separator():
    # OCR (--psm 6) liest «Menge Preis» oft als eine Zeile: das normale Leerzeichen darf Menge und
    # Preis nicht zu einer 1000x grösseren Zahl verschmelzen (Qualitätsregel Finanzen).
    assert extract_amount_rappen("Menue 3 250.00") == 25_000
    assert extract_amount_rappen("1 250.00") == 25_000


def test_dash_cents_swiss_format():
    assert extract_amount_rappen("Total CHF 50.-") == 5_000
    assert extract_amount_rappen("Mitgliederbeitrag 120.–") == 12_000


def test_saldo_is_not_treated_as_total():
    # «Saldo (Vortrag)» ist ein Kontostand, nicht der Buchungsbetrag.
    assert extract_amount_rappen("Saldo Vortrag 980.00\nTotal 12.50") == 1_250


def test_amount_largest_when_no_total_keyword():
    assert extract_amount_rappen("Artikel A 4.00\nArtikel B 12.90\n") == 1290


def test_amount_rejects_noise_and_too_large():
    assert extract_amount_rappen("Kundennr 123456789 Tel 0313334455") is None
    assert extract_amount_rappen("Total 9'999'999.00") is None  # > 1 Mio CHF -> kein Vorschlag


def test_amount_none_when_no_decimal_amount():
    assert extract_amount_rappen("Menge 3 Stueck") is None
    assert extract_amount_rappen("") is None


def test_date_formats_ch():
    assert extract_date("Datum 15.12.2026", today=TODAY) == "2026-12-15"
    assert extract_date("01.12.26", today=TODAY) == "2026-12-01"
    assert extract_date("Rechnungsdatum: 2026-10-07", today=TODAY) == "2026-10-07"
    assert extract_date("12. Januar 2026", today=TODAY) == "2026-01-12"


def test_date_prefers_keyword_line():
    text = "Gültig bis 31.12.2026\nBelegdatum 05.11.2026\n"
    assert extract_date(text, today=TODAY) == "2026-11-05"


def test_date_ignores_future_and_implausible():
    assert extract_date("Datum 40.13.2026", today=TODAY) is None
    assert extract_date("01.01.2099", today=TODAY) is None
    assert extract_date("Datum 01.01.1990", today=TODAY) is None


def test_vendor_header_line():
    assert extract_vendor(MIGROS) == "MIGROS"
    assert extract_vendor(RESTO) == "Restaurant Sternen"


def test_vendor_skips_document_type_and_numbers():
    text = "QUITTUNG\n1234 5678\nCoop Pronto\nTotal 5.00\n"
    assert extract_vendor(text) == "Coop Pronto"


def test_vendor_none_when_no_text_header():
    assert extract_vendor("12.50\n3.00\n") is None


def test_vendor_stopword_matches_whole_words_only():
    # «Bongénie» enthält «bon», ist aber ein gültiger Lieferant (Wortgrenzen-Prüfung).
    assert extract_vendor("Bongénie Grand Passage\nTotal 42.00\n") == "Bongénie Grand Passage"
    # Eine reine Belegart-Zeile wird weiterhin übersprungen.
    assert extract_vendor("Kassenbon\nCoop\n") == "Coop"


def test_empty_text_yields_all_none():
    suggestion = extract_fields("   \n\n ", today=TODAY)
    assert suggestion.amount_rappen is None and suggestion.date is None and suggestion.vendor is None


@pytest.mark.parametrize("text,amount,date,vendor", [
    (MIGROS, 1355, "2026-12-15", "MIGROS"),
    (RESTO, 4950, "2026-11-03", "Restaurant Sternen"),
])
def test_extract_fields_golden(text, amount, date, vendor):
    suggestion = extract_fields(text, today=TODAY)
    assert suggestion.amount_rappen == amount
    assert suggestion.date == date
    assert suggestion.vendor == vendor
