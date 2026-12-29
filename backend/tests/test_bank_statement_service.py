"""Bankabgleich-Dienst (F6): Import inkl. Doppelimport/Überlappung, Vollautomatik nur exact,
Bestätigen, Rückgängig (Rechnung UND Saldo wiederhergestellt) - mit unabhängiger Nachrechnung.

Qualitätsregel Finanzen 2/3: Invarianten direkt auf den Rohbuchungen nachgerechnet, konkrete Rappen.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.swiss_date import swiss_today
from app.models.entities import (
    BankStatementImport,
    BankStatementLine,
    FinanceTransaction,
    Invoice,
    InvoicePayment,
    LedgerAccount,
    LedgerLine,
)
from app.services import bank_statement_service as svc
from app.services import fiscal_year_service, finance_book_service, invoice_service, ledger_service
from tests.bank_setup import income_pid, make_open_invoice, setup_book
from tests.camt_fixtures import Entry, Tx, build_camt053

pytestmark = pytest.mark.serial


# Buchungsdatum in der jüngeren Vergangenheit (nicht in der Zukunft), damit das Geschäftsjahr
# abschliessbar ist und die Buchungen in ein offenes Jahr fallen.
_BOOK_DAY = (swiss_today().replace(day=1)).isoformat()


def _camt(*txs: tuple[str, str], booking_date: str | None = None) -> bytes:
    """(amount, reference) je Buchung -> camt.053-Bytes (eine Ntry je Buchung)."""
    booking_date = booking_date or _BOOK_DAY  # erst beim Aufruf (tests/_swiss_day.py)
    return build_camt053([
        Entry(acct_svcr_ref=f"REF-{i}", booking_date=booking_date, value_date=booking_date, txs=[Tx(amount=a, reference=r)])
        for i, (a, r) in enumerate(txs)
    ])


def _money_balance(db, finance_account_id: int) -> int:
    la = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == finance_account_id))
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0)).where(LedgerLine.ledger_account_id == la)
    ) or 0)


def _lines(db, record):
    return list(db.scalars(select(BankStatementLine).where(BankStatementLine.import_id == record.id).order_by(BankStatementLine.id)))


def test_import_matches_open_invoice(db):
    tenant, bank, book, admin = setup_book(db, "Imp A")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                               data=_camt(("49.95", inv.reference)), has_invoicing=True)
    db.flush()
    lines = _lines(db, rec)
    assert rec.line_count == 1 and len(lines) == 1
    assert lines[0].status == "suggested"
    assert lines[0].suggestion["confidence"] == "exact"
    assert svc.bucket_counts(db, rec)["clear"] == 1


def test_duplicate_import_rejected(db):
    tenant, bank, book, admin = setup_book(db, "Imp B")
    inv = make_open_invoice(db, book, admin)
    data = _camt(("49.95", inv.reference))
    svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=data, has_invoicing=True)
    db.flush()
    with pytest.raises(svc.BankStatementError) as exc:
        svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=data, has_invoicing=True)
    assert exc.value.code == "duplicate_import"


def test_overlapping_statements_skip_known_lines(db):
    tenant, bank, book, admin = setup_book(db, "Imp C")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    inv2 = make_open_invoice(db, book, admin, amount_rappen=6000, name="Zweite")
    # Erster Auszug: eine Buchung (AcctSvcrRef REF-0).
    first = build_camt053([Entry(acct_svcr_ref="SVCR-1", txs=[Tx(amount="49.95", reference=inv.reference)])])
    rec1 = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=first, has_invoicing=True)
    db.flush()
    assert rec1.line_count == 1
    # Zweiter Auszug: dieselbe Buchung (gleiche AcctSvcrRef) plus eine neue -> nur die neue zählt.
    second = build_camt053([
        Entry(acct_svcr_ref="SVCR-1", txs=[Tx(amount="49.95", reference=inv.reference)]),
        Entry(acct_svcr_ref="SVCR-2", txs=[Tx(amount="60.00", reference=inv2.reference)]),
    ])
    rec2 = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=second, has_invoicing=True)
    db.flush()
    assert rec2.line_count == 1  # überlappende Zeile übersprungen
    total_lines = db.scalar(select(func.count()).select_from(BankStatementLine).where(BankStatementLine.finance_account_id == bank.id))
    assert total_lines == 2


def test_auto_books_only_exact(db):
    tenant, bank, book, admin = setup_book(db, "Auto A")
    book.bank_match_mode = "auto"
    db.flush()
    exact = make_open_invoice(db, book, admin, amount_rappen=4995, name="Exakt")
    partial = make_open_invoice(db, book, admin, amount_rappen=10000, name="Teil")
    rec = svc.import_statement(
        db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
        data=_camt(("49.95", exact.reference), ("40.00", partial.reference)), has_invoicing=True,
    )
    db.flush()
    db.refresh(rec)
    assert rec.auto_booked_count == 1
    db.refresh(exact); db.refresh(partial)
    assert exact.status == "paid"           # exact automatisch gebucht
    assert partial.status == "issued"       # Teilzahlung NICHT automatisch
    # unabhängige Nachrechnung: Geldkonto trägt genau die 4995 der Auto-Buchung.
    assert _money_balance(db, bank.id) == 4995
    booked = [l for l in _lines(db, rec) if l.status == "booked"]
    assert len(booked) == 1 and booked[0].auto is True


def test_confirm_single_line_books_payment(db):
    tenant, bank, book, admin = setup_book(db, "Conf A")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                               data=_camt(("49.95", inv.reference)), has_invoicing=True)
    db.flush()
    line = _lines(db, rec)[0]
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.flush(); db.refresh(inv); db.refresh(line)
    assert inv.status == "paid"
    assert line.status == "booked" and line.invoice_payment_id is not None
    assert _money_balance(db, bank.id) == 4995


def test_overpayment_confirm_settles_and_books_remainder(db):
    tenant, bank, book, admin = setup_book(db, "Over A")
    inv = make_open_invoice(db, book, admin, amount_rappen=4000)
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                               data=_camt(("50.00", inv.reference)), has_invoicing=True)
    db.flush()
    line = _lines(db, rec)[0]
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.flush(); db.refresh(inv)
    assert inv.status == "paid"
    # Kassenstand = voller Zahlungseingang 5000 (4000 Zahlung + 1000 Überzahlungs-Rest als Einnahme).
    assert _money_balance(db, bank.id) == 5000


def test_undo_restores_invoice_and_balance(db):
    tenant, bank, book, admin = setup_book(db, "Undo A")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                               data=_camt(("49.95", inv.reference)), has_invoicing=True)
    db.flush()
    line = _lines(db, rec)[0]
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.flush(); db.refresh(inv)
    assert inv.status == "paid" and _money_balance(db, bank.id) == 4995

    svc.undo_line(db, line, actor_user_id=admin.user_id, today=swiss_today())
    db.flush(); db.refresh(inv); db.refresh(line)
    assert inv.status == "issued"                       # Rechnung wieder offen
    assert line.status == "suggested" and line.invoice_payment_id is None
    assert line.undone_at is not None
    # Saldo wiederhergestellt: Zahlung + Storno heben sich auf.
    assert _money_balance(db, bank.id) == 0
    settled = db.scalar(select(func.coalesce(func.sum(InvoicePayment.amount_rappen), 0)).where(InvoicePayment.invoice_id == inv.id))
    assert int(settled) == 0


def test_undo_blocked_in_closed_year(db):
    tenant, bank, book, admin = setup_book(db, "Undo B")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                               data=_camt(("49.95", inv.reference)), has_invoicing=True)
    db.flush()
    line = _lines(db, rec)[0]
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.flush()
    from app.models.entities import FiscalYear

    tx = db.get(FinanceTransaction, line.finance_transaction_id)
    # Geschäftsjahr der Buchung anlegen und abschliessen.
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=tx.transaction_date, since=tx.transaction_date)
    db.flush()
    fy = db.scalar(
        select(FiscalYear).where(
            FiscalYear.book_id == book.id, FiscalYear.start_date <= tx.transaction_date, FiscalYear.end_date >= tx.transaction_date
        )
    )
    fiscal_year_service.close_year(db, tenant.id, book.id, fy.public_id, actor_user_id=admin.user_id, today=swiss_today())
    db.flush()
    with pytest.raises(svc.BankStatementError) as exc:
        svc.undo_line(db, line, actor_user_id=admin.user_id, today=swiss_today())
    assert exc.value.code == "year_closed"


def test_overpayment_undo_restores_balance(db):
    # B1-Regression: Überzahlung bucht offenen Betrag + Rest; Rückgängig muss BEIDE stornieren.
    tenant, bank, book, admin = setup_book(db, "OverUndo")
    inv = make_open_invoice(db, book, admin, amount_rappen=4000)
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                               data=_camt(("50.00", inv.reference)), has_invoicing=True)
    db.flush()
    line = _lines(db, rec)[0]
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.flush(); db.refresh(inv)
    assert inv.status == "paid" and _money_balance(db, bank.id) == 5000
    assert len(line.booked_transaction_ids or []) == 2   # Zahlung + Überzahlungs-Rest
    svc.undo_line(db, line, actor_user_id=admin.user_id, today=swiss_today())
    db.flush(); db.refresh(inv)
    assert inv.status == "issued"
    assert _money_balance(db, bank.id) == 0              # Rest-Buchung ebenfalls storniert -> Saldo 0


def test_batch_import_keeps_all_lines(db):
    # B2-Regression: Sammelbuchung (eine Ntry, zwei TxDtls, geteilter AcctSvcrRef) -> zwei Zeilen.
    tenant, bank, book, admin = setup_book(db, "Batch")
    inv1 = make_open_invoice(db, book, admin, amount_rappen=4995, name="Eins")
    inv2 = make_open_invoice(db, book, admin, amount_rappen=6000, name="Zwei")
    data = build_camt053([Entry(acct_svcr_ref="SAMMEL-1", booking_date=_BOOK_DAY, value_date=_BOOK_DAY, txs=[
        Tx(amount="49.95", reference=inv1.reference), Tx(amount="60.00", reference=inv2.reference)])])
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=data, has_invoicing=True)
    db.flush()
    lines = _lines(db, rec)
    assert rec.line_count == 2 and len(lines) == 2        # keine Zeile als «Duplikat» verworfen
    assert all(l.suggestion["confidence"] == "exact" for l in lines)


def test_eur_line_not_booked_against_chf_invoice(db):
    # M2-Regression: EUR-Gutschrift trifft eine CHF-Rechnung nicht als Treffer.
    tenant, bank, book, admin = setup_book(db, "EurGuard")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    data = build_camt053([Entry(acct_svcr_ref="EUR-X", booking_date=_BOOK_DAY, value_date=_BOOK_DAY, txs=[
        Tx(amount="49.95", reference=inv.reference, currency="EUR")])])
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=data, has_invoicing=True)
    db.flush()
    line = _lines(db, rec)[0]
    assert line.currency == "EUR"
    assert line.suggestion["type"] == "simple_booking"    # nie 1:1 gegen die CHF-Rechnung


def test_simple_booking_for_unmatched_debit(db):
    tenant, bank, book, admin = setup_book(db, "Simple A")
    # Belastung mit Bankspesen-Text -> Vorschlag einfache Buchung; bestätigen mit Kategorie.
    data = build_camt053([Entry(acct_svcr_ref="FEE-1", txs=[Tx(amount="2.50", credit=False, remittance="Kontoführungsgebühr")])])
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=data, has_invoicing=True)
    db.flush()
    line = _lines(db, rec)[0]
    assert line.suggestion["type"] == "simple_booking"
    expense = db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "other_expense"))
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True, category_public_id=expense)
    db.flush(); db.refresh(line)
    assert line.status == "booked" and line.finance_transaction_id is not None
    assert _money_balance(db, bank.id) == -250   # Belastung mindert den Kassenstand


def test_booked_ids_exclude_concurrent_foreign_payment(db, monkeypatch):
    """Race B1/M3-Regression: eine gleichzeitige fremde Zahlung auf DEMSELBEN Geldkonto, die im
    Buchungsfenster committet, darf NICHT als «eigene» Buchung eingesammelt werden - sonst würde
    «Rückgängig» fremde Buchungen stornieren. Früher über einen ID-Bereich erfasst (anfällig), jetzt
    über die exakt in diesem Vorgang erzeugten IDs."""
    tenant, bank, book, admin = setup_book(db, "Race A")   # double-Buch
    inv = make_open_invoice(db, book, admin, amount_rappen=4995)
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                               data=_camt(("49.95", inv.reference)), has_invoicing=True)
    db.flush()
    line = _lines(db, rec)[0]

    real_add = invoice_service.add_payment
    foreign: dict[str, int] = {}

    def racing_add(db_, invoice_, **kw):
        payment, tx_ids = real_add(db_, invoice_, **kw)
        # Fremde, gleichzeitig committende Zahlung auf demselben Geldkonto (grössere tx-id, im Fenster).
        tx = FinanceTransaction(
            account_id=bank.id, book_id=book.id, amount=Decimal("10.00"),
            description="Fremde gleichzeitige Zahlung", transaction_date=swiss_today(),
        )
        db_.add(tx)
        db_.flush()
        foreign["id"] = tx.id
        return payment, tx_ids

    monkeypatch.setattr(svc.invoice_service, "add_payment", racing_add)
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.flush(); db.refresh(line)

    ids = set(line.booked_transaction_ids or [])
    assert foreign["id"] not in ids                       # fremde Buchung NICHT eingesammelt
    assert ids == {line.finance_transaction_id}           # genau die eigene Zahlungsbuchung


def test_cashbook_payment_captures_all_split_transactions(db):
    """Fix 2: im Kassenbuch erzeugt eine Zahlung je Ertragskonto der Rechnung eine eigene Buchung.
    ALLE Split-Buchungen müssen in booked_transaction_ids landen (nicht nur die erste), damit
    «Rückgängig» vollständig storniert."""
    tenant, bank, book, admin = setup_book(db, "Split A", method="cashbook")
    inv = invoice_service.create_draft(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH", "email": "pia@example.org"},
        currency="CHF", message=None, event_public_id=None,
        line_inputs=[
            {"description": "Beitrag", "quantity": 1, "unit_rappen": 3000, "income_account_id": income_pid(db, book.id, "member_fees")},
            {"description": "Spende", "quantity": 1, "unit_rappen": 2000, "income_account_id": income_pid(db, book.id, "donations")},
        ],
    )
    issue = swiss_today() - timedelta(days=int(book.payment_terms_days or 30))
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id, issue_date=issue)
    db.flush(); db.refresh(inv)
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                               data=_camt(("50.00", inv.reference)), has_invoicing=True)
    db.flush()
    line = _lines(db, rec)[0]
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.flush(); db.refresh(inv); db.refresh(line)
    assert inv.status == "paid"
    ids = line.booked_transaction_ids or []
    assert len(ids) == 2                                  # beide Split-Buchungen erfasst
    assert line.finance_transaction_id in ids
    txs = [db.get(FinanceTransaction, i) for i in ids]
    assert all(tx is not None and tx.account_id == bank.id and tx.reversal_of_id is None for tx in txs)
    assert sum(int(round(tx.amount * 100)) for tx in txs) == 5000
    assert _money_balance(db, bank.id) == 5000
    # Rückgängig storniert BEIDE Splits -> Saldo 0, Rechnung wieder offen.
    svc.undo_line(db, line, actor_user_id=admin.user_id, today=swiss_today())
    db.flush(); db.refresh(inv)
    assert inv.status == "issued" and _money_balance(db, bank.id) == 0
