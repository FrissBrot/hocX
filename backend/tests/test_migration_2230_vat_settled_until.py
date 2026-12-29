"""Deploy-naher Migrationstest für 2230_vat_settled_until («MWST abgerechnet bis» je Buch).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2 = v1.18.0)
mit Finanzdaten (Buch, ausgestellte Rechnung, Zahlung, Gutschrift), dann ``alembic upgrade head`` in EINER Transaktion;
danach Rückbau und erneut Upgrade. Qualitätsregel Finanzen 10: kein Betrag und kein Beleg ändert sich (Fingerabdruck);
neu sind nur die leere Spalte, die Trigger (Absicherung HX015) und die Sicht für den Assistenten.
"""
from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2230_vat_settled_until"
_SEED = SeedColumns()
DAY = date(swiss_today().year, 1, 10)


def _seed(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('MWST-Sperre Bestand', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method, chart) "
            "VALUES (:t, 'Hauptbuch', 'CHF', true, 'cashbook', 'jugendverein') RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        fees = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": book}).scalar_one()
        snapshot = json.dumps({"name": "Pia Dritt", "street": "Gasse 2", "postal_code": "9400", "town": "Rorschach", "country": "CH"})
        creditor = json.dumps({"name": "Sperre", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
        invoice = conn.execute(text(
            "INSERT INTO invoice (tenant_id, book_id, status, recipient_snapshot, creditor_snapshot, currency, total_rappen, paid_rappen, "
            "issue_date, due_date, reference_type) VALUES (:t, :b, 'draft', CAST(:rs AS jsonb), CAST(:cs AS jsonb), 'CHF', 5000, 0, "
            ":d, :d, 'NON') RETURNING id"), {"t": t, "b": book, "rs": snapshot, "cs": creditor, "d": DAY}).scalar_one()
        conn.execute(text(
            "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen, income_account_id) "
            "VALUES (:t, :i, 1, 'Beitrag', 1, 5000, 5000, :inc)"), {"t": t, "i": invoice, "inc": fees})
        conn.execute(text("UPDATE invoice SET status = 'partially_paid', number = '2026-0001', paid_rappen = 1500 WHERE id = :i"),
                     {"i": invoice})
        conn.execute(text(
            "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) VALUES (:t, :i, 1000, :d, 'manual')"),
            {"t": t, "i": invoice, "d": DAY})
        conn.execute(text(
            "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) VALUES (:t, :i, 500, :d, 'credit')"),
            {"t": t, "i": invoice, "d": DAY})
    ids = {"t": t, "book": book, "invoice": invoice}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        return {
            table: _SEED.row_hash(conn, table, sql, p)
            for table, sql in (
                ("invoice", "SELECT * FROM invoice WHERE tenant_id = :t"),
                ("invoice_line", "SELECT * FROM invoice_line WHERE tenant_id = :t"),
                ("invoice_payment", "SELECT * FROM invoice_payment WHERE tenant_id = :t"),
            )
        }


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    with engine.connect() as conn:
        assert conn.execute(text("SELECT vat_settled_until FROM finance_book WHERE id = :b"), {"b": ids["book"]}).scalar() is None
        triggers = set(conn.execute(text(
            "SELECT tgname FROM pg_trigger WHERE tgname LIKE 'trg_%vat_settled' AND NOT tgisinternal")).scalars())
        assert triggers == {"trg_invoice_vat_settled", "trg_invoice_payment_vat_settled", "trg_supplier_invoice_vat_settled",
                            "trg_supplier_invoice_payment_vat_settled"}
        assert conn.execute(text("SELECT to_regclass('public.v_assistant_finance_vat_settled')")).scalar() is not None
    # Wirkung: Sperre bis DAY → Gutschrift am DAY abgelehnt, am Tag danach erlaubt (alles zurückgerollt)
    with engine.connect() as conn:
        tx = conn.begin()
        conn.execute(text("UPDATE finance_book SET vat_settled_until = :d WHERE id = :b"), {"d": DAY, "b": ids["book"]})
        conn.execute(text("SAVEPOINT s"))
        with pytest.raises(DBAPIError) as exc:
            conn.execute(text(
                "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) VALUES (:t, :i, 100, :d, 'credit')"),
                {"t": ids["t"], "i": ids["invoice"], "d": DAY})
        assert "vat_period_settled" in str(exc.value)
        conn.execute(text("ROLLBACK TO SAVEPOINT s"))
        conn.execute(text(
            "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) VALUES (:t, :i, 100, :d, 'credit')"),
            {"t": ids["t"], "i": ids["invoice"], "d": date(DAY.year, 1, 11)})
        tx.rollback()
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2230") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
