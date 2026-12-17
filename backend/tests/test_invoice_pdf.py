"""QR-Rücklesetest (F4, Qualitätsregel Finanzen 6): den QR aus dem gerenderten PDF zurücklesen
und mit dem Payload vergleichen. So ist belegt, dass die Typst/Zint-Darstellung genau den
serverseitig gebauten SPC-Payload enthält.
"""

from __future__ import annotations

import importlib.util

import pytest

# Serial (Typst-Compiler + Rasterung: nicht mit vielen Workers parallelisieren) und - falls die
# optionalen Rücklese-Pakete fehlen - als Skip je Test, NICHT per module-level importorskip:
# ein Collection-Skip ist kein gesammeltes Item (zaehlt nicht in _sharding total), umgeht die
# Shard-Auswahl und erscheint deshalb in JEDEM Shard und in beiden Durchgaengen (parallel/serial) -
# das blaeht die JUnit-Summe gegenueber `total` auf (Sammeljob backend-tests, check_shards.py).
_QR_READBACK = importlib.util.find_spec("zxingcpp") is not None and importlib.util.find_spec("pypdfium2") is not None
pytestmark = [
    pytest.mark.serial,
    pytest.mark.skipif(not _QR_READBACK, reason="QR-Rücklesetest braucht zxingcpp und pypdfium2"),
]

from app.documents import invoice_pdf  # noqa: E402
from app.services import qr_bill  # noqa: E402


def _data_for(bill: qr_bill.QrBill) -> dict:
    payload = qr_bill.build_qr_payload(bill)
    cred = bill.creditor
    deb = bill.debtor
    return {
        "qr_payload": payload,
        "currency": bill.currency,
        "amount": qr_bill.format_amount(bill.amount_rappen),
        "account": invoice_pdf._format_iban(qr_bill.normalize_iban(bill.iban)),
        "reference": invoice_pdf._format_reference(bill.reference_type, bill.reference),
        "reference_type": bill.reference_type,
        "additional_info": bill.message,
        "creditor": {"name": cred.name, "line1": f"{cred.street} {cred.building_number}".strip(), "line2": f"{cred.postal_code} {cred.town}"},
        "debtor": None if deb is None else {"name": deb.name, "line1": f"{deb.street} {deb.building_number}".strip(), "line2": f"{deb.postal_code} {deb.town}"},
        "labels": invoice_pdf._SLIP_LABELS["de"],
        "letter": {
            "number": "JW-2027-0001", "title": "Rechnung", "place_date": "Biel, 17.12.2026",
            "dates_line": "Rechnungsdatum: 17.12.2026 · Fällig bis: 16.01.2027",
            "recipient_name": deb.name if deb else "", "recipient_lines": ["Grosse Marktgasse 28", "9400 Rorschach"],
            "headings": {"description": "Beschreibung", "quantity": "Menge", "unit": "Einzelpreis", "amount": "Betrag", "total": "Total"},
            "lines": [{"description": "Mitgliederbeitrag 2027", "quantity": "1", "unit": invoice_pdf._amount_str(bill.amount_rappen or 0), "amount": invoice_pdf._amount_str(bill.amount_rappen or 0)}],
            "total": invoice_pdf._amount_str(bill.amount_rappen or 0), "message": bill.message,
        },
    }


def _decode_qr_from_pdf(pdf_bytes: bytes) -> list[str]:
    import pypdfium2 as pdfium
    import zxingcpp

    doc = pdfium.PdfDocument(pdf_bytes)
    page = doc[0]
    # A4-Masse prüfen (Punkte: 595×842 ± Toleranz)
    width, height = page.get_size()
    assert abs(width - 595.28) < 2 and abs(height - 841.89) < 2, (width, height)
    bitmap = page.render(scale=300 / 72)  # 300 dpi, damit die QR-Module sauber auflösen
    image = bitmap.to_pil()
    results = zxingcpp.read_barcodes(image)
    return [r.text for r in results]


def test_qr_readback_matches_payload_qrr():
    bill = qr_bill.QrBill(
        iban="CH4431999123000889012",
        creditor=qr_bill.QrAddress(name="Pfadi Musterstadt", street="Rue du Lac", building_number="1268/2/22", postal_code="2501", town="Biel", country="CH"),
        currency="CHF", amount_rappen=194975, reference_type="QRR", reference="210000000003139471430009017",
        debtor=qr_bill.QrAddress(name="Pia-Maria Rutschmann-Schnyder", street="Grosse Marktgasse", building_number="28", postal_code="9400", town="Rorschach", country="CH"),
        message="Mitgliederbeitrag 2027",
    )
    data = _data_for(bill)
    pdf_bytes, sha = invoice_pdf.compile_pdf(data)
    assert len(sha) == 64
    texts = _decode_qr_from_pdf(pdf_bytes)
    assert data["qr_payload"] in texts, f"QR nicht gefunden/abweichend; dekodiert: {texts!r}"


def test_qr_readback_matches_payload_scor_no_debtor():
    bill = qr_bill.QrBill(
        iban="CH9300762011623852957",
        creditor=qr_bill.QrAddress(name="Pfadi Musterstadt", street="Rue du Lac", building_number="1268/2/22", postal_code="2501", town="Biel", country="CH"),
        currency="CHF", amount_rappen=5000, reference_type="SCOR", reference=qr_bill.format_scor("539007547034"),
        debtor=None, message="Beitrag 2027",
    )
    data = _data_for(bill)
    pdf_bytes, _ = invoice_pdf.compile_pdf(data)
    texts = _decode_qr_from_pdf(pdf_bytes)
    assert data["qr_payload"] in texts
