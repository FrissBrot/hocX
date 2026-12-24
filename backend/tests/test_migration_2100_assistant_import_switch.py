"""Deploy-naher Migrationstest für 2100_assistant_import_switch.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2100_assistant_import_switch"

COLUMNS = SeedColumns()
_ROWS = "SELECT tenant_id AS id, * FROM assistant_tenant WHERE tenant_id = ANY(:t)"


def _seed(engine) -> dict:
    """Zwei Organisationen mit Assistent-Einstellungen (eine mit Datenfragen und Verlauf, eine aus)."""
    with engine.begin() as conn:
        tenants = []
        for name in ("I4 An", "I4 Aus"):
            t = conn.execute(text("INSERT INTO tenant (name) VALUES (:n) RETURNING id"), {"n": name}).scalar_one()
            conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
            tenants.append(t)
        conn.execute(text(
            "INSERT INTO assistant_tenant (tenant_id, enabled, data_enabled, history_days) VALUES (:a, true, true, 7), (:b, false, false, 0)"
        ), {"a": tenants[0], "b": tenants[1]})
        fingerprint = COLUMNS.row_hash(conn, "assistant_tenant", _ROWS, {"t": tenants})
    return {"tenants": tenants, "hash": fingerprint}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert COLUMNS.row_hash(conn, "assistant_tenant", _ROWS, {"t": ids["tenants"]}) == ids["hash"]
        values = conn.execute(text("SELECT import_enabled FROM assistant_tenant WHERE tenant_id = ANY(:t)"), {"t": ids["tenants"]}).scalars().all()
        assert values == [False, False]


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2100") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
