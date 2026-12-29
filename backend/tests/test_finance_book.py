"""Finanzbücher (FB, 1.18, Migration 1730): Verwaltung je Buch und die Buch-Guards.

Deckt die Dienstlogik (finance_book_service) und die DB-Guards (hocx_finance_book_guard,
Eindeutigkeit/Spiegel je Buch) ab, die der Migrationstest nicht über die SQL-Ebene prüft.
Läuft in der äusseren Transaktion (conftest.db); verzögerte Trigger mit SET CONSTRAINTS IMMEDIATE.
"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.models.entities import FinanceBook, LedgerAccount
from app.services import finance_book_service, ledger_service
from tests.factories import make_tenant


def test_ensure_default_creates_single_hauptbuch(db):
    t = make_tenant(db, name="Buch A").id
    book = finance_book_service.ensure_default(db, t)
    assert book.is_default and book.name == "Hauptbuch" and book.method == "cashbook"
    # idempotent: genau ein Standard-Buch
    again = finance_book_service.ensure_default(db, t)
    assert again.id == book.id
    assert db.scalar(select(func.count()).select_from(FinanceBook).where(FinanceBook.tenant_id == t, FinanceBook.is_default.is_(True))) == 1


def test_create_double_book_with_chart_and_set_default(db):
    t = make_tenant(db, name="Buch B").id
    default = finance_book_service.ensure_default(db, t)
    book = finance_book_service.create_book(db, t, name="Vereinskasse", method="double", chart="verein", currency=None, actor_user_id=None)
    assert book.method == "double" and book.chart == "verein" and not book.is_default
    # Kontenrahmen der Vorlage im neuen Buch anlegen (wie die Route)
    ledger_service.apply_template(db, book.id, "verein")
    assert db.scalar(
        select(func.count()).select_from(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key.is_not(None))
    ) > 0
    # Standard umhängen: altes verliert, neues bekommt die Markierung; weiterhin genau eines
    finance_book_service.set_default(db, t, book, actor_user_id=None)
    db.refresh(default)
    assert book.is_default and not default.is_default
    assert db.scalar(select(func.count()).select_from(FinanceBook).where(FinanceBook.tenant_id == t, FinanceBook.is_default.is_(True))) == 1


def test_double_book_requires_chart(db):
    t = make_tenant(db, name="Buch C").id
    with pytest.raises(finance_book_service.BookError) as exc:
        finance_book_service.create_book(db, t, name="X", method="double", chart=None, currency=None, actor_user_id=None)
    assert exc.value.code == "chart_required"


def test_cannot_archive_default_book(db):
    t = make_tenant(db, name="Buch D").id
    default = finance_book_service.ensure_default(db, t)
    with pytest.raises(finance_book_service.BookError) as exc:
        finance_book_service.set_archived(db, t, default, archived=True, actor_user_id=None)
    assert exc.value.code == "default_archived"


def test_guard_blocks_removing_only_default(db):
    """DB-Guard: das einzige (Standard-)Buch darf seine Markierung nicht verlieren."""
    t = make_tenant(db, name="Buch E").id
    book = finance_book_service.ensure_default(db, t)
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("UPDATE finance_book SET is_default = false WHERE id = :id"), {"id": book.id})


def test_guard_blocks_method_downgrade_with_journal(db):
    """DB-Guard: ein doppelt geführtes Buch mit Journalsatz lässt sich nicht auf Kassenbuch zurückdrehen."""
    t = make_tenant(db, name="Buch F").id
    finance_book_service.ensure_default(db, t)
    book = finance_book_service.create_book(db, t, name="Doppelt", method="double", chart="verein", currency=None, actor_user_id=None)
    ledger_service.apply_template(db, book.id, "verein")
    accounts = db.execute(
        select(LedgerAccount.id).where(LedgerAccount.book_id == book.id, LedgerAccount.kind.in_(("income", "expense"))).limit(2)
    ).scalars().all()
    assert len(accounts) == 2
    entry = db.execute(text(
        "INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
        "VALUES (:t, :b, (now() AT TIME ZONE 'Europe/Zurich')::date, 'Journal', 'journal') RETURNING id"), {"t": t, "b": book.id}).scalar_one()
    db.execute(text(
        "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency) "
        "VALUES (:t, :b, :e, :a, 1000, 0, 'CHF'), (:t, :b, :e, :c, 0, 1000, 'CHF')"),
        {"t": t, "b": book.id, "e": entry, "a": accounts[0], "c": accounts[1]})
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("UPDATE finance_book SET method = 'cashbook' WHERE id = :id"), {"id": book.id})


def test_books_isolated_per_tenant(db):
    a = make_tenant(db, name="Iso A").id
    b = make_tenant(db, name="Iso B").id
    finance_book_service.ensure_default(db, a)
    finance_book_service.ensure_default(db, b)
    books_a = finance_book_service.list_books(db, a)
    assert all(book.tenant_id == a for book in books_a)
    assert finance_book_service.get_default(db, a).id != finance_book_service.get_default(db, b).id
