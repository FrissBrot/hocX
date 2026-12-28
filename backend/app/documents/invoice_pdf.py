"""Rechnungs-PDF mit QR-Zahlteil (F4, 1.18).

Baut den SPC-Payload (``services/qr_bill``) und rendert die eigenständige Typst-Vorlage
``typst/qr_bill.typ`` zu einem PDF/A. Die Rechnungsdaten kommen aus den Snapshots der Rechnung
(unveränderlich nach dem Ausstellen), damit das PDF deterministisch immer gleich entsteht; der Hash
(``invoice.pdf_sha256``) wird beim Ausstellen gespeichert und beim Versand verglichen.

Fremdtext (Namen/Adressen) geht nur als JSON über ``sys.inputs`` in die Vorlage - Typst behandelt
Zeichenketten als Text, nicht als Markup (kein eval, keine Injektion).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import typst
from sqlalchemy.orm import Session

from app.documents.renderer import FONTS_DIR, PACKAGES_DIR, PDF_STANDARD, TYPST_DIR
from app.models.entities import Invoice
from app.services import invoice_service, qr_bill
from app.core.swiss_date import swiss_today

_TEMPLATE = TYPST_DIR / "qr_bill.typ"

# Beschriftungen des QR-Zahlteils je Sprache (SIX-Standard; Empfänger-Sprache, Rückfall Deutsch).
_SLIP_LABELS = {
    "de": {
        "receipt": "Empfangsschein", "payment_part": "Zahlteil", "account_payable_to": "Konto / Zahlbar an",
        "reference": "Referenz", "additional_info": "Zusätzliche Informationen", "payable_by": "Zahlbar durch",
        "currency": "Währung", "amount": "Betrag", "acceptance_point": "Annahmestelle",
    },
    "en": {
        "receipt": "Receipt", "payment_part": "Payment part", "account_payable_to": "Account / Payable to",
        "reference": "Reference", "additional_info": "Additional information", "payable_by": "Payable by",
        "currency": "Currency", "amount": "Amount", "acceptance_point": "Acceptance point",
    },
    "fr": {
        "receipt": "Récépissé", "payment_part": "Section paiement", "account_payable_to": "Compte / Payable à",
        "reference": "Référence", "additional_info": "Informations supplémentaires", "payable_by": "Payable par",
        "currency": "Monnaie", "amount": "Montant", "acceptance_point": "Point de dépôt",
    },
    "it": {
        "receipt": "Ricevuta", "payment_part": "Sezione pagamento", "account_payable_to": "Conto / Pagabile a",
        "reference": "Riferimento", "additional_info": "Informazioni supplementari", "payable_by": "Pagabile da",
        "currency": "Valuta", "amount": "Importo", "acceptance_point": "Punto di accettazione",
    },
}

_LETTER_TEXTS = {
    "de": {"title": "Rechnung", "description": "Beschreibung", "quantity": "Menge", "unit": "Einzelpreis",
           "amount": "Betrag", "total": "Total", "invoice_date": "Rechnungsdatum", "due": "Fällig bis",
           "service_date": "Leistungsdatum",
           "lines_total": "Total Positionen", "rounding": "Rundung auf 5 Rappen"},
    "en": {"title": "Invoice", "description": "Description", "quantity": "Qty", "unit": "Unit price",
           "amount": "Amount", "total": "Total", "invoice_date": "Invoice date", "due": "Due by",
           "service_date": "Date of supply",
           "lines_total": "Total of items", "rounding": "Rounding to 5 centimes"},
    "fr": {"title": "Facture", "description": "Description", "quantity": "Qté", "unit": "Prix unitaire",
           "amount": "Montant", "total": "Total", "invoice_date": "Date de facture", "due": "Échéance",
           "service_date": "Date de la prestation",
           "lines_total": "Total des positions", "rounding": "Arrondi à 5 centimes"},
    "it": {"title": "Fattura", "description": "Descrizione", "quantity": "Qtà", "unit": "Prezzo unitario",
           "amount": "Importo", "total": "Totale", "invoice_date": "Data fattura", "due": "Scadenza",
           "service_date": "Data della prestazione",
           "lines_total": "Totale posizioni", "rounding": "Arrotondamento a 5 centesimi"},
}


# MWST-Ausweis (1.19 MW, Art. 26 Abs. 2 MWSTG: MWST-Nummer, Satz, Steuerbetrag je Satz). Je Sprache der Rechnung.
_VAT_TEXTS = {
    "de": {"rate": "MWST", "amount": "Betrag exkl. MWST", "net_total": "Total exkl. MWST",
           "vat_on": "MWST {rate} % auf {net}", "without": "Ohne MWST", "total": "Total inkl. MWST",
           "number": "MWST-Nr.", "no_rate": "–", "rounding": "Rundung auf 5 Rappen"},
    "en": {"rate": "VAT", "amount": "Amount excl. VAT", "net_total": "Total excl. VAT",
           "vat_on": "VAT {rate} % on {net}", "without": "Without VAT", "total": "Total incl. VAT",
           "number": "VAT no.", "no_rate": "–", "rounding": "Rounding to 5 centimes"},
    "fr": {"rate": "TVA", "amount": "Montant hors TVA", "net_total": "Total hors TVA",
           "vat_on": "TVA {rate} % sur {net}", "without": "Sans TVA", "total": "Total TVA incluse",
           "number": "N° TVA", "no_rate": "–", "rounding": "Arrondi à 5 centimes"},
    "it": {"rate": "IVA", "amount": "Importo IVA esclusa", "net_total": "Totale IVA esclusa",
           "vat_on": "IVA {rate} % su {net}", "without": "Senza IVA", "total": "Totale IVA inclusa",
           "number": "N. IVA", "no_rate": "–", "rounding": "Arrotondamento a 5 centesimi"},
}


def _rate_display(rate_bp: int) -> str:
    """Satz in Prozent ohne überflüssige Nullen: 810 -> «8.1», 800 -> «8», 260 -> «2.6», 5 -> «0.05»."""
    whole, frac = divmod(int(rate_bp), 100)
    return f"{whole}.{frac:02d}".rstrip("0").rstrip(".")


def _vat_data(invoice: Invoice, lang: str) -> dict | None:
    """Daten des MWST-Blocks (None = Rechnung ohne MWST: Vorlage zeigt exakt die bisherige Darstellung)."""
    if invoice.vat_number is None:
        return None
    from app.services import invoice_vat_service

    texts = _VAT_TEXTS.get(lang, _VAT_TEXTS["de"])
    rows = [{"label": texts["net_total"], "amount": _amount_display(int(invoice.net_rappen or 0))}]
    for group in invoice.vat_breakdown or []:
        if group.get("rate_bp") is None:
            rows.append({"label": texts["without"], "amount": _amount_display(int(group["net_rappen"]))})
            continue
        label = texts["vat_on"].format(rate=_rate_display(int(group["rate_bp"])),
                                       net=f"{invoice.currency} {_amount_display(int(group['net_rappen']))}")
        rows.append({"label": label, "amount": _amount_display(int(group["vat_rappen"]))})
    rounding = int(invoice.payable_rounding_rappen or 0)
    if rounding:
        # Rundung des Zahlbetrags auf 5 Rappen (1.19 MW2) als eigene Zeile vor dem Total (QR = gerundetes Total)
        rows.append({"label": texts["rounding"], "amount": _signed_amount_display(rounding)})
    return {
        "rate_heading": texts["rate"],
        "amount_heading": texts["amount"],
        "rows": rows,
        "total_label": texts["total"],
        "number_line": f"{texts['number']} {invoice_vat_service.vat_number_for_language(invoice.vat_number, lang)}",
    }


def _amount_str(rappen: int) -> str:
    return f"{rappen // 100}.{rappen % 100:02d}"


def _amount_display(rappen: int) -> str:
    """Betrag für die gedruckte Darstellung (Zahlteil/Brief) mit Leerzeichen als Tausendertrenner
    nach SIX Style Guide (z. B. ``1 949.75``). Der QR-Payload nutzt weiter ``format_amount`` ohne
    Trenner."""
    whole = f"{rappen // 100:,}".replace(",", " ")
    return f"{whole}.{rappen % 100:02d}"


def _signed_amount_display(rappen: int) -> str:
    """Wie ``_amount_display``, mit Vorzeichen für negative Beträge (Abrundung «-0.02»)."""
    return f"-{_amount_display(-rappen)}" if rappen < 0 else _amount_display(rappen)


def _group_from_right(digits: str, size: int = 5) -> str:
    rev = digits[::-1]
    chunks = [rev[i:i + size][::-1] for i in range(0, len(rev), size)]
    return " ".join(reversed(chunks))


def _format_reference(reference_type: str, reference: str) -> str:
    if not reference:
        return ""
    if reference_type == "QRR":
        return _group_from_right(reference, 5)
    if reference_type == "SCOR":
        return reference[:4] + " " + " ".join(reference[i:i + 4] for i in range(4, len(reference), 4))
    return reference


def _format_iban(iban: str) -> str:
    return " ".join(iban[i:i + 4] for i in range(0, len(iban), 4))


def _address_lines(snapshot: dict) -> dict:
    street = snapshot.get("street", "")
    building = snapshot.get("building_number", "")
    line1 = f"{street} {building}".strip()
    line2 = f"{snapshot.get('postal_code', '')} {snapshot.get('town', '')}".strip()
    return {"name": snapshot.get("name", ""), "line1": line1, "line2": line2}


def _qr_address(snapshot: dict) -> qr_bill.QrAddress:
    return qr_bill.QrAddress(
        name=snapshot.get("name", ""),
        street=snapshot.get("street", ""),
        building_number=snapshot.get("building_number", ""),
        postal_code=snapshot.get("postal_code", ""),
        town=snapshot.get("town", ""),
        country=snapshot.get("country", "CH") or "CH",
        address_type="S",
    )


def build_payload(invoice: Invoice) -> str:
    """Baut den geprüften SPC-Payload für die Rechnung (wirft ``qr_bill.QrBillError`` bei Verstoss)."""
    creditor = invoice.creditor_snapshot
    debtor = invoice.recipient_snapshot
    has_debtor_address = bool(debtor.get("street") and debtor.get("postal_code") and debtor.get("town"))
    bill = qr_bill.QrBill(
        iban=creditor["iban"],
        creditor=_qr_address(creditor),
        currency=invoice.currency,
        amount_rappen=invoice.total_rappen,
        reference_type=invoice.reference_type,
        reference=invoice.reference or "",
        debtor=_qr_address(debtor) if has_debtor_address else None,
        message=invoice.message or "",
    )
    return qr_bill.build_qr_payload(bill)


def _build_data(db: Session, invoice: Invoice) -> dict:
    lang = (invoice.recipient_snapshot.get("language") or "de")[:2]
    labels = _SLIP_LABELS.get(lang, _SLIP_LABELS["de"])
    texts = _LETTER_TEXTS.get(lang, _LETTER_TEXTS["de"])
    creditor = invoice.creditor_snapshot
    debtor = invoice.recipient_snapshot
    has_debtor_address = bool(debtor.get("street") and debtor.get("postal_code") and debtor.get("town"))
    payload = build_payload(invoice)

    vat = _vat_data(invoice, lang)
    lines = []
    for line in invoice_service.lines_of(db, invoice.id):
        qty = line.quantity
        row = {
            "description": line.description,
            "quantity": (f"{qty:.2f}".rstrip("0").rstrip(".") if qty is not None else "1"),
            "unit": _amount_display(int(line.unit_rappen)),
            "amount": _amount_display(int(line.amount_rappen)),
        }
        if vat is not None:
            # Satz je Position (Zuordnung bei mehreren Sätzen); Betrag der Position ist netto
            row["rate"] = f"{_rate_display(int(line.vat_rate_bp))} %" if line.vat_rate_bp is not None else _VAT_TEXTS.get(lang, _VAT_TEXTS["de"])["no_rate"]
        lines.append(row)

    issue = invoice.issue_date or swiss_today()
    due = invoice.due_date or issue
    dates_line = f"{texts['invoice_date']}: {issue.strftime('%d.%m.%Y')} · {texts['due']}: {due.strftime('%d.%m.%Y')}"
    if invoice.service_date is not None:
        # Leistungsdatum (1.19 MW2, Art. 26 Abs. 2 lit. d MWSTG) nur, wenn gesetzt
        dates_line += f" · {texts['service_date']}: {invoice.service_date.strftime('%d.%m.%Y')}"
    place_date = f"{creditor.get('town', '')}, {issue.strftime('%d.%m.%Y')}"

    return {
        "qr_payload": payload,
        "currency": invoice.currency,
        "amount": _amount_display(invoice.total_rappen),
        "account": _format_iban(creditor["iban"]),
        "reference": _format_reference(invoice.reference_type, invoice.reference or ""),
        "reference_type": invoice.reference_type,
        "additional_info": invoice.message or "",
        "creditor": _address_lines(creditor),
        "debtor": _address_lines(debtor) if has_debtor_address else None,
        "labels": labels,
        "letter": {
            "number": invoice.number or "",
            "title": texts["title"],
            "place_date": place_date,
            "dates_line": dates_line,
            "recipient_name": debtor.get("name", ""),
            # Adresszusatz (z. B. «c/o», 1.19 GP3) nur im Brief - der QR-Zahlteil (Typ S) kennt ihn nicht.
            "recipient_lines": [x for x in [
                (debtor.get("address_extra") or "").strip(),
                f"{debtor.get('street', '')} {debtor.get('building_number', '')}".strip(),
                f"{debtor.get('postal_code', '')} {debtor.get('town', '')}".strip(),
            ] if x],
            "headings": {
                "description": texts["description"], "quantity": texts["quantity"],
                "unit": texts["unit"], "amount": texts["amount"], "total": texts["total"],
            },
            "lines": lines,
            "total": _amount_display(invoice.total_rappen),
            "message": invoice.message or "",
            **({"vat": vat} if vat is not None else {}),
            # Rundung auf 5 Rappen ohne MWST (1.19 MW3): Zwischentotal und Rundungszeile vor dem Total
            **({"rounding": {
                "lines_label": texts["lines_total"],
                "lines_total": _amount_display(int(invoice.total_rappen) - int(invoice.payable_rounding_rappen)),
                "label": texts["rounding"], "amount": _signed_amount_display(int(invoice.payable_rounding_rappen)),
            }} if vat is None and invoice.payable_rounding_rappen else {}),
        },
    }


def compile_pdf(data: dict) -> tuple[bytes, str]:
    """Kompiliert die Typst-Vorlage mit den fertigen Daten (ohne Datenbank). Rückgabe (PDF, sha256)."""
    compiler = typst.Compiler(
        str(_TEMPLATE),
        root=str(TYPST_DIR),
        font_paths=[str(FONTS_DIR)],
        ignore_system_fonts=True,
        package_path=str(PACKAGES_DIR),
        sys_inputs={"data": json.dumps(data, ensure_ascii=False)},
    )
    pdf = compiler.compile(
        format="pdf",
        pdf_standards=[PDF_STANDARD],
        timestamp=datetime.now(timezone.utc).replace(microsecond=0),
    )
    if isinstance(pdf, (list, tuple)):  # defensiv: manche Versionen liefern (bytes, warnings)
        pdf = pdf[0]
    return bytes(pdf), hashlib.sha256(bytes(pdf)).hexdigest()


def render_invoice_pdf(db: Session, invoice: Invoice) -> tuple[bytes, str]:
    """Rendert das Rechnungs-PDF einer Rechnung und gibt (PDF-Bytes, sha256-Hex) zurück."""
    return compile_pdf(_build_data(db, invoice))
