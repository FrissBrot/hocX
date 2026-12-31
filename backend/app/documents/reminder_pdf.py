"""Mahnschreiben (1.19 M-b, Entscheid M5): Brief mit Stufe, Rechnungsnummer, ursprünglichem Betrag, bereits bezahlt,
**offenem Rest** und neuer Frist, mit QR-Zahlteil über den offenen Rest (gleiche Referenz wie die Rechnung). Nutzt die
Typst-Vorlage der Rechnung (``invoice_pdf``): die Positionen sind die Zeilen «Rechnung …» und «bereits bezahlt», das Total ist
der offene Rest. Beträge nur in Rappen (Qualitätsregel Finanzen); der offene Rest kommt aus den Zahlungen
(``invoice_service.payments_of``), nie aus einem gespeicherten Feld.
"""
from __future__ import annotations

import io

from sqlalchemy.orm import Session

from app.documents import invoice_pdf
from app.models.entities import FinanceBook, Invoice, InvoiceReminder
from app.core.swiss_date import swiss_today
from app.services import invoice_reminder_service, invoice_service, qr_bill

_TITLES = {
    "de": {"reminder": "Zahlungserinnerung", "dunning_first": "1. Mahnung", "dunning_last": "Letzte Mahnung"},
    "en": {"reminder": "Payment reminder", "dunning_first": "1st reminder", "dunning_last": "Final reminder"},
    "fr": {"reminder": "Rappel de paiement", "dunning_first": "1er rappel", "dunning_last": "Dernier rappel"},
    "it": {"reminder": "Promemoria di pagamento", "dunning_first": "1° sollecito", "dunning_last": "Ultimo sollecito"},
}
_TEXTS = {
    "de": {"invoice": "Rechnung {number} vom {date}", "paid": "Bereits bezahlt", "credit": "Gutschrift", "fees": "Mahngebühren", "open": "Offener Betrag",
           "date": "Datum", "number": "Rechnung", "deadline": "Neue Frist",
           "reminder": "Vielleicht ist diese Rechnung untergegangen. Bitte bezahle sie bis {date} mit dem Zahlteil unten.",
           "dunning_first": "Zu dieser Rechnung ist noch ein Betrag offen. Bitte überweise den offenen Betrag bis {date} mit dem Zahlteil unten.",
           "partial": "Zu dieser Rechnung fehlt uns noch ein Teil der Zahlung. Bitte überweise den offenen Betrag bis {date} mit dem Zahlteil unten.",
           "dunning_last": "Trotz unserer Schreiben ist die Rechnung noch offen. Bitte bezahle den Betrag bis {date}. Geht bis dahin keine "
                           "Zahlung ein, prüfen wir weitere Schritte. Melde dich vorher bei uns, wenn du eine Ratenzahlung brauchst.",
           "closing": "Hast du schon bezahlt, betrachte dieses Schreiben als erledigt. Bei Fragen melde dich bei der Kasse."},
    "en": {"invoice": "Invoice {number} of {date}", "paid": "Already paid", "credit": "Credit note", "fees": "Reminder fees", "open": "Amount due",
           "date": "Date", "number": "Invoice", "deadline": "New deadline",
           "reminder": "Perhaps this invoice slipped through. Please pay it by {date} using the payment part below.",
           "dunning_first": "An amount is still open on this invoice. Please transfer the amount due by {date} using the payment part below.",
           "partial": "Part of the payment for this invoice is still missing. Please transfer the amount due by {date} using the payment part below.",
           "dunning_last": "Despite our letters, the invoice is still open. Please pay the amount by {date}. If no payment is received by "
                           "then, we will consider further steps. Please contact us beforehand if you need to pay in instalments.",
           "closing": "If you have already paid, please consider this letter settled. If you have any questions, please contact the treasurer."},
    "fr": {"invoice": "Facture {number} du {date}", "paid": "Déjà payé", "credit": "Note de crédit", "fees": "Frais de rappel", "open": "Montant ouvert",
           "date": "Date", "number": "Facture", "deadline": "Nouveau délai",
           "reminder": "Cette facture vous a peut-être échappé. Merci de la régler d’ici au {date} avec la section paiement ci-dessous.",
           "dunning_first": "Un montant de cette facture est encore ouvert. Merci de virer le montant ouvert d’ici au {date} avec la section paiement ci-dessous.",
           "partial": "Il nous manque encore une partie du paiement de cette facture. Merci de virer le montant ouvert d’ici au {date} avec la section paiement ci-dessous.",
           "dunning_last": "Malgré nos courriers, la facture est toujours ouverte. Merci de régler le montant d’ici au {date}. Sans paiement "
                           "d’ici là, nous examinerons d’autres démarches. Contactez-nous avant si vous avez besoin d’un paiement échelonné.",
           "closing": "Si vous avez déjà payé, ce courrier est sans objet. Pour toute question, adressez-vous à la caisse."},
    "it": {"invoice": "Fattura {number} del {date}", "paid": "Già pagato", "credit": "Nota di credito", "fees": "Spese di sollecito", "open": "Importo aperto",
           "date": "Data", "number": "Fattura", "deadline": "Nuovo termine",
           "reminder": "Forse questa fattura è sfuggita. Vi preghiamo di pagarla entro il {date} con la sezione pagamento qui sotto.",
           "dunning_first": "Su questa fattura è ancora aperto un importo. Vi preghiamo di versare l’importo aperto entro il {date} con la sezione pagamento qui sotto.",
           "partial": "Ci manca ancora una parte del pagamento di questa fattura. Vi preghiamo di versare l’importo aperto entro il {date} con la sezione pagamento qui sotto.",
           "dunning_last": "Nonostante i nostri scritti, la fattura è ancora aperta. Vi preghiamo di pagare l’importo entro il {date}. Senza "
                           "pagamento entro tale data valuteremo ulteriori passi. Contattateci prima se vi serve un pagamento rateale.",
           "closing": "Se avete già pagato, considerate questa lettera come evasa. Per domande rivolgetevi alla cassa."},
}


def letter_message(texts: dict, kind: str, *, deadline_text: str, partially_paid: bool) -> str:
    """Text je Stufe (1.19 Design Nr. 114): sachlich und freundlich; die letzte Mahnung droht nicht, sondern bietet eine
    Ratenzahlung an. Bei einer Teilzahlung nennt die 1. Mahnung den fehlenden Teil."""
    key = "partial" if kind == "dunning_first" and partially_paid else kind
    return f"{texts[key].format(date=deadline_text)} {texts['closing']}"


class ReminderPdfError(ValueError):
    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def open_rappen(db: Session, invoice: Invoice) -> int:
    """Offener Rest inkl. offener Mahngebühren (1.19 M2), aus den Rohdaten."""
    return invoice_service.open_total_rappen(db, invoice)


def prospective_fee(db: Session, reminder: InvoiceReminder, book: FinanceBook | None) -> int:
    """Gebühr, die mit dem Versand dieser (noch vorgeschlagenen) Mahnung belastet wird - für Vorschau und Sammel-PDF, damit
    der gedruckte Brief denselben Betrag nennt wie nach «per Post versendet». 0, wenn schon belastet oder versendet."""
    from sqlalchemy import select

    from app.models.entities import InvoiceFee

    if reminder.status != "proposed":
        return 0
    if db.scalar(select(InvoiceFee.id).where(InvoiceFee.reminder_id == reminder.id, InvoiceFee.kind == "charge")) is not None:
        return 0
    invoice = db.get(Invoice, reminder.invoice_id)
    if invoice is None or invoice_service.principal_open_rappen(db, invoice) <= 0:
        return 0  # nur noch Gebühren offen: der Versand belastet keine Gebühr auf die Gebühr (charge_reminder_fee)
    return invoice_reminder_service.stage_fee(book, reminder.level)


def build_data(db: Session, reminder: InvoiceReminder, invoice: Invoice) -> dict:
    """Daten der Vorlage: wie die Rechnung, Positionen = Rechnungsbetrag und bereits bezahlt, Total und QR = offener Rest."""
    if invoice.status not in ("issued", "partially_paid"):
        raise ReminderPdfError("Die Rechnung ist nicht offen.", code="invoice_not_open")
    book = db.get(FinanceBook, invoice.book_id)
    upcoming = prospective_fee(db, reminder, book)
    rest = open_rappen(db, invoice) + upcoming
    if rest <= 0:
        raise ReminderPdfError("Die Rechnung ist beglichen.", code="invoice_settled")
    data = invoice_pdf._build_data(db, invoice)
    lang = (invoice.recipient_snapshot.get("language") or "de")[:2]
    texts, titles = _TEXTS.get(lang, _TEXTS["de"]), _TITLES.get(lang, _TITLES["de"])
    kind = invoice_reminder_service.stage_kind(reminder.level, invoice_reminder_service.stage_count(book))
    issue = invoice.issue_date
    today = swiss_today()
    # Vorschlag (noch nicht versendet): Frist ab heute, wie beim Versand (invoice_reminder_service.deadline)
    deadline = reminder.due_on or invoice_reminder_service.deadline(book, today)
    payments = invoice_service.payments_of(db, invoice.id)
    credited = -sum(int(p.amount_rappen) for p in payments if p.source in ("credit", "write_off"))
    # bezahlt = Geld (Rechnungs- und Gebührenanteil); Gebühren = belastet − erlassen (+ die mit dieser Mahnung kommende)
    paid = sum(int(p.amount_rappen) + int(p.fee_rappen or 0) for p in payments if p.source not in ("credit", "write_off"))
    fees = invoice_service.fees_net_rappen(db, invoice.id) + upcoming
    # QR über den offenen Rest, sonst wie die Rechnung (gleiche Referenz, Gläubiger, Schuldner, Mitteilung)
    creditor, debtor = invoice.creditor_snapshot, invoice.recipient_snapshot
    has_debtor = bool(debtor.get("street") and debtor.get("postal_code") and debtor.get("town"))
    data["qr_payload"] = qr_bill.build_qr_payload(qr_bill.QrBill(
        iban=creditor["iban"], creditor=invoice_pdf._qr_address(creditor), currency=invoice.currency, amount_rappen=rest,
        reference_type=invoice.reference_type, reference=invoice.reference or "",
        debtor=invoice_pdf._qr_address(debtor) if has_debtor else None, message=invoice.message or "",
    ))
    data["amount"] = invoice_pdf._amount_display(rest)
    letter = data["letter"]
    letter["title"] = titles[kind]
    sent_on = reminder.sent_at.astimezone(invoice_reminder_service.TZ).date() if reminder.sent_at else today
    deadline_text = deadline.strftime("%d.%m.%Y")
    # Kopfzeile wie im Design Nr. 114: Datum · Rechnung · Neue Frist
    letter["dates_line"] = (f"{texts['date']}: {sent_on.strftime('%d.%m.%Y')} · {texts['number']}: {invoice.number or ''}"
                            f" · {texts['deadline']}: {deadline_text}")
    # Reihenfolge wie im Design: Rechnung, bereits bezahlt, Gutschrift, Mahngebühren, dann der offene Betrag (Total)
    letter["lines"] = [
        {"description": texts["invoice"].format(number=invoice.number or "", date=issue.strftime("%d.%m.%Y") if issue else ""),
         "quantity": "1", "unit": invoice_pdf._amount_display(int(invoice.total_rappen)),
         "amount": invoice_pdf._amount_display(int(invoice.total_rappen))},
        *([{"description": texts["paid"], "quantity": "", "unit": "",
            "amount": invoice_pdf._signed_amount_display(-paid)}] if paid else []),
        *([{"description": texts["credit"], "quantity": "", "unit": "",
            "amount": invoice_pdf._signed_amount_display(credited)}] if credited else []),
        *([{"description": texts["fees"], "quantity": "", "unit": "",
            "amount": invoice_pdf._amount_display(fees)}] if fees else []),
    ]
    letter["place_date"] = f"{creditor.get('town', '')}, {sent_on.strftime('%d.%m.%Y')}"
    letter["headings"] = {**letter["headings"], "total": texts["open"]}
    letter["total"] = invoice_pdf._amount_display(rest)
    letter["message"] = letter_message(texts, kind, deadline_text=deadline_text, partially_paid=paid > 0)
    letter.pop("vat", None)
    letter.pop("rounding", None)
    return data


def render(db: Session, reminder: InvoiceReminder, invoice: Invoice) -> tuple[bytes, str]:
    return invoice_pdf.compile_pdf(build_data(db, reminder, invoice))


def render_many(db: Session, pairs: list[tuple[InvoiceReminder, Invoice]]) -> bytes:
    """Sammel-PDF (Entscheid M4) für den Briefversand: je Mahnschreiben gefolgt von der Originalrechnung."""
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for reminder, invoice in pairs:
        letter, _sha = render(db, reminder, invoice)
        original, _sha2 = invoice_pdf.render_invoice_pdf(db, invoice)
        for blob in (letter, original):
            for page in PdfReader(io.BytesIO(blob)).pages:
                writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
