"""Deploy-naher Migrationstest für 2370_event_reminder_template (Erinnerung je Vorlage).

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
REVISION = "2370_event_reminder_template"


def _seed(engine) -> dict:
    """Bestehende Vorlage in einer Organisation (die berührte Tabelle)."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 2370') RETURNING id")
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Leitungsteam') RETURNING id", t=tenant)
    return {"tenant": tenant, "template": template}


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestehende Vorlagen: keine eigenen Zeitpunkte (NULL = Organisation); Prüfregel greift."""
    with engine.connect() as conn:
        assert conn.execute(text("SELECT reminder_config FROM template WHERE id = :id"), {"id": ids["template"]}).scalar() is None
    for bad in ("'[]'::jsonb", "'{\"days\": []}'::jsonb", "'{\"days\": [1,2,3,4]}'::jsonb"):
        with pytest.raises(Exception):  # noqa: B017 - CHECK-Verletzung (IntegrityError)
            with engine.begin() as conn:
                conn.execute(text(f"UPDATE template SET reminder_config = {bad} WHERE id = :id"), {"id": ids["template"]})
    with engine.begin() as conn:
        conn.execute(text("""UPDATE template SET reminder_config = '{"days": [7, 1], "audience": null}'::jsonb WHERE id = :id"""), {"id": ids["template"]})
        conn.execute(text("UPDATE template SET reminder_config = NULL WHERE id = :id"), {"id": ids["template"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2370") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
