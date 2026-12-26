"""Hauptbuch-Stand einer Kundenrechnung (1.19, Finanz-Altfehler): Soll-Stand, Ist-Stand, Ausgleich.

Bis 1.19 bekam eine Rechnung, die im Kassenbuch ausgestellt und erst nach dem Einschalten der Buchhaltung (Buch
``cashbook`` → ``double``) bezahlt, gutgeschrieben oder storniert wurde, nie eine Debitoren-Buchung
(``backfill_open_receivables`` wurde nie aufgerufen). Die Zahlung buchte dann «Bank an Debitoren» ohne Gegenstück, der
Ertrag fehlte.

Die Lösung rechnet **wegunabhängig**: der Soll-Stand einer Rechnung im doppischen Buch ist genau der Stand, den eine von
Anfang an doppisch geführte Rechnung hätte (Rappen-Integer, Schlüssel = Konto + Termin + Projekt, Soll − Haben):

* Debitoren = offener Betrag (Total − Zahlungen − Gutschriften); storniert: 0,
* Ertrag je Konto = −(Netto je Konto − Anteil aller Gutschriften), Steuer und Rundung ebenso (Gutschriften mit
  derselben Formel wie ``invoice_service._book_credit``: ab MWST/Rundung kumuliert, Altbestand je Gutschrift verteilt).
* Ausbuchung als Verlust (1.19 M7, ``source='write_off'``): Steuer und Rundung wie eine Gutschrift (gemeinsamer Zähler
  der Minderungen), Ertrag unverändert, «Debitorenverluste» (mit Termin/Projekt) = Nettoanteil + ausgebuchte Gebühren.
* Mahngebühren (1.19 M2): «Mahngebühren» = −(belastet − erlassen), Debitoren zusätzlich + (belastet − erlassen − mit
  Zahlungen getilgt); storniert: 0. Der Ist-Stand liest die Gebührenbuchungen (``invoice_fee.ledger_entry_id``) und die
  Gebühren-Einnahmen des Kassenbuchs aus ``booking_ids``.

Der Ist-Stand liest die gebuchten Zeilen (Ausstellung, Eröffnung, Gutschriften, Wiedereröffnungen, Storno) und die
Kassenbuch-Buchungen aller Zahlungen (``invoice_payment.booking_ids``; Altbestand ohne vollständige Zuordnung wird so
nachgerechnet, wie ``_book_payment`` damals gebucht hat). Der **Ausgleich** (Soll − Ist) ist bei einer korrekt geführten
Rechnung leer; nach der Umstellung ist er genau die Eröffnung des offenen Teils. Summe des Ausgleichs = 0, sonst stimmt
etwas mit den Rohdaten nicht (``LedgerSyncError``, es wird nichts gebucht).

Benutzt von ``invoice_service`` (Eröffnen vor jeder Änderung im doppischen Buch, Wiedereröffnen nach «Rückgängig»),
``finance_open_items`` (Umstellung und Einmal-Job) und dem Prüflauf ``finance_receivables_consistency``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import (
    FinanceBook,
    FinanceTransaction,
    Invoice,
    InvoiceFee,
    InvoiceLine,
    InvoicePayment,
    LedgerAccount,
    LedgerLine,
)

Key = tuple[int, int | None, int | None]  # (Hauptbuchkonto, Termin, Projekt)

OPENING_TEXT = "Eröffnung Rechnung {number}"  # fester Text: Migration 2190 verknüpft darüber neu
REOPEN_TEXT = "Wiedereröffnung Rechnung {number}"
CANCEL_TEXT = "Storno Rechnung {number}"
OPEN_STATUSES = ("issued", "partially_paid")


class LedgerSyncError(ValueError):
    """Rohdaten widersprüchlich (Ausgleich ≠ 0 bzw. Zahlung nicht zuordenbar): nichts buchen, Prüflauf meldet."""

    def __init__(self, message: str, *, code: str = "ledger_inconsistent") -> None:
        super().__init__(message)
        self.code = code


def _rappen(amount) -> int:
    return int((Decimal(amount) * 100).to_integral_value())


REDUCTION_SOURCES = ("credit", "write_off")  # wie invoice_service.REDUCTION_SOURCES (Minderungen ohne Geldfluss)


def bad_debt_id(db: Session, book_id: int) -> int | None:
    return db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "bad_debt"))


def receivables_id(db: Session, book_id: int) -> int | None:
    return db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "receivables"))


def _add(state: dict[Key, int], key: Key, value: int) -> None:
    if value:
        state[key] = state.get(key, 0) + value
        if not state[key]:
            del state[key]


def _norm(key: Key, plain: set[int]) -> Key:
    """Bilanz-/Steuerkonten ohne Kostenstelle vergleichen (Zahlungen tragen Termin/Projekt auch auf Debitoren)."""
    return (key[0], None, None) if key[0] in plain else key


def lines_of(db: Session, invoice: Invoice) -> list[InvoiceLine]:
    return list(db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == invoice.id).order_by(InvoiceLine.position)))


def fees_of(db: Session, invoice: Invoice) -> list[InvoiceFee]:
    return list(db.scalars(select(InvoiceFee).where(InvoiceFee.invoice_id == invoice.id).order_by(InvoiceFee.id)))


def rows_of(db: Session, invoice: Invoice) -> list[InvoicePayment]:
    return list(db.scalars(select(InvoicePayment).where(InvoicePayment.invoice_id == invoice.id).order_by(InvoicePayment.id)))


def _weights(lines: list[InvoiceLine]) -> tuple[list[int], list[int]]:
    from app.services import invoice_vat_service

    order, by_income = invoice_vat_service.net_by_income(lines)
    return order, [by_income[a] for a in order]


def credit_split(invoice: Invoice, weights: list[int], amount: int, before: int) -> tuple[list[int], int, int]:
    """Anteil einer Gutschrift an Ertrag je Konto, Steuer und Rundung - dieselbe Formel wie ``_book_credit``."""
    from app.services import invoice_math

    if invoice.vat_number is not None or invoice.payable_rounding_rappen is not None:
        return invoice_math.split_settlement(
            amount, weights, int(invoice.vat_rappen or 0), int(invoice.payable_rounding_rappen or 0), settled_before_rappen=before
        )
    return invoice_math.allocate_rappen(amount, weights), 0, 0


def target_state(db: Session, invoice: Invoice, rows: list[InvoicePayment] | None = None,
                 lines: list[InvoiceLine] | None = None) -> dict[Key, int]:
    """Soll-Stand im doppischen Buch (Soll − Haben je Schlüssel, ohne Nullen)."""
    state: dict[Key, int] = {}
    if invoice.status in ("draft", "cancelled"):
        return state
    rows = rows_of(db, invoice) if rows is None else rows
    lines = lines_of(db, invoice) if lines is None else lines
    order, weights = _weights(lines)
    income = dict(zip(order, weights))
    vat = int(invoice.vat_rappen or 0)
    rounding = int(invoice.payable_rounding_rappen or 0)
    before = 0
    bad_debt = 0
    for row in rows:
        if row.source not in REDUCTION_SOURCES:
            continue
        parts, vat_part, rnd_part = credit_split(invoice, weights, int(row.amount_rappen), before)
        if row.source == "credit":
            for account, part in zip(order, parts):
                income[account] -= part
        else:
            # Ausbuchung (1.19 M7): Ertrag bleibt, Nettoanteil und Gebühren gehen auf «Debitorenverluste»
            bad_debt += sum(parts) + int(row.fee_rappen or 0)
        vat -= vat_part
        rounding -= rnd_part
        before += int(row.amount_rappen)
    if bad_debt:
        bad_id = bad_debt_id(db, invoice.book_id)
        if bad_id is None:
            raise LedgerSyncError("Konto Debitorenverluste fehlt.", code="account_missing")
        _add(state, (bad_id, invoice.event_id, invoice.project_id), bad_debt)
    for account, amount in income.items():
        _add(state, (account, invoice.event_id, invoice.project_id), -amount)
    if vat:
        _add(state, (invoice.vat_account_id, None, None), -vat)
    if rounding:
        _add(state, (invoice.rounding_account_id, None, None), -rounding)
    rid = receivables_id(db, invoice.book_id)
    settled = sum(int(row.amount_rappen) for row in rows)
    fees_net = 0
    for fee in fees_of(db, invoice):
        _add(state, (fee.ledger_account_id, None, None), -int(fee.amount_rappen))
        fees_net += int(fee.amount_rappen)
    fees_paid = sum(int(row.fee_rappen or 0) for row in rows)
    if rid is not None:
        _add(state, (rid, None, None), int(invoice.total_rappen) - settled + fees_net - fees_paid)
    return state


def _cashbook_style(db: Session, row: InvoicePayment, by_id: dict[int, InvoicePayment], rid: int | None) -> bool | None:
    """Wurde die Zahlung (bzw. die Zahlung einer Rückbuchung) ins Kassenbuch-Ertrag gebucht (True), doppisch auf Debitoren
    (False) oder ist das nicht mehr feststellbar (None)?"""
    original = by_id.get(row.reversed_payment_id, row) if row.reversed_payment_id is not None else row
    if original.booked_split is not None:
        return True
    tx_id = original.finance_transaction_id or ((original.booking_ids or [None])[0])
    tx = db.get(FinanceTransaction, tx_id) if tx_id is not None else None
    if tx is None:
        return None
    return tx.category_id != rid


def _replayed(invoice: Invoice, order: list[int], weights: list[int], row: InvoicePayment, running: int,
              by_split: dict[int, tuple[list[int], int, int]]) -> tuple[list[int], int, int]:
    """Aufteilung einer Kassenbuch-Zahlung ohne vollständige Buchungsliste, so wie ``_book_payment`` sie gebucht hat."""
    from app.services import invoice_math

    if row.booked_split is not None:
        income = {int(i["account_id"]): int(i["rappen"]) for i in row.booked_split.get("income") or []}
        return [income.get(a, 0) for a in order], int(row.booked_split.get("vat_rappen") or 0), int(row.booked_split.get("rounding_rappen") or 0)
    if row.reversed_payment_id is not None and row.reversed_payment_id in by_split:
        parts, vat, rnd = by_split[row.reversed_payment_id]
        return [-p for p in parts], -vat, -rnd
    amount = int(row.amount_rappen)
    if invoice.payable_rounding_rappen is not None:
        return invoice_math.split_settlement(amount, weights, int(invoice.vat_rappen or 0), int(invoice.payable_rounding_rappen),
                                             settled_before_rappen=running)
    if invoice.vat_number is not None:
        parts, vat = invoice_math.split_with_vat(amount, weights, int(invoice.vat_rappen or 0), settled_before_rappen=running)
        return parts, vat, 0
    return invoice_math.allocate_rappen(amount, weights), 0, 0


def entry_ids(invoice: Invoice, rows: list[InvoicePayment], fees: list[InvoiceFee] | None = None) -> set[int]:
    ids = {invoice.ledger_entry_id, invoice.opening_entry_id, invoice.cancel_entry_id}
    ids |= {row.ledger_entry_id for row in rows}
    ids |= {fee.ledger_entry_id for fee in (fees or [])}
    return {i for i in ids if i is not None}


def current_state(db: Session, invoice: Invoice, rows: list[InvoicePayment] | None = None,
                  lines: list[InvoiceLine] | None = None, *, extra_tx_ids: tuple[int, ...] = ()) -> dict[Key, int]:
    """Ist-Stand aus Rohdaten: Zeilen der Buchungen der Rechnung + Kassenbuch-Buchungen ihrer Zahlungen."""
    rows = rows_of(db, invoice) if rows is None else rows
    lines = lines_of(db, invoice) if lines is None else lines
    rid = receivables_id(db, invoice.book_id)
    fees = fees_of(db, invoice)
    plain = {a for a in (rid, invoice.vat_account_id, invoice.rounding_account_id) if a is not None}
    plain |= {fee.ledger_account_id for fee in fees}
    state: dict[Key, int] = {}
    ids = entry_ids(invoice, rows, fees)
    if ids:
        for line in db.scalars(select(LedgerLine).where(LedgerLine.entry_id.in_(ids), LedgerLine.tenant_id == invoice.tenant_id)):
            _add(state, _norm((line.ledger_account_id, line.event_id, line.project_id), plain),
                 int(line.debit_rappen) - int(line.credit_rappen))
    order, weights = _weights(lines)
    by_id = {row.id: row for row in rows}
    by_split: dict[int, tuple[list[int], int, int]] = {}
    tx_ids: list[int] = list(extra_tx_ids)
    running = 0
    for row in rows:
        if row.source in REDUCTION_SOURCES:
            continue
        if row.booking_ids is not None:
            tx_ids += list(row.booking_ids)
        else:
            style = _cashbook_style(db, row, by_id, rid)
            if style is None:
                raise LedgerSyncError(f"Zahlung {row.id} nicht zuordenbar.", code="payment_unresolved")
            if style:
                parts, vat, rnd = _replayed(invoice, order, weights, row, running, by_split)
                by_split[row.id] = (parts, vat, rnd)
                for account, part in zip(order, parts):
                    _add(state, (account, invoice.event_id, invoice.project_id), -part)
                if vat:
                    _add(state, (invoice.vat_account_id, None, None), -vat)
                if rnd:
                    _add(state, (invoice.rounding_account_id, None, None), -rnd)
            elif rid is not None:
                _add(state, (rid, None, None), -int(row.amount_rappen))
        running += int(row.amount_rappen)
    if tx_ids:
        found = list(db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(set(tx_ids)))))
        if len(found) != len(set(tx_ids)):
            raise LedgerSyncError("Buchung einer Zahlung fehlt.", code="payment_transaction_missing")
        for tx in found:
            # Einnahme = Geldkonto Soll, Gegenkonto (Kategorie) Haben
            _add(state, _norm((tx.category_id, tx.event_id, tx.project_id), plain), -_rappen(tx.amount))
    return state


def delta(db: Session, invoice: Invoice, *, extra_tx_ids: tuple[int, ...] = ()) -> dict[Key, int]:
    rows = rows_of(db, invoice)
    lines = lines_of(db, invoice)
    target = target_state(db, invoice, rows, lines)
    current = current_state(db, invoice, rows, lines, extra_tx_ids=extra_tx_ids)
    out: dict[Key, int] = dict(target)
    for key, value in current.items():
        _add(out, key, -value)
    if sum(out.values()) != 0:
        raise LedgerSyncError("Ausgleich der Rechnung geht nicht auf.")
    return out


def has_booking(invoice: Invoice) -> bool:
    return invoice.ledger_entry_id is not None or invoice.opening_entry_id is not None


def book_delta(db: Session, invoice: Invoice, *, entry_date: date, description: str, actor_user_id: int | None,
               as_opening: bool) -> int | None:
    """Ausgleich (Soll − Ist) als eine Journalbuchung (Quelle ``invoice``, keine Geldkonto-Zeile). ``as_opening``: hat die
    Rechnung noch keine Ausstellungs-/Eröffnungsbuchung, wird diese Buchung ihre Eröffnung. Gibt die Buchungs-ID zurück."""
    from app.services import journal_service
    from app.services.journal_service import _ResolvedLine

    diff = delta(db, invoice)
    if not diff:
        return None
    resolved: list[_ResolvedLine] = []
    for (account_id, event_id, project_id), value in sorted(diff.items(), key=lambda kv: (kv[1] < 0, kv[0][0])):
        account = db.get(LedgerAccount, account_id)
        if account is None or account.book_id != invoice.book_id or account.tenant_id != invoice.tenant_id:
            raise LedgerSyncError("Konto der Rechnung fehlt.", code="account_missing")
        resolved.append(_ResolvedLine(
            account=account, debit_rappen=max(value, 0), credit_rappen=max(-value, 0), currency=invoice.currency, text=None,
            event_internal_id=event_id, project_internal_id=project_id,
        ))
    entry = journal_service._write_entry(
        db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id or None, entry_date=entry_date,
        description=description, source="invoice", resolved=resolved,
    )
    if as_opening and not has_booking(invoice):
        invoice.opening_entry_id = entry.id
    db.flush()
    return entry.id


def is_double(db: Session, invoice: Invoice) -> bool:
    return db.scalar(select(FinanceBook.method).where(FinanceBook.id == invoice.book_id)) == "double"


def open_invoice(db: Session, invoice: Invoice, *, actor_user_id: int | None, switch_date: date | None = None) -> int | None:
    """Rechnung im doppischen Buch eröffnen, falls sie noch keine Debitoren-Buchung hat (idempotent).

    Ohne Zahlungen/Gutschriften: die normale Ausstellungsbuchung «Debitoren an Ertrag» (``ledger_entry_id``). Sonst der
    Ausgleich auf den Soll-Stand (nur der offene Teil, ``opening_entry_id``). Eine im Kassenbuch schon ganz beglichene
    Rechnung bleibt unberührt (nichts offen). Datum: ``fiscal_year_service.opening_date`` (Rechnungsdatum, solange
    Geschäftsjahr und MWST-Periode offen sind, sonst der Umstelltag ``switch_date``, Standard heute)."""
    from app.services import fiscal_year_service, invoice_service

    if invoice.status in ("draft", "cancelled") or has_booking(invoice) or not is_double(db, invoice):
        return None
    on = fiscal_year_service.opening_date(db, invoice.tenant_id, invoice.book_id, invoice.issue_date, switch_date)
    rows = rows_of(db, invoice)
    if not rows and not fees_of(db, invoice):
        invoice_service._book_issue(db, invoice, lines_of(db, invoice), actor_user_id=actor_user_id, entry_date=on)
        db.flush()
        return invoice.ledger_entry_id
    rid = receivables_id(db, invoice.book_id)
    diff = delta(db, invoice)
    if not diff.get((rid, None, None)):
        return None
    return book_delta(db, invoice, entry_date=on, description=OPENING_TEXT.format(number=invoice.number),
                      actor_user_id=actor_user_id, as_opening=True)


def receivable(state: dict[Key, int], rid: int | None) -> int:
    return state.get((rid, None, None), 0) if rid is not None else 0
