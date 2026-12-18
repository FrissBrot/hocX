"""Deploy-naher Migrationstest für 1820_hitobito_person_fields.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1660_connector_extraction_level),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
REVISION = "1820_hitobito_person_fields"


def _seed(engine) -> dict:
    """Bestand bei 1660: Liste mit zwei Einträgen (ohne die neuen Spalten source/source_key)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1820') RETURNING id")).scalar_one()
        definition = conn.execute(
            text("INSERT INTO list_definition (tenant_id, name, show_in_profile) VALUES (:t, 'Funktionen 1820', true) RETURNING id"),
            {"t": tenant},
        ).scalar_one()
        first = conn.execute(
            text("INSERT INTO list_entry (list_definition_id, values_json) VALUES (:d, '{}'::jsonb) RETURNING id"), {"d": definition},
        ).scalar_one()
        second = conn.execute(
            text("INSERT INTO list_entry (list_definition_id, values_json) VALUES (:d, '{}'::jsonb) RETURNING id"), {"d": definition},
        ).scalar_one()
    return {"definition": definition, "first": first, "second": second}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        # Neue Spalten vorhanden und ab Werk leer (Herkunft NULL = in hocX gepflegt).
        row = conn.execute(text("SELECT source, source_key FROM list_entry WHERE id = :e"), {"e": ids["first"]}).one()
        assert row.source is None and row.source_key is None
        # Eine Zeile als hitobito-verwaltet markieren.
        conn.execute(
            text("UPDATE list_entry SET source = 'hitobito', source_key = :k WHERE id = :e"),
            {"k": "conn-1:Group::Flock::Leader", "e": ids["first"]},
        )
    # CHECK: source akzeptiert nur NULL oder 'hitobito'.
    with pytest.raises(Exception):  # noqa: PT011
        with engine.begin() as conn:
            conn.execute(text("UPDATE list_entry SET source = 'bogus' WHERE id = :e"), {"e": ids["second"]})
    # Teilindex: zweiter Eintrag mit demselben source_key in derselben Liste ist unzulässig.
    with pytest.raises(Exception):  # noqa: PT011
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE list_entry SET source = 'hitobito', source_key = :k WHERE id = :e"),
                {"k": "conn-1:Group::Flock::Leader", "e": ids["second"]},
            )


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1820") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        with engine.begin() as conn:
            count = conn.execute(
                text("SELECT count(*) FROM list_entry WHERE id IN (:a, :b)"), {"a": ids["first"], "b": ids["second"]}
            ).scalar_one()
            assert count == 2
