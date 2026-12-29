"""Deploy-naher Migrationstest für 2100_supplier_invoice (Lieferantenrechnungen, 1.19 GP6).

Stand des letzten Release-Tags (1950_invoice_editor_v2) mit einer Organisation, ``upgrade head`` in EINER Transaktion;
danach ein Schritt direkt vor dieser Migration (``2090_event_import_batch``) mit Daten in allen berührten
Bestandstabellen (Buch, Zahlungsauftrag + Zeile, Kontoauszug + Zeile), dann ``upgrade head``, Rückbau und erneut Upgrade.
Qualitätsregel Finanzen 10: Fingerabdruck der alten Spalten (``SeedColumns``) bleibt gleich, neue Spalten leer, Regeln
der neuen Tabellen greifen, Funktionen nicht für PUBLIC ausführbar.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BASE_REVISION = "1950_invoice_editor_v2"
BEFORE = "2090_event_import_batch"
REVISION = "2100_supplier_invoice"
IBAN = "CH9300762011623852957"


def _seed_release(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('GP6 Release', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
    return {"release_tenant": t}


def _seed(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('GP6 Altdaten', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method) VALUES (:t, 'Kasse', 'CHF', true, 'cashbook') "
            "RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        cash = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, book_id, name, currency_label) VALUES (:t, :b, 'Bank', 'CHF') RETURNING id"),
            {"t": t, "b": book}).scalar_one()
        order = conn.execute(text(
            "INSERT INTO payment_order (tenant_id, book_id, title, debtor_name, debtor_iban, status) "
            "VALUES (:t, :b, 'Dezember', 'Verein', :iban, 'exported') RETURNING id"), {"t": t, "b": book, "iban": IBAN}).scalar_one()
        conn.execute(text(
            "INSERT INTO payment_order_line (tenant_id, order_id, position, creditor_name, creditor_postal_code, creditor_town, "
            "creditor_iban, amount_rappen, message) VALUES (:t, :o, 1, 'Saal AG', '3000', 'Bern', :iban, 12000, 'Miete')"),
            {"t": t, "o": order, "iban": IBAN})
        imp = conn.execute(text(
            "INSERT INTO bank_statement_import (tenant_id, book_id, finance_account_id, format, file_sha256) "
            "VALUES (:t, :b, :a, 'camt053', 'gp6seed') RETURNING id"), {"t": t, "b": book, "a": cash}).scalar_one()
        conn.execute(text(
            "INSERT INTO bank_statement_line (tenant_id, book_id, import_id, finance_account_id, bank_ref, amount_rappen, booking_date) "
            "VALUES (:t, :b, :i, :a, 'ref-1', -12000, :d)"), {"t": t, "b": book, "i": imp, "a": cash, "d": swiss_today()})
    ids = {"t": t, "book": book, "cash": cash, "order": order}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


_SEED = SeedColumns()


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        return {
            "finance_book": _SEED.row_hash(conn, "finance_book", "SELECT * FROM finance_book WHERE tenant_id = :t", p),
            "payment_order": _SEED.row_hash(conn, "payment_order", "SELECT * FROM payment_order WHERE tenant_id = :t", p),
            "payment_order_line": _SEED.row_hash(conn, "payment_order_line", "SELECT * FROM payment_order_line WHERE tenant_id = :t", p),
            "bank_statement_line": _SEED.row_hash(conn, "bank_statement_line", "SELECT * FROM bank_statement_line WHERE tenant_id = :t", p),
        }


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT supplier_four_eyes FROM finance_book WHERE tenant_id = :t"), p).scalar_one() is False
        assert conn.execute(text("SELECT count(*) FROM payment_order_line WHERE tenant_id = :t AND supplier_invoice_id IS NOT NULL"), p).scalar_one() == 0
        assert conn.execute(text(
            "SELECT count(*) FROM bank_statement_line WHERE tenant_id = :t AND (end_to_end_id IS NOT NULL OR supplier_invoice_payment_id IS NOT NULL)"),
            p).scalar_one() == 0
        for fn in ("hocx_supplier_invoice_guard", "hocx_supplier_invoice_paid_check", "hocx_payment_order_line_supplier"):
            assert conn.execute(text(
                "SELECT has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p WHERE p.proname = :f"), {"f": fn}).scalar_one() is False
        for table in ("supplier_invoice", "supplier_invoice_line", "supplier_invoice_payment"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :r"), {"r": table}).scalar_one() is True
        assert conn.execute(text("SELECT count(*) FROM pg_views WHERE viewname = 'v_assistant_finance_payables'")).scalar_one() == 1
    # Bestehende Zahlungsauftrag-Zeile (von Hand) bleibt änderbar - die Sperre gilt nur für Zeilen aus Lieferantenrechnungen
    with engine.begin() as conn:
        conn.execute(text("UPDATE payment_order_line SET message = 'Miete Dez' WHERE tenant_id = :t"), p)
        conn.execute(text("UPDATE payment_order_line SET message = 'Miete' WHERE tenant_id = :t"), p)
    # Regel der neuen Tabelle: erfasste Rechnung ohne Nummer abgelehnt
    with pytest.raises(Exception, match="ck_supplier_invoice"):
        with engine.begin() as bad:
            partner = bad.execute(text(
                "INSERT INTO business_partner (tenant_id, kind, name) VALUES (:t, 'organization', 'Druck AG') RETURNING id"), p).scalar_one()
            bad.execute(text(
                "INSERT INTO supplier_invoice (tenant_id, book_id, partner_id, status, total_rappen, net_rappen) "
                "VALUES (:t, :b, :p, 'open', 100, 100)"), {**p, "b": ids["book"], "p": partner})
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2100") as (url, engine):
        head = version(engine)
        release = deploy_upgrade(url, engine, BASE_REVISION, _seed_release)
        assert version(engine) == head and release["release_tenant"]

        ids = deploy_upgrade(url, engine, BEFORE, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BEFORE))
        assert version(engine) == BEFORE
        assert _fingerprint(engine, ids) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
