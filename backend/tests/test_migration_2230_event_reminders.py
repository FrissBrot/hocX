"""Deploy-naher Migrationstest für 2230_event_reminders.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2230_event_reminders"


def _seed(engine) -> dict:
    """Bestehende Organisation mit einem Termin (beide berührten Tabellen)."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 2230') RETURNING id")
        event = q("INSERT INTO event (tenant_id, title, event_date, event_category_id) VALUES (:t, 'GV', DATE '2027-03-19', 1) RETURNING id", t=tenant)
    return {"tenant": tenant, "event": event}


def _assert_upgraded(engine, ids: dict) -> None:
    """Nach dem Update aus (R7) mit Vorgabe 2 Tage (R5); Termine ohne Abschaltung."""
    with engine.connect() as conn:
        config = conn.execute(text("SELECT event_reminder_config FROM tenant WHERE id = :id"), {"id": ids["tenant"]}).scalar()
        assert config == {"enabled": False, "days": [2]}
        assert conn.execute(text("SELECT reminders_off FROM event WHERE id = :id"), {"id": ids["event"]}).scalar() is False


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2230") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
