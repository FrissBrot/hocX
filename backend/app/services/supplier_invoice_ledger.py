"""Hauptbuch-Stand einer Lieferantenrechnung (1.19, Finanz-Altfehler): Soll-Stand, Ist-Stand, Eröffnung.

Gegenstück zu ``invoice_ledger`` für Kreditoren. Eine im Kassenbuch erfasste Lieferantenrechnung hat keine
Erfassungsbuchung; nach der Umstellung des Buchs auf doppelt blieb sie im Kassenbuch-Weg, die offene Schuld fehlte in
den Kreditoren. Soll-Stand (wie eine von Anfang an doppisch erfasste Rechnung, Soll − Haben je Konto + Termin + Projekt):

* Kreditoren = −offen (Total − Zahlungen − Minderungen); storniert: 0,
* Aufwand je Zeile = Netto − Minderungsanteil (``supplier_invoice_math.settlement_target`` aller geltenden Minderungen),
  Vorsteuer = Steuer − Minderungsanteil.

Ist-Stand: Zeilen von Erfassung, Eröffnung, Storno und der Buchungen der Zahlungszeilen (Minderung, Wiedereröffnung)
plus die Kassenbuch-Buchungen aller Zahlungszeilen (``transaction_ids``, immer vollständig). Der Ausgleich ist die
Eröffnung (nur der offene Teil, ``opening_entry_id``); danach läuft die Rechnung wie eine erfasste (``is_double``).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import FinanceBook, FinanceTransaction, LedgerAccount, LedgerLine
from app.models.supplier_invoice_entities import SupplierInvoice, SupplierInvoiceLine, SupplierInvoicePayment
from app.services.invoice_ledger import Key, LedgerSyncError, _add

OPENING_TEXT = "Eröffnung Lieferantenrechnung {number}"  # fester Text: Migration 2190 verknüpft darüber neu
REOPEN_TEXT = "Wiedereröffnung Lieferantenrechnung {number}"
CANCEL_TEXT = "Storno Lieferantenrechnung {number}"


def _rappen(amount) -> int:
    return int((Decimal(amount) * 100).to_integral_value())


def payables_id(db: Session, book_id: int) -> int | None:
    return db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "payables"))


def is_double(invoice: SupplierInvoice) -> bool:
    """Kreditoren-Weg: Erfassungs- oder Eröffnungsbuchung vorhanden (massgebend, nicht die heutige Methode des Buchs)."""
    return invoice.ledger_entry_id is not None or invoice.opening_entry_id is not None


def _lines(db: Session, invoice: SupplierInvoice) -> list[SupplierInvoiceLine]:
    return list(db.scalars(select(SupplierInvoiceLine).where(SupplierInvoiceLine.invoice_id == invoice.id)
                           .order_by(SupplierInvoiceLine.position)))


def _rows(db: Session, invoice: SupplierInvoice) -> list[SupplierInvoicePayment]:
    return list(db.scalars(select(SupplierInvoicePayment).where(SupplierInvoicePayment.invoice_id == invoice.id)
                           .order_by(SupplierInvoicePayment.id)))


def target_state(db: Session, invoice: SupplierInvoice, *, money: int | None = None, reduced: int | None = None,
                 cancelled: bool | None = None) -> dict[Key, int]:
    """Soll-Stand; ``money``/``reduced``/``cancelled`` überschreiben den gespeicherten Stand (Vorgang vor dem Speichern)."""
    from app.services import supplier_invoice_math as math

    state: dict[Key, int] = {}
    if (invoice.status == "cancelled") if cancelled is None else cancelled:
        return state
    if money is None or reduced is None:
        money_now = reduced_now = 0
        for row in _rows(db, invoice):
            if row.kind == "payment":
                money_now += int(row.amount_rappen)
            else:
                reduced_now += int(row.amount_rappen)
        money = money_now if money is None else money
        reduced = reduced_now if reduced is None else reduced
    lines = _lines(db, invoice)
    nets = [int(line.net_rappen) for line in lines]
    vat = int(invoice.vat_rappen)
    red_parts, red_vat = math.settlement_target(reduced, nets, vat)
    for line, red in zip(lines, red_parts):
        _add(state, (line.expense_account_id, line.event_id, line.project_id), int(line.net_rappen) - red)
    if vat - red_vat:
        _add(state, (invoice.input_vat_account_id, None, None), vat - red_vat)
    pid = payables_id(db, invoice.book_id)
    if pid is not None:
        _add(state, (pid, None, None), -(int(invoice.total_rappen) - money - reduced))
    return state


def current_state(db: Session, invoice: SupplierInvoice, *, extra_tx_ids: tuple[int, ...] = (),
                  extra_entry_ids: tuple[int, ...] = ()) -> dict[Key, int]:
    pid = payables_id(db, invoice.book_id)
    plain = {a for a in (pid, invoice.input_vat_account_id) if a is not None}
    rows = _rows(db, invoice)
    ids = {invoice.ledger_entry_id, invoice.opening_entry_id, invoice.cancel_entry_id, *extra_entry_ids}
    ids |= {row.ledger_entry_id for row in rows}
    ids = {i for i in ids if i is not None}
    state: dict[Key, int] = {}
    if ids:
        for line in db.scalars(select(LedgerLine).where(LedgerLine.entry_id.in_(ids), LedgerLine.tenant_id == invoice.tenant_id)):
            key = (line.ledger_account_id, line.event_id, line.project_id)
            _add(state, (key[0], None, None) if key[0] in plain else key, int(line.debit_rappen) - int(line.credit_rappen))
    tx_ids = set(extra_tx_ids)
    for row in rows:
        tx_ids |= set(row.transaction_ids or [])
    if tx_ids:
        found = list(db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(tx_ids))))
        if len(found) != len(tx_ids):
            raise LedgerSyncError("Buchung einer Zahlung fehlt.", code="payment_transaction_missing")
        for tx in found:
            key = (tx.category_id, tx.event_id, tx.project_id)
            # Ausgabe = negativer Betrag: Geldkonto Haben, Gegenkonto (Kategorie) Soll
            _add(state, (key[0], None, None) if key[0] in plain else key, -_rappen(tx.amount))
    return state


def delta(db: Session, invoice: SupplierInvoice, *, money: int | None = None, reduced: int | None = None,
          cancelled: bool | None = None, extra_tx_ids: tuple[int, ...] = ()) -> dict[Key, int]:
    out = dict(target_state(db, invoice, money=money, reduced=reduced, cancelled=cancelled))
    for key, value in current_state(db, invoice, extra_tx_ids=extra_tx_ids).items():
        _add(out, key, -value)
    if sum(out.values()) != 0:
        raise LedgerSyncError("Ausgleich der Lieferantenrechnung geht nicht auf.")
    return out


def book_delta(db: Session, invoice: SupplierInvoice, diff: dict[Key, int], *, entry_date: date, description: str,
               actor_user_id: int | None) -> int | None:
    from app.services import journal_service
    from app.services.journal_service import _ResolvedLine

    if not diff:
        return None
    resolved: list[_ResolvedLine] = []
    for (account_id, event_id, project_id), value in sorted(diff.items(), key=lambda kv: (kv[1] < 0, kv[0][0])):
        account = db.get(LedgerAccount, account_id) if account_id is not None else None
        if account is None or account.book_id != invoice.book_id or account.tenant_id != invoice.tenant_id:
            raise LedgerSyncError("Konto der Lieferantenrechnung fehlt.", code="account_missing")
        resolved.append(_ResolvedLine(
            account=account, debit_rappen=max(value, 0), credit_rappen=max(-value, 0), currency=invoice.currency, text=None,
            event_internal_id=event_id, project_internal_id=project_id,
        ))
    entry = journal_service._write_entry(
        db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id or None, entry_date=entry_date,
        description=description[:200], source="invoice", resolved=resolved,
    )
    return entry.id


def open_invoice(db: Session, invoice: SupplierInvoice, *, actor_user_id: int | None,
                 switch_date: date | None = None) -> int | None:
    """Erfasste Lieferantenrechnung im doppischen Buch als Kreditor eröffnen (idempotent). Ohne Zahlung/Minderung die
    normale Erfassungsbuchung (``ledger_entry_id``), sonst der Ausgleich auf den Soll-Stand (``opening_entry_id``). Ganz
    bezahlt oder storniert: nichts (nichts offen). Datum: ``fiscal_year_service.opening_date`` (Rechnungsdatum, solange
    Geschäftsjahr und MWST-Periode offen sind, sonst der Umstelltag ``switch_date``, Standard heute)."""
    from app.services import fiscal_year_service

    if invoice.status in ("draft", "cancelled", "paid") or is_double(invoice):
        return None
    if db.scalar(select(FinanceBook.method).where(FinanceBook.id == invoice.book_id)) != "double":
        return None
    if payables_id(db, invoice.book_id) is None:
        return None
    on = fiscal_year_service.opening_date(db, invoice.tenant_id, invoice.book_id, invoice.vat_date or invoice.invoice_date,
                                          switch_date)
    if not _rows(db, invoice):
        entry = _book_capture_on(db, invoice, actor_user_id=actor_user_id, entry_date=on)
        invoice.ledger_entry_id = entry
        db.flush()
        return entry
    diff = delta(db, invoice)
    entry_id = book_delta(db, invoice, diff, entry_date=on, description=OPENING_TEXT.format(number=invoice.number),
                          actor_user_id=actor_user_id)
    if entry_id is not None:
        invoice.opening_entry_id = entry_id
        db.flush()
    return entry_id


def _book_capture_on(db: Session, invoice: SupplierInvoice, *, actor_user_id: int | None, entry_date: date) -> int:
    from app.services import journal_service, supplier_invoice_service

    entry = journal_service._write_entry(
        db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id or None, entry_date=entry_date,
        description=f"Lieferantenrechnung {invoice.number}", source="invoice",
        resolved=supplier_invoice_service._capture_lines(db, invoice),
    )
    return entry.id
