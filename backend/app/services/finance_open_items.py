"""Offene Posten eröffnen beim Wechsel Kassenbuch → doppelte Buchhaltung (1.19, Finanz-Altfehler 1 und 3).

* ``open_book``: eröffnet in einem doppischen Buch alle Kundenrechnungen ohne Debitoren-Buchung
  (``invoice_ledger.open_invoice``) und alle Lieferantenrechnungen ohne Kreditoren-Buchung
  (``supplier_invoice_ledger.open_invoice``) - nur der offene Teil, gleiche Rechnung wie eine von Anfang an doppisch
  geführte Rechnung. Idempotent. Aufgerufen beim Einschalten der Buchhaltung (``accounting_service.update_settings``).
* ``run_backfill_job`` (Einmal-Job ``finance_opening_backfill``, Entscheid Nutzer 23.12.2026 «beim Update automatische
  Nachbuchung für Bestand», keine Bereinigungs-Knöpfe): Bücher mit ``opening_due`` (gesetzt von Migration 2170) je
  Mandant eröffnen, Markierung zurücksetzen, Zähler ins Audit (``finance.opening_backfilled``). Ein Buch mit
  widersprüchlichen Rohdaten bleibt markiert (Lauf schlägt fehl, Fehlerprotokoll); der Prüflauf
  ``finance_receivables_consistency`` zeigt die betroffenen Rechnungen.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.documents.locking import lock_row
from app.models.entities import FinanceBook
from app.models.supplier_invoice_entities import SupplierInvoice
from app.services import invoice_service, supplier_invoice_ledger
from app.services.audit_service import AuditService
from app.services.invoice_ledger import LedgerSyncError
from app.services.supplier_invoice_service import SupplierInvoiceError

JOB_NAME = "finance_opening_backfill"
audit = AuditService()


class OpeningBackfillError(RuntimeError):
    """Mindestens ein Buch liess sich nicht eröffnen (Rohdaten widersprüchlich); nichts davon wurde gebucht."""


@dataclass
class OpeningResult:
    receivables: int = 0
    receivables_rappen: int = 0
    payables: int = 0
    payables_rappen: int = 0
    failed: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.receivables + self.payables

    def details(self) -> dict:
        return {"receivables": self.receivables, "receivables_rappen": self.receivables_rappen,
                "payables": self.payables, "payables_rappen": self.payables_rappen, "skipped": list(self.failed)}


def open_book(db: Session, book: FinanceBook, *, actor_user_id: int | None) -> OpeningResult:
    """Alle offenen Posten eines doppischen Buchs eröffnen. ``LedgerSyncError`` (widersprüchlich) bricht ab - der Aufrufer
    rollt zurück, es bleibt kein halber Stand."""
    result = OpeningResult()
    if book.method != "double":
        return result
    try:
        count, amount = invoice_service.backfill_open_receivables(
            db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=actor_user_id, failed=result.failed
        )
    except invoice_service.InvoiceError as exc:  # z. B. Steuer-/Rundungskonto fehlt: wie widersprüchlich behandeln
        raise LedgerSyncError(str(exc), code=exc.code) from exc
    result.receivables, result.receivables_rappen = count, amount
    candidates = list(db.scalars(
        select(SupplierInvoice).where(
            SupplierInvoice.tenant_id == book.tenant_id, SupplierInvoice.book_id == book.id,
            SupplierInvoice.status.in_(("open", "partially_paid")),
            SupplierInvoice.ledger_entry_id.is_(None), SupplierInvoice.opening_entry_id.is_(None),
        ).order_by(SupplierInvoice.id)
    ))
    for invoice in candidates:
        invoice = lock_row(db, invoice)
        try:
            opened = supplier_invoice_ledger.open_invoice(db, invoice, actor_user_id=actor_user_id)
        except LedgerSyncError:
            result.failed.append(invoice.number or str(invoice.id))  # wie bei Kundenrechnungen: überspringen, Prüflauf meldet
            continue
        except SupplierInvoiceError as exc:
            raise LedgerSyncError(str(exc), code=exc.code) from exc
        if opened is not None:
            result.payables += 1
            result.payables_rappen += int(invoice.total_rappen) - int(invoice.paid_rappen)
    book.opening_due = False
    db.flush()
    return result


def backfill_book(db: Session, book_id: int) -> OpeningResult | None:
    """Ein markiertes Buch eröffnen, Markierung zurücksetzen, Zähler ins Audit (ohne Commit). None = nichts zu tun."""
    book = db.get(FinanceBook, book_id)
    if book is None:
        return None
    book = lock_row(db, book)
    if not book.opening_due:
        return None
    result = open_book(db, book, actor_user_id=None)
    book.opening_due = False
    audit.log(
        db, action="finance.opening_backfilled", tenant_id=book.tenant_id, entity_type="finance_book",
        entity_id=book.id, details=result.details(), commit=False,
    )
    db.flush()
    return result


def run_backfill_job(db: Session) -> dict[str, int]:
    """Einmal-Job: Bestand eröffnen (je Buch eine Transaktion). Ohne markierte Bücher ein leerer Lauf."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope

    stats = {"books": 0, "receivables": 0, "payables": 0, "failed": 0}
    books = [(row.id, row.tenant_id) for row in db.execute(
        select(FinanceBook.id, FinanceBook.tenant_id).where(FinanceBook.opening_due.is_(True)).order_by(FinanceBook.id)
    )]
    db.rollback()
    for book_id, tenant_id in books:
        try:
            with tenant_scope(db, tenant_id):
                result = backfill_book(db, book_id)
                db.commit()
            if result is None:
                continue
        except Exception as exc:  # noqa: BLE001 - nächstes Buch; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            continue
        stats["books"] += 1
        stats["receivables"] += result.receivables
        stats["payables"] += result.payables
    if stats["failed"]:
        raise OpeningBackfillError(f"Eröffnung offener Posten: {stats['failed']} Buch/Bücher widersprüchlich - nichts gebucht")
    return stats
