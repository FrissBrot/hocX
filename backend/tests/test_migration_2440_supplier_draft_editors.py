"""Deploy-naher Migrationstest für 2440_supplier_draft_editors.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Der Backfill (Lieferantenrechnungen erst ab 2100) läuft als
eigener Test vom Vorgänger 2430 aus.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2440_supplier_draft_editors"


def _seed(engine) -> dict:
    """Bestand v1.18.0: Mandant mit Buch (Lieferantenrechnungen gibt es erst ab 2100, siehe Backfill-Test unten)."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Bearbeitende Bestand', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text("INSERT INTO finance_book (tenant_id, name, currency, is_default, method) "
                                 "VALUES (:t, 'Hauptbuch', 'CHF', true, 'cashbook') RETURNING id"), {"t": t}).scalar_one()
    return {"t": t, "book": book}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        col = conn.execute(text(
            "SELECT is_nullable, column_default FROM information_schema.columns "
            "WHERE table_name = 'supplier_invoice' AND column_name = 'draft_editor_ids'")).one()
        assert col[0] == "NO" and "{}" in col[1]
        assert conn.execute(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_supplier_invoice_editors_frozen'")).scalar_one() == 1


def _users(conn, t: int, n: int) -> list[int]:
    return [conn.execute(text("INSERT INTO app_user (tenant_id, email, display_name) VALUES (:t, :e, :d) RETURNING id"),
                         {"t": t, "e": f"m2440-{t}-{i}@example.com", "d": f"Person {i}"}).scalar_one() for i in range(n)]


def test_backfill_from_creator_and_audit():
    """Bestehende Entwürfe: angelegt (created_by) plus Bearbeitende aus dem Audit; Fremd-Mandant und andere Aktionen nicht."""
    with deploy_db("m2440b") as (url, engine):
        ok(alembic(url, "downgrade", "2430_swiss_date_defaults"))
        with engine.begin() as conn:
            t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Bearbeitende Backfill', 'CHF') RETURNING id")).scalar_one()
            other = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Fremd', 'CHF') RETURNING id")).scalar_one()
            book = conn.execute(text("INSERT INTO finance_book (tenant_id, name, currency, is_default, method) "
                                     "VALUES (:t, 'Hauptbuch', 'CHF', true, 'cashbook') RETURNING id"), {"t": t}).scalar_one()
            a, b, c, d = _users(conn, t, 4)
            partner = conn.execute(text("INSERT INTO business_partner (tenant_id, kind, name) VALUES (:t, 'organization', 'Druck AG') "
                                        "RETURNING id"), {"t": t}).scalar_one()
            inv = conn.execute(text("INSERT INTO supplier_invoice (tenant_id, book_id, partner_id, created_by, updated_by) "
                                    "VALUES (:t, :b, :p, :a, :a) RETURNING id"), {"t": t, "b": book, "p": partner, "a": a}).scalar_one()
            empty = conn.execute(text("INSERT INTO supplier_invoice (tenant_id, book_id, partner_id) "
                                      "VALUES (:t, :b, :p) RETURNING id"), {"t": t, "b": book, "p": partner}).scalar_one()
            for tenant, actor, action in ((t, b, "finance_supplier_invoice.updated"), (t, b, "finance_supplier_invoice.updated"),
                                          (t, c, "finance_supplier_invoice.captured"), (other, d, "finance_supplier_invoice.updated")):
                conn.execute(text("INSERT INTO audit_log (tenant_id, actor_user_id, action, entity_type, entity_id) "
                                  "VALUES (:t, :u, :a, 'supplier_invoice', :i)"), {"t": tenant, "u": actor, "a": action, "i": inv})
        ok(alembic(url, "upgrade", "head"))
        with engine.connect() as conn:
            rows = dict(conn.execute(text("SELECT id, draft_editor_ids FROM supplier_invoice WHERE tenant_id = :t"), {"t": t}).all())
        assert rows[inv] == sorted([a, b])
        assert rows[empty] == []


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2440") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
