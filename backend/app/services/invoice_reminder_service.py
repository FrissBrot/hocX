"""Zahlungserinnerungen für überfällige Rechnungen (F6, 1.18), buch-fähig.

Der Job ``finance_reminders`` (täglich ab 06:00 Europe/Zurich) legt je überfällige Rechnung und je
Stufe einen Vorschlag (``invoice_reminder``) an. Die Stufen und ihre Tage kommen aus dem Buch
(``finance_book.reminder_after_days``, höchstens drei). ``reminder_mode``:

1.19 M-a (Entscheide M1/M3/M6): bis drei Stufen, jede versendete Mahnung setzt eine neue Frist (``due_on``), die nächste
Stufe kommt erst danach; Mahnsperre je Rechnung bzw. je Geschäftspartner unterdrückt Vorschlag und Versand.

1.19 M2: optionale Gebühr je Stufe (``finance_book.reminder_fees_rappen``, Standard keine). Sie wird belastet, sobald die
Mahnung als versendet gilt (E-Mail eingereiht, automatisch oder «per Post»), höchstens einmal je Mahnung
(``invoice_service.charge_reminder_fee``).

* ``suggest`` (Standard): Vorschlag (``mode='manual'``). Die Kasse sieht «n Erinnerungen bereit» und
  sendet sie gesammelt mit einem Klick.
* ``auto``: Vorschlag (``mode='auto'``) und sofort versandfertig über ``finance_invoice_dispatch``
  (Rechnungs-PDF per E-Mail).

Keine Erinnerung, wenn in den letzten 5 Tagen eine Bank-Zahlung zur Rechnung importiert wurde oder
ein offener (noch unentschiedener) Kontoauszugsposten mit der Referenz der Rechnung besteht.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.documents.locking import lock_row
from app.models.entities import (
    BankStatementLine,
    FinanceBook,
    Invoice,
    InvoiceDelivery,
    InvoicePayment,
    InvoiceReminder,
    TenantFeature,
)
from app.services import public_id_service

TZ = ZoneInfo("Europe/Zurich")
REMINDER_HOUR = 6
FRESH_PAYMENT_DAYS = 5
_OPEN_STATUS = ("issued", "partially_paid")


class ReminderError(ValueError):
    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


MAX_STAGES = 3


def _stages(book: FinanceBook) -> list[int]:
    # Aufsteigend sortiert (Stufe 1 = früher): eine absteigende Eingabe darf Stufe 1 nicht überspringen. 1.19 M-a: bis 3.
    days = sorted({int(d) for d in (book.reminder_after_days or []) if d})
    return days[:MAX_STAGES]


def stage_kind(level: int, stage_count: int) -> str:
    """Bezeichnung der Stufe (Entscheid M1): eine Stufe = Erinnerung; zwei = Erinnerung, Mahnung; drei = Erinnerung,
    1. Mahnung, 2. und letzte Mahnung. Rückgabe ist ein Schlüssel für Oberfläche und Mahnschreiben."""
    if level <= 1:
        return "reminder"
    if stage_count == 2:
        return "dunning_last"
    return "dunning_first" if level == 2 else "dunning_last"


def block_reason(db: Session, invoice: Invoice, today) -> str | None:
    """Grund der geltenden Mahnsperre (Entscheid M6) je Rechnung oder je Geschäftspartner des Zahlers, sonst None.
    Gilt, wenn ein Grund gesetzt ist und die Sperre unbefristet ist oder bis und mit heute läuft. Die Sperre der
    Rechnung geht vor (Tooltip «gesperrt» im Reiter Erinnerungen, 1.19 Design)."""
    if invoice.reminder_block_reason and (invoice.reminder_block_until is None or invoice.reminder_block_until >= today):
        return invoice.reminder_block_reason
    if invoice.partner_id is not None:
        from app.models.partner_entities import BusinessPartner

        partner = db.scalar(select(BusinessPartner).where(BusinessPartner.id == invoice.partner_id,
                                                          BusinessPartner.tenant_id == invoice.tenant_id))
        if partner is not None and partner.reminder_block_reason and (
            partner.reminder_block_until is None or partner.reminder_block_until >= today
        ):
            return partner.reminder_block_reason
    return None


def blocked(db: Session, invoice: Invoice, today) -> bool:
    """Mahnsperre (Entscheid M6) je Rechnung oder je Geschäftspartner des Zahlers: Grund gesetzt und (unbefristet oder
    bis und mit heute)."""
    return block_reason(db, invoice, today) is not None


def has_email(invoice: Invoice) -> bool:
    """Empfänger mit E-Mail im Snapshot: nur dann geht die Erinnerung per E-Mail, sonst per Post (Sammel-PDF)."""
    return bool(((invoice.recipient_snapshot or {}).get("email") or "").strip())


def _previous_deadline_passed(db: Session, invoice_id: int, level: int, today) -> bool:
    """Nächste Stufe erst, wenn die vorige versendet ist und ihre neue Frist (Entscheid M3) abgelaufen ist."""
    if level <= 1:
        return True
    previous = db.scalar(select(InvoiceReminder).where(
        InvoiceReminder.invoice_id == invoice_id, InvoiceReminder.level == level - 1, InvoiceReminder.status == "sent",
    ))
    if previous is None:
        return False
    due_on = previous.due_on
    if due_on is None and previous.sent_at is not None:  # Rückfall (Bestand ohne Frist): Versandtag + Frist des Buchs
        book = db.scalar(select(FinanceBook).join(Invoice, Invoice.book_id == FinanceBook.id).where(Invoice.id == invoice_id))
        due_on = deadline(book, previous.sent_at.astimezone(TZ).date()) if book is not None else None
    return due_on is not None and due_on < today


def deadline(book: FinanceBook, sent_on) -> object:
    return sent_on + timedelta(days=int(book.reminder_deadline_days or 10))


def _has_reminder(db: Session, invoice_id: int, level: int) -> bool:
    return db.scalar(
        select(InvoiceReminder.id).where(
            InvoiceReminder.invoice_id == invoice_id,
            InvoiceReminder.level == level,
            InvoiceReminder.status != "cancelled",
        )
    ) is not None


def _suppressed(db: Session, invoice: Invoice, now: datetime) -> bool:
    """Keine Erinnerung nach frischer Bank-Zahlung oder bei offenem Kontoauszugsposten zur Referenz."""
    since = now - timedelta(days=FRESH_PAYMENT_DAYS)
    fresh_payment = db.scalar(
        select(InvoicePayment.id).where(
            InvoicePayment.invoice_id == invoice.id,
            InvoicePayment.source == "bank",
            InvoicePayment.amount_rappen + InvoicePayment.fee_rappen > 0,  # auch reine Gebührenzahlung (1.19 M2)
            InvoicePayment.created_at >= since,
        )
    )
    if fresh_payment is not None:
        return True
    if invoice.reference:
        open_line = db.scalar(
            select(BankStatementLine.id).where(
                BankStatementLine.tenant_id == invoice.tenant_id,
                BankStatementLine.reference == invoice.reference,
                BankStatementLine.status.in_(("new", "suggested")),
            )
        )
        if open_line is not None:
            return True
    return False


def _enqueue_delivery(db: Session, invoice: Invoice) -> InvoiceDelivery | None:
    """Versand der Rechnung (als Erinnerung) über finance_invoice_dispatch. Nur an die Adresse des
    Empfängers aus dem Snapshot (nie an eine frei wählbare)."""
    to_address = ((invoice.recipient_snapshot or {}).get("email") or "").strip()
    if not to_address:
        return None
    delivery = InvoiceDelivery(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, channel="email", to_address=to_address, status="queued",
    )
    db.add(delivery)
    db.flush()
    return delivery


def scan(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Ein Durchlauf des Jobs ``finance_reminders``: überfällige Rechnungen je Stufe erinnern.
    Läuft im Systemkontext (mandantenübergreifend wie finance_invoice_dispatch)."""
    now = now or datetime.now(TZ)
    counts = {"proposed": 0, "auto_sent": 0, "suppressed": 0}
    if now.hour < REMINDER_HOUR:
        return counts
    today = now.date()

    invoices = db.scalars(
        select(Invoice).where(
            Invoice.status.in_(_OPEN_STATUS),
            Invoice.due_date.is_not(None),
            Invoice.due_date < today,
            # Abo-Feature wie in den Routen (require_feature INVOICING, Schreiben = voll gebucht):
            # nach einem Downgrade keine neuen Erinnerungen und keine Auto-Mails mehr
            Invoice.tenant_id.in_(
                select(TenantFeature.tenant_id).where(TenantFeature.feature_code == "invoicing", TenantFeature.access == "full")
            ),
        )
    )
    for invoice in invoices:
        book = db.get(FinanceBook, invoice.book_id)
        if book is None:
            continue
        stages = _stages(book)
        if not stages:
            continue
        overdue_days = (today - invoice.due_date).days
        # Niedrigste fällige Stufe ohne bestehende Erinnerung (eine Stufe je Lauf: natürliche Eskalation). Ab Stufe 2 erst
        # nach Ablauf der Frist der vorigen Mahnung (M3).
        target_level: int | None = None
        for level, after in enumerate(stages, start=1):
            if overdue_days >= after and not _has_reminder(db, invoice.id, level):
                target_level = level if _previous_deadline_passed(db, invoice.id, level, today) else None
                break
        if target_level is None:
            continue
        if blocked(db, invoice, today):
            counts["suppressed"] += 1
            continue
        if _suppressed(db, invoice, now):
            counts["suppressed"] += 1
            continue

        mode = "auto" if book.reminder_mode == "auto" else "manual"
        reminder = InvoiceReminder(
            tenant_id=invoice.tenant_id, invoice_id=invoice.id, level=target_level, status="proposed", mode=mode,
        )
        db.add(reminder)
        db.flush()
        if mode == "auto" and ((invoice.recipient_snapshot or {}).get("email") or "").strip():
            # Gebühr und Versand gemeinsam (Sicherungspunkt): scheitert die Gebühr, bleibt die Mahnung Vorschlag
            savepoint = db.begin_nested()
            try:
                charge_fee(db, invoice, reminder, actor_user_id=None, on=today)
                delivery = _enqueue_delivery(db, invoice)
                reminder.delivery_id = delivery.id if delivery is not None else None
                reminder.status = "sent"
                reminder.sent_at = now
                reminder.due_on = deadline(book, today)
                savepoint.commit()
                counts["auto_sent"] += 1
            except (ReminderError, SQLAlchemyError) as exc:  # nächste Rechnung; Fehler sichtbar im Fehlerprotokoll
                savepoint.rollback()
                from app.core.error_log import record_system_error

                record_system_error(db, exc=exc, tenant_id=invoice.tenant_id)
                counts["proposed"] += 1
        else:
            counts["proposed"] += 1  # Vorschlag; ohne E-Mail-Adresse druckt die Kasse
    db.commit()
    return counts


# ── Für die UI (Reiter «Erinnerungen» in /finances/invoices) ────────────────────────────────────


def pending_count(db: Session, tenant_id: int, book_id: int | None = None) -> int:
    query = select(func.count()).select_from(InvoiceReminder).join(Invoice, Invoice.id == InvoiceReminder.invoice_id).where(
        InvoiceReminder.tenant_id == tenant_id,
        InvoiceReminder.status == "proposed",
        InvoiceReminder.mode == "manual",
    )
    if book_id:
        query = query.where(Invoice.book_id == book_id)
    return int(db.scalar(query) or 0)


def list_proposed(db: Session, tenant_id: int, book_id: int | None = None) -> list[tuple[InvoiceReminder, Invoice]]:
    query = select(InvoiceReminder, Invoice).join(Invoice, Invoice.id == InvoiceReminder.invoice_id).where(
        InvoiceReminder.tenant_id == tenant_id,
        InvoiceReminder.status == "proposed",
    )
    if book_id:
        query = query.where(Invoice.book_id == book_id)
    return [(row[0], row[1]) for row in db.execute(query.order_by(InvoiceReminder.level, InvoiceReminder.id))]


def send_proposed(db: Session, *, tenant_id: int, reminder_public_ids: list[uuid.UUID], actor_user_id: int) -> dict:
    """Gesammelter Versand ausgewählter Vorschläge (Kasse, ``suggest``-Modus): reiht die Rechnung
    je Erinnerung als E-Mail ein und markiert die Erinnerung als versendet.

    Rückgabe: ``sent``/``skipped`` (Anzahl) und ``skipped_items`` - je übersprungenem Vorschlag Empfänger, Nummer und
    Grund (``blocked`` Mahnsperre, ``no_email`` geht per Post, ``closed`` inzwischen bezahlt/storniert, ``fee_failed``
    Gebühr nicht buchbar, ``not_found`` schon versendet/verworfen), damit der Reiter sagt, was liegen blieb."""
    result: dict = {"sent": 0, "skipped": 0, "skipped_items": []}

    def skip(reason: str, invoice: Invoice | None = None) -> None:
        result["skipped"] += 1
        result["skipped_items"].append({
            "invoice_number": invoice.number if invoice is not None else None,
            "recipient_name": ((invoice.recipient_snapshot or {}).get("name") or "") if invoice is not None else "",
            "reason": reason,
        })

    for public_id in reminder_public_ids:
        reminder = public_id_service.get_by_public_id(db, InvoiceReminder, public_id, tenant_id=tenant_id)
        if reminder is not None:
            reminder = lock_row(db, reminder)  # Doppelklick/zweiter Kassier: nicht zweimal einreihen
        if reminder is None or reminder.status != "proposed":
            skip("not_found")
            continue
        invoice = db.get(Invoice, reminder.invoice_id)
        if invoice is None or invoice.status not in _OPEN_STATUS:
            reminder.status = "cancelled"
            skip("closed", invoice)
            continue
        now = datetime.now(TZ)
        if blocked(db, invoice, now.date()):
            skip("blocked", invoice)  # inzwischen gesperrt: Vorschlag bleibt, wird nicht versendet
            continue
        if not has_email(invoice):
            skip("no_email", invoice)
            continue
        savepoint = db.begin_nested()  # vor dem Versand: das Schreiben zeigt die Gebühr; scheitert sie, bleibt der Vorschlag
        try:
            charge_fee(db, invoice, reminder, actor_user_id=actor_user_id, on=now.date())
        except ReminderError:
            savepoint.rollback()
            skip("fee_failed", invoice)
            continue
        savepoint.commit()
        delivery = _enqueue_delivery(db, invoice)
        book = db.get(FinanceBook, invoice.book_id)
        reminder.delivery_id = delivery.id
        reminder.status = "sent"
        reminder.sent_at = now
        reminder.due_on = deadline(book, now.date()) if book is not None else None
        reminder.created_by = reminder.created_by or actor_user_id
        result["sent"] += 1
    db.flush()
    return result


def mark_sent_by_post(db: Session, *, tenant_id: int, reminder_public_id: uuid.UUID, actor_user_id: int) -> InvoiceReminder:
    """Vorschlag als «per Post versendet» markieren (Empfänger ohne E-Mail): setzt Versand und neue Frist ohne E-Mail, damit
    die nächste Stufe möglich wird. Gesperrte oder nicht mehr offene Rechnungen werden abgelehnt."""
    reminder = public_id_service.get_by_public_id(db, InvoiceReminder, reminder_public_id, tenant_id=tenant_id)
    if reminder is not None:
        reminder = lock_row(db, reminder)
    if reminder is None or reminder.status != "proposed":
        raise ReminderError("Erinnerung nicht gefunden oder bereits versendet.", code="not_found")
    invoice = db.get(Invoice, reminder.invoice_id)
    now = datetime.now(TZ)
    if invoice is None or invoice.status not in _OPEN_STATUS:
        raise ReminderError("Die Rechnung ist nicht mehr offen.", code="invoice_not_open")
    if blocked(db, invoice, now.date()):
        raise ReminderError("Für diese Rechnung gilt eine Mahnsperre.", code="blocked")
    book = db.get(FinanceBook, invoice.book_id)
    charge_fee(db, invoice, reminder, actor_user_id=actor_user_id, on=now.date())
    reminder.status = "sent"
    reminder.sent_at = now
    reminder.due_on = deadline(book, now.date()) if book is not None else None
    reminder.created_by = reminder.created_by or actor_user_id
    db.flush()
    return reminder


def charge_fee(db: Session, invoice: Invoice, reminder: InvoiceReminder, *, actor_user_id: int | None, on) -> None:
    """Gebühr der Stufe belasten (1.19 M2); fachliche Fehler als ``ReminderError`` (Route 409/422, Job: bleibt Vorschlag)."""
    from app.services import invoice_service

    try:
        invoice_service.charge_reminder_fee(db, invoice, reminder, actor_user_id=actor_user_id, on=on)
    except invoice_service.InvoiceError as exc:
        raise ReminderError(str(exc), code=f"fee_{exc.code}") from exc


def stage_fee(book: FinanceBook | None, level: int) -> int:
    """Gebühr einer Stufe laut Buch (0 = keine), für Vorschau und Liste."""
    from app.services import invoice_math

    if book is None:
        return 0
    try:
        return invoice_math.stage_fee_rappen(list(book.reminder_fees_rappen or []), int(level))
    except ValueError:
        return 0


def stage_count(book: FinanceBook | None) -> int:
    return len(_stages(book)) if book is not None else 1


def cancel_proposed(db: Session, *, tenant_id: int, reminder_public_id: uuid.UUID) -> None:
    reminder = public_id_service.get_by_public_id(db, InvoiceReminder, reminder_public_id, tenant_id=tenant_id)
    if reminder is not None:
        reminder = lock_row(db, reminder)
    if reminder is None or reminder.status != "proposed":
        raise ReminderError("Erinnerung nicht gefunden oder bereits versendet.", code="not_found")
    reminder.status = "cancelled"
    db.flush()
