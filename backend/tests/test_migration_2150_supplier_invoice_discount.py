"""Deploy-naher Migrationstest für 2150_supplier_invoice_discount (Vorsteuer laut Beleg, Skonto, Abschreibung, 1.19 GP6b).

Schritt direkt vor dieser Migration (``2130_assistant_search_synonyms``) mit einer erfassten, teilbezahlten Lieferantenrechnung
(Zeile, Zahlung) und einer Zahlungsauftrag-Zeile daraus; dann ``upgrade head`` in EINER Transaktion, Rückbau und erneut
Upgrade. Qualitätsregel Finanzen 10: Fingerabdruck der alten Spalten bleibt gleich, Bestandszahlungen sind ``payment``,
neue Spalten leer; die neuen Regeln (Skonto-Bedingung, Skonto in der Auftragszeile) greifen.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BEFORE = "2140_assistant_feedback_reason"
IBAN = "CH9300762011623852957"
_SEED = SeedColumns()


def _seed(engine) -> dict:
    today = swiss_today()
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('GP6b Altdaten', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method) VALUES (:t, 'Kasse', 'CHF', true, 'cashbook') "
            "RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        expense = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'material'"), {"b": book}).scalar_one()
        partner = conn.execute(text("INSERT INTO business_partner (tenant_id, kind, name) VALUES (:t, 'organization', 'Alt AG') RETURNING id"),
                               {"t": t}).scalar_one()
        inv = conn.execute(text(
            "INSERT INTO supplier_invoice (tenant_id, book_id, partner_id, status, total_rappen, net_rappen, creditor_name, invoice_date, "
            "due_date, captured_at, creditor_iban, creditor_postal_code, creditor_town) VALUES (:t, :b, :p, 'draft', 1000, 1000, 'Alt AG', "
            ":d, :d, now(), :iban, '3000', 'Bern') RETURNING id"), {"t": t, "b": book, "p": partner, "d": today, "iban": IBAN}).scalar_one()
        conn.execute(text(
            "INSERT INTO supplier_invoice_line (tenant_id, invoice_id, position, description, amount_rappen, net_rappen, expense_account_id) "
            "VALUES (:t, :i, 1, 'Material', 1000, 1000, :e)"), {"t": t, "i": inv, "e": expense})
        conn.execute(text("UPDATE supplier_invoice SET status = 'open' WHERE id = :i"), {"i": inv})
        conn.execute(text("INSERT INTO supplier_invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) "
                          "VALUES (:t, :i, 400, :d, 'manual')"), {"t": t, "i": inv, "d": today})
        conn.execute(text("UPDATE supplier_invoice SET status = 'partially_paid', paid_rappen = 400 WHERE id = :i"), {"i": inv})
        order = conn.execute(text(
            "INSERT INTO payment_order (tenant_id, book_id, title, debtor_name, debtor_iban) VALUES (:t, :b, 'Dez', 'V', :iban) RETURNING id"),
            {"t": t, "b": book, "iban": IBAN}).scalar_one()
        conn.execute(text(
            "INSERT INTO payment_order_line (tenant_id, order_id, position, creditor_name, creditor_postal_code, creditor_town, creditor_iban, "
            "amount_rappen, supplier_invoice_id) VALUES (:t, :o, 1, 'Alt AG', '3000', 'Bern', :iban, 600, :i)"),
            {"t": t, "o": order, "iban": IBAN, "i": inv})
    ids = {"t": t, "inv": inv, "order": order}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        return {
            table: _SEED.row_hash(conn, table, f"SELECT * FROM {table} WHERE tenant_id = :t", p)  # noqa: S608 - feste Tabellen
            for table in ("supplier_invoice", "supplier_invoice_line", "supplier_invoice_payment", "payment_order_line")
        }


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT array_agg(DISTINCT kind) FROM supplier_invoice_payment WHERE tenant_id = :t"), p).scalar_one() == ["payment"]
        assert conn.execute(text(
            "SELECT count(*) FROM supplier_invoice WHERE tenant_id = :t AND (vat_declared IS NOT NULL OR discount_bp IS NOT NULL)"), p).scalar_one() == 0
        # ersetzte Funktionen bleiben für PUBLIC gesperrt (CREATE OR REPLACE behält die Rechte)
        for fn in ("hocx_supplier_invoice_guard", "hocx_payment_order_line_supplier"):
            assert conn.execute(text(
                "SELECT has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p WHERE p.proname = :f"), {"f": fn}).scalar_one() is False
    for sql in ("UPDATE supplier_invoice SET discount_bp = 200 WHERE id = :i",  # ohne Datum
                "UPDATE supplier_invoice SET discount_bp = 200, discount_until = (now() AT TIME ZONE 'Europe/Zurich')::date WHERE id = :i"):  # erfasst: eingefroren
        with pytest.raises(Exception):
            with engine.begin() as bad:
                bad.execute(text(sql), {"i": ids["inv"]})
    with pytest.raises(Exception, match="payment_order_line_supplier"):
        with engine.begin() as bad:
            bad.execute(text("UPDATE payment_order_line SET supplier_discount_rappen = 1 WHERE tenant_id = :t"), p)
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_with_supplier_data_downgrade_and_upgrade_again():
    with deploy_db("m2150") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BEFORE, _seed)
        _assert_upgraded(engine, ids)
        ok(alembic(url, "downgrade", BEFORE))
        assert _fingerprint(engine, ids) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
