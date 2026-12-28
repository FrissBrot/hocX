"""Deploy-naher Migrationstest für 2470_project_notes_milestones.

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
REVISION = "2470_project_notes_milestones"


def _seed(engine) -> dict:
    """Mandant mit Konto und einer bestehenden Pendenz (Stand 1.18: noch keine Projekte)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Notizen-Deploy') RETURNING id")).scalar_one()
        user = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Leitung', 'm2470@example.com') RETURNING id"),
            {"t": tenant},
        ).scalar_one()
        todo = conn.execute(text(
            "INSERT INTO protocol_todo (tenant_id, task, todo_status_id) "
            "VALUES (:t, 'Zelte', (SELECT id FROM todo_status WHERE code = 'open')) RETURNING id"), {"t": tenant}).scalar_one()
    return {"tenant": tenant, "user": user, "todo": todo}


def _assert_upgraded(engine, ids: dict) -> None:
    tenant = ids["tenant"]
    with engine.begin() as conn:
        # Bestehende Pendenz ohne Markierung
        assert conn.execute(text("SELECT is_milestone FROM protocol_todo WHERE id = :id"), {"id": ids["todo"]}).scalar_one() is False
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'project_note'")).scalar_one() is True
        general = conn.execute(text("SELECT id FROM project_type WHERE tenant_id = :t AND system_key = 'general'"), {"t": tenant}).scalar_one()
        project = conn.execute(text("INSERT INTO project (tenant_id, title, project_type_id) VALUES (:t, 'Sola', :ty) RETURNING id"),
                               {"t": tenant, "ty": general}).scalar_one()
        note = conn.execute(text(
            "INSERT INTO project_note (tenant_id, project_id, body, author_user_id) VALUES (:t, :p, 'Telefon', :u) RETURNING id"),
            {"t": tenant, "p": project, "u": ids["user"]}).scalar_one()
        # Text leer und Projekt eines fremden Mandanten: CHECK bzw. mandantengleicher Fremdschlüssel
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO project_note (tenant_id, project_id, body) VALUES (:t, :p, '')"), {"t": tenant, "p": project})
        other = conn.execute(text("INSERT INTO tenant (name) VALUES ('Notizen-Fremd') RETURNING id")).scalar_one()
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO project_note (tenant_id, project_id, body) VALUES (:t, :p, 'x')"), {"t": other, "p": project})
        # Aufräumen, damit Rückbau und erneutes Upgrade dieselben Bedingungen sehen
        conn.execute(text("DELETE FROM project_note WHERE id = :id"), {"id": note})
        conn.execute(text("DELETE FROM project WHERE id = :id"), {"id": project})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2470") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
