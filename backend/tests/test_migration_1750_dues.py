"""Deploy-naher Migrationstest für 1750_dues (Beiträge/Rechnungslauf, F5).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1660_connector_extraction_level = v1.17.0) mit Finanzdaten, dann ``alembic upgrade head`` in EINER
Transaktion über 1700 → 1710 → 1720 → 1730 → 1740 → 1750; danach Rückbau und erneut Upgrade.

Prüft 1750: die drei Beitrags-Tabellen sind da, der Doppelrechnungs-Teilindex
``uq_dues_run_item_year`` verhindert eine zweite ausgestellte Rechnung je (Jahr, Beitragsart, Person)
ausserhalb eines Nachlaufs, der Wächter ``hocx_dues_run_item_guard`` friert eine gesetzte
``invoice_id`` ein und verhindert Zeilen im falschen Mandanten/Buch.
"""
from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
REVISION = "1750_dues"

_SNAP = json.dumps({"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH"})
_CRED = json.dumps({"name": "Inv Org", "iban": "CH4431999123000889012", "iban_type": "qr_iban",
                    "postal_code": "2501", "town": "Biel", "country": "CH"})


def _seed(engine) -> dict:
    """Ein Verein mit Kassenbuch auf dem Stand v1.17.0 (wie der 1740-Test), plus zwei Mitglieder."""
    year = swiss_today().year
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Dues Org', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant})
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:t)"), {"t": tenant})
        acc = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, name, currency_label) VALUES (:t, 'Kasse', 'CHF') RETURNING id"),
            {"t": tenant}).scalar_one()
        conn.execute(text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, 100, 'Beitrag', :on, (SELECT id FROM ledger_account WHERE tenant_id = :t AND template_key = 'member_fees'))"),
            {"a": acc, "on": date(year, 3, 1), "t": tenant})
        member_a = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Pia Muster', 'pia@example.com') RETURNING id"),
            {"t": tenant}).scalar_one()
        member_b = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Max Muster', 'max@example.com') RETURNING id"),
            {"t": tenant}).scalar_one()
        other = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Other Org', 'CHF') RETURNING id")).scalar_one()
    return {"tenant": tenant, "member_a": member_a, "member_b": member_b, "other": other}


def _invoice(conn, tenant: int, book: int) -> int:
    inv = conn.execute(text(
        "INSERT INTO invoice (tenant_id, book_id, recipient_snapshot, creditor_snapshot, currency, total_rappen, "
        "reference_type, status) VALUES (:t, :b, CAST(:r AS jsonb), CAST(:c AS jsonb), 'CHF', 5000, 'NON', 'draft') RETURNING id"),
        {"t": tenant, "b": book, "r": _SNAP, "c": _CRED}).scalar_one()
    conn.execute(text("INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen) "
                      "VALUES (:t, :i, 1, 'Beitrag', 1, 5000, 5000)"), {"t": tenant, "i": inv})
    conn.execute(text("UPDATE invoice SET status = 'issued', issue_date = (now() AT TIME ZONE 'Europe/Zurich')::date, payable_rounding_rappen = 0 WHERE id = :i"), {"i": inv})
    return inv


def _assert_upgraded(engine, ids: dict) -> None:
    tenant = ids["tenant"]
    year = swiss_today().year
    with engine.begin() as conn:
        tables = {r[0] for r in conn.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'dues\\_%'"))}
        assert {"dues_type", "dues_run", "dues_run_item"} <= tables

        book = conn.execute(text("SELECT id FROM finance_book WHERE tenant_id = :t AND is_default"), {"t": tenant}).scalar_one()
        income = conn.execute(text(
            "SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": book}).scalar_one()
        role = conn.execute(text(
            "SELECT id FROM tenant_role WHERE tenant_id = :t AND system_key = 'reader'"), {"t": tenant}).scalar_one()
        # fiscal_year (Tabelle aus 0860, unterhalb BASE_REVISION) überlebt den Downgrade-Zyklus; der
        # Test läuft zweimal -> idempotent anlegen (ON CONFLICT), sonst kollidiert uq_fiscal_year_start.
        conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, book_id, start_date, end_date, label, status) "
            "VALUES (:t, :b, :s, :e, :l, 'open') ON CONFLICT (book_id, start_date) DO NOTHING"),
            {"t": tenant, "b": book, "s": date(year, 1, 1), "e": date(year, 12, 31), "l": str(year)})
        fy = conn.execute(text(
            "SELECT id FROM fiscal_year WHERE book_id = :b AND start_date = :s"),
            {"b": book, "s": date(year, 1, 1)}).scalar_one()
        dues_type = conn.execute(text(
            "INSERT INTO dues_type (tenant_id, book_id, name, amount_rappen, income_account_id, assign_role_id, priority) "
            "VALUES (:t, :b, 'Jahresbeitrag', 5000, :inc, :role, 0) RETURNING id"),
            {"t": tenant, "b": book, "inc": income, "role": role}).scalar_one()
        run = conn.execute(text(
            "INSERT INTO dues_run (tenant_id, book_id, fiscal_year_id, title, status, preview_hash) "
            "VALUES (:t, :b, :fy, 'Lauf', 'issuing', 'hash') RETURNING id"),
            {"t": tenant, "b": book, "fy": fy}).scalar_one()
        inv = _invoice(conn, tenant, book)
        # Erste ausgestellte Zeile für (Jahr, Beitragsart, Mitglied A): ok.
        conn.execute(text(
            "INSERT INTO dues_run_item (tenant_id, run_id, book_id, fiscal_year_id, dues_type_id, user_id, amount_rappen, invoice_id) "
            "VALUES (:t, :r, :b, :fy, :dt, :u, 5000, :inv)"),
            {"t": tenant, "r": run, "b": book, "fy": fy, "dt": dues_type, "u": ids["member_a"], "inv": inv})

    # Doppelrechnungs-Schutz: zweite ausgestellte Zeile für dasselbe (Jahr, Beitragsart, Mitglied A)
    # in einem NICHT-Nachlauf-Lauf wird vom Teilindex abgelehnt.
    with engine.connect() as conn:
        trans = conn.begin()
        book = conn.execute(text("SELECT id FROM finance_book WHERE tenant_id = :t AND is_default"), {"t": tenant}).scalar_one()
        fy = conn.execute(text("SELECT id FROM fiscal_year WHERE tenant_id = :t LIMIT 1"), {"t": tenant}).scalar_one()
        dues_type = conn.execute(text("SELECT id FROM dues_type WHERE tenant_id = :t LIMIT 1"), {"t": tenant}).scalar_one()
        run2 = conn.execute(text(
            "INSERT INTO dues_run (tenant_id, book_id, fiscal_year_id, title, status, preview_hash) "
            "VALUES (:t, :b, :fy, 'Lauf 2', 'issuing', 'hash') RETURNING id"),
            {"t": tenant, "b": book, "fy": fy}).scalar_one()
        inv2 = _invoice(conn, tenant, book)
        with pytest.raises(DBAPIError):
            conn.execute(text(
                "INSERT INTO dues_run_item (tenant_id, run_id, book_id, fiscal_year_id, dues_type_id, user_id, amount_rappen, invoice_id) "
                "VALUES (:t, :r, :b, :fy, :dt, :u, 5000, :inv)"),
                {"t": tenant, "r": run2, "b": book, "fy": fy, "dt": dues_type, "u": ids["member_a"], "inv": inv2})
        trans.rollback()

    # HX006: eine gesetzte invoice_id lässt sich nicht umschreiben (Idempotenz-Verteidigung).
    with engine.connect() as conn:
        trans = conn.begin()
        with pytest.raises(DBAPIError):
            conn.execute(text("UPDATE dues_run_item SET invoice_id = invoice_id + 1 WHERE tenant_id = :t"), {"t": tenant})
        trans.rollback()

    # HX003: Zeile im falschen Mandanten (Kind-Wächter gegen den Lauf).
    with engine.connect() as conn:
        trans = conn.begin()
        run = conn.execute(text("SELECT id FROM dues_run WHERE tenant_id = :t LIMIT 1"), {"t": tenant}).scalar_one()
        book = conn.execute(text("SELECT book_id FROM dues_run WHERE id = :r"), {"r": run}).scalar_one()
        fy = conn.execute(text("SELECT fiscal_year_id FROM dues_run WHERE id = :r"), {"r": run}).scalar_one()
        dues_type = conn.execute(text("SELECT id FROM dues_type WHERE tenant_id = :t LIMIT 1"), {"t": tenant}).scalar_one()
        with pytest.raises(DBAPIError):
            conn.execute(text(
                "INSERT INTO dues_run_item (tenant_id, run_id, book_id, fiscal_year_id, dues_type_id, user_id, amount_rappen) "
                "VALUES (:other, :r, :b, :fy, :dt, :u, 5000)"),
                {"other": ids["other"], "r": run, "b": book, "fy": fy, "dt": dues_type, "u": ids["member_b"]})
        trans.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1750") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
