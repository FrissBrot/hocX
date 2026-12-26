"""Mehr-Buch-Isolation (FB, 1.18, Migration 1730): beweist genau das, worum es beim Umbau von
je-Mandant auf je-Buch geht — zwei Bücher desselben Vereins laufen unabhängig.

Deckt die von der Finanz-Korrektheits-Review als ungetestet markierten Pfade ab: zweites Buch mit
eigenem Geldkonto + eigenem Spiegel (Salden isoliert), Jahressperre je Buch (ein abgeschlossenes Jahr
in Buch A sperrt Buch B nicht), laufende Buchungsnummer je Buch, Fülltrigger HX003
(finance_transaction.book_id ≠ Buch des Kontos), Buch-Guard HX006 (Standard/abgeschlossene Jahre nicht
löschbar; Methode nicht nach unten bei Bilanzkonto mit Saldo) und der Journal-Geldkonto-Satz, der
dasselbe Buch tragen muss (offene Klärung Nr. 10).

Läuft in der äusseren Transaktion (conftest.db); verzögerte Trigger mit SET CONSTRAINTS IMMEDIATE.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core.swiss_date import swiss_today
from app.models.entities import FinanceTransaction, LedgerAccount
from app.schemas.journal import JournalLineWrite
from app.services import finance_book_service, journal_service, ledger_service
from tests.factories import make_finance_account, make_tenant


def _immediate(db) -> None:
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def _post(db, account_id: int, amount, on: date, *, category_id: int | None = None, description: str = "Buchung") -> int:
    return db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, :amt, :d, :on, :c) RETURNING id"
        ),
        {"a": account_id, "amt": amount, "d": description, "on": on, "c": category_id},
    ).scalar_one()


def _money_saldo(db, finance_account_id: int) -> int:
    return db.scalar(
        text(
            "SELECT COALESCE(sum(l.debit_rappen - l.credit_rappen), 0) FROM ledger_line l "
            "JOIN ledger_account la ON la.id = l.ledger_account_id WHERE la.finance_account_id = :fa"
        ),
        {"fa": finance_account_id},
    )


def test_second_book_mirror_balances_isolated(db):
    """Zwei Kassenbücher mit je eigenem Geldkonto: der Spiegel bucht je Buch, die Salden sind getrennt."""
    t = make_tenant(db, name="Iso Mirror").id
    default = finance_book_service.ensure_default(db, t)
    book2 = finance_book_service.create_book(db, t, name="Leiterkasse", method="cashbook", chart=None, currency=None, actor_user_id=None)
    acc1 = make_finance_account(db, t, name="Kasse A", book_id=default.id)
    acc2 = make_finance_account(db, t, name="Kasse B", book_id=book2.id)
    _immediate(db)
    _post(db, acc1.id, 100, swiss_today())
    _post(db, acc2.id, 40, swiss_today())
    _immediate(db)
    # Jeder Geldkonto-Saldo ist der seines Buchs, nichts vermischt sich.
    assert _money_saldo(db, acc1.id) == 10000
    assert _money_saldo(db, acc2.id) == 4000
    # Die gespiegelten Hauptbuch-Einträge tragen das Buch ihres Kontos.
    assert db.scalar(text(
        "SELECT bool_and(e.book_id = :b) FROM ledger_entry e JOIN finance_transaction ft ON ft.id = e.finance_transaction_id "
        "WHERE ft.account_id = :a"), {"b": default.id, "a": acc1.id})
    assert db.scalar(text(
        "SELECT bool_and(e.book_id = :b) FROM ledger_entry e JOIN finance_transaction ft ON ft.id = e.finance_transaction_id "
        "WHERE ft.account_id = :a"), {"b": book2.id, "a": acc2.id})


def test_fiscal_year_closed_is_per_book(db):
    """Ein abgeschlossenes Jahr in Buch A sperrt Buch A (HX001), aber NICHT Buch B am selben Datum."""
    t = make_tenant(db, name="Iso Year").id
    default = finance_book_service.ensure_default(db, t)
    book2 = finance_book_service.create_book(db, t, name="Buch B", method="cashbook", chart=None, currency=None, actor_user_id=None)
    acc_a = make_finance_account(db, t, name="Kasse A", book_id=default.id)
    acc_b = make_finance_account(db, t, name="Kasse B", book_id=book2.id)
    last_year = swiss_today().year - 1
    db.execute(
        text(
            "INSERT INTO fiscal_year (tenant_id, book_id, start_date, end_date, label, status, closed_at) "
            "VALUES (:t, :b, :s, :e, :l, 'closed', now())"
        ),
        {"t": t, "b": default.id, "s": date(last_year, 1, 1), "e": date(last_year, 12, 31), "l": str(last_year)},
    )
    on_closed = date(last_year, 6, 1)
    _immediate(db)
    # Buch A: Buchung im abgeschlossenen Jahr abgelehnt (HX001).
    with pytest.raises(DBAPIError) as exc:
        with db.begin_nested():
            _post(db, acc_a.id, 5, on_closed)
            _immediate(db)
    assert "fiscal_year_closed" in str(exc.value) or "HX001" in str(exc.value)
    # Buch B: dasselbe Datum ist offen (kein abgeschlossenes Jahr in Buch B).
    tx = _post(db, acc_b.id, 5, on_closed)
    _immediate(db)
    assert tx is not None and _money_saldo(db, acc_b.id) == 500


def test_entry_number_runs_per_book(db):
    """Die laufende Buchungsnummer zählt je Buch unabhängig (Kalenderjahr-Bündel ohne Geschäftsjahr)."""
    t = make_tenant(db, name="Iso Number").id
    default = finance_book_service.ensure_default(db, t)
    book2 = finance_book_service.create_book(db, t, name="Buch B", method="cashbook", chart=None, currency=None, actor_user_id=None)
    today = swiss_today()

    def add_entry(book_id: int, desc: str) -> int:
        return db.execute(
            text(
                "INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
                "VALUES (:t, :b, :on, :d, 'journal') RETURNING entry_number"
            ),
            {"t": t, "b": book_id, "on": today, "d": desc},
        ).scalar_one()

    _immediate(db)
    assert add_entry(default.id, "A1") == 1
    assert add_entry(default.id, "A2") == 2
    assert add_entry(book2.id, "B1") == 1  # Buch B beginnt eigenständig bei 1


def test_tx_book_must_match_account_book(db):
    """hocx_finance_tx_book: eine Buchung mit fremdem book_id (nicht dem Buch des Kontos) wird abgewiesen (HX003)."""
    t = make_tenant(db, name="Iso TxBook").id
    default = finance_book_service.ensure_default(db, t)
    book2 = finance_book_service.create_book(db, t, name="Buch B", method="cashbook", chart=None, currency=None, actor_user_id=None)
    acc = make_finance_account(db, t, name="Kasse A", book_id=default.id)
    _immediate(db)
    with pytest.raises(DBAPIError) as exc:
        with db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO finance_transaction (account_id, book_id, amount, description, transaction_date) "
                    "VALUES (:a, :b, 5, 'x', :on)"
                ),
                {"a": acc.id, "b": book2.id, "on": swiss_today()},
            )
    assert "finance_tx_book_mismatch" in str(exc.value) or "HX003" in str(exc.value)


def test_guard_blocks_deleting_default_book(db):
    t = make_tenant(db, name="Iso DelDefault").id
    default = finance_book_service.ensure_default(db, t)
    _immediate(db)
    with pytest.raises(DBAPIError) as exc:
        with db.begin_nested():
            db.execute(text("DELETE FROM finance_book WHERE id = :id"), {"id": default.id})
    assert "finance_book_default_locked" in str(exc.value) or "HX006" in str(exc.value)


def test_guard_blocks_deleting_book_with_closed_years(db):
    t = make_tenant(db, name="Iso DelClosed").id
    finance_book_service.ensure_default(db, t)
    book2 = finance_book_service.create_book(db, t, name="Buch B", method="cashbook", chart=None, currency=None, actor_user_id=None)
    last_year = swiss_today().year - 1
    db.execute(
        text(
            "INSERT INTO fiscal_year (tenant_id, book_id, start_date, end_date, label, status, closed_at) "
            "VALUES (:t, :b, :s, :e, :l, 'closed', now())"
        ),
        {"t": t, "b": book2.id, "s": date(last_year, 1, 1), "e": date(last_year, 12, 31), "l": str(last_year)},
    )
    _immediate(db)
    with pytest.raises(DBAPIError) as exc:
        with db.begin_nested():
            db.execute(text("DELETE FROM finance_book WHERE id = :id"), {"id": book2.id})
    assert "finance_book_has_closed_years" in str(exc.value) or "HX006" in str(exc.value)


def test_method_downgrade_blocked_by_balance_account_with_lines(db):
    """Doppelt → Kassenbuch ist gesperrt, solange ein Bilanzkonto (kein Geldkonto) Zeilen trägt."""
    t = make_tenant(db, name="Iso Downgrade").id
    finance_book_service.ensure_default(db, t)
    book = finance_book_service.create_book(db, t, name="Doppelt", method="double", chart="verein", currency=None, actor_user_id=None)
    ledger_service.apply_template(db, book.id, "verein")
    acc = make_finance_account(db, t, name="Bank", book_id=book.id)
    # Nicht-Geld-Bilanzkonto (Aktivum) im Buch: als Gegenkonto einer einfachen Buchung bekommt es Zeilen.
    asset = db.execute(
        text("INSERT INTO ledger_account (tenant_id, book_id, kind, number, name) VALUES (:t, :b, 'asset', '1099', 'Darlehen') RETURNING id"),
        {"t": t, "b": book.id},
    ).scalar_one()
    _immediate(db)
    _post(db, acc.id, 100, swiss_today(), category_id=asset)  # Spiegel: Bank an Darlehen (source 'simple')
    _immediate(db)
    with pytest.raises(DBAPIError) as exc:
        with db.begin_nested():
            db.execute(text("UPDATE finance_book SET method = 'cashbook' WHERE id = :id"), {"id": book.id})
    assert "finance_book_method_locked" in str(exc.value) or "HX006" in str(exc.value)


def test_journal_money_line_transaction_carries_book(db):
    """Journal-Geldkonto-Satz (offene Klärung Nr. 10): die erzeugte einfache Buchung trägt dasselbe Buch."""
    t = make_tenant(db, name="Iso Journal").id
    finance_book_service.ensure_default(db, t)
    book = finance_book_service.create_book(db, t, name="Doppelt", method="double", chart="verein", currency=None, actor_user_id=None)
    ledger_service.apply_template(db, book.id, "verein")
    acc = make_finance_account(db, t, name="Bank", book_id=book.id)
    money_id = ledger_service.money_account_id(db, acc.id, book.id)
    money_public = db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.id == money_id))
    income_public = db.scalar(
        select(LedgerAccount.public_id).where(
            LedgerAccount.book_id == book.id, LedgerAccount.template_key == "member_fees"
        )
    )
    _immediate(db)
    journal_service.create_journal(
        db, t, book.id, actor_user_id=None, entry_date=swiss_today(), description="Beitrag bar", source="journal",
        lines=[
            JournalLineWrite(account_id=money_public, debit_rappen=5000, credit_rappen=0),
            JournalLineWrite(account_id=income_public, debit_rappen=0, credit_rappen=5000),
        ],
    )
    _immediate(db)
    # Die aus der Geldkonto-Zeile erzeugte einfache Buchung trägt das Buch der Journalbuchung.
    tx_book = db.scalar(
        select(FinanceTransaction.book_id).where(FinanceTransaction.account_id == acc.id, FinanceTransaction.journal_entry_id.is_not(None))
    )
    assert tx_book == book.id
