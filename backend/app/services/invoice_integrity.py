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
6. Guthaben (1.19 Ü, ``credit_balance_service.check_tenant``): Summe der Buchungen auf «Vorauszahlungen» = offene bzw. zur
   Rückzahlung vorgesehene Guthaben je Buch; Eingangs- und Auflösungsbuchungen vorhanden und vollständig.
5. Mahngebühren (1.19 M2): ``invoice.fees_rappen`` = Summe der Belastungen/Erlasse, ``fees_paid_rappen`` = Summe der
   Gebührenanteile der Zahlungen (0 ≤ bezahlt ≤ belastet), ``paid_rappen`` = Zahlungen + Gutschriften; im Kassenbuch hat
   keine Gebühr eine Hauptbuch-Buchung, der Gebührenanteil einer Kassenbuch-Zahlung ist genau eine Einnahme auf
   «Mahngebühren»; Rückbuchung = Spiegelbild der Zahlung (Rechnungs- und Gebührenanteil).

Altbestand: ein Storno vor 2190 ohne verknüpfte Storno-Buchung wird nur unter 1. geprüft.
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


def _double_for(invoice: Invoice, book: FinanceBook) -> bool:
    """Methode je Rechnung: doppisches Buch, oder - nach einem Rückweg aufs Kassenbuch (1.19) - eine Rechnung aus der
    Zeit der doppelten Buchhaltung (sie bleibt dort abgerechnet, sonst Fehlalarm, Finanz-Review M3)."""
    return book.method == "double" or (book.cashbook_since is not None and invoice_ledger.has_booking(invoice))


def _fees_consistent(db: Session, invoice: Invoice, book: FinanceBook, rows: list) -> bool:
    double = _double_for(invoice, book)
    fees = invoice_ledger.fees_of(db, invoice)
    net = sum(int(f.amount_rappen) for f in fees)
    paid = sum(int(r.fee_rappen or 0) for r in rows)
    settled = sum(int(r.amount_rappen) for r in rows)
    if int(invoice.fees_rappen) != net or int(invoice.fees_paid_rappen) != paid or not 0 <= paid <= net:
        return False
    if invoice.status not in ("draft",) and int(invoice.paid_rappen) != max(settled, 0):
        return False
    accounts = {f.ledger_account_id for f in fees}
    if len(accounts) > 1:
        return False
    by_id = {r.id: r for r in rows}
    for row in rows:
        if row.reversed_payment_id is not None:
            original = by_id.get(row.reversed_payment_id)
            if original is None or int(original.fee_rappen or 0) != -int(row.fee_rappen or 0):
                return False
        if not double and int(row.fee_rappen or 0) != 0 and row.booking_ids is not None:
            fee_txs = [tx for tx in db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(list(row.booking_ids))))
                       if tx.category_id in accounts]
            if sum(_rappen(tx.amount) for tx in fee_txs) != int(row.fee_rappen):
                return False
    if not double and any(f.ledger_entry_id is not None for f in fees):
        return False
    return True


def invoice_consistent(db: Session, invoice: Invoice, book: FinanceBook, seen: set[int]) -> bool:
    rows = invoice_ledger.rows_of(db, invoice)
    if not _fees_consistent(db, invoice, book, rows):
        return False
    for row in rows:
        if row.source in ("credit", "write_off"):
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
        if sum(_rappen(tx.amount) for tx in txs) != int(row.amount_rappen) + int(row.fee_rappen or 0):
            return False
        if row.finance_transaction_id is not None and row.finance_transaction_id not in ids:
            return False
    lines = invoice_ledger.lines_of(db, invoice)
    current = invoice_ledger.current_state(db, invoice, rows, lines)
    rid = invoice_ledger.receivables_id(db, invoice.book_id)
    if not _double_for(invoice, book):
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
    # Guthaben aus Überzahlungen (1.19 Ü): «Vorauszahlungen» = offene Guthaben je Buch, Auflösungen vollständig
    from app.services import credit_balance_service

    failures += credit_balance_service.check_tenant(db, tenant_id)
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
