"""Deploy-naher Migrationstest für 1710_ledger_journal (Journal F2).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand vor 1710 (``1540_list_classification``,
d. h. mit dem Kontenrahmen aus 1700), Daten in ALLEN berührten Tabellen, dann ``alembic upgrade head``
in einer Transaktion; danach Rückbau und erneut Upgrade. Berührt: ``ledger_entry`` (Buchungsnummer,
Storno-Verweis, Backfill in offenem UND abgeschlossenem Jahr), ``ledger_line`` (Termin/Text),
``finance_transaction`` (journal_entry_id), ``finance_receipt`` (nullbare transaction_id + ledger_entry_id),
``ledger_entry_template`` und der Dateikontext.

Besonders geprüft (Lehre 1.13.1): die Übernahme der bestehenden Buchungen reiht Ereignisse des
zurückgestellten Soll=Haben-Triggers ein; die Migration setzt vor den ALTERs ``SET CONSTRAINTS ALL
IMMEDIATE``.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BASE_REVISION = "1540_list_classification"
REVISION = "1710_ledger_journal"


def _seed(engine) -> dict:
    """Mandant mit Kontenrahmen (1700) und Kassenbuch: Geldkonto, Buchungen im abgeschlossenen Vorjahr
    und im laufenden Jahr (über den Spiegel-Trigger als Hauptbuch-Einträge), abgeschlossenes Vorjahr."""
    year = swiss_today().year
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1710') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant})
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:t)"), {"t": tenant})
        account = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, name, currency_label) VALUES (:t, 'Kasse', 'CHF') RETURNING id"),
            {"t": tenant}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_money_account(:a, :t)"), {"a": account, "t": tenant})
        cat = conn.execute(text(
            "SELECT id FROM ledger_account WHERE tenant_id = :t AND template_key = 'member_fees'"), {"t": tenant}).scalar_one()
        insert = text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, :amount, :d, :on, :c) RETURNING id")
        # Vorjahr (wird abgeschlossen) und laufendes Jahr: je Buchung erzeugt der Trigger einen ledger_entry
        conn.execute(insert, {"a": account, "amount": 100, "d": "Vorjahr 1", "on": date(year - 1, 3, 1), "c": cat})
        conn.execute(insert, {"a": account, "amount": 50, "d": "Vorjahr 2", "on": date(year - 1, 5, 1), "c": cat})
        conn.execute(insert, {"a": account, "amount": 30, "d": "Jahr 1", "on": date(year, 2, 1), "c": cat})
        conn.execute(insert, {"a": account, "amount": 20, "d": "Jahr 2", "on": date(year, 4, 1), "c": cat})
        fiscal = conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, start_date, end_date, label, status) VALUES (:t, :s, :e, :l, 'open') RETURNING id"),
            {"t": tenant, "s": date(year - 1, 1, 1), "e": date(year - 1, 12, 31), "l": str(year - 1)}).scalar_one()
        conn.execute(text(
            "UPDATE fiscal_year SET status = 'closed', closed_at = now(), account_snapshot = public.hocx_fiscal_year_snapshot(id) "
            "WHERE id = :y"), {"y": fiscal})
        entries_before = conn.execute(text("SELECT count(*) FROM ledger_entry WHERE tenant_id = :t"), {"t": tenant}).scalar_one()
    return {"tenant": tenant, "account": account, "cat": cat, "year": year, "fiscal": fiscal, "entries_before": entries_before}


def _assert_upgraded(engine, ids: dict) -> None:
    tenant, account, year = ids["tenant"], ids["account"], ids["year"]
    with engine.begin() as conn:
        # Backfill: jede Buchung hat eine Nummer; je Bündel lückenlos ab 1
        rows = conn.execute(text(
            "SELECT entry_number, entry_date FROM ledger_entry WHERE tenant_id = :t ORDER BY entry_date, id"), {"t": tenant}).all()
        assert len(rows) == ids["entries_before"] and all(r.entry_number is not None for r in rows)
        last_year = sorted(r.entry_number for r in rows if r.entry_date < date(year, 1, 1))
        this_year = sorted(r.entry_number for r in rows if r.entry_date >= date(year, 1, 1))
        assert last_year == list(range(1, len(last_year) + 1))  # abgeschlossenes Jahr wird trotzdem nummeriert
        assert this_year == list(range(1, len(this_year) + 1))

        # Neue Spalten / Tabelle vorhanden
        for column in ("reversal_of_entry_id", "reversal_reason", "created_by", "lock_version"):
            assert conn.execute(text(
                "SELECT count(*) FROM information_schema.columns WHERE table_name = 'ledger_entry' AND column_name = :c"),
                {"c": column}).scalar() == 1
        assert conn.execute(text(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'finance_transaction' AND column_name = 'journal_entry_id'")).scalar() == 1
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.ledger_entry_template'::regclass")).scalar()
        assert conn.execute(text(
            "SELECT is_nullable FROM information_schema.columns WHERE table_name = 'finance_receipt' AND column_name = 'transaction_id'")).scalar() == "YES"

        # Buchungsnummer-Trigger für eine neue Buchung im laufenden Jahr: nächste Nummer, keine Lücke
        new_entry = conn.execute(text(
            "INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) VALUES (:t, (SELECT id FROM finance_book WHERE tenant_id = :t AND is_default), :d, 'Neu', 'journal') RETURNING entry_number"),
            {"t": tenant, "d": date(year, 6, 1)}).scalar_one()
        assert new_entry == len(this_year) + 1

        # Quelle «opening» ist jetzt erlaubt (erweiterter CHECK)
        conn.execute(text("INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) VALUES (:t, (SELECT id FROM finance_book WHERE tenant_id = :t AND is_default), :d, 'Eröffnung', 'opening')"),
                     {"t": tenant, "d": date(year, 1, 1)})
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) VALUES (:t, (SELECT id FROM finance_book WHERE tenant_id = :t AND is_default), :d, 'Falsch', 'nonsense')"),
                             {"t": tenant, "d": date(year, 1, 1)})

        # finance_receipt: genau eines von transaction_id / ledger_entry_id (CHECK)
        some_entry = conn.execute(text("SELECT id FROM ledger_entry WHERE tenant_id = :t LIMIT 1"), {"t": tenant}).scalar_one()
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO finance_receipt (tenant_id, transaction_id, ledger_entry_id, stored_file_id) VALUES (:t, NULL, NULL, 1)"),
                    {"t": tenant})

        # HX001 weiterhin: kein ledger_entry ins abgeschlossene Vorjahr
        with pytest.raises(Exception) as exc:
            with conn.begin_nested():
                conn.execute(text("INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) VALUES (:t, (SELECT id FROM finance_book WHERE tenant_id = :t AND is_default), :d, 'Alt', 'journal')"),
                             {"t": tenant, "d": date(year - 1, 6, 1)})
        assert "fiscal_year_closed" in str(exc.value) or "HX001" in str(exc.value)

        # Aufräumen, damit Rückbau und erneutes Upgrade dieselben Daten sehen
        conn.execute(text("DELETE FROM ledger_entry WHERE tenant_id = :t AND description IN ('Neu', 'Eröffnung')"), {"t": tenant})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1710") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
