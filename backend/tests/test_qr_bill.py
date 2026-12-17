"""QR-Zahlteil (F4): Prüfziffern gegen Normbeispiele, Golden-Payloads, Ablehnungen.

Normbeispiele:
* ISO 11649 SCOR: ``RF18 5390 0754 7034`` (Prüfziffern 18).
* SIX QRR: ``21 00000 00003 13947 14300 09017`` (Mod-10-Prüfziffer 7).
* SIX IG QR-Rechnung Beispiel «Robert Schneider AG» -> «Pia-Maria Rutschmann-Schnyder» (CHF/QRR).
"""

from __future__ import annotations

import pytest

from app.services import qr_bill as q
from app.services.qr_bill import QrAddress, QrBill, QrBillError

CRLF = "\r\n"


def _creditor() -> QrAddress:
    return QrAddress(
        name="Robert Schneider AG", street="Rue du Lac", building_number="1268/2/22",
        postal_code="2501", town="Biel", country="CH",
    )


def _debtor() -> QrAddress:
    return QrAddress(
        name="Pia-Maria Rutschmann-Schnyder", street="Grosse Marktgasse", building_number="28",
        postal_code="9400", town="Rorschach", country="CH",
    )


# --- Prüfziffern -------------------------------------------------------------------------------

def test_scor_check_digits_iso_11649():
    assert q.scor_check_digits("539007547034") == "18"
    assert q.format_scor("539007547034") == "RF18539007547034"
    assert q.validate_scor("RF18 5390 0754 7034")


def test_qrr_mod10_six_example():
    assert q.mod10_recursive("21000000000313947143000901") == 7
    assert q.format_qrr("21000000000313947143000901") == "210000000003139471430009017"
    assert q.validate_qrr("21 00000 00003 13947 14300 09017")


def test_qr_iban_detection():
    assert q.is_qr_iban("CH44 3199 9123 0008 8901 2") is True   # IID 31999
    assert q.is_qr_iban("CH93 0076 2011 6238 5295 7") is False  # normale IBAN (IID 00762)


def test_amount_formatting_and_bounds():
    assert q.format_amount(194975) == "1949.75"
    assert q.format_amount(1) == "0.01"
    assert q.format_amount(None) == ""
    with pytest.raises(QrBillError):
        q.format_amount(0)
    with pytest.raises(QrBillError):
        q.format_amount(100_000_000_000)


# --- Golden-Payloads ---------------------------------------------------------------------------

def test_golden_chf_qrr():
    bill = QrBill(
        iban="CH4431999123000889012", creditor=_creditor(), currency="CHF", amount_rappen=194975,
        reference_type="QRR", reference="210000000003139471430009017", debtor=_debtor(),
        message="Instruction of 15.09.2019",
    )
    expected = CRLF.join([
        "SPC", "0200", "1", "CH4431999123000889012",
        "S", "Robert Schneider AG", "Rue du Lac", "1268/2/22", "2501", "Biel", "CH",
        "", "", "", "", "", "", "",
        "1949.75", "CHF",
        "S", "Pia-Maria Rutschmann-Schnyder", "Grosse Marktgasse", "28", "9400", "Rorschach", "CH",
        "QRR", "210000000003139471430009017",
        "Instruction of 15.09.2019", "EPD",
    ])
    assert q.build_qr_payload(bill) == expected
    assert expected.split(CRLF)[:4][0] == "SPC"
    assert len(expected.split(CRLF)) == 31


def test_golden_chf_scor_normal_iban():
    bill = QrBill(
        iban="CH9300762011623852957", creditor=_creditor(), currency="CHF", amount_rappen=5000,
        reference_type="SCOR", reference=q.format_scor("539007547034"), debtor=_debtor(), message="Beitrag 2027",
    )
    payload = q.build_qr_payload(bill).split(CRLF)
    assert payload[3] == "CH9300762011623852957"
    assert payload[18] == "50.00"
    assert payload[19] == "CHF"
    assert payload[27] == "SCOR"
    assert payload[28] == "RF18539007547034"


def test_golden_eur_scor():
    bill = QrBill(
        iban="CH9300762011623852957", creditor=_creditor(), currency="EUR", amount_rappen=12000,
        reference_type="SCOR", reference=q.format_scor("539007547034"), debtor=_debtor(),
    )
    payload = q.build_qr_payload(bill).split(CRLF)
    assert payload[19] == "EUR"
    assert payload[27] == "SCOR"


def test_golden_no_amount_non_reference():
    bill = QrBill(
        iban="CH9300762011623852957", creditor=_creditor(), currency="CHF", amount_rappen=None,
        reference_type="NON", reference="", debtor=None,
    )
    payload = q.build_qr_payload(bill).split(CRLF)
    assert payload[18] == ""        # kein Betrag
    assert payload[19] == "CHF"
    # Schuldner leer (7 leere Felder), Referenztyp NON, keine Referenz
    assert payload[20:27] == ["", "", "", "", "", "", ""]
    assert payload[27] == "NON"
    assert payload[28] == ""
    assert payload[-1] == "EPD"


# --- Ablehnungen -------------------------------------------------------------------------------

def test_reject_type_k_address():
    addr = QrAddress(name="X AG", postal_code="2501", town="Biel", country="CH", address_type="K")
    bill = QrBill(iban="CH9300762011623852957", creditor=addr, currency="CHF", amount_rappen=100,
                  reference_type="NON", reference="")
    with pytest.raises(QrBillError):
        q.build_qr_payload(bill)


def test_reject_po_box_only():
    addr = QrAddress(name="X AG", street="Postfach", building_number="", postal_code="2501", town="Biel", country="CH")
    bill = QrBill(iban="CH9300762011623852957", creditor=addr, currency="CHF", amount_rappen=100,
                  reference_type="NON", reference="")
    with pytest.raises(QrBillError):
        q.build_qr_payload(bill)


def test_reject_charset():
    addr = QrAddress(name="Firma \U0001F600 GmbH", postal_code="2501", town="Biel", country="CH")
    bill = QrBill(iban="CH9300762011623852957", creditor=addr, currency="CHF", amount_rappen=100,
                  reference_type="NON", reference="")
    with pytest.raises(QrBillError):
        q.build_qr_payload(bill)


def test_reject_qrr_without_qr_iban():
    bill = QrBill(iban="CH9300762011623852957", creditor=_creditor(), currency="CHF", amount_rappen=100,
                  reference_type="QRR", reference="210000000003139471430009017", debtor=_debtor())
    with pytest.raises(QrBillError):
        q.build_qr_payload(bill)


def test_reject_scor_with_qr_iban():
    bill = QrBill(iban="CH4431999123000889012", creditor=_creditor(), currency="CHF", amount_rappen=100,
                  reference_type="SCOR", reference=q.format_scor("539007547034"), debtor=_debtor())
    with pytest.raises(QrBillError):
        q.build_qr_payload(bill)


def test_reject_eur_qrr():
    bill = QrBill(iban="CH4431999123000889012", creditor=_creditor(), currency="EUR", amount_rappen=100,
                  reference_type="QRR", reference="210000000003139471430009017", debtor=_debtor())
    with pytest.raises(QrBillError):
        q.build_qr_payload(bill)


def test_reject_foreign_iban():
    with pytest.raises(QrBillError):
        q.normalize_iban("DE89370400440532013000")


# --- serverseitige Referenzvergabe -------------------------------------------------------------

def test_build_reference_qr_iban_gives_qrr_and_is_valid():
    ref_type, reference = q.build_reference(
        iban="CH4431999123000889012", currency="CHF", invoice_id=42, random_digits="1234567890"
    )
    assert ref_type == "QRR"
    assert q.validate_qrr(reference)
    assert reference.startswith("0000000000000042")  # Rechnungs-ID in den ersten 16 Stellen


def test_build_reference_normal_iban_gives_scor():
    ref_type, reference = q.build_reference(
        iban="CH9300762011623852957", currency="CHF", invoice_id=42, random_digits="1234567890"
    )
    assert ref_type == "SCOR"
    assert q.validate_scor(reference)


def test_build_payload_from_invoice_snapshots_matches_golden():
    """build_payload (Dienst) erzeugt aus den Snapshots exakt den SIX-Golden-Payload - belegt, dass
    die Vorlage genau diese Zeichenkette als QR erhält (ohne Datenbank)."""
    from types import SimpleNamespace

    from app.documents import invoice_pdf

    invoice = SimpleNamespace(
        creditor_snapshot={
            "name": "Robert Schneider AG", "street": "Rue du Lac", "building_number": "1268/2/22",
            "postal_code": "2501", "town": "Biel", "country": "CH", "iban": "CH4431999123000889012",
        },
        recipient_snapshot={
            "name": "Pia-Maria Rutschmann-Schnyder", "street": "Grosse Marktgasse", "building_number": "28",
            "postal_code": "9400", "town": "Rorschach", "country": "CH", "language": "de",
        },
        currency="CHF", total_rappen=194975, reference_type="QRR",
        reference="210000000003139471430009017", message="Instruction of 15.09.2019",
    )
    expected = CRLF.join([
        "SPC", "0200", "1", "CH4431999123000889012",
        "S", "Robert Schneider AG", "Rue du Lac", "1268/2/22", "2501", "Biel", "CH",
        "", "", "", "", "", "", "",
        "1949.75", "CHF",
        "S", "Pia-Maria Rutschmann-Schnyder", "Grosse Marktgasse", "28", "9400", "Rorschach", "CH",
        "QRR", "210000000003139471430009017",
        "Instruction of 15.09.2019", "EPD",
    ])
    assert invoice_pdf.build_payload(invoice) == expected


def test_build_reference_unique_per_invoice_even_same_random():
    _, a = q.build_reference(iban="CH4431999123000889012", currency="CHF", invoice_id=1, random_digits="0000000000")
    _, b = q.build_reference(iban="CH4431999123000889012", currency="CHF", invoice_id=2, random_digits="0000000000")
    assert a != b  # Eindeutigkeit aus der Rechnungs-ID, nicht aus dem Zufall
