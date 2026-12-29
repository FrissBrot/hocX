"""Deploy-naher Migrationstest für 2260_supplier_invoice_vat_date (MWST-Datum der Lieferantenrechnung, 1.19).

Schritt direkt vor dieser Migration (wie 2150: die Lieferantenrechnungen gibt es erst seit 2100, ein Seed auf dem Stand
v1.18.0 hätte keine Zeile) mit einer erfassten, teilbezahlten Lieferantenrechnung, einem Skonto und einem Entwurf; dann
``upgrade head`` in EINER Transaktion, Rückbau und erneut Upgrade. Qualitätsregel Finanzen 10: alle bisherigen Spalten
und Beträge bleiben gleich (Fingerabdruck), erfasste Rechnungen bekommen MWST-Datum = Rechnungsdatum (so wie bisher
gebucht und ausgewertet), Entwürfe keines; danach ist das MWST-Datum unveränderlich und die Vorsteuer-Sicht unverändert.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BEFORE = "2250_event_reminders"
IBAN = "CH9300762011623852957"
DAY = date(swiss_today().year, 1, 10)
_SEED = SeedColumns()
_COLUMNS = ("id, status, invoice_date, due_date, total_rappen, net_rappen, vat_rappen, paid_rappen, vat_breakdown, "
            "ledger_entry_id, number")


def _seed(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('MWST-Datum Bestand', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method) VALUES (:t, 'Kasse', 'CHF', true, 'cashbook') "
            "RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        expense = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'material'"), {"b": book}).scalar_one()
        partner = conn.execute(text("INSERT INTO business_partner (tenant_id, kind, name) VALUES (:t, 'organization', 'Alt AG') RETURNING id"),
                               {"t": t}).scalar_one()
        ids = {"t": t, "book": book}
        for key, status in (("open", "open"), ("draft", "draft")):
            inv = conn.execute(text(
                "INSERT INTO supplier_invoice (tenant_id, book_id, partner_id, status, total_rappen, net_rappen, creditor_name, "
                "invoice_date, due_date, captured_at, creditor_iban, creditor_postal_code, creditor_town) VALUES (:t, :b, :p, 'draft', "
                "1000, 1000, 'Alt AG', :d, :due, now(), :iban, '3000', 'Bern') RETURNING id"),
                {"t": t, "b": book, "p": partner, "d": DAY, "due": DAY + timedelta(days=30), "iban": IBAN}).scalar_one()
            conn.execute(text(
                "INSERT INTO supplier_invoice_line (tenant_id, invoice_id, position, description, amount_rappen, net_rappen, "
                "expense_account_id) VALUES (:t, :i, 1, 'Material', 1000, 1000, :e)"), {"t": t, "i": inv, "e": expense})
            if status == "open":
                conn.execute(text("UPDATE supplier_invoice SET status = 'open' WHERE id = :i"), {"i": inv})
                conn.execute(text("INSERT INTO supplier_invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) "
                                  "VALUES (:t, :i, 400, :d, 'manual')"), {"t": t, "i": inv, "d": DAY})
                conn.execute(text("UPDATE supplier_invoice SET status = 'partially_paid', paid_rappen = 400 WHERE id = :i"), {"i": inv})
            ids[key] = inv
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        out = {
            "supplier_invoice": _SEED.row_hash(conn, "supplier_invoice",
                                               f"SELECT {_COLUMNS} FROM supplier_invoice WHERE tenant_id = :t", p),  # noqa: S608 - feste Spalten
        }
        for table in ("supplier_invoice_line", "supplier_invoice_payment"):
            out[table] = _SEED.row_hash(conn, table, f"SELECT * FROM {table} WHERE tenant_id = :t", p)  # noqa: S608 - feste Tabellen
        return out


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    with engine.connect() as conn:
        rows = dict(conn.execute(text("SELECT id, vat_date FROM supplier_invoice WHERE tenant_id = :t"), {"t": ids["t"]}).all())
        assert rows == {ids["open"]: DAY, ids["draft"]: None}
        columns = set(conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'v_assistant_supplier_invoice'")).scalars())
        assert "vat_date" in columns
    # erfasst: MWST-Datum unveränderlich (HX006); MWST-Datum vor dem Rechnungsdatum verboten (CHECK)
    for sql in ("UPDATE supplier_invoice SET vat_date = vat_date + 1 WHERE id = :i",):
        with pytest.raises(Exception, match="supplier_invoice_immutable"):
            with engine.begin() as bad:
                bad.execute(text(sql), {"i": ids["open"]})
    with pytest.raises(Exception, match="ck_supplier_invoice_vat_date"):
        with engine.begin() as bad:
            bad.execute(text("UPDATE supplier_invoice SET vat_date = invoice_date - 1 WHERE id = :i"), {"i": ids["draft"]})
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_with_supplier_data_downgrade_and_upgrade_again():
    with deploy_db("m2260") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BEFORE, _seed)
        _assert_upgraded(engine, ids)
        ok(alembic(url, "downgrade", BEFORE))
        assert _fingerprint(engine, ids) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
