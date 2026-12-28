"""Versand der QR-Rechnungen per E-Mail (F4, 1.18).

Eigener Versandweg (nicht der Benachrichtigungs-Bündler): der Loop ``finance_invoice_dispatch``
arbeitet die ``invoice_delivery``-Zeilen (Kanal ``email``, Status ``queued``) ab, rendert das
Rechnungs-PDF deterministisch neu, vergleicht den Hash mit ``invoice.pdf_sha256`` und schickt die
Mail mit PDF-Anhang. Absender «Organisation via hocX», Antwortadresse = Org-E-Mail. Rate-Limit je
Mandant (Standard 30/min). Fehlversuche mit Rückstau wie der Benachrichtigungs-Versand.

Nur an Adressen von Personen der Organisation bzw. an die beim Ausstellen erfasste Dritt-Adresse:
die Zieladresse steht als Snapshot in ``invoice_delivery.to_address`` (beim Einreihen gesetzt).
"""

from __future__ import annotations

import dataclasses
import html as _html
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error
from app.documents import invoice_pdf
from app.models.entities import FinanceBook, Invoice, InvoiceDelivery, TenantOrganizationDetails
from app.notifications import delivery_status, email_transport
from app.notifications.dispatch import tenant_brand

_logger = logging.getLogger(__name__)

BATCH = 200
RATE_PER_TENANT = 30            # höchstens N Mails je Minute und Mandant (Tick = 60 s)
MAX_ATTEMPTS = 5
RETRY_MINUTES = (5, 15, 60, 240)

_SUBJECT = {
    "de": "Rechnung {number}", "en": "Invoice {number}",
    "fr": "Facture {number}", "it": "Fattura {number}",
}
_BODY = {
    "de": "Guten Tag\n\nim Anhang finden Sie die Rechnung {number} über {currency} {amount}.\n"
          "Zahlbar bis {due}. Vielen Dank.\n\n{org}",
    "en": "Hello\n\nplease find attached invoice {number} for {currency} {amount}.\n"
          "Due by {due}. Thank you.\n\n{org}",
    "fr": "Bonjour\n\nvous trouverez en annexe la facture {number} de {currency} {amount}.\n"
          "Payable jusqu'au {due}. Merci.\n\n{org}",
    "it": "Buongiorno\n\nin allegato la fattura {number} di {currency} {amount}.\n"
          "Pagabile entro il {due}. Grazie.\n\n{org}",
}


_REMINDER_SUBJECT = {
    "de": "{title}: Rechnung {number}", "en": "{title}: invoice {number}",
    "fr": "{title} : facture {number}", "it": "{title}: fattura {number}",
}
_REMINDER_BODY = {
    "de": "Guten Tag\n\nfür die Rechnung {number} ist noch {currency} {amount} offen. Bitte bezahlen Sie den Betrag bis "
          "{due}. Im Anhang finden Sie das Schreiben mit Zahlteil und die Rechnung. Haben Sie in den letzten Tagen bezahlt, "
          "betrachten Sie diese Nachricht als gegenstandslos.\n\n{org}",
    "en": "Hello\n\n{currency} {amount} is still due for invoice {number}. Please pay by {due}. Attached are the letter "
          "with payment slip and the invoice. If you have paid in the last few days, please disregard this message.\n\n{org}",
    "fr": "Bonjour\n\nil reste {currency} {amount} à payer pour la facture {number}. Merci de régler ce montant d'ici au "
          "{due}. Vous trouverez en annexe le courrier avec bulletin et la facture. Si vous avez payé ces derniers jours, "
          "veuillez ne pas tenir compte de ce message.\n\n{org}",
    "it": "Buongiorno\n\nper la fattura {number} sono ancora aperti {currency} {amount}. Vi preghiamo di pagare entro il "
          "{due}. In allegato la lettera con polizza e la fattura. Se avete pagato negli ultimi giorni, considerate questo "
          "messaggio come non avvenuto.\n\n{org}",
}


def _amount_str(rappen: int) -> str:
    return f"{rappen // 100}.{rappen % 100:02d}"


def _fail(delivery: InvoiceDelivery, error: str) -> None:
    delivery.attempts += 1
    delivery.last_error = error[:500]
    delivery.error_code = "send_failed"
    if delivery.attempts >= MAX_ATTEMPTS:
        delivery.status = "failed"
    else:
        minutes = RETRY_MINUTES[min(delivery.attempts, len(RETRY_MINUTES)) - 1]
        delivery.deliver_after = datetime.now(timezone.utc) + timedelta(minutes=minutes)


def _send_one(db: Session, config: email_transport.EmailConfig, delivery: InvoiceDelivery) -> str:
    invoice = db.get(Invoice, delivery.invoice_id)
    if invoice is None or invoice.status in ("draft", "cancelled"):
        delivery.status = "cancelled"
        return "cancelled"
    to_address = (delivery.to_address or "").strip()
    if not to_address:
        delivery.status = "failed"
        delivery.error_code = "no_address"
        return "failed"

    # Erinnerung/Mahnung (1.19 M-b): Mahnschreiben mit offenem Rest und neuer Frist, Originalrechnung als Anhang
    from app.models.entities import InvoiceReminder

    reminder = db.scalar(select(InvoiceReminder).where(InvoiceReminder.delivery_id == delivery.id,
                                                       InvoiceReminder.tenant_id == invoice.tenant_id))
    pdf_bytes, sha = invoice_pdf.render_invoice_pdf(db, invoice)
    if invoice.pdf_sha256 and sha != invoice.pdf_sha256:
        # Determinismus-Schutz: das neu gerenderte PDF weicht vom ausgestellten ab -> nicht senden.
        _fail(delivery, "pdf_hash_mismatch")
        record_system_error(db, exc=RuntimeError("invoice pdf hash mismatch"), tenant_id=invoice.tenant_id)
        return "error"
    if len(pdf_bytes) > email_transport.MAX_ATTACHMENT_BYTES:
        delivery.status = "failed"
        delivery.error_code = "pdf_too_large"
        return "failed"

    lang = (invoice.recipient_snapshot.get("language") or "de")[:2]
    brand = tenant_brand(db, invoice.tenant_id, config.link_base_url)
    org = db.scalar(select(TenantOrganizationDetails).where(TenantOrganizationDetails.tenant_id == invoice.tenant_id))
    reply_to = (org.email.strip() if org and org.email else None) or config.reply_to
    send_config = dataclasses.replace(config, reply_to=reply_to)

    # Das Präfix der Nummer ist freier Text: ohne Zeilenumbrüche, sonst lehnt der Mail-Header den Betreff ab
    number = " ".join((invoice.number or "").split())
    due = invoice.due_date.strftime("%d.%m.%Y") if invoice.due_date else ""
    fields = {
        "number": number, "currency": invoice.currency,
        "amount": _amount_str(invoice.total_rappen), "due": due, "org": brand.name,
    }
    subject = _SUBJECT.get(lang, _SUBJECT["de"]).format(**fields)
    text = _BODY.get(lang, _BODY["de"]).format(**fields)
    filename = f"{(number or 'Rechnung').replace('/', '-')}.pdf"
    attachments = [email_transport.Attachment(filename=filename, content=pdf_bytes)]
    if reminder is None and invoice.timesheet_mode in ("full", "no_persons"):
        # Beilage «Stundennachweis» (1.19 P8): an der Rechnung gewählt; ohne Namen, wenn so eingestellt
        # Ausnahme SECURITY-RULES 4.4 (1.19 P8): nur an den Rechnungsempfänger, nur bis «intern», ohne Inhalt auditiert
        from app.documents import timesheet_pdf
        from app.models.project_entities import Project
        from app.services import content_access

        project = db.get(Project, invoice.project_id) if invoice.project_id is not None else None
        sheet = None
        if project is not None and content_access.effective_level(project.classification, project.classification_min) <= 1:
            try:
                sheet = timesheet_pdf.render(db, invoice, show_persons=invoice.timesheet_mode == "full")
            except timesheet_pdf.TimesheetError:
                sheet = None
        if sheet is not None:
            if len(pdf_bytes) + len(sheet) > email_transport.MAX_ATTACHMENT_BYTES:
                delivery.status = "failed"
                delivery.error_code = "pdf_too_large"
                return "failed"
            attachments.append(email_transport.Attachment(filename=f"{timesheet_pdf.filename(invoice, lang)}", content=sheet))
            from app.services.audit_service import AuditService

            AuditService().log(db, action="finance_invoice.timesheet_mailed", actor=None, tenant_id=invoice.tenant_id,
                               entity_type="invoice", entity_id=invoice.id,
                               details={"persons": invoice.timesheet_mode == "full", "encrypted": False}, commit=False)
    if reminder is not None:
        from app.documents import reminder_pdf
        from app.services import invoice_reminder_service

        try:
            letter, _letter_sha = reminder_pdf.render(db, reminder, invoice)
        except reminder_pdf.ReminderPdfError:
            delivery.status = "cancelled"  # inzwischen beglichen: keine Mahnung mehr
            return "cancelled"
        kind = invoice_reminder_service.stage_kind(reminder.level, invoice_reminder_service.stage_count(
            db.get(FinanceBook, invoice.book_id)))
        rest = reminder_pdf.open_rappen(db, invoice)
        reminder_fields = {**fields, "amount": _amount_str(rest),
                           "due": reminder.due_on.strftime("%d.%m.%Y") if reminder.due_on else due,
                           "title": reminder_pdf._TITLES.get(lang, reminder_pdf._TITLES["de"])[kind]}
        subject = _REMINDER_SUBJECT.get(lang, _REMINDER_SUBJECT["de"]).format(**reminder_fields)
        text = _REMINDER_BODY.get(lang, _REMINDER_BODY["de"]).format(**reminder_fields)
        if len(letter) > email_transport.MAX_ATTACHMENT_BYTES:
            delivery.status = "failed"
            delivery.error_code = "pdf_too_large"
            return "failed"
        attachments = [email_transport.Attachment(filename=f"{reminder_fields['title']}-{filename}", content=letter),
                       *attachments]
    email = email_transport.OutgoingEmail(
        to=to_address, subject=subject, text=text, html=f"<pre>{_html.escape(text)}</pre>", organisation=brand.name,
        attachments=tuple(attachments),
    )
    try:
        email_transport.send(send_config, email)
    except email_transport.EmailError as exc:
        _fail(delivery, str(exc))
        delivery_status.record_failure(db, exc, kind="invoice_dispatch", tenant_id=invoice.tenant_id)
        return "failed"
    delivery.status = "sent"
    delivery.sent_at = datetime.now(timezone.utc)
    delivery.last_error = None
    delivery.error_code = None
    delivery_status.record_success(db)
    return "sent"


def run(db: Session) -> dict[str, int]:
    """Ein Durchlauf: ausstehende Rechnungs-E-Mails versenden (rate-limitiert je Mandant)."""
    counts: dict[str, int] = defaultdict(int)
    config = email_transport.load_config(db)
    if config is None:
        return dict(counts)
    rows = list(
        db.scalars(
            select(InvoiceDelivery)
            .where(
                InvoiceDelivery.channel == "email",
                InvoiceDelivery.status == "queued",
            )
            .order_by(InvoiceDelivery.id)
            .limit(BATCH)
        )
    )
    per_tenant: dict[int, int] = defaultdict(int)
    for delivery in rows:
        if delivery.deliver_after is not None and delivery.deliver_after > datetime.now(timezone.utc):
            continue
        if per_tenant[delivery.tenant_id] >= RATE_PER_TENANT:
            continue  # Rate-Limit: Rest beim nächsten Tick
        per_tenant[delivery.tenant_id] += 1
        try:
            counts[_send_one(db, config, delivery)] += 1
            db.commit()
        except Exception as exc:  # Daten-/Programmfehler: Zeile auslassen, Rest läuft weiter
            db.rollback()
            _logger.exception("Rechnungsversand %s fehlgeschlagen", delivery.id)
            record_system_error(db, exc=exc, tenant_id=delivery.tenant_id)
            counts["error"] += 1
    return dict(counts)
