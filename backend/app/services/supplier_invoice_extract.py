"""Vorschläge für eine Lieferantenrechnung aus dem erkannten Text (1.19 GP6) - reine Funktionen.

Kein Modell, keine externe KI, kein Zugriff auf Datei, Netz oder Datenbank: der Text kommt aus der lokalen Beleg-OCR
(``finance_receipt_ocr``, Sandbox). Wie die Beleg-Heuristik konservativ - lieber kein Vorschlag als ein falscher:

* **QR-Zahlteil** (SIX-Implementation-Guidelines): ist der Inhalt des QR-Codes als Text vorhanden (``SPC``-Block), wird er
  nach dem Standard gelesen (IBAN, Empfänger, Betrag, Referenz, Mitteilung). Sonst der gedruckte Zahlteil: IBAN nur mit
  gültiger Prüfziffer (Mod-97), QRR nur mit gültiger Mod-10-Prüfziffer und nur zusammen mit einer QR-IBAN, SCOR nur mit
  gültiger ISO-11649-Prüfziffer, Betrag aus der Zeile nach «Betrag/Montant/Importo/Amount» (Tausender auch mit Leerzeichen,
  wie im Zahlteil gedruckt).
* Rechnungsnummer nach «Rechnung Nr.», «Rechnungsnummer», «Facture n°», «Fattura n.», «Invoice no.».
* Datum über die Beleg-Heuristik; Fälligkeit aus «zahlbar bis/fällig am <Datum>» bzw. «zahlbar innert/innerhalb <n> Tagen».
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass

from app.services import qr_bill
from app.services.finance_receipt_extract import _collect_dates, extract_amount_rappen, extract_date, extract_vendor
from app.core.swiss_date import swiss_today


@dataclass(frozen=True)
class SupplierSuggestion:
    vendor: str | None = None
    supplier_reference: str | None = None
    invoice_date: str | None = None
    due_date: str | None = None
    amount_rappen: int | None = None
    iban: str | None = None
    reference_type: str | None = None
    reference: str | None = None
    message: str | None = None
    from_qr: bool = False

    def count(self) -> int:
        return sum(1 for v in (self.vendor, self.supplier_reference, self.invoice_date, self.due_date, self.amount_rappen,
                               self.iban, self.reference) if v)


_MAX_AMOUNT = 1_000_000_00
_IBAN_RE = re.compile(r"\b((?:CH|LI)\d{2}(?:[ ]?[0-9A-Z]){17})\b")
_QRR_RE = re.compile(r"(?<!\d)(\d{2}(?:[ ]?\d){25})(?!\d)")
_SCOR_RE = re.compile(r"\b(RF\d{2}(?:[ ]?[0-9A-Z]){1,21})\b")
_AMOUNT_LABELS = ("betrag", "montant", "importo", "amount")
_ZAHLTEIL_AMOUNT_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:[ '’]\d{3})*|\d+)[.,](\d{2})(?![\d])")
_INVOICE_NO_RE = re.compile(
    r"(?:rechnung(?:s)?[- ]?(?:nr|nummer|no)|rechnung\s+nr|facture\s*(?:n°|no|nr|numéro)|fattura\s*(?:n\.|nr|no|numero)|"
    r"invoice\s*(?:no|nr|number|#))\.?\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/._]{1,30})",
    re.IGNORECASE,
)
_DUE_HINT_RE = re.compile(r"(zahlbar bis|fällig am|faellig am|fällig bis|payable jusqu|échéance|pagabile entro il|due date|due by)", re.IGNORECASE)
_DUE_DAYS_RE = re.compile(r"(?:zahlbar|zahlung|payable|pagabile|net|netto)[^\n\d]{0,30}?(\d{1,3})\s*(?:tage|tagen|jours|giorni|days)", re.IGNORECASE)


def parse_qr_payload(text: str) -> SupplierSuggestion | None:
    """Inhalt eines Swiss-QR-Codes (SPC, Version 02xx, Codierung 1) nach SIX IG 2.x lesen; ungültig -> None."""
    start = text.find("SPC\n")
    if start < 0:
        start = text.replace("\r\n", "\n").find("SPC\n")
        text = text.replace("\r\n", "\n")
    if start < 0:
        return None
    rows = text[start:].replace("\r\n", "\n").split("\n")
    if len(rows) < 31 or not rows[1].startswith("02") or rows[2] != "1":
        return None
    try:
        iban = qr_bill.normalize_iban(rows[3])
    except qr_bill.QrBillError:
        return None
    name = rows[5].strip() or None
    amount = None
    if rows[18].strip():
        match = re.fullmatch(r"(\d{1,9})\.(\d{2})", rows[18].strip())
        if not match:
            return None
        amount = int(match.group(1)) * 100 + int(match.group(2))
        if amount <= 0 or amount > _MAX_AMOUNT:
            amount = None
    if rows[19].strip() not in ("CHF", "EUR"):
        return None
    ref_type = rows[27].strip()
    reference = rows[28].strip() or None
    if ref_type == "QRR" and not (reference and qr_bill.is_qr_iban(iban) and qr_bill.validate_qrr(reference)):
        return None
    if ref_type == "SCOR" and not (reference and qr_bill.validate_scor(reference)):
        return None
    if ref_type not in ("QRR", "SCOR", "NON"):
        return None
    message = rows[29].strip() or None
    return SupplierSuggestion(
        vendor=name[:70] if name else None, amount_rappen=amount, iban=iban, reference_type=ref_type,
        reference=reference if ref_type != "NON" else None, message=(message[:140] if message and ref_type == "NON" else None),
        from_qr=True,
    )


def _find_iban(text: str) -> str | None:
    found: list[str] = []
    for match in _IBAN_RE.finditer(text.upper()):
        try:
            iban = qr_bill.normalize_iban(match.group(1))
        except qr_bill.QrBillError:
            continue
        if iban not in found:
            found.append(iban)
    return found[0] if len(found) == 1 else None  # mehrere verschiedene IBAN: kein Vorschlag


def _find_reference(text: str, iban: str | None) -> tuple[str | None, str | None]:
    if iban and qr_bill.is_qr_iban(iban):
        refs = {m.group(1).replace(" ", "") for m in _QRR_RE.finditer(text)}
        valid = [r for r in refs if qr_bill.validate_qrr(r)]
        return ("QRR", valid[0]) if len(valid) == 1 else (None, None)
    refs = {m.group(1).replace(" ", "") for m in _SCOR_RE.finditer(text.upper())}
    valid = [r for r in refs if qr_bill.validate_scor(r)]
    if iban and len(valid) == 1:
        return "SCOR", valid[0]
    return None, None


def _zahlteil_amount(text: str) -> int | None:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        lowered = line.lower()
        if not any(label in lowered for label in _AMOUNT_LABELS):
            continue
        for candidate in lines[index:index + 3]:
            for match in _ZAHLTEIL_AMOUNT_RE.finditer(candidate):
                digits = re.sub(r"[^\d]", "", match.group(1))
                rappen = int(digits) * 100 + int(match.group(2))
                if 0 < rappen <= _MAX_AMOUNT:
                    return rappen
    return None


def _due_date(text: str, invoice_date: str | None, today: datetime.date) -> str | None:
    for line in text.splitlines():
        if _DUE_HINT_RE.search(line):
            dates = _collect_dates(line, today=today + datetime.timedelta(days=400))
            if dates:
                return max(value for value, _hinted in dates).isoformat()
    match = _DUE_DAYS_RE.search(text)
    if match and invoice_date:
        days = int(match.group(1))
        if 0 < days <= 365:
            return (datetime.date.fromisoformat(invoice_date) + datetime.timedelta(days=days)).isoformat()
    return None


def extract(text: str, *, today: datetime.date | None = None) -> SupplierSuggestion:
    today = today or swiss_today()
    if not text or not text.strip():
        return SupplierSuggestion()
    qr = parse_qr_payload(text)
    invoice_no = None
    match = _INVOICE_NO_RE.search(text)
    if match:
        invoice_no = match.group(1).strip(".-/_")[:60] or None
    invoice_date = extract_date(text, today=today)
    due = _due_date(text, invoice_date, today)
    if due and invoice_date and due < invoice_date:
        due = None
    if qr is not None:
        return SupplierSuggestion(
            vendor=qr.vendor or extract_vendor(text), supplier_reference=invoice_no, invoice_date=invoice_date, due_date=due,
            amount_rappen=qr.amount_rappen, iban=qr.iban, reference_type=qr.reference_type, reference=qr.reference,
            message=qr.message, from_qr=True,
        )
    iban = _find_iban(text)
    ref_type, reference = _find_reference(text, iban)
    amount = _zahlteil_amount(text) or extract_amount_rappen(text)
    return SupplierSuggestion(
        vendor=extract_vendor(text), supplier_reference=invoice_no, invoice_date=invoice_date, due_date=due,
        amount_rappen=amount, iban=iban, reference_type=ref_type if reference else None, reference=reference,
    )
