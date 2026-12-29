"""Deploy-naher Migrationstest für 1300_track_changes_default_off.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1100_protocol_classification),
Protokolle mit «an» und «aus», dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade.

Erwartet: bestehende Protokolle behalten ihren Wert, neue ohne Angabe starten mit «aus» (Rückbau: «an»).
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1300_track_changes_default_off"

_INSERT = (
    "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status) "
    "VALUES (:t, :tpl, 1, :n, (now() AT TIME ZONE 'Europe/Zurich')::date, :s) RETURNING id"
)


def _seed(engine) -> dict:
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1300') RETURNING id")).scalar_one()
        template = conn.execute(text("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id"), {"t": tenant}).scalar_one()
        on = conn.execute(text(_INSERT), {"t": tenant, "tpl": template, "n": "M-1", "s": "geplant"}).scalar_one()
        off = conn.execute(text(_INSERT), {"t": tenant, "tpl": template, "n": "M-2", "s": "abgeschlossen"}).scalar_one()
        conn.execute(text("UPDATE protocol SET track_changes_enabled = false WHERE id = :i"), {"i": off})
        assert conn.execute(text("SELECT track_changes_enabled FROM protocol WHERE id = :i"), {"i": on}).scalar_one() is True
    return {"tenant": tenant, "template": template, "on": on, "off": off}


def _value(engine, protocol_id: int) -> bool:
    with engine.connect() as conn:
        return conn.execute(text("SELECT track_changes_enabled FROM protocol WHERE id = :i"), {"i": protocol_id}).scalar_one()


def _assert_upgraded(engine, ids: dict) -> None:
    assert _value(engine, ids["on"]) is True
    assert _value(engine, ids["off"]) is False
    with engine.begin() as conn:
        new = conn.execute(text(_INSERT), {"t": ids["tenant"], "tpl": ids["template"], "n": "M-NEU", "s": "geplant"}).scalar_one()
        assert conn.execute(text("SELECT track_changes_enabled FROM protocol WHERE id = :i"), {"i": new}).scalar_one() is False
        conn.execute(text("DELETE FROM protocol WHERE id = :i"), {"i": new})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1300") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
