"""Deploy-naher Migrationstest für 1605_assistant_cost_cap.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags, Daten in
allen berührten Tabellen (Plan, Mandant mit Assistent-Zeile, Person), dann ``alembic upgrade head`` in
einer Transaktion; danach Rückbau und erneut Upgrade. Prüft Spalten, Wächter-Trigger, RLS und die
Löschung der Tageszähler mit der Person.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags (wie test_migration_1600_assistant_credits)
BASE_REVISION = "1100_protocol_classification"
BEFORE = "1600_assistant_credits"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO plan (code, name) VALUES ('mig1605', 'Migration 1605')"))
        tenant = conn.execute(text("INSERT INTO tenant (name, plan_code) VALUES ('Migration Org 1605', 'mig1605') RETURNING id")).scalar_one()
        user = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Mitglied 1605', FALSE) RETURNING id"
        ), {"t": tenant}).scalar_one()
    return {"tenant": tenant, "user": user}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert conn.execute(text("SELECT assistant_cost_cap_rp FROM plan WHERE code = 'mig1605'")).scalar() is None
        conn.execute(text("UPDATE plan SET assistant_cost_cap_rp = 500 WHERE code = 'mig1605'"))
        conn.execute(text("INSERT INTO assistant_tenant (tenant_id) VALUES (:t) ON CONFLICT DO NOTHING"), {"t": ids["tenant"]})
        row = conn.execute(text("SELECT cost_cap_override, cost_cap_rp FROM assistant_tenant WHERE tenant_id = :t"), {"t": ids["tenant"]}).one()
        assert tuple(row) == (False, None)
        # Systemkontext darf setzen, Mandantenkontext nicht
        conn.execute(text("UPDATE assistant_tenant SET cost_cap_override = true, cost_cap_rp = 100 WHERE tenant_id = :t"), {"t": ids["tenant"]})
        conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ids["tenant"])})
        conn.execute(text("UPDATE assistant_tenant SET cost_cap_override = false, cost_cap_rp = NULL, pilot = true WHERE tenant_id = :t"),
                     {"t": ids["tenant"]})
        conn.execute(text("SELECT set_config('app.tenant_id', '', true)"))
        row = conn.execute(text("SELECT cost_cap_override, cost_cap_rp, pilot FROM assistant_tenant WHERE tenant_id = :t"),
                           {"t": ids["tenant"]}).one()
        assert tuple(row) == (True, 100, False)
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("UPDATE plan SET assistant_cost_cap_rp = -1 WHERE code = 'mig1605'"))
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'assistant_help_day'")).scalar() is True
        conn.execute(text("INSERT INTO assistant_help_day (tenant_id, user_id, day, count) VALUES (:t, :u, (now() AT TIME ZONE 'Europe/Zurich')::date, 2)"),
                     {"t": ids["tenant"], "u": ids["user"]})
        # Tageszähler fallen mit der Person (CASCADE)
        person = conn.execute(text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Wegwerf 1605', FALSE) "
                                   "RETURNING id"), {"t": ids["tenant"]}).scalar_one()
        conn.execute(text("INSERT INTO assistant_help_day (tenant_id, user_id, day, count) VALUES (:t, :u, (now() AT TIME ZONE 'Europe/Zurich')::date, 1)"),
                     {"t": ids["tenant"], "u": person})
        conn.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": person})
        assert conn.execute(text("SELECT count(*) FROM assistant_help_day WHERE user_id = :u"), {"u": person}).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM pg_policies WHERE tablename = 'assistant_help_day'")).scalar() == 1
        # Aufräumen für Rückbau/erneutes Upgrade
        conn.execute(text("DELETE FROM assistant_help_day WHERE tenant_id = :t"), {"t": ids["tenant"]})
        conn.execute(text("DELETE FROM assistant_tenant WHERE tenant_id = :t"), {"t": ids["tenant"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1605") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BEFORE))
        with engine.begin() as conn:
            # Wächter nach dem Rückbau wieder wie in 1170 (nur Pilot), Spalten weg
            assert conn.execute(text(
                "SELECT count(*) FROM information_schema.columns WHERE table_name = 'assistant_tenant' AND column_name LIKE 'cost_cap%'"
            )).scalar() == 0
            conn.execute(text("INSERT INTO assistant_tenant (tenant_id, pilot) VALUES (:t, true)"), {"t": ids["tenant"]})
            assert conn.execute(text("SELECT pilot FROM assistant_tenant WHERE tenant_id = :t"), {"t": ids["tenant"]}).scalar() is True
            # Pilot-Schutz im Mandantenkontext bleibt nach dem Rückbau
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(ids["tenant"])})
            conn.execute(text("UPDATE assistant_tenant SET pilot = false WHERE tenant_id = :t"), {"t": ids["tenant"]})
            conn.execute(text("SELECT set_config('app.tenant_id', '', true)"))
            assert conn.execute(text("SELECT pilot FROM assistant_tenant WHERE tenant_id = :t"), {"t": ids["tenant"]}).scalar() is True
            conn.execute(text("DELETE FROM assistant_tenant WHERE tenant_id = :t"), {"t": ids["tenant"]})
        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
