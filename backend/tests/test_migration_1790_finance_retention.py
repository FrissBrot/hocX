"""Deploy-naher Migrationstest für 1790_finance_retention.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1660_connector_extraction_level = v1.17.0), Daten in den berührten Tabellen (tenant_retention_policy,
retention_proposal), dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut
Upgrade. Prüft die Pflichtfrist finance_years (NOT NULL DEFAULT 10, CHECK >= 10) und die neue
Vorschlagsart ``finance_year``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
REVISION = "1790_finance_retention"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Aufbewahrung') RETURNING id")).scalar_one()
        conn.execute(
            text("INSERT INTO tenant_retention_policy (tenant_id, submissions_months, auto_apply) VALUES (:t, 12, false)"),
            {"t": tenant},
        )
        # Bestehender Vorschlag der alten Arten - die Umstellung der CHECK-Bedingung darf ihn nicht brechen.
        conn.execute(
            text("INSERT INTO retention_proposal (tenant_id, kind, subject_id, status) VALUES (:t, 'submission_upload', 1, 'open')"),
            {"t": tenant},
        )
    return {"tenant": tenant}


def _assert_upgraded(engine, ids: dict) -> None:
    tenant = ids["tenant"]
    with engine.begin() as conn:
        # finance_years backfilled auf 10 (Pflichtfrist, immer aktiv).
        assert conn.execute(text("SELECT finance_years FROM tenant_retention_policy WHERE tenant_id = :t"), {"t": tenant}).scalar_one() == 10
        # Neue Vorschlagsart finance_year ist erlaubt; alte Vorschläge bleiben gültig.
        conn.execute(
            text("INSERT INTO retention_proposal (tenant_id, kind, subject_id, status) VALUES (:t, 'finance_year', 42, 'open') "
                 "ON CONFLICT (tenant_id, kind, subject_id) DO NOTHING"),
            {"t": tenant},
        )
        assert conn.execute(
            text("SELECT count(*) FROM retention_proposal WHERE tenant_id = :t AND kind = 'finance_year'"), {"t": tenant}
        ).scalar_one() == 1
    # CHECK >= 10 greift (eigene Transaktion, die scheitern darf).
    with pytest.raises(Exception):
        with engine.begin() as bad:
            bad.execute(text("UPDATE tenant_retention_policy SET finance_years = 9 WHERE tenant_id = :t"), {"t": tenant})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1790") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
