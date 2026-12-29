"""Deploy-naher Migrationstest für 0960_todo_collective.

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
REVISION = "0960_todo_collective"


def _seed(engine) -> dict:
    """Bestehende Pendenzen auf dem Stand v1.13.1: im Protokollblock (Reihenfolge 0/1) und ohne
    Protokoll, eine davon gemeinsam für zwei Personen (protocol_todo_assignee)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Sammelpendenz') RETURNING id")).scalar_one()
        people = [
            conn.execute(text(
                "INSERT INTO app_user (tenant_id, first_name, last_name, display_name, email, password_hash) "
                "VALUES (:t, :f, 'Muster', :d, :e, 'x') RETURNING id"
            ), {"t": tenant, "f": name, "d": f"{name} Muster", "e": f"{name.lower()}-0960@example.com"}).scalar_one()
            for name in ("Lea", "Nico")
        ]
        template = conn.execute(text("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id"), {"t": tenant}).scalar_one()
        protocol = conn.execute(text(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status) "
            "VALUES (:t, :tpl, 1, 'MIG-0960', (now() AT TIME ZONE 'Europe/Zurich')::date, 'abgeschlossen') RETURNING id"
        ), {"t": tenant, "tpl": template}).scalar_one()
        element = conn.execute(text(
            "INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot) VALUES (:p, 0, 'Traktandum') RETURNING id"
        ), {"p": protocol}).scalar_one()
        type_id = conn.execute(text("SELECT id FROM element_type WHERE code = 'todo'")).scalar_one()
        render_id = conn.execute(text("SELECT min(id) FROM render_type")).scalar_one()
        block = conn.execute(text(
            "INSERT INTO protocol_element_block (protocol_element_id, element_type_id, render_type_id, title_snapshot, "
            "is_editable_snapshot, sort_index) VALUES (:e, :et, :rt, 'Pendenzen', true, 0) RETURNING id"
        ), {"e": element, "et": type_id, "rt": render_id}).scalar_one()
        todos = {}
        for key, block_id, sort_index, status in (("block0", block, 0, 1), ("block1", block, 1, 3), ("free", None, 0, 2)):
            todos[key] = conn.execute(text(
                "INSERT INTO protocol_todo (tenant_id, protocol_element_block_id, sort_index, task, todo_status_id, assigned_participant_id) "
                "VALUES (:t, :b, :s, :task, :st, :p) RETURNING id"
            ), {"t": tenant, "b": block_id, "s": sort_index, "task": key, "st": status, "p": people[0]}).scalar_one()
        for index, person in enumerate(people):
            conn.execute(text(
                "INSERT INTO protocol_todo_assignee (protocol_todo_id, participant_id, sort_index) VALUES (:todo, :p, :s)"
            ), {"todo": todos["free"], "p": person, "s": index})
        rows = _todo_rows(conn, tenant)
    return {"tenant": tenant, "people": people, "block": block, "todos": todos, "rows": rows}


def _todo_rows(conn, tenant: int) -> list[tuple]:
    return [tuple(row) for row in conn.execute(text(
        "SELECT t.id, t.protocol_element_block_id, t.sort_index, t.task, t.todo_status_id, t.assigned_participant_id, "
        "(SELECT array_agg(a.participant_id ORDER BY a.sort_index) FROM protocol_todo_assignee a WHERE a.protocol_todo_id = t.id) "
        "FROM protocol_todo t WHERE t.tenant_id = :t ORDER BY t.id"
    ), {"t": tenant})]


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestand unverändert und «gemeinsam»; Reihenfolge im Block weiter eindeutig."""
    with engine.connect() as conn:
        assert _todo_rows(conn, ids["tenant"]) == ids["rows"]
        modes = conn.execute(text(
            "SELECT DISTINCT completion_mode, parent_id FROM protocol_todo WHERE tenant_id = :t"
        ), {"t": ids["tenant"]}).all()
        assert [tuple(row) for row in modes] == [("shared", None)]
        with pytest.raises(Exception):
            with conn.begin():
                conn.execute(text(
                    "INSERT INTO protocol_todo (tenant_id, protocol_element_block_id, sort_index, task, todo_status_id) "
                    "VALUES (:t, :b, 0, 'Doppelt', 1)"
                ), {"t": ids["tenant"], "b": ids["block"]})


def _collective_round_trip(engine, ids: dict) -> int:
    """Sammelpendenz per SQL: Kinder teilen die Position der Eltern, Status folgt den Kindern,
    fremder Mandant als Eltern abgelehnt."""
    with engine.begin() as conn:
        parent = ids["todos"]["block0"]
        conn.execute(text(
            "UPDATE protocol_todo SET completion_mode = 'individual', assigned_participant_id = NULL WHERE id = :id"
        ), {"id": parent})
        children = [
            conn.execute(text(
                "INSERT INTO protocol_todo (tenant_id, protocol_element_block_id, sort_index, task, todo_status_id, "
                "assigned_participant_id, parent_id) VALUES (:t, :b, 0, 'block0', 1, :p, :parent) RETURNING id"
            ), {"t": ids["tenant"], "b": ids["block"], "p": person, "parent": parent}).scalar_one()
            for person in ids["people"]
        ]
        status = lambda: conn.execute(text(
            "SELECT s.code, t.completed_at IS NOT NULL FROM protocol_todo t JOIN todo_status s ON s.id = t.todo_status_id WHERE t.id = :id"
        ), {"id": parent}).one()
        assert tuple(status()) == ("open", False)
        conn.execute(text("UPDATE protocol_todo SET todo_status_id = 3, completed_at = now() WHERE id = :id"), {"id": children[0]})
        assert tuple(status()) == ("in_progress", False)
        conn.execute(text("UPDATE protocol_todo SET todo_status_id = 4, completed_at = now() WHERE id = :id"), {"id": children[1]})
        assert tuple(status()) == ("done", True)
        conn.execute(text("DELETE FROM protocol_todo WHERE id = :id"), {"id": children[1]})
        assert tuple(status()) == ("done", True)
        other = conn.execute(text("INSERT INTO tenant (name) VALUES ('Fremd 0960') RETURNING id")).scalar_one()
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO protocol_todo (tenant_id, sort_index, task, todo_status_id, parent_id) VALUES (:t, 0, 'fremd', 1, :parent)"
                ), {"t": other, "parent": parent})
    return parent


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m0960") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)
        parent = _collective_round_trip(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.connect() as conn:
            # Rückbau: die Sammelpendenz wird wieder gemeinsam (Personen der Kinder), Kinder entfernt
            assert conn.execute(text(
                "SELECT array_agg(participant_id ORDER BY sort_index) FROM protocol_todo_assignee WHERE protocol_todo_id = :id"
            ), {"id": parent}).scalar_one() == ids["people"][:1]
            assert conn.execute(text("SELECT count(*) FROM protocol_todo WHERE tenant_id = :t"), {"t": ids["tenant"]}).scalar_one() == 3
        with engine.begin() as conn:
            # Stand vor der Sammelpendenz wiederherstellen, damit der Bestand danach wieder gleich ist
            conn.execute(text("DELETE FROM protocol_todo_assignee WHERE protocol_todo_id = :id"), {"id": parent})
            conn.execute(text(
                "UPDATE protocol_todo SET assigned_participant_id = :p, todo_status_id = 1, completed_at = NULL WHERE id = :id"
            ), {"p": ids["people"][0], "id": parent})
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
