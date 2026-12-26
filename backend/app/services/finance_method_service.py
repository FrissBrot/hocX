"""Methode eines Finanzbuchs umstellen: Kassenbuch -> doppelte Buchhaltung (1.19 Finanz-Reste C3, Mockup Nr. 91).

* ``preview``: zeigt **genau** die Eröffnungsbuchungen, die die Umstellung schreiben würde. Dafür läuft die echte
  Umstellung (``accounting_service.switch_book_to_double``: Vorlage, Geldkonten, offene Posten über
  ``finance_open_items.open_book`` mit den Regeln aus 1.19 - nur der offene Teil, Eröffnungsdatum
  ``fiscal_year_service.opening_date`` mit Jahressperre und «MWST abgerechnet bis», MWST-Datum der
  Lieferantenrechnung) in einem SAVEPOINT, die erzeugten Buchungen werden gelesen und der SAVEPOINT verworfen. So
  können Vorschau und Umstellung nie auseinanderlaufen (keine zweite Rechenlogik).
* ``switch``: die Umstellung selbst; das Standard-Buch läuft wie bisher über den Organisationsschalter
  (``accounting_service.update_settings``), weitere Bücher nur bei eingeschalteter Buchhaltung.

Der Rückweg doppelt -> Kassenbuch ist nicht Teil davon (abgeschlossene Jahre bleiben in ihrer Methode, nichts wird
nachträglich umgebucht; das Ausschalten der Organisation ändert wie bisher keine Daten).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import accounting_switch
from app.documents.locking import lock_row
from app.models.entities import FinanceBook, Invoice, LedgerAccount, LedgerEntry, LedgerLine
from app.models.supplier_invoice_entities import SupplierInvoice
from app.services import accounting_service
from app.services.ledger_service import LedgerError


class MethodSwitchError(ValueError):
    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class PreviewLine:
    account_number: str | None
    account_name: str
    debit_rappen: int
    credit_rappen: int
    currency: str


@dataclass
class PreviewEntry:
    entry_date: date
    description: str
    kind: str  # receivable | payable
    document_number: str | None
    lines: list[PreviewLine] = field(default_factory=list)


@dataclass
class SwitchPreview:
    book_id: uuid.UUID
    chart: str
    accounts_added: int
    receivables: int
    receivables_rappen: int
    payables: int
    payables_rappen: int
    skipped: list[str]
    entries: list[PreviewEntry]


def _check(db: Session, book: FinanceBook) -> None:
    if book.is_archived:
        raise MethodSwitchError("Ein archiviertes Buch kann nicht umgestellt werden.", code="book_archived")
    if book.method == "double" and not book.opening_due:
        raise MethodSwitchError("Das Buch führt schon die doppelte Buchhaltung.", code="already_double")
    if not book.is_default and not accounting_switch.switch_on(db, book.tenant_id):
        raise MethodSwitchError("Die Buchhaltung der Organisation ist ausgeschaltet.", code="accounting_disabled")


def _resolve_chart(db: Session, book: FinanceBook, chart: str | None) -> str | None:
    """Kontenrahmen wie ``accounting_service.update_settings``: gewählt, sonst der des Buchs, beim Standard-Buch sonst der
    der Organisation - damit Vorschau und Umstellung nie verschieden auflösen."""
    if chart:
        return chart
    if book.chart:
        return book.chart
    if book.is_default:
        settings = accounting_service.get_settings(db, book.tenant_id)
        return settings.accounting_chart if settings else None
    return None


def _candidates(db: Session, book: FinanceBook) -> tuple[list[int], list[int]]:
    """Rechnungen ohne Debitoren-/Kreditoren-Buchung vor der Umstellung (danach zeigt ihr Verweis die neue Buchung)."""
    invoices = list(db.scalars(select(Invoice.id).where(
        Invoice.tenant_id == book.tenant_id, Invoice.book_id == book.id,
        Invoice.ledger_entry_id.is_(None), Invoice.opening_entry_id.is_(None),
    )))
    suppliers = list(db.scalars(select(SupplierInvoice.id).where(
        SupplierInvoice.tenant_id == book.tenant_id, SupplierInvoice.book_id == book.id,
        SupplierInvoice.ledger_entry_id.is_(None), SupplierInvoice.opening_entry_id.is_(None),
    )))
    return invoices, suppliers


def _entries(db: Session, book: FinanceBook, invoice_ids: list[int], supplier_ids: list[int]) -> list[PreviewEntry]:
    refs: list[tuple[int, str, str | None]] = []
    if invoice_ids:
        for number, entry, opening in db.execute(select(Invoice.number, Invoice.ledger_entry_id, Invoice.opening_entry_id)
                                                 .where(Invoice.id.in_(invoice_ids))):
            if entry or opening:
                refs.append((entry or opening, "receivable", number))
    if supplier_ids:
        for number, entry, opening in db.execute(select(SupplierInvoice.number, SupplierInvoice.ledger_entry_id,
                                                        SupplierInvoice.opening_entry_id).where(SupplierInvoice.id.in_(supplier_ids))):
            if entry or opening:
                refs.append((entry or opening, "payable", number))
    out: list[PreviewEntry] = []
    for entry_id, kind, number in refs:
        entry = db.get(LedgerEntry, entry_id)
        if entry is None or entry.book_id != book.id:
            continue
        item = PreviewEntry(entry_date=entry.entry_date, description=entry.description, kind=kind, document_number=number)
        for line, account in db.execute(
            select(LedgerLine, LedgerAccount).join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
            .where(LedgerLine.entry_id == entry.id).order_by(LedgerLine.id)
        ):
            item.lines.append(PreviewLine(account.number, account.name, int(line.debit_rappen), int(line.credit_rappen), line.currency))
        out.append(item)
    out.sort(key=lambda e: (e.entry_date, e.kind, e.document_number or ""))
    return out


def preview(db: Session, book: FinanceBook, *, chart: str | None, actor_user_id: int | None) -> SwitchPreview:
    """Eröffnungsbuchungen der Umstellung zeigen, ohne etwas zu speichern (SAVEPOINT, danach verworfen)."""
    _check(db, book)
    chart = _resolve_chart(db, book, chart)
    book_public_id, book_pk = book.public_id, book.id
    savepoint = db.begin_nested()
    try:
        invoice_ids, supplier_ids = _candidates(db, book)
        before = set(db.scalars(select(LedgerEntry.id).where(LedgerEntry.book_id == book_pk)))
        try:
            result = accounting_service.switch_book_to_double(
                db, book, chart=chart, money_numbers=None, actor_user_id=actor_user_id,
            )
        except LedgerError as exc:
            raise MethodSwitchError(str(exc), code=exc.code) from exc
        opened = result.opened or {}
        entries = _entries(db, book, invoice_ids, supplier_ids)
        # Robustheit: jede neue Buchung des Buchs muss einer Rechnung zugeordnet sein, sonst fehlte sie in der Vorschau
        created = set(db.scalars(select(LedgerEntry.id).where(LedgerEntry.book_id == book_pk))) - before
        if len(created) != len(entries):
            raise MethodSwitchError("Die Vorschau ist unvollständig.", code="preview_incomplete")
        data = SwitchPreview(
            book_id=book_public_id, chart=str(book.chart), accounts_added=result.added,
            receivables=int(opened.get("receivables", 0)), receivables_rappen=int(opened.get("receivables_rappen", 0)),
            payables=int(opened.get("payables", 0)), payables_rappen=int(opened.get("payables_rappen", 0)),
            skipped=list(opened.get("skipped", [])), entries=entries,
        )
    finally:
        savepoint.rollback()
    db.expire_all()
    db.get(FinanceBook, book_pk)
    return data


def switch(db: Session, book: FinanceBook, *, chart: str | None, actor_user_id: int) -> accounting_service.EnableResult:
    """Buch umstellen. Das Standard-Buch schaltet dabei die Buchhaltung der Organisation ein (wie bisher). Die Zeile des
    Buchs wird gesperrt: eine zweite, gleichzeitige Umstellung sieht danach «schon doppelt» (409)."""
    book = lock_row(db, book)
    _check(db, book)
    chart = _resolve_chart(db, book, chart)
    try:
        if book.is_default:
            _settings, result = accounting_service.update_settings(
                db, book.tenant_id, book.id, actor_user_id=actor_user_id, enabled=True, chart=chart, money_numbers=None,
            )
            return result
        return accounting_service.switch_book_to_double(db, book, chart=chart, money_numbers=None,
                                                        actor_user_id=actor_user_id)
    except LedgerError as exc:
        raise MethodSwitchError(str(exc), code=exc.code) from exc
