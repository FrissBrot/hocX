"""Deploy-naher Migrationstest für 2000_project_core.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1660_connector_extraction_level),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.17.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1660_connector_extraction_level"
REVISION = "2000_project_core"


def _seed(engine) -> dict:
    """Mandant mit Standardrollen (Trigger), eigene Rolle, ein Konto und je eine Zeile in allen Tabellen,
    die ``project_id`` bekommen (Termin, Vorlage, Protokoll, Pendenz, Abgabe, Album, Datei)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Projekt-Deploy') RETURNING id")).scalar_one()
        custom = conn.execute(text("INSERT INTO tenant_role (tenant_id, name) VALUES (:t, 'Revision') RETURNING id"), {"t": tenant}).scalar_one()
        user = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Leitung', 'm2000@example.com') RETURNING id"),
            {"t": tenant},
        ).scalar_one()
        event = conn.execute(text(
            "INSERT INTO event (tenant_id, title, event_date, event_category_id) VALUES (:t, 'Lager', '2026-07-01', 1) RETURNING id"),
            {"t": tenant}).scalar_one()
        template = conn.execute(text("INSERT INTO template (tenant_id, name) VALUES (:t, 'Sitzung') RETURNING id"), {"t": tenant}).scalar_one()
        protocol = conn.execute(text(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status) "
            "VALUES (:t, :tpl, 1, 'P-1', '2026-01-01', 'geplant') RETURNING id"), {"t": tenant, "tpl": template}).scalar_one()
        todo = conn.execute(text(
            "INSERT INTO protocol_todo (tenant_id, task, todo_status_id) "
            "VALUES (:t, 'Zelte', (SELECT id FROM todo_status WHERE code = 'open')) RETURNING id"), {"t": tenant}).scalar_one()
        stored = conn.execute(text(
            "INSERT INTO stored_file (tenant_id, original_name, storage_path, mime_type, file_size_bytes) "
            "VALUES (:t, 'plan.pdf', 'x/plan.pdf', 'application/pdf', 1) RETURNING id"), {"t": tenant}).scalar_one()
    return {"tenant": tenant, "custom": custom, "user": user, "event": event, "template": template, "protocol": protocol,
            "todo": todo, "file": stored}


def _role_keys(conn, tenant: int, system_key: str) -> set[str]:
    return set(conn.execute(text(
        "SELECT p.permission_key FROM tenant_role_permission p JOIN tenant_role r ON r.id = p.role_id "
        "WHERE r.tenant_id = :t AND r.system_key = :k"), {"t": tenant, "k": system_key}).scalars())


def _assert_upgraded(engine, ids: dict) -> None:
    tenant = ids["tenant"]
    with engine.begin() as conn:
        for table in ("project", "project_type"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :t"), {"t": table}).scalar_one() is True
        # Bestand bekommt die mitgelieferten Arten; neue Mandanten über den Trigger
        keys = set(conn.execute(text("SELECT system_key FROM project_type WHERE tenant_id = :t"), {"t": tenant}).scalars())
        assert keys == {"camp", "event", "general", "customer_order", "internal"}
        fresh = conn.execute(text("INSERT INTO tenant (name) VALUES ('Projekt-Neu') RETURNING id")).scalar_one()
        assert conn.execute(text("SELECT count(*) FROM project_type WHERE tenant_id = :t"), {"t": fresh}).scalar_one() == 5
        # Rechte: Präsident und Schreibend, eigene Rollen nicht; neue Mandanten ebenso
        for role in ("president", "writer"):
            assert {"projects.read", "projects.manage"} <= _role_keys(conn, tenant, role), role
            assert {"projects.read", "projects.manage"} <= _role_keys(conn, fresh, role), role
        # projects.read bekommt der Leser erst mit 2030 (Entscheid 22.12.2026), verwalten nie
        assert "projects.manage" not in _role_keys(conn, tenant, "reader")
        assert conn.execute(text("SELECT count(*) FROM tenant_role_permission WHERE role_id = :r"), {"r": ids["custom"]}).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM feature WHERE code = 'projects'")).scalar_one() == 1
        # Bestehende Zeilen bleiben unverknüpft; Verknüpfen über den mandantengleichen Fremdschlüssel
        general = conn.execute(text("SELECT id FROM project_type WHERE tenant_id = :t AND system_key = 'general'"), {"t": tenant}).scalar_one()
        number, project = conn.execute(text(
            "INSERT INTO project (tenant_id, title, project_type_id, leader_user_id) VALUES (:t, 'Sola', :ty, :u) RETURNING number, id"),
            {"t": tenant, "ty": general, "u": ids["user"]}).one()
        assert number == 1
        for table, key in (("event", "event"), ("template", "template"), ("protocol", "protocol"), ("protocol_todo", "todo"),
                           ("stored_file", "file")):
            assert conn.execute(text(f"SELECT project_id FROM {table} WHERE id = :id"), {"id": ids[key]}).scalar_one() is None  # sql-ok: feste Tabellennamen im Test
            conn.execute(text(f"UPDATE {table} SET project_id = :p WHERE id = :id"), {"p": project, "id": ids[key]})  # sql-ok: feste Tabellennamen im Test
        # Projekt löschen löst die Verknüpfungen (SET NULL nur der Spalte, tenant_id bleibt)
        conn.execute(text("DELETE FROM project WHERE id = :p"), {"p": project})
        assert conn.execute(text("SELECT tenant_id, project_id FROM event WHERE id = :id"), {"id": ids["event"]}).one() == (tenant, None)
        conn.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": fresh})


def test_seed_roles_match_catalog():
    import importlib.util
    from pathlib import Path

    from app.core.permissions_generated import SYSTEM_ROLE_PERMISSIONS

    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{REVISION}.py"
    spec = importlib.util.spec_from_file_location("m2000", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Zeit-Rechte kamen mit 2010_time_tracking dazu (Vergleich in test_time_tracking.py)
    later = {"time.track", "time.approve", "time.read_all", "time.manage", "billing.manage", "expenses.submit", "expenses.decide"}  # billing.manage: 2390_project_billing
    # Kassier/Leser: 2030_kassier_reader_rights (Vergleich in test_migration_2030_kassier_reader_rights.py)
    later_for_role = {"kassier": {"participants.read", "participants.contact_details", "projects.read"}, "reader": {"projects.read"}}
    for role, keys in module.SYSTEM_ROLES.items():
        assert set(keys) == {key.value for key in SYSTEM_ROLE_PERMISSIONS[role]} - later - later_for_role.get(role, set()), role


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2000") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
