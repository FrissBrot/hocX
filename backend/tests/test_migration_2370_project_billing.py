"""Deploy-naher Migrationstest für 2370_project_billing.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in den Tabellen, die 2360 erweitert (``invoice``, ``invoice_line``; Projekt und Zeit gibt es erst ab 2000/2010),
dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade. Altdaten unverändert, neue
Tabellen mit RLS, Invarianten-Trigger, Recht für Präsident/Kassier, Feature, Sicht.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2370_project_billing"


COLUMNS = SeedColumns()  # nur Spalten vom Stand des Seeds: neue Spalten (billing_key, timesheet_mode) zählen nicht
_INVOICES = "SELECT * FROM invoice WHERE tenant_id = :t ORDER BY id"
_LINES = "SELECT * FROM invoice_line WHERE tenant_id = :t ORDER BY id"


def _seed(engine) -> dict:
    """Mandant mit Rechnungsentwurf samt Position (Tabellen, die 2360 um Spalten/Trigger erweitert)."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('P8 Altdaten', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method, chart) "
            "VALUES (:t, 'Hauptbuch', 'CHF', true, 'cashbook', 'jugendverein') RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        income = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": book}).scalar_one()
        snapshot = json.dumps({"name": "Pia Dritt", "street": "Gasse 2", "postal_code": "9400", "town": "Rorschach", "country": "CH"})
        creditor = json.dumps({"name": "P8 Altdaten", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
        invoice = conn.execute(text(
            "INSERT INTO invoice (tenant_id, book_id, status, recipient_snapshot, creditor_snapshot, currency, total_rappen, paid_rappen, "
            "reference_type, message) VALUES (:t, :b, 'draft', CAST(:rs AS jsonb), CAST(:cs AS jsonb), 'CHF', 1500, 0, 'NON', 'Beitrag') "
            "RETURNING id"), {"t": t, "b": book, "rs": snapshot, "cs": creditor}).scalar_one()
        conn.execute(text(
            "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen, income_account_id) "
            "VALUES (:t, :i, 1, 'Beitrag', 1, 1500, 1500, :inc)"), {"t": t, "i": invoice, "inc": income})
        fingerprint = (COLUMNS.row_hash(conn, "invoice", _INVOICES, {"t": t}), COLUMNS.row_hash(conn, "invoice_line", _LINES, {"t": t}))
    return {"t": t, "invoice": invoice, "fingerprint": fingerprint}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        t = ids["t"]
        assert (COLUMNS.row_hash(conn, "invoice", _INVOICES, {"t": t}),
                COLUMNS.row_hash(conn, "invoice_line", _LINES, {"t": t})) == ids["fingerprint"]
        assert conn.execute(text("SELECT billing_key, billing_source FROM invoice_line WHERE invoice_id = :i"),
                            {"i": ids["invoice"]}).one() == (None, None)
        for table in ("project_charge", "billing_item"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :r"), {"r": table}).scalar() is True
        assert conn.execute(text("SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'trg_%billing%'")).scalar() >= 6
        # Recht für Präsident und Kassier (bestehende Mandanten und neue über die Seed-Funktion)
        roles = set(conn.execute(text(
            "SELECT r.system_key FROM tenant_role_permission p JOIN tenant_role r ON r.id = p.role_id "
            "WHERE r.tenant_id = :t AND p.permission_key = 'billing.manage'"), {"t": t}).scalars())
        assert roles == {"president", "kassier"}
        assert conn.execute(text("SELECT count(*) FROM feature WHERE code = 'project_billing'")).scalar() == 1
        # Entwurf ohne Leistungen bleibt löschbar (Trigger greift nur mit Leistungen); Sicht ohne Mandant leer
        assert conn.execute(text("SELECT count(*) FROM public.v_assistant_project_billing")).scalar() == 0


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2370") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
