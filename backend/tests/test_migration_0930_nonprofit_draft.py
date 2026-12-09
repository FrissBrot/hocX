"""Deploy-naher Migrationstest für 0930_nonprofit_draft.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "0930_nonprofit_draft"


def _seed(engine) -> dict:
    """Schema-Stand 1.13.1: Mandanten und ein offener Antrag (die Tabelle des Entwurfs gibt es noch nicht)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Entwurf A') RETURNING id")).scalar_one()
        other = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Entwurf B') RETURNING id")).scalar_one()
        conn.execute(
            text(
                "INSERT INTO nonprofit_application (tenant_id, tenant_name, legal_form, purpose, contribution, contact_name, "
                "contact_role, confirms_no_profit, confirms_volunteer_led) VALUES (:t, 'A', 'association', 'x', 'y', 'n', 'r', true, true)"
            ),
            {"t": tenant},
        )
    return {"tenant": tenant, "other": other}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.nonprofit_draft'::regclass")).scalar_one()
        assert conn.execute(text("SELECT count(*) FROM pg_policy WHERE polrelid = 'public.nonprofit_draft'::regclass")).scalar_one() == 1
        assert conn.execute(text("SELECT count(*) FROM nonprofit_application WHERE tenant_id = :t"), {"t": ids["tenant"]}).scalar_one() == 1
        conn.execute(text("INSERT INTO nonprofit_draft (tenant_id, purpose) VALUES (:t, 'Entwurf')"), {"t": ids["tenant"]})
        conn.execute(text("DELETE FROM nonprofit_draft"))


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m0930") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
