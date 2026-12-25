"""Tageslauf Kundenrechnungen (1.19, Finanz-Altfehler): Debitoren und Zahlungsbuchungen je Mandant prüfen, **nie
korrigieren** (Qualitätsregel Finanzen 8). Ein Fund lässt den Lauf fehlschlagen (/admin/jobs, «Braucht Aufmerksamkeit»).

Je ausgestellte Rechnung, direkt auf den Rohdaten:

1. Zahlungsbuchungen (Sperrgrund ``invoice_payment``): jede Buchung aus ``booking_ids`` existiert, liegt im Buch der
   Rechnung, gehört nur zu einer Zahlung und ihre Summe ist der Zahlbetrag; Gutschriften haben keine Kassenbuch-Buchung.
   Erkennt geänderte oder gelöschte Zahlungsbuchungen.
2. Doppisches Buch: Debitoren der Rechnung (Ist aus Ausstellung, Eröffnung, Gutschriften, Wiedereröffnungen, Storno und
   Zahlungsbuchungen) = offener Betrag. Erkennt nicht eröffnete Rechnungen aus der Kassenbuch-Zeit (Altfehler 1).
3. Doppisches Buch mit Ausstellungs- oder Eröffnungsbuchung: Ertrag je Konto/Termin/Projekt, Steuer und Rundung = Soll-Stand
   (Netto − Anteil der Gutschriften, ``invoice_ledger.target_state``) - unabhängig vom Weg (vor/nach der Umstellung).
4. Kassenbuch: keine Debitoren-Bewegung.

Altbestand: ein Storno vor 2170 ohne verknüpfte Storno-Buchung wird nur unter 1. geprüft.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import FinanceBook, FinanceTransaction, Invoice
from app.services import invoice_ledger
from app.services.invoice_ledger import LedgerSyncError


class ReceivablesIntegrityError(RuntimeError):
    """Eine Debitoren-Invariante ist verletzt (darf nie vorkommen); korrigiert wird nichts."""


def _rappen(amount) -> int:
    return int((Decimal(amount) * 100).to_integral_value())


def invoice_consistent(db: Session, invoice: Invoice, book: FinanceBook, seen: set[int]) -> bool:
    rows = invoice_ledger.rows_of(db, invoice)
    for row in rows:
        if row.source == "credit":
            if row.booking_ids or row.finance_transaction_id is not None:
                return False
            continue
        if row.booking_ids is None:
            continue
        ids = list(row.booking_ids)
        if len(set(ids)) != len(ids) or seen & set(ids):
            return False
        seen |= set(ids)
        txs = list(db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(ids or [0]))))
        if len(txs) != len(ids) or any(tx.book_id != invoice.book_id for tx in txs):
            return False
        if sum(_rappen(tx.amount) for tx in txs) != int(row.amount_rappen):
            return False
        if row.finance_transaction_id is not None and row.finance_transaction_id not in ids:
            return False
    lines = invoice_ledger.lines_of(db, invoice)
    current = invoice_ledger.current_state(db, invoice, rows, lines)
    rid = invoice_ledger.receivables_id(db, invoice.book_id)
    if book.method != "double":
        return invoice_ledger.receivable(current, rid) == 0
    if book.opening_due and not invoice_ledger.has_booking(invoice):
        return True  # Bestand wartet auf den Einmal-Job finance_opening_backfill (kein Fehlalarm direkt nach dem Update)
    legacy_cancel = invoice.status == "cancelled" and invoice.cancel_entry_id is None and invoice_ledger.has_booking(invoice)
    if legacy_cancel:
        return True
    target = invoice_ledger.target_state(db, invoice, rows, lines)
    if invoice_ledger.receivable(current, rid) != invoice_ledger.receivable(target, rid):
        return False
    if invoice_ledger.has_booking(invoice) or invoice.status == "cancelled":
        return current == target
    return True


def check_tenant(db: Session, tenant_id: int) -> int:
    """Anzahl Abweichungen der ausgestellten Rechnungen eines Mandanten (Soll 0)."""
    failures = 0
    books: dict[int, FinanceBook] = {}
    seen: set[int] = set()
    for invoice in db.scalars(select(Invoice).where(Invoice.tenant_id == tenant_id, Invoice.status != "draft").order_by(Invoice.id)):
        if invoice.book_id not in books:
            books[invoice.book_id] = db.get(FinanceBook, invoice.book_id)
        try:
            ok = invoice_consistent(db, invoice, books[invoice.book_id], seen)
        except (LedgerSyncError, TypeError, ValueError, KeyError):
            ok = False
        if not ok:
            failures += 1
    return failures


def run_consistency_job(db: Session) -> dict[str, int]:
    """Täglich je Mandant mit ausgestellten Rechnungen: Invarianten prüfen; ändert nie Daten."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope

    stats = {"tenants": 0, "invoices_failed": 0, "failed": 0}
    tenant_ids = sorted(set(db.scalars(select(Invoice.tenant_id).where(Invoice.status != "draft").distinct())))
    db.rollback()
    affected = 0
    for tenant_id in tenant_ids:
        try:
            with tenant_scope(db, tenant_id):
                failures = check_tenant(db, tenant_id)
                db.rollback()
        except Exception as exc:  # noqa: BLE001 - nächster Mandant; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            continue
        stats["tenants"] += 1
        stats["invoices_failed"] += failures
        if failures:
            affected += 1
    if stats["invoices_failed"] or stats["failed"]:
        raise ReceivablesIntegrityError(
            f"Debitoren: {stats['invoices_failed']} Abweichungen in {affected} Organisation(en), "
            f"{stats['failed']} Prüfung(en) fehlgeschlagen - nichts korrigiert"
        )
    return stats
