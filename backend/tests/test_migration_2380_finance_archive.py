"""Deploy-naher Migrationstest für 2380_finance_archive.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2380_finance_archive"


def _seed(engine) -> dict:
    """Bestand v1.18.0: Kassenbuch- und doppisches Buch mit Kontenplan und Buchungen, ein Aufbewahrungsvorschlag."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Archiv Bestand', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        books = []
        for name, method, chart, default in (("Hauptbuch", "cashbook", None, True), ("Lagerkasse", "double", "jugendverein", False)):
            book = conn.execute(text(
                "INSERT INTO finance_book (tenant_id, name, currency, is_default, method, chart) "
                "VALUES (:t, :n, 'CHF', :d, :m, :c) RETURNING id"), {"t": t, "n": name, "d": default, "m": method, "c": chart}).scalar_one()
            conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
            books.append(book)
        account = conn.execute(text("INSERT INTO finance_account (tenant_id, book_id, name) VALUES (:t, :b, 'Kasse') RETURNING id"),
                               {"t": t, "b": books[0]}).scalar_one()
        category = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'material'"),
                                {"b": books[0]}).scalar_one()
        for amount in ("120.00", "-45.50"):
            conn.execute(text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                              "VALUES (:a, CAST(:x AS numeric), 'Bestand', (now() AT TIME ZONE 'Europe/Zurich')::date, :c)"), {"a": account, "x": amount, "c": category})
        conn.execute(text("INSERT INTO retention_proposal (tenant_id, kind, subject_id, label) VALUES (:t, 'finance_year', 1, 'alt')"),
                     {"t": t})
    ids = {"t": t, "books": books}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


def _fingerprint(engine, ids: dict) -> tuple:
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        tx = conn.execute(text("SELECT ft.id, ft.amount, ft.book_id FROM finance_transaction ft JOIN finance_account fa "
                               "ON fa.id = ft.account_id WHERE fa.tenant_id = :t ORDER BY ft.id"), p).all()
        ledger = conn.execute(text("SELECT count(*), coalesce(sum(debit_rappen), 0), coalesce(sum(credit_rappen), 0) "
                                   "FROM ledger_line WHERE tenant_id = :t"), p).one()
        proposals = conn.execute(text("SELECT kind, subject_id, status FROM retention_proposal WHERE tenant_id = :t"), p).all()
    return tuple(map(tuple, tx)), tuple(ledger), tuple(map(tuple, proposals))


def _assert_upgraded(engine, ids: dict) -> None:
    # Qualitätsregel Finanzen 10: Buchungen, Hauptbuch und Vorschläge vorher = nachher; Archiv leer, mit RLS
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    with engine.connect() as conn:
        for table in ("finance_archive_batch", "finance_archive_entry"):
            assert conn.execute(text(f"SELECT count(*) FROM public.{table}")).scalar_one() == 0  # sql-ok: feste Namen
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :n"), {"n": table}).scalar_one() is True
        kinds = conn.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_retention_proposal_kind'")).scalar_one()
        assert "finance_archive" in kinds and "contact_exit" in kinds
        conn.execute(text("SELECT * FROM public.v_assistant_finance_archive LIMIT 1"))
    # Ablegen und Unveränderlichkeit nach dem Upgrade (Trigger aktiv)
    with engine.begin() as conn:
        batch = conn.execute(text(
            "INSERT INTO finance_archive_batch (tenant_id, book_id, year_label, year_start, year_end, source_filename, source_format) "
            "VALUES (:t, :b, '2015', '2015-01-01', '2015-12-31', 'alt.csv', 'csv') RETURNING id"),
            {"t": ids["t"], "b": ids["books"][0]}).scalar_one()
        conn.execute(text("INSERT INTO finance_archive_entry (tenant_id, book_id, batch_id, row_number, amount_rappen) "
                          "VALUES (:t, :b, :x, 2, -1234)"), {"t": ids["t"], "b": ids["books"][0], "x": batch})
    with engine.connect() as conn:
        with pytest.raises(Exception):
            conn.execute(text("UPDATE finance_archive_entry SET amount_rappen = 1 WHERE batch_id = :x"), {"x": batch})
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM finance_archive_batch WHERE id = :x"), {"x": batch})
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2380") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
