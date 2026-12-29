"""Deploy-naher Migrationstest für 1770_bank_statement (Bankabgleich/Erinnerungen, F6).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1660_connector_extraction_level = v1.17.0) mit Finanzdaten, dann ``alembic upgrade head`` in EINER
Transaktion über 1700 → … → 1770; danach Rückbau und erneut Upgrade.

Prüft 1760: die drei Tabellen sind da, die Buch-Einstellungen tragen die Standardwerte
(``reminder_after_days`` = {10,30}), der Trigger ``hocx_bank_statement_book`` leitet ``book_id`` aus
dem Geldkonto ab, der Doppel-Schutz greift (``uq_bank_statement_line_ref``, ``uq_bank_statement_import_sha``),
und die Mandanten-Wächter (HX003) verhindern buch-/mandantenfremde Zeilen und Erinnerungen.
"""
from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
REVISION = "1770_bank_statement"


_SNAP = json.dumps({"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH"})
_CRED = json.dumps({"name": "Inv Org", "iban": "CH4431999123000889012", "iban_type": "qr_iban",
                    "postal_code": "2501", "town": "Biel", "country": "CH"})


def _seed(engine) -> dict:
    """Ein Verein mit Geldkonto auf dem Stand v1.17.0 (vor den Finanz-1.18-Tabellen) plus ein zweiter Mandant."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Bank Org', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant})
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:t)"), {"t": tenant})
        acc = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, name, currency_label) VALUES (:t, 'Bank', 'CHF') RETURNING id"),
            {"t": tenant}).scalar_one()
        other = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Other Org', 'CHF') RETURNING id")).scalar_one()
    return {"tenant": tenant, "account": acc, "other": other}


def _invoice(conn, tenant: int, book: int) -> int:
    inv = conn.execute(text(
        "INSERT INTO invoice (tenant_id, book_id, recipient_snapshot, creditor_snapshot, currency, total_rappen, "
        "reference_type, status, due_date) VALUES (:t, :b, CAST(:r AS jsonb), CAST(:c AS jsonb), 'CHF', 5000, 'NON', 'issued', (now() AT TIME ZONE 'Europe/Zurich')::date) RETURNING id"),
        {"t": tenant, "b": book, "r": _SNAP, "c": _CRED}).scalar_one()
    return inv


def _assert_upgraded(engine, ids: dict) -> None:
    tenant = ids["tenant"]
    account = ids["account"]
    with engine.begin() as conn:
        tables = {r[0] for r in conn.execute(text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_name IN ('bank_statement_import','bank_statement_line','invoice_reminder')"))}
        assert tables == {"bank_statement_import", "bank_statement_line", "invoice_reminder"}

        # Buch-Standardwerte (Spalten auf finance_book, nicht tenant_finance_settings).
        book, match_mode, rem_mode, days = conn.execute(text(
            "SELECT id, bank_match_mode, reminder_mode, reminder_after_days FROM finance_book WHERE tenant_id = :t AND is_default"),
            {"t": tenant}).one()
        assert match_mode == "suggest" and rem_mode == "suggest"
        assert list(days) == [10, 30]
        # finance_account hat die gemerkte CSV-Zuordnung (nullable) und das 1730-Backfill-book_id.
        acc_book = conn.execute(text("SELECT book_id FROM finance_account WHERE id = :a"), {"a": account}).scalar_one()
        assert acc_book == book

        # Import ohne book_id -> Trigger füllt es aus dem Geldkonto.
        imp = conn.execute(text(
            "INSERT INTO bank_statement_import (tenant_id, finance_account_id, format, file_sha256) "
            "VALUES (:t, :a, 'camt053', 'sha-1') RETURNING id, book_id"), {"t": tenant, "a": account}).one()
        assert imp.book_id == book
        line = conn.execute(text(
            "INSERT INTO bank_statement_line (tenant_id, import_id, finance_account_id, bank_ref, amount_rappen) "
            "VALUES (:t, :i, :a, 'REF-1', 4995) RETURNING id, book_id, status"),
            {"t": tenant, "i": imp.id, "a": account}).one()
        assert line.book_id == book and line.status == "new"

        # Erinnerung je Rechnung.
        inv = _invoice(conn, tenant, book)
        conn.execute(text(
            "INSERT INTO invoice_reminder (tenant_id, invoice_id, level, status, mode) VALUES (:t, :i, 1, 'proposed', 'manual')"),
            {"t": tenant, "i": inv})

    # Doppelzeile (gleiche finance_account_id + bank_ref) -> abgelehnt (uq_bank_statement_line_ref).
    with engine.connect() as conn:
        trans = conn.begin()
        imp = conn.execute(text("SELECT id FROM bank_statement_import WHERE tenant_id = :t LIMIT 1"), {"t": tenant}).scalar_one()
        with pytest.raises(DBAPIError):
            conn.execute(text(
                "INSERT INTO bank_statement_line (tenant_id, import_id, finance_account_id, bank_ref, amount_rappen) "
                "VALUES (:t, :i, :a, 'REF-1', 100)"), {"t": tenant, "i": imp, "a": account})
        trans.rollback()

    # Doppelimport (gleicher tenant + file_sha256) -> abgelehnt (uq_bank_statement_import_sha).
    with engine.connect() as conn:
        trans = conn.begin()
        with pytest.raises(DBAPIError):
            conn.execute(text(
                "INSERT INTO bank_statement_import (tenant_id, finance_account_id, format, file_sha256) "
                "VALUES (:t, :a, 'camt053', 'sha-1')"), {"t": tenant, "a": account})
        trans.rollback()

    # HX003: Import mit fremdem book_id (nicht das Buch des Kontos) -> Wächter lehnt ab.
    with engine.connect() as conn:
        trans = conn.begin()
        with pytest.raises(DBAPIError):
            conn.execute(text(
                "INSERT INTO bank_statement_import (tenant_id, book_id, finance_account_id, format, file_sha256) "
                "VALUES (:t, 999999, :a, 'camt053', 'sha-x')"), {"t": tenant, "a": account})
        trans.rollback()

    # HX003: Erinnerung im falschen Mandanten -> Wächter lehnt ab.
    with engine.connect() as conn:
        trans = conn.begin()
        inv = conn.execute(text("SELECT id FROM invoice WHERE tenant_id = :t LIMIT 1"), {"t": tenant}).scalar_one()
        with pytest.raises(DBAPIError):
            conn.execute(text(
                "INSERT INTO invoice_reminder (tenant_id, invoice_id, level, status, mode) VALUES (:other, :i, 1, 'proposed', 'manual')"),
                {"other": ids["other"], "i": inv})
        trans.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1770") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
