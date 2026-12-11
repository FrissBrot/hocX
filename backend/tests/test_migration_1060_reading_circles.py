"""Deploy-naher Migrationstest für 1060_reading_circles.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1060_reading_circles"


def _seed(engine) -> dict:
    """Mandant mit Vorlage und Protokollen (Entwurf, abgeschlossen) und einer eigenen Rolle - die
    Migration fügt Spalten an protocol/template, neue Tabellen und ein Recht hinzu."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1060') RETURNING id")).scalar_one()
        template = conn.execute(text("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id"), {"t": tenant}).scalar_one()
        protocols = [
            conn.execute(
                text("INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status) "
                     "VALUES (:t, :tpl, 1, :n, DATE '2026-03-01', :s) RETURNING id"),
                {"t": tenant, "tpl": template, "n": number, "s": status},
            ).scalar_one()
            for number, status in (("V-1", "abgeschlossen"), ("V-2", "geplant"))
        ]
    return {"tenant": tenant, "template": template, "protocols": protocols}


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestand ohne Kreis (keine Sichtänderung), Recht vorhanden, Trigger übernimmt den Standard."""
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM protocol WHERE id = ANY(:ids) AND reading_circle_id IS NULL"),
                            {"ids": ids["protocols"]}).scalar() == 2
        assert conn.execute(text("SELECT default_reading_circle_id FROM template WHERE id = :id"), {"id": ids["template"]}).scalar() is None
        assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'reading_circles.manage'")).scalar() == 1
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'circle_member'")).scalar() is True
        circle = conn.execute(text("INSERT INTO circle (tenant_id, name) VALUES (:t, 'Kreis') RETURNING id"), {"t": ids["tenant"]}).scalar_one()
        conn.execute(text("UPDATE template SET default_reading_circle_id = :c WHERE id = :id"), {"c": circle, "id": ids["template"]})
        new = conn.execute(
            text("INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date) "
                 "VALUES (:t, :tpl, 1, 'V-3', DATE '2026-04-01') RETURNING reading_circle_id"),
            {"t": ids["tenant"], "tpl": ids["template"]},
        ).scalar_one()
        assert new == circle
        conn.execute(text("DELETE FROM protocol WHERE protocol_number = 'V-3' AND tenant_id = :t"), {"t": ids["tenant"]})
        conn.execute(text("UPDATE template SET default_reading_circle_id = NULL WHERE id = :id"), {"id": ids["template"]})
        conn.execute(text("DELETE FROM circle WHERE id = :c"), {"c": circle})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1060") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
