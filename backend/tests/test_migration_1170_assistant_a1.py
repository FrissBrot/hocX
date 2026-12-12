"""Deploy-naher Migrationstest für 1170_assistant_a1.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1170_assistant_a1"


def _seed(engine) -> dict:
    """Mandant mit Standardrollen und einer eigenen Rolle (Rechte-Zuordnung), dazu ein Plan
    (plan_feature bleibt ohne das neue Feature)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1170') RETURNING id")).scalar_one()
        custom = conn.execute(
            text("INSERT INTO tenant_role (tenant_id, name) VALUES (:t, 'Eigene Rolle') RETURNING id"), {"t": tenant},
        ).scalar_one()
    return {"tenant": tenant, "custom": custom}


def _assert_upgraded(engine, ids: dict) -> None:
    """Recht für alle Rollen ausser admin (auch eigene), Feature in keinem Plan/Mandant, Plattform
    aus, neue Mandanten bekommen das Recht über die Seed-Funktion, RLS aktiv."""
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'assistant.use'")).scalar() == 1
        holders = set(conn.execute(text(
            "SELECT coalesce(r.system_key, 'custom') FROM tenant_role r JOIN tenant_role_permission p ON p.role_id = r.id "
            "WHERE r.tenant_id = :t AND p.permission_key = 'assistant.use'"), {"t": ids["tenant"]}).scalars())
        assert {"president", "writer", "kassier", "reader", "custom"} <= holders and "admin" not in holders
        assert conn.execute(text("SELECT count(*) FROM tenant_feature WHERE feature_code = 'assistant'")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM plan_feature WHERE feature_code = 'assistant'")).scalar() == 0
        platform = conn.execute(text("SELECT availability, paused FROM assistant_platform")).one()
        assert platform == ("none", False)
        assert conn.execute(text("SELECT count(*) FROM assistant_tenant")).scalar() == 0
        for table in ("assistant_tenant", "assistant_question"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :n"), {"n": table}).scalar() is True
        fresh = conn.execute(text("INSERT INTO tenant (name) VALUES ('Neu nach 1170') RETURNING id")).scalar_one()
        reader_has = conn.execute(text(
            "SELECT count(*) FROM tenant_role r JOIN tenant_role_permission p ON p.role_id = r.id "
            "WHERE r.tenant_id = :t AND r.system_key = 'reader' AND p.permission_key = 'assistant.use'"), {"t": fresh}).scalar()
        assert reader_has == 1
        conn.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": fresh})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1170") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
