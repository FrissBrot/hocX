"""Deploy-naher Migrationstest für 2020_partner_payer_link (Zahler-Zuordnung, 1.19 GP4).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (v1.17.0,
``1660_connector_extraction_level``) mit einem Verein, dann ``alembic upgrade head`` in EINER Transaktion.
Weil es Beitragsläufe und Geschäftspartner erst später gibt, folgt ein zweiter Schritt direkt vor dieser
Migration (``2010_time_tracking``): Altdaten in ALLEN berührten Tabellen (Beitragslauf mit ausgestellter und
offener Zeile, Rechnung, Mitglieder, Geschäftspartner), dann ``upgrade head``, Rückbau und erneut Upgrade.

Qualitätsregel Finanzen 10: kein Backfill - ein Hash über alle alten Spalten jeder Lauf-Zeile und Rechnung
sowie die Summen bleiben über Upgrade, Rückbau und erneutes Upgrade identisch; die neue Spalte
``payer_partner_id`` ist bei Altdaten leer, die neue Tabelle leer. Danach greifen die neuen Regeln.
"""
from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.17.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1660_connector_extraction_level"
BEFORE = "2010_time_tracking"
REVISION = "2020_partner_payer_link"


def _seed_release(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('GP4 Release', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
    return {"release_tenant": t}


def _seed_finance(engine) -> dict:
    year = swiss_today().year
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('GP4 Altdaten', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method) VALUES (:t, 'Hauptbuch', 'CHF', true, 'cashbook') RETURNING id"
        ), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(CAST(:b AS bigint))"), {"b": book})
        income = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": book}).scalar_one()
        role = conn.execute(text("SELECT id FROM tenant_role WHERE tenant_id = :t AND system_key = 'reader'"), {"t": t}).scalar_one()
        kid = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, first_name, last_name, login_enabled) VALUES (:t, 'Mia Muster', 'Mia', 'Muster', false) RETURNING id"
        ), {"t": t}).scalar_one()
        sibling = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, first_name, last_name, login_enabled) VALUES (:t, 'Leo Muster', 'Leo', 'Muster', false) RETURNING id"
        ), {"t": t}).scalar_one()
        partner = conn.execute(text(
            "INSERT INTO business_partner (tenant_id, kind, first_name, last_name, street, postal_code, town) "
            "VALUES (:t, 'person', 'Pia', 'Muster', 'Weg 1', '9000', 'St. Gallen') RETURNING id"
        ), {"t": t}).scalar_one()
        fy = conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, book_id, start_date, end_date, label, status) VALUES (:t, :b, :s, :e, :l, 'open') RETURNING id"
        ), {"t": t, "b": book, "s": date(year, 1, 1), "e": date(year, 12, 31), "l": str(year)}).scalar_one()
        dues_type = conn.execute(text(
            "INSERT INTO dues_type (tenant_id, book_id, name, amount_rappen, income_account_id, assign_role_id, priority) "
            "VALUES (:t, :b, 'Jahresbeitrag', 8000, :inc, :role, 0) RETURNING id"
        ), {"t": t, "b": book, "inc": income, "role": role}).scalar_one()
        run = conn.execute(text(
            "INSERT INTO dues_run (tenant_id, book_id, fiscal_year_id, title, status, preview_hash) "
            "VALUES (:t, :b, :fy, 'Lauf', 'issuing', 'hash') RETURNING id"
        ), {"t": t, "b": book, "fy": fy}).scalar_one()
        snapshot = json.dumps({"name": "Mia Muster", "street": "Weg 1", "postal_code": "9000", "town": "St. Gallen", "country": "CH", "has_address": True})
        creditor = json.dumps({"name": "GP4 Altdaten", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
        invoice = conn.execute(text(
            "INSERT INTO invoice (tenant_id, book_id, recipient_user_id, recipient_snapshot, creditor_snapshot, currency, total_rappen, "
            "reference_type, status, message) VALUES (:t, :b, :u, CAST(:r AS jsonb), CAST(:c AS jsonb), 'CHF', 8000, 'NON', 'draft', 'Lauf') RETURNING id"
        ), {"t": t, "b": book, "u": kid, "r": snapshot, "c": creditor}).scalar_one()
        conn.execute(text(
            "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen) "
            "VALUES (:t, :i, 1, 'Jahresbeitrag', 1, 8000, 8000)"
        ), {"t": t, "i": invoice})
        conn.execute(text("UPDATE invoice SET status = 'issued', issue_date = (now() AT TIME ZONE 'Europe/Zurich')::date WHERE id = :i"), {"i": invoice})
        issued_item = conn.execute(text(
            "INSERT INTO dues_run_item (tenant_id, run_id, book_id, fiscal_year_id, dues_type_id, user_id, amount_rappen, invoice_id, delivery) "
            "VALUES (:t, :r, :b, :fy, :dt, :u, 8000, :inv, 'print') RETURNING id"
        ), {"t": t, "r": run, "b": book, "fy": fy, "dt": dues_type, "u": kid, "inv": invoice}).scalar_one()
        open_item = conn.execute(text(
            "INSERT INTO dues_run_item (tenant_id, run_id, book_id, fiscal_year_id, dues_type_id, user_id, amount_rappen, delivery) "
            "VALUES (:t, :r, :b, :fy, :dt, :u, 4000, 'print') RETURNING id"
        ), {"t": t, "r": run, "b": book, "fy": fy, "dt": dues_type, "u": sibling}).scalar_one()
    ids = {"t": t, "kid": kid, "sibling": sibling, "partner": partner, "run": run, "invoice": invoice,
           "issued_item": issued_item, "open_item": open_item}
    ids["fingerprint"] = _fingerprint(engine, t)
    return ids


_SEED = SeedColumns()  # Spalten beim Seed festhalten (spätere Migrationen ergänzen Spalten, z. B. 2050 MWST)


def _row_hash(conn, table: str, tenant_id: int, drop: tuple[str, ...] = ()) -> str | None:
    return _SEED.row_hash(conn, table, f"SELECT * FROM {table} WHERE tenant_id = :t", {"t": tenant_id}, drop)  # sql-ok: feste Tabellennamen


def _fingerprint(engine, tenant_id: int) -> dict:
    with engine.connect() as conn:
        sums = conn.execute(text(
            "SELECT count(*), sum(amount_rappen), count(invoice_id) FROM dues_run_item WHERE tenant_id = :t"), {"t": tenant_id}).one()
        invoices = conn.execute(text("SELECT count(*), sum(total_rappen) FROM invoice WHERE tenant_id = :t"), {"t": tenant_id}).one()
        return {
            "items": _row_hash(conn, "dues_run_item", tenant_id, ("payer_partner_id",)),
            "invoices": _row_hash(conn, "invoice", tenant_id),
            "lines": _row_hash(conn, "invoice_line", tenant_id),
            "sums": tuple(int(x or 0) for x in sums), "invoice_sums": tuple(int(x or 0) for x in invoices),
        }


def _assert_upgraded(engine, ids: dict) -> None:
    t = ids["t"]
    assert _fingerprint(engine, t) == ids["fingerprint"]
    # unabhängig aus den Saat-Werten: 2 Zeilen (8000 + 4000), 1 ausgestellt; 1 Rechnung über 8000
    assert ids["fingerprint"]["sums"] == (2, 12000, 1) and ids["fingerprint"]["invoice_sums"] == (1, 8000)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM dues_run_item WHERE tenant_id = :t AND payer_partner_id IS NOT NULL"), {"t": t}).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM partner_payer_link WHERE tenant_id = :t"), {"t": t}).scalar_one() == 0
        for name in ("fk_dues_run_item_payer", "fk_partner_payer_link_member", "fk_partner_payer_link_partner", "ck_partner_payer_link_member"):
            assert conn.execute(text("SELECT count(*) FROM pg_constraint WHERE conname = :n"), {"n": name}).scalar_one() == 1, name
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'partner_payer_link'")).scalar_one() is True
        for function in ("hocx_partner_payer_link_guard", "hocx_partner_payer_member_deleted", "hocx_partner_payer_partner_closed"):
            assert conn.execute(text("SELECT has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p WHERE p.proname = :f"),
                                {"f": function}).scalar_one() is False
    # Altdaten mit den neuen Regeln: offene Zeile darf einen Zahler bekommen, die ausgestellte nicht
    with engine.begin() as conn:
        conn.execute(text("UPDATE dues_run_item SET payer_partner_id = :p WHERE id = :i"), {"p": ids["partner"], "i": ids["open_item"]})
        conn.execute(text("UPDATE dues_run_item SET payer_partner_id = NULL WHERE id = :i"), {"i": ids["open_item"]})
    with pytest.raises(Exception, match="dues_run_item_invoice_frozen"):
        with engine.begin() as bad:
            bad.execute(text("UPDATE dues_run_item SET payer_partner_id = :p WHERE id = :i"), {"p": ids["partner"], "i": ids["issued_item"]})
    # Zuordnung an den Bestandspartner: höchstens eine bestätigte je Mitglied
    with engine.begin() as conn:
        link = conn.execute(text(
            "INSERT INTO partner_payer_link (tenant_id, member_user_id, partner_id, status, confirmed_at) "
            "VALUES (:t, :m, :p, 'confirmed', now()) RETURNING id"), {"t": t, "m": ids["kid"], "p": ids["partner"]}).scalar_one()
    with pytest.raises(Exception, match="uq_partner_payer_link_confirmed"):
        with engine.begin() as bad:
            bad.execute(text(
                "INSERT INTO partner_payer_link (tenant_id, member_user_id, partner_id, status, confirmed_at, valid_from) "
                "VALUES (:t, :m, :p, 'confirmed', now(), (now() AT TIME ZONE 'Europe/Zurich')::date + 1)"), {"t": t, "m": ids["kid"], "p": ids["partner"]})
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM partner_payer_link WHERE id = :i"), {"i": link})


def test_deploy_upgrade_from_last_release_with_dues_data_downgrade_and_upgrade_again():
    with deploy_db("gp4") as (url, engine):
        head = version(engine)
        release = deploy_upgrade(url, engine, BASE_REVISION, _seed_release)
        assert version(engine) == head and release["release_tenant"]

        ids = deploy_upgrade(url, engine, BEFORE, _seed_finance)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BEFORE))
        assert version(engine) == BEFORE
        assert _fingerprint(engine, ids["t"]) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
