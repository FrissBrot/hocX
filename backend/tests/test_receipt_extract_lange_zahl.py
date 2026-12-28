"""Belegtext mit extrem langer Ziffernfolge: kein Absturz (int() hat in Python ein Stellenlimit)."""

from app.services.finance_receipt_extract import extract_fields


def test_extrem_lange_zahl_ergibt_keinen_vorschlag_statt_fehler():
    text = "Kiosk Muster\nTotal " + "9" * 5000 + ".00\n2026-03-12"
    result = extract_fields(text)
    assert result.amount_rappen is None
    assert result.date == "2026-03-12"


def test_lange_zahl_neben_gueltigem_betrag():
    text = "Total " + "9" * 5000 + ".00\nBetrag CHF 12.50"
    assert extract_fields(text).amount_rappen == 1250
