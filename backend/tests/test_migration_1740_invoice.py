"""Deploy-naher Migrationstest für 1740_invoice (QR-Rechnung, F4).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1660_connector_extraction_level = v1.17.0) mit Finanzdaten, dann ``alembic upgrade head`` in EINER
Transaktion über 1700 → 1710 → 1720 → 1730 → 1740; danach Rückbau und erneut Upgrade.

Prüft 1740: die vier Rechnungstabellen und die buchweiten Einstellungen auf ``finance_book`` sind da,
das Abo-Feature ``invoicing`` ist im Katalog, der Nummern-Trigger vergibt beim Ausstellen eine
lückenlose Nummer, der Unveränderlichkeits-Trigger (HX006) sperrt Änderungen nach dem Ausstellen,
und der Kind-Mandanten-Wächter (HX003) verhindert eine Position im falschen Mandanten.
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
REVISION = "1740_invoice"


def _seed(engine) -> dict:
    """Ein Verein mit Kassenbuch auf dem Stand v1.17.0 (vor F1–FB), damit 1730 ein Standard-Buch
    anlegt, in dem 1740 geprüft werden kann."""
    year = swiss_today().year
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Inv Org', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant})
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:t)"), {"t": tenant})
        acc = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, name, currency_label) VALUES (:t, 'Kasse', 'CHF') RETURNING id"),
            {"t": tenant}).scalar_one()
        conn.execute(text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, 100, 'Beitrag', :on, (SELECT id FROM ledger_account WHERE tenant_id = :t AND template_key = 'member_fees'))"),
            {"a": acc, "on": date(year, 3, 1), "t": tenant})
        other = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Other Org', 'CHF') RETURNING id")).scalar_one()
    return {"tenant": tenant, "other": other}


_SNAP = json.dumps({"name": "Pia Muster", "street": "Grosse Marktgasse", "building_number": "28",
                    "postal_code": "9400", "town": "Rorschach", "country": "CH"})
_CRED = json.dumps({"name": "Inv Org", "iban": "CH4431999123000889012", "iban_type": "qr_iban",
                    "postal_code": "2501", "town": "Biel", "country": "CH"})


def _assert_upgraded(engine, ids: dict) -> None:
    tenant = ids["tenant"]
    with engine.begin() as conn:
        # buchweite Einstellungen auf finance_book
        cols = {
            r[0] for r in conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'finance_book'"))
        }
        assert {"qr_iban", "invoice_prefix", "payment_terms_days"} <= cols
        book = conn.execute(text("SELECT id, payment_terms_days FROM finance_book WHERE tenant_id = :t AND is_default"), {"t": tenant}).one()
        book_id, terms = book
        assert terms == 30  # Default

        # Abo-Feature invoicing im Katalog
        assert conn.execute(text("SELECT count(*) FROM feature WHERE code = 'invoicing'")).scalar_one() == 1

        # alle vier Tabellen vorhanden
        tables = {r[0] for r in conn.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'invoice%'"))}
        assert {"invoice", "invoice_line", "invoice_payment", "invoice_delivery"} <= tables

        # Entwurf anlegen und ausstellen -> Nummer vom Trigger
        inv = conn.execute(text(
            "INSERT INTO invoice (tenant_id, book_id, recipient_snapshot, creditor_snapshot, currency, total_rappen, "
            "reference_type, status) VALUES (:t, :b, CAST(:r AS jsonb), CAST(:c AS jsonb), 'CHF', 5000, 'NON', 'draft') RETURNING id"),
            {"t": tenant, "b": book_id, "r": _SNAP, "c": _CRED}).scalar_one()
        conn.execute(text("INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen) "
                          "VALUES (:t, :i, 1, 'Beitrag', 1, 5000, 5000)"), {"t": tenant, "i": inv})
        conn.execute(text("UPDATE invoice SET status = 'issued', issue_date = (now() AT TIME ZONE 'Europe/Zurich')::date, payable_rounding_rappen = 0 WHERE id = :i"), {"i": inv})
        number = conn.execute(text("SELECT number FROM invoice WHERE id = :i"), {"i": inv}).scalar_one()
        assert number and number.endswith("-0001"), number

    # HX006: Betrag nach dem Ausstellen nicht änderbar
    with engine.connect() as conn:
        trans = conn.begin()
        with pytest.raises(DBAPIError):
            conn.execute(text("UPDATE invoice SET total_rappen = 1 WHERE tenant_id = :t"), {"t": tenant})
        trans.rollback()

    # HX003: Position im falschen Mandanten (Kind-Wächter)
    with engine.connect() as conn:
        trans = conn.begin()
        inv = conn.execute(text("SELECT id FROM invoice WHERE tenant_id = :t LIMIT 1"), {"t": tenant}).scalar_one()
        with pytest.raises(DBAPIError):
            conn.execute(text("INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen) "
                              "VALUES (:other, :i, 2, 'X', 1, 1, 1)"), {"other": ids["other"], "i": inv})
        trans.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1740") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
