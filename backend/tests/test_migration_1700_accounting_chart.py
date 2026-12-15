"""Deploy-naher Migrationstest für 1700_accounting_chart.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1350_document_language_merge),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Berührt: ``ledger_account`` (Gruppen, Nummern-Index,
Duplikate), Spiegel-Trigger, Schnappschuss, ``tenant_finance_settings``, Rechte (Kassier) und Features.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.16.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1350_document_language_merge"
REVISION = "1700_accounting_chart"


def _seed(engine) -> dict:
    """Mandant mit Kassenbuch auf dem Stand v1.16.0: Geldkonto, Kategorien (doppelte Nummer 410 über eine
    eigene Kategorie), Buchungen im Vorjahr und im laufenden Jahr, Storno, Bussen-Kategorie, abgeschlossenes
    Vorjahr mit Schnappschuss, Standardrollen."""
    year = date.today().year
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1700') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant})
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:t)"), {"t": tenant})
        own_410 = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, kind, number, name, sort_index) VALUES (:t, 'income', '410', 'Eigene 410', 99) "
            "RETURNING id"), {"t": tenant}).scalar_one()
        account = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, name, currency_label) VALUES (:t, 'Kasse', 'CHF') RETURNING id"),
            {"t": tenant}).scalar_one()
        cat = lambda key: conn.execute(text(  # noqa: E731
            "SELECT id FROM ledger_account WHERE tenant_id = :t AND template_key = :k"), {"t": tenant, "k": key}).scalar_one()
        insert = text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, reversal_of_id, reversal_reason) "
            "VALUES (:a, :amount, :d, :on, :c, :r, :reason) RETURNING id")
        old = conn.execute(insert, {"a": account, "amount": 100, "d": "Beitrag", "on": date(year - 1, 3, 1), "c": cat("member_fees"),
                                    "r": None, "reason": None}).scalar_one()
        conn.execute(insert, {"a": account, "amount": 12.5, "d": "Busse", "on": date(year - 1, 4, 1), "c": cat("fines"),
                              "r": None, "reason": None})
        spent = conn.execute(insert, {"a": account, "amount": -20.05, "d": "Material", "on": date(year, 1, 2), "c": cat("material"),
                                      "r": None, "reason": None}).scalar_one()
        conn.execute(insert, {"a": account, "amount": 20.05, "d": "Storno", "on": date(year, 1, 3), "c": cat("material"),
                              "r": spent, "reason": "Fehlbuchung"})
        conn.execute(insert, {"a": account, "amount": 7, "d": "Eigene", "on": date(year, 1, 4), "c": own_410, "r": None, "reason": None})
        fiscal = conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, start_date, end_date, label, status) VALUES (:t, :s, :e, :l, 'open') RETURNING id"),
            {"t": tenant, "s": date(year - 1, 1, 1), "e": date(year - 1, 12, 31), "l": str(year - 1)}).scalar_one()
        conn.execute(text(
            "UPDATE fiscal_year SET status = 'closed', closed_at = now(), account_snapshot = public.hocx_fiscal_year_snapshot(id) "
            "WHERE id = :y"), {"y": fiscal})
        balance = conn.execute(text("SELECT round(sum(amount) * 100)::bigint FROM finance_transaction WHERE account_id = :a"),
                               {"a": account}).scalar_one()
    return {"tenant": tenant, "own_410": own_410, "account": account, "balance": balance, "old": old, "year": year,
            "fiscal": fiscal}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        tenant, account = ids["tenant"], ids["account"]
        # Saldo des Geldkontos im Hauptbuch unverändert = Summe der einfachen Buchungen
        money = conn.execute(text("SELECT id FROM ledger_account WHERE finance_account_id = :a"), {"a": account}).scalar_one()
        ledger = conn.execute(text("SELECT sum(debit_rappen - credit_rappen) FROM ledger_line WHERE ledger_account_id = :m"),
                              {"m": money}).scalar_one()
        assert ledger == ids["balance"] == 11950
        # Duplikat-Regel: die eigene Kategorie verliert die Nummer, die Vorlage behält sie; Zähler im Audit
        rows = dict(conn.execute(text("SELECT id, number FROM ledger_account WHERE tenant_id = :t AND (id = :o OR template_key = 'member_fees')"),
                                 {"t": tenant, "o": ids["own_410"]}).all())
        assert rows[ids["own_410"]] is None and "410" in rows.values()
        assert conn.execute(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'finance.account_numbers_deduplicated'"),
                            {"t": tenant}).scalar() >= 1
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO ledger_account (tenant_id, kind, number, name) VALUES (:t, 'income', '410', 'Doppelt')"),
                             {"t": tenant})
        # Neue Spalten mit Standard; abgeschlossenes Jahr behält seinen Schnappschuss
        assert conn.execute(text("SELECT count(*) FROM ledger_account WHERE tenant_id = :t AND (is_group OR parent_id IS NOT NULL)"),
                            {"t": tenant}).scalar() == 0
        assert conn.execute(text("SELECT jsonb_array_length(account_snapshot) FROM fiscal_year WHERE id = :y"), {"y": ids["fiscal"]}).scalar() > 0
        # Spiegel-Trigger: Bilanzkonto (Aktiven ohne Geldkonto) als Gegenkonto erlaubt
        receivable = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, kind, name) VALUES (:t, 'asset', 'Debitoren Test') RETURNING id"), {"t": tenant}).scalar_one()
        tx = conn.execute(text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, 30, 'Zahlung Debitor', :on, :c) RETURNING id"), {"a": account, "on": date(ids["year"], 2, 1), "c": receivable}).scalar_one()
        lines = conn.execute(text(
            "SELECT l.ledger_account_id, l.debit_rappen, l.credit_rappen FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id "
            "WHERE e.finance_transaction_id = :tx"), {"tx": tx}).all()
        assert {tuple(row) for row in lines} == {(money, 3000, 0), (receivable, 0, 3000)}
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        # HX001 weiterhin: im abgeschlossenen Vorjahr keine Buchung
        with pytest.raises(Exception) as exc:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                    "VALUES (:a, 5, 'alt', :on, :c)"), {"a": account, "on": date(ids["year"] - 1, 6, 1), "c": receivable})
        assert "fiscal_year_closed" in str(exc.value)
        # Rechte, Features, Einstellungen
        assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'finances.close'")).scalar() == 1
        # Kein Standardrollen-Seed (MFA-Pflicht für alle Kassiere vermieden)
        assert conn.execute(text(
            "SELECT count(*) FROM tenant_role_permission WHERE permission_key = 'finances.close'")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM feature WHERE code = 'accounting'")).scalar() == 1
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.tenant_finance_settings'::regclass")).scalar()
        # Aufräumen der Testbuchung (offenes Jahr), damit Rückbau und erneutes Upgrade dieselben Daten sehen
        conn.execute(text("DELETE FROM finance_transaction WHERE id = :tx"), {"tx": tx})
        conn.execute(text("DELETE FROM ledger_account WHERE id = :r"), {"r": receivable})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1700") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
