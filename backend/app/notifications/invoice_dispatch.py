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
from app.models.entities import Invoice, InvoiceDelivery, TenantOrganizationDetails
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
    email = email_transport.OutgoingEmail(
        to=to_address, subject=subject, text=text, html=f"<pre>{_html.escape(text)}</pre>", organisation=brand.name,
        attachments=(email_transport.Attachment(filename=filename, content=pdf_bytes),),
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
