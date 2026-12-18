"""F-Härtung 1.18: Geldkonto bleibt fest in seinem Buch (Migration 1830) + Spiegel-Defense (Fix 3).

Qualitätsregel Finanzen 2 (Invarianten als Constraints UND Tests). Läuft in der äusseren Transaktion
(conftest.db); verzögerte Trigger werden mit SET CONSTRAINTS ALL IMMEDIATE sofort ausgewertet.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.services import finance_book_service
from tests.factories import make_finance_account, make_tenant


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def test_finance_account_book_id_is_immutable(db):
    """Fix 1: ein Geldkonto darf sein Buch nicht wechseln (auch nicht auf ein anderes Buch DESSELBEN
    Mandanten) - sonst würden ledger_account/finance_transaction/Spiegel desynchronisieren."""
    t = make_tenant(db, name="Härtung A").id
    book_a = finance_book_service.ensure_default(db, t)
    book_b = finance_book_service.create_book(
        db, t, name="Zweitbuch", method="cashbook", chart="verein", currency=None, actor_user_id=None
    )
    acc = make_finance_account(db, t, "Bankkonto", book_id=book_a.id)
    _immediate(db)
    with pytest.raises(DBAPIError) as exc:
        with db.begin_nested():
            db.execute(text("UPDATE finance_account SET book_id = :b WHERE id = :id"), {"b": book_b.id, "id": acc.id})
    assert "finance_account_book_locked" in str(exc.value) or "HX003" in str(exc.value)
    # Konto hängt weiterhin am ursprünglichen Buch.
    assert db.execute(text("SELECT book_id FROM finance_account WHERE id = :id"), {"id": acc.id}).scalar_one() == book_a.id


def test_finance_account_other_updates_still_allowed(db):
    """Fix 1 bleibt eng: Anlegen und das Ändern anderer Spalten (Name) sind weiter erlaubt; ein
    No-Op auf book_id (gleicher Wert) ebenfalls."""
    t = make_tenant(db, name="Härtung B").id
    book_a = finance_book_service.ensure_default(db, t)
    acc = make_finance_account(db, t, "Kasse", book_id=book_a.id)
    _immediate(db)
    db.execute(text("UPDATE finance_account SET name = 'Kasse neu' WHERE id = :id"), {"id": acc.id})
    db.execute(text("UPDATE finance_account SET book_id = :b WHERE id = :id"), {"b": book_a.id, "id": acc.id})  # No-Op
    db.refresh(acc)
    assert acc.name == "Kasse neu" and acc.book_id == book_a.id


def test_generic_book_tenant_guard_unchanged_for_other_tables(db):
    """Fix 1 ist auf finance_account beschränkt: der generische hocx_finance_book_tenant_guard bleibt
    unverändert, legitime book_id-Vorgänge auf anderen Tabellen (hier ledger_entry_template, analog
    fiscal_year/ledger_entry-Backfill) auf ein anderes Buch DESSELBEN Mandanten sind weiter erlaubt."""
    t = make_tenant(db, name="Härtung C").id
    book_a = finance_book_service.ensure_default(db, t)
    book_b = finance_book_service.create_book(
        db, t, name="Zweitbuch", method="cashbook", chart="verein", currency=None, actor_user_id=None
    )
    tpl = db.execute(
        text("INSERT INTO ledger_entry_template (tenant_id, book_id, name, lines) "
             "VALUES (:t, :b, 'Vorlage', '[]'::jsonb) RETURNING id"),
        {"t": t, "b": book_a.id},
    ).scalar_one()
    _immediate(db)
    # Umhängen auf ein anderes Buch desselben Mandanten: erlaubt (kein Guard bricht).
    db.execute(text("UPDATE ledger_entry_template SET book_id = :b WHERE id = :id"), {"b": book_b.id, "id": tpl})
    assert db.execute(text("SELECT book_id FROM ledger_entry_template WHERE id = :id"), {"id": tpl}).scalar_one() == book_b.id
    # Fremdes Buch (anderer Mandant) bleibt verboten (generischer Guard, HX003).
    t2 = make_tenant(db, name="Härtung C2").id
    foreign = finance_book_service.ensure_default(db, t2)
    with pytest.raises(DBAPIError) as exc:
        with db.begin_nested():
            db.execute(text("UPDATE ledger_entry_template SET book_id = :b WHERE id = :id"), {"b": foreign.id, "id": tpl})
    assert "finance_book_tenant_mismatch" in str(exc.value) or "HX003" in str(exc.value)


def test_mirror_on_conflict_refreshes_book_and_tenant(db):
    """Fix 3 (Defense-in-depth): das ON CONFLICT (finance_transaction_id) DO UPDATE von
    hocx_ledger_post_transaction frischt neben entry_date/description/source auch book_id/tenant_id auf."""
    body = db.execute(text(
        "SELECT pg_get_functiondef('public.hocx_ledger_post_transaction(bigint)'::regprocedure)"
    )).scalar_one()
    assert "ON CONFLICT (finance_transaction_id) DO UPDATE" in body
    assert "book_id = EXCLUDED.book_id" in body
    assert "tenant_id = EXCLUDED.tenant_id" in body
