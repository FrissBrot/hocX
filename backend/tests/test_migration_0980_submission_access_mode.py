"""Deploy-naher Migrationstest für 0980_submission_access_mode.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
eine Abgabe mit Link-Zuordnung und persönlichem Link, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "0980_submission_access_mode"


def _seed(engine) -> dict:
    """Bestehende Abgaben: eine über einen Link erreichbar (mit persönlichem Link), eine ohne Link."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Abgabe intern') RETURNING id")).scalar_one()
        link = conn.execute(text(
            "INSERT INTO submission_link (tenant_id, name, token) VALUES (:t, 'Mitglieder', 'tok-0970-migration-abc') RETURNING id"
        ), {"t": tenant}).scalar_one()
        ids = {}
        for key, owner_access in (("linked", "manage"), ("unlinked", "off")):
            ids[key] = conn.execute(text(
                "INSERT INTO submission_assignment (tenant_id, title, public_slug, source_type, owner_access) "
                "VALUES (:t, :title, :slug, 'manual', :oa) RETURNING id"
            ), {"t": tenant, "title": key, "slug": f"m0970-{key}", "oa": owner_access}).scalar_one()
        conn.execute(text("INSERT INTO submission_assignment_link (assignment_id, link_id) VALUES (:a, :l)"), {"a": ids["linked"], "l": link})
    return {"tenant": tenant, "link": link, **ids}


def _assert_upgraded(engine, ids: dict) -> None:
    """Alle bestehenden Abgaben bleiben Link-Abgaben; die Sperren für «intern» greifen."""
    with engine.connect() as conn:
        rows = dict(conn.execute(text(
            "SELECT title, access_mode FROM submission_assignment WHERE tenant_id = :t"
        ), {"t": ids["tenant"]}).all())
        links = conn.execute(text("SELECT count(*) FROM submission_assignment_link WHERE assignment_id = :a"), {"a": ids["linked"]}).scalar_one()
    assert rows == {"linked": "link", "unlinked": "link"}
    assert links == 1
    # Umstellen auf «intern» mit Link-Zuordnung bzw. mit persönlichem Link scheitert
    for statement, assignment in (
        ("UPDATE submission_assignment SET access_mode = 'internal', owner_access = 'off' WHERE id = :a", ids["linked"]),
        ("UPDATE submission_assignment SET access_mode = 'internal', owner_access = 'manage' WHERE id = :a", ids["unlinked"]),
    ):
        with pytest.raises(Exception):
            with engine.begin() as conn:
                conn.execute(text(statement), {"a": assignment})
    # Ohne Link geht es; danach keine Link-Zuordnung mehr
    with engine.begin() as conn:
        conn.execute(text("UPDATE submission_assignment SET access_mode = 'internal' WHERE id = :a"), {"a": ids["unlinked"]})
    with pytest.raises(Exception):
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO submission_assignment_link (assignment_id, link_id) VALUES (:a, :l)"), {"a": ids["unlinked"], "l": ids["link"]})
    with engine.begin() as conn:
        conn.execute(text("UPDATE submission_assignment SET access_mode = 'link' WHERE id = :a"), {"a": ids["unlinked"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m0980") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
