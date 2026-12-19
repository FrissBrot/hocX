"""pain.001.001.09 (Paket 9): Schema-Validierung gegen die offizielle ISO-XSD, Golden-Datei,
Beträge/Referenzen/IBAN, Mandanten-unabhängige Bau-Regeln und Ablehnungen.

Die XSD ``fixtures/pain001/pain.001.001.09.xsd`` ist die unveränderte offizielle ISO-20022-Datei
(Namespace ``urn:iso:std:iso:20022:tech:xsd:pain.001.001.09``). Jedes erzeugte XML wird unabhängig
gegen dieses Schema validiert; zusätzlich fixiert eine Golden-Datei den vollständigen Payload eines
deterministischen Auftrags (QRR, SCOR und unstrukturierte Mitteilung in einer Datei).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import defusedxml.ElementTree as DET
import pytest
from lxml import etree

from app.services import pain001 as p
from app.services.pain001 import (
    Pain001Address,
    Pain001Error,
    Pain001Line,
    Pain001Order,
)

_FIX = Path(__file__).parent / "fixtures" / "pain001"
_NS = {"p": p.NAMESPACE}

# Normbeispiele (aus test_qr_bill): QR-IBAN (IID 31999), normale IBAN, QRR, SCOR.
_QR_IBAN = "CH4431999123000889012"
_IBAN = "CH9300762011623852957"
_DEBTOR_IBAN = "CH9300762011623852957"
_QRR = "210000000003139471430009017"
_SCOR = "RF18539007547034"


def _schema() -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(_FIX / "pain.001.001.09.xsd")))


def _creditor(name: str = "Lieferant AG") -> Pain001Address:
    return Pain001Address(name=name, street="Bahnhofstrasse", building_number="1",
                          postal_code="8001", town="Zürich", country="CH")


def _order(lines: tuple[Pain001Line, ...]) -> Pain001Order:
    return Pain001Order(
        message_id="PO-TEST-0001",
        payment_info_id="PMT-TEST-0001",
        initiating_party="Musterverein",
        debtor_name="Musterverein",
        debtor_iban=_DEBTOR_IBAN,
        requested_execution_date=date(2026, 12, 31),
        creation_datetime=datetime(2026, 12, 19, 10, 30, 0, tzinfo=timezone.utc),
        lines=lines,
    )


def _qrr_line() -> Pain001Line:
    return Pain001Line("E2E-001", _creditor("Druckerei GmbH"), _QR_IBAN, 194975, "QRR", _QRR)


def _scor_line() -> Pain001Line:
    return Pain001Line("E2E-002", _creditor("Verband"), _IBAN, 5000, "SCOR", _SCOR)


def _non_line() -> Pain001Line:
    return Pain001Line("E2E-003", _creditor("Platzmiete"), _IBAN, 12000, "NON", "", "Saalmiete Januar")


# --- Schema-Validierung gegen die offizielle ISO-XSD -------------------------------------------

def test_xml_validates_against_official_xsd():
    xml = p.build_pain001_xml(_order((_qrr_line(), _scor_line(), _non_line())))
    doc = etree.fromstring(xml)
    schema = _schema()
    assert schema.validate(doc), schema.error_log


@pytest.mark.parametrize("line", [_qrr_line(), _scor_line(), _non_line()])
def test_each_reference_type_validates(line):
    xml = p.build_pain001_xml(_order((line,)))
    schema = _schema()
    assert schema.validate(etree.fromstring(xml)), schema.error_log


# --- Golden-Datei (vollständiger Payload fixiert) ----------------------------------------------

def test_golden_payload_stable():
    xml = p.build_pain001_xml(_order((_qrr_line(), _scor_line(), _non_line())))
    golden = (_FIX / "golden_basic.xml").read_bytes()
    assert xml == golden


# --- Beträge / Kontrollsumme / Anzahl ----------------------------------------------------------

def test_control_sum_and_count():
    xml = p.build_pain001_xml(_order((_qrr_line(), _scor_line(), _non_line())))
    root = etree.fromstring(xml)
    grp_sum = root.findtext(".//p:GrpHdr/p:CtrlSum", namespaces=_NS)
    grp_nb = root.findtext(".//p:GrpHdr/p:NbOfTxs", namespaces=_NS)
    # 1949.75 + 50.00 + 120.00 = 2119.75
    assert grp_sum == "2119.75"
    assert grp_nb == "3"
    amounts = [e.text for e in root.findall(".//p:CdtTrfTxInf/p:Amt/p:InstdAmt", namespaces=_NS)]
    assert amounts == ["1949.75", "50.00", "120.00"]


def test_amount_formatting():
    assert p.format_amount_chf(1) == "0.01"
    assert p.format_amount_chf(100) == "1.00"
    assert p.format_amount_chf(194975) == "1949.75"
    with pytest.raises(Pain001Error):
        p.format_amount_chf(0)
    with pytest.raises(Pain001Error):
        p.format_amount_chf(True)  # bool ist kein gültiger Rappen-Integer


def test_swiss_iid_from_iban():
    assert p.swiss_iid(_DEBTOR_IBAN) == "00762"
    # Debitor-Agent trägt die IID als Clearing-Mitglied.
    xml = p.build_pain001_xml(_order((_non_line(),)))
    root = etree.fromstring(xml)
    assert root.findtext(".//p:DbtrAgt//p:MmbId", namespaces=_NS) == "00762"
    assert root.findtext(".//p:DbtrAgt//p:ClrSysId/p:Cd", namespaces=_NS) == "CHBCC"


# --- Referenz-Verzweigung ----------------------------------------------------------------------

def test_qrr_structured_reference():
    root = etree.fromstring(p.build_pain001_xml(_order((_qrr_line(),))))
    assert root.findtext(".//p:Strd/p:CdtrRefInf/p:Tp/p:CdOrPrtry/p:Prtry", namespaces=_NS) == "QRR"
    assert root.findtext(".//p:Strd/p:CdtrRefInf/p:Ref", namespaces=_NS) == _QRR
    assert root.find(".//p:RmtInf/p:Ustrd", namespaces=_NS) is None


def test_scor_structured_reference():
    root = etree.fromstring(p.build_pain001_xml(_order((_scor_line(),))))
    assert root.findtext(".//p:Strd/p:CdtrRefInf/p:Tp/p:CdOrPrtry/p:Cd", namespaces=_NS) == "SCOR"
    assert root.findtext(".//p:Strd/p:CdtrRefInf/p:Ref", namespaces=_NS) == _SCOR


def test_non_unstructured_message():
    root = etree.fromstring(p.build_pain001_xml(_order((_non_line(),))))
    assert root.findtext(".//p:RmtInf/p:Ustrd", namespaces=_NS) == "Saalmiete Januar"
    assert root.find(".//p:Strd", namespaces=_NS) is None


# --- XML-Sicherheit: Maskierung, kein Injection ------------------------------------------------

def test_xml_escaping_no_injection():
    # Sonderzeichen im Namen (im zulässigen Zeichensatz) werden maskiert, nicht als Markup eingefügt.
    line = Pain001Line("E2E-x", _creditor("Mueller & Co <AG>"), _IBAN, 100, "NON", "", "A & B")
    xml = p.build_pain001_xml(_order((line,)))
    assert b"<AG>" not in xml  # spitze Klammern maskiert
    assert b"&amp;" in xml or b"&lt;" in xml
    # Weiterhin wohlgeformt + schemagültig und über defusedxml parsebar.
    DET.fromstring(xml)
    schema = _schema()
    assert schema.validate(etree.fromstring(xml)), schema.error_log


# --- Ablehnungen -------------------------------------------------------------------------------

def test_reject_non_chf():
    with pytest.raises(Pain001Error):
        p.build_pain001_xml(Pain001Order(
            message_id="M", payment_info_id="P", initiating_party="V", debtor_name="V",
            debtor_iban=_DEBTOR_IBAN, requested_execution_date=date(2026, 1, 1),
            lines=(_non_line(),), currency="EUR"))


def test_reject_empty_order():
    with pytest.raises(Pain001Error):
        p.build_pain001_xml(_order(()))


def test_reject_qrr_without_qr_iban():
    with pytest.raises(Pain001Error):
        p.build_pain001_xml(_order((Pain001Line("E", _creditor(), _IBAN, 100, "QRR", _QRR),)))


def test_reject_scor_with_qr_iban():
    with pytest.raises(Pain001Error):
        p.build_pain001_xml(_order((Pain001Line("E", _creditor(), _QR_IBAN, 100, "SCOR", _SCOR),)))


def test_reject_bad_qrr_checkdigit():
    bad = _QRR[:-1] + ("0" if _QRR[-1] != "0" else "1")
    with pytest.raises(Pain001Error):
        p.build_pain001_xml(_order((Pain001Line("E", _creditor(), _QR_IBAN, 100, "QRR", bad),)))


def test_reject_invalid_iban():
    with pytest.raises(Pain001Error):
        p.build_pain001_xml(_order((Pain001Line("E", _creditor(), "CH0000000000000000000", 100, "NON", "", "x"),)))


def test_reject_debtor_qr_iban():
    # Von einer QR-IBAN kann man nicht belasten.
    order = Pain001Order(
        message_id="M", payment_info_id="P", initiating_party="V", debtor_name="V",
        debtor_iban=_QR_IBAN, requested_execution_date=date(2026, 1, 1), lines=(_non_line(),))
    with pytest.raises(Pain001Error):
        p.build_pain001_xml(order)


def test_reject_bad_identifier():
    with pytest.raises(Pain001Error):
        p.build_pain001_xml(Pain001Order(
            message_id="has space", payment_info_id="P", initiating_party="V", debtor_name="V",
            debtor_iban=_DEBTOR_IBAN, requested_execution_date=date(2026, 1, 1), lines=(_non_line(),)))
