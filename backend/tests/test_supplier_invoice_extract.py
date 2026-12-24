"""Vorschläge aus dem erkannten Text einer Lieferantenrechnung (1.19 GP6): QR-Inhalt nach SIX IG, gedruckter Zahlteil,
Prüfziffern (nie ein Vorschlag mit falscher IBAN/Referenz)."""

from __future__ import annotations

from datetime import date

from app.services import qr_bill
from app.services.supplier_invoice_extract import extract, parse_qr_payload

TODAY = date(2026, 12, 23)
QR_IBAN = "CH4431999123000889012"
QRR = "210000000003139471430009017"


def _payload(*, iban=QR_IBAN, amount="1949.75", ref_type="QRR", ref=QRR, msg="") -> str:
    rows = ["SPC", "0200", "1", iban, "S", "Beispiel Druck GmbH", "Industriestrasse", "5", "8000", "Zürich", "CH",
            "", "", "", "", "", "", "", amount, "CHF", "S", "Muster Verein", "Weg", "1", "3000", "Bern", "CH",
            ref_type, ref, msg, "EPD"]
    return "\n".join(rows)


def test_qr_payload_six_example():
    s = parse_qr_payload(_payload())
    assert s and s.from_qr and s.iban == QR_IBAN and s.amount_rappen == 194_975
    assert s.reference_type == "QRR" and s.reference == QRR and s.vendor == "Beispiel Druck GmbH"


def test_qr_payload_rejects_bad_checksums():
    assert parse_qr_payload(_payload(ref="210000000003139471430009018")) is None  # Mod-10 falsch
    assert parse_qr_payload(_payload(iban="CH4431999123000889013")) is None  # Mod-97 falsch
    assert parse_qr_payload(_payload(iban="CH9300762011623852957")) is None  # QRR ohne QR-IBAN
    s = parse_qr_payload(_payload(iban="CH9300762011623852957", ref_type="NON", ref="", msg="Rechnung 118", amount=""))
    assert s and s.reference is None and s.message == "Rechnung 118" and s.amount_rappen is None


def test_printed_payment_part():
    text = """Beispiel Druck GmbH
Industriestrasse 5, 8000 Zürich
Rechnung Nr. 2027-118
Datum: 15.12.2026
Zahlbar innert 30 Tagen
Total CHF 1'949.75

Empfangsschein
Konto / Zahlbar an
CH44 3199 9123 0008 8901 2
Beispiel Druck GmbH
Referenz
21 00000 00003 13947 14300 09017
Währung Betrag
CHF 1 949.75
"""
    s = extract(text, today=TODAY)
    assert s.iban == QR_IBAN and s.reference_type == "QRR" and s.reference == QRR
    assert s.amount_rappen == 194_975 and s.supplier_reference == "2027-118"
    assert s.invoice_date == "2026-12-15" and s.due_date == "2027-01-14"
    assert s.vendor == "Beispiel Druck GmbH" and not s.from_qr


def test_no_suggestion_on_bad_iban_or_two_ibans():
    assert extract("Konto CH44 3199 9123 0008 8901 3\nBetrag\nCHF 10.00", today=TODAY).iban is None
    two = "IBAN CH93 0076 2011 6238 5295 7\nIBAN CH56 0483 5012 3456 7800 9"
    assert extract(two, today=TODAY).iban is None


def test_scor_reference_with_normal_iban():
    scor = qr_bill.format_scor("539007547034").replace(" ", "")
    s = extract(f"IBAN CH93 0076 2011 6238 5295 7\nReferenz {scor}\nBetrag 50.00", today=TODAY)
    assert s.reference_type == "SCOR" and s.reference == scor and s.amount_rappen == 5_000


def test_due_date_explicit_and_empty_text():
    s = extract("Rechnungsdatum 01.12.2026\nZahlbar bis 31.12.2026\nTotal 10.00", today=TODAY)
    assert s.due_date == "2026-12-31"
    assert extract("", today=TODAY).count() == 0
