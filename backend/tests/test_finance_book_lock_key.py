"""Buch-Sperren ohne int4-Überlauf (1.19 Finanz-Reste C5, Migration 2290)."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.services import fiscal_year_service

pytestmark = pytest.mark.serial


@pytest.mark.parametrize("book_id", [1, 42, 2_147_483_646, 2_147_483_647, 2_147_483_658, 9_000_000_000_123])
def test_sql_and_python_lock_key_match_and_fit_int4(db, book_id):
    sql_key = db.execute(text("SELECT public.hocx_lock_key(:b)"), {"b": book_id}).scalar_one()
    assert sql_key == fiscal_year_service.lock_key(book_id)
    assert 0 <= sql_key <= 2_147_483_647
    if book_id < 2_147_483_647:
        assert sql_key == book_id  # heutige IDs: gleicher Schlüssel wie vor 2290 (keine Sperrlücke beim Deploy)
    # die Sperre selbst nimmt den Schlüssel an (vorher «integer out of range» ab 2^31)
    db.execute(text("SELECT pg_advisory_xact_lock_shared(909100074, :k)"), {"k": sql_key})


@pytest.mark.parametrize("function", ["hocx_fiscal_year_closed", "hocx_ledger_account_guard", "hocx_ledger_entry_number",
                                      "hocx_vat_settled_guard"])
def test_finance_functions_use_lock_key_instead_of_int4_cast(db, function):
    body = db.execute(text("SELECT string_agg(pg_get_functiondef(p.oid), ' ') FROM pg_proc p JOIN pg_namespace n "
                           "ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.proname = :f"), {"f": function}).scalar_one()
    assert "hocx_lock_key(" in body
    for cast in ("p_book::integer", "NEW.book_id::integer", "v_book::integer"):
        assert cast not in body, (function, cast)


def test_fiscal_year_lock_with_large_book_id_does_not_overflow(db):
    fiscal_year_service._lock(db, 5_000_000_000)
    fiscal_year_service.lock_shared(db, 5_000_000_000)
