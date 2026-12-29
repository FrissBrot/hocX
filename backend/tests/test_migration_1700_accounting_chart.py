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
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.16.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1350_document_language_merge"
REVISION = "1700_accounting_chart"


def _seed(engine) -> dict:
    """Mandant mit Kassenbuch auf dem Stand v1.16.0: Geldkonto, Kategorien (doppelte Nummer 410 über eine
    eigene Kategorie), Buchungen im Vorjahr und im laufenden Jahr, Storno, Bussen-Kategorie, abgeschlossenes
    Vorjahr mit Schnappschuss, Standardrollen."""
    year = swiss_today().year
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
        # Stornos ohne Kategorie (Fehler seit 1.13): offenes Jahr wird korrigiert, abgeschlossenes bleibt
        open_orig = conn.execute(insert, {"a": account, "amount": -35.80, "d": "Ohne Kat.", "on": date(year, 1, 5), "c": None,
                                          "r": None, "reason": None}).scalar_one()
        open_rev = conn.execute(insert, {"a": account, "amount": 35.80, "d": "Storno ohne Kat.", "on": date(year, 1, 6), "c": None,
                                         "r": open_orig, "reason": "Falsch"}).scalar_one()
        closed_orig = conn.execute(insert, {"a": account, "amount": -10, "d": "Alt ohne Kat.", "on": date(year - 1, 5, 1), "c": None,
                                            "r": None, "reason": None}).scalar_one()
        closed_rev = conn.execute(insert, {"a": account, "amount": 10, "d": "Alt Storno", "on": date(year - 1, 6, 1), "c": None,
                                           "r": closed_orig, "reason": "Falsch"}).scalar_one()
        # Weitere Duplikate: drei gleiche Nummern (Vorlage 330 + zwei eigene), ein archiviertes Duplikat (bleibt)
        own_330 = [conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, kind, number, name, sort_index) VALUES (:t, 'expense', '330', :n, 98) RETURNING id"),
            {"t": tenant, "n": name}).scalar_one() for name in ("Eigene 330 a", "Eigene 330 b")]
        archived_420 = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, kind, number, name, is_archived) VALUES (:t, 'income', '420', 'Alt 420', true) "
            "RETURNING id"), {"t": tenant}).scalar_one()
        # Zweiter Mandant mit denselben Nummern: behält sie (Eindeutigkeit gilt je Mandant)
        other = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1700 b') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:t)"), {"t": other})
        fiscal = conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, start_date, end_date, label, status) VALUES (:t, :s, :e, :l, 'open') RETURNING id"),
            {"t": tenant, "s": date(year - 1, 1, 1), "e": date(year - 1, 12, 31), "l": str(year - 1)}).scalar_one()
        conn.execute(text(
            "UPDATE fiscal_year SET status = 'closed', closed_at = now(), account_snapshot = public.hocx_fiscal_year_snapshot(id) "
            "WHERE id = :y"), {"y": fiscal})
        balance = conn.execute(text("SELECT round(sum(amount) * 100)::bigint FROM finance_transaction WHERE account_id = :a"),
                               {"a": account}).scalar_one()
    return {"tenant": tenant, "own_410": own_410, "account": account, "balance": balance, "old": old, "year": year,
            "fiscal": fiscal, "open": (open_orig, open_rev), "closed": (closed_orig, closed_rev), "own_330": own_330,
            "archived_420": archived_420, "other": other}


def _counter(conn, transaction_id: int, money: int) -> int:
    return conn.execute(text(
        "SELECT l.ledger_account_id FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id "
        "WHERE e.finance_transaction_id = :tx AND l.ledger_account_id <> :m"), {"tx": transaction_id, "m": money}).scalar_one()


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        tenant, account = ids["tenant"], ids["account"]
        # Saldo des Geldkontos im Hauptbuch unverändert = Summe der einfachen Buchungen
        money = conn.execute(text("SELECT id FROM ledger_account WHERE finance_account_id = :a"), {"a": account}).scalar_one()
        ledger = conn.execute(text("SELECT sum(debit_rappen - credit_rappen) FROM ledger_line WHERE ledger_account_id = :m"),
                              {"m": money}).scalar_one()
        assert ledger == ids["balance"] == 11950
        # Duplikat-Regel: die eigene Kategorie verliert die Nummer, die Vorlage behält sie; je Konto im Audit
        rows = dict(conn.execute(text("SELECT id, number FROM ledger_account WHERE tenant_id = :t AND (id = :o OR template_key = 'member_fees')"),
                                 {"t": tenant, "o": ids["own_410"]}).all())
        assert rows[ids["own_410"]] is None and "410" in rows.values()
        numbers = dict(conn.execute(text("SELECT id, number FROM ledger_account WHERE id = ANY(:ids)"),
                                    {"ids": [*ids["own_330"], ids["archived_420"]]}).all())
        assert numbers == {ids["own_330"][0]: None, ids["own_330"][1]: None, ids["archived_420"]: "420"}
        assert conn.execute(text("SELECT number FROM ledger_account WHERE tenant_id = :t AND template_key = 'admin_expense'"),
                            {"t": tenant}).scalar() == "330"
        assert conn.execute(text("SELECT number FROM ledger_account WHERE tenant_id = :t AND template_key = 'member_fees'"),
                            {"t": ids["other"]}).scalar() == "410"
        details = conn.execute(text(
            "SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'finance.account_numbers_deduplicated' ORDER BY id LIMIT 1"),
            {"t": tenant}).scalar_one()
        assert details["cleared"] == 3
        assert {(item["account_id"], item["number"]) for item in details["accounts"]} == {
            (ids["own_410"], "410"), (ids["own_330"][0], "330"), (ids["own_330"][1], "330")}
        assert conn.execute(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'finance.account_numbers_deduplicated'"),
                            {"t": ids["other"]}).scalar() == 0
        # Storno ohne Kategorie: offenes Jahr spiegelt jetzt das Gegenkonto des Originals, abgeschlossenes bleibt
        open_orig, open_rev = ids["open"]
        assert _counter(conn, open_rev, money) == _counter(conn, open_orig, money)
        closed_orig, closed_rev = ids["closed"]
        assert _counter(conn, closed_rev, money) != _counter(conn, closed_orig, money)
        repaired = [row for row in conn.execute(text(
            "SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'finance.reversal_counter_repaired'"),
            {"t": tenant}).scalars()]
        assert any(item["fixed"] == 1 and item["skipped_closed_year"] == 1 for item in repaired)
        # Hauptbuch je Buchung ausgeglichen (Nachweis nach der Korrektur)
        assert conn.execute(text(
            "SELECT count(*) FROM (SELECT entry_id FROM ledger_line WHERE tenant_id = :t GROUP BY entry_id, currency "
            "HAVING sum(debit_rappen) <> sum(credit_rappen)) x"), {"t": tenant}).scalar() == 0
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO ledger_account (tenant_id, book_id, kind, number, name) VALUES (:t, (SELECT id FROM finance_book WHERE tenant_id = :t AND is_default), 'income', '410', 'Doppelt')"),
                             {"t": tenant})
        # Neue Spalten mit Standard; abgeschlossenes Jahr behält seinen Schnappschuss
        assert conn.execute(text("SELECT count(*) FROM ledger_account WHERE tenant_id = :t AND (is_group OR parent_id IS NOT NULL)"),
                            {"t": tenant}).scalar() == 0
        assert conn.execute(text("SELECT jsonb_array_length(account_snapshot) FROM fiscal_year WHERE id = :y"), {"y": ids["fiscal"]}).scalar() > 0
        # Spiegel-Trigger: Bilanzkonto (Aktiven ohne Geldkonto) als Gegenkonto erlaubt
        receivable = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, book_id, kind, name) VALUES (:t, (SELECT id FROM finance_book WHERE tenant_id = :t AND is_default), 'asset', 'Debitoren Test') RETURNING id"), {"t": tenant}).scalar_one()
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
        # Rückbau stellt die beim Update entfernten Nummern wieder her
        with engine.begin() as conn:
            restored = dict(conn.execute(text("SELECT id, number FROM ledger_account WHERE id = ANY(:ids)"),
                                         {"ids": [ids["own_410"], *ids["own_330"]]}).all())
        assert restored == {ids["own_410"]: "410", ids["own_330"][0]: "330", ids["own_330"][1]: "330"}
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
