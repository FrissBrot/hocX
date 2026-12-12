"""Deploy-naher Migrationstest für 1110_todo_own_due.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1110_todo_own_due"


def _seed(engine) -> dict:
    """Sammelpendenz auf dem Stand v1.14.0: Eltern-Pendenz mit zwei Kindern (gemeinsame Frist) und
    eine gewöhnliche Pendenz ohne Protokoll."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration eigene Frist') RETURNING id")).scalar_one()
        people = [
            conn.execute(text(
                "INSERT INTO app_user (tenant_id, first_name, last_name, display_name, email, password_hash) "
                "VALUES (:t, :f, 'Muster', :d, :e, 'x') RETURNING id"
            ), {"t": tenant, "f": name, "d": f"{name} Muster", "e": f"{name.lower()}-1110@example.com"}).scalar_one()
            for name in ("Lea", "Nico")
        ]
        parent = conn.execute(text(
            "INSERT INTO protocol_todo (tenant_id, sort_index, task, todo_status_id, completion_mode, due_date) "
            "VALUES (:t, 0, 'Sammel', 1, 'individual', DATE '2027-01-31') RETURNING id"
        ), {"t": tenant}).scalar_one()
        children = [
            conn.execute(text(
                "INSERT INTO protocol_todo (tenant_id, sort_index, task, todo_status_id, assigned_participant_id, parent_id, due_date) "
                "VALUES (:t, 0, 'Sammel', 1, :p, :parent, DATE '2027-01-31') RETURNING id"
            ), {"t": tenant, "p": person, "parent": parent}).scalar_one()
            for person in people
        ]
        single = conn.execute(text(
            "INSERT INTO protocol_todo (tenant_id, sort_index, task, todo_status_id, assigned_participant_id) "
            "VALUES (:t, 1, 'Einzeln', 1, :p) RETURNING id"
        ), {"t": tenant, "p": people[0]}).scalar_one()
        rows = _rows(conn, tenant)
    return {"tenant": tenant, "parent": parent, "children": children, "single": single, "rows": rows}


def _rows(conn, tenant: int) -> list[tuple]:
    return [tuple(row) for row in conn.execute(text(
        "SELECT id, parent_id, task, todo_status_id, due_date, assigned_participant_id FROM protocol_todo WHERE tenant_id = :t ORDER BY id"
    ), {"t": tenant})]


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestand unverändert, keine Pendenz mit eigener Frist; das Kennzeichen lässt sich setzen."""
    with engine.connect() as conn:
        assert _rows(conn, ids["tenant"]) == ids["rows"]
        assert conn.execute(text(
            "SELECT count(*) FROM protocol_todo WHERE tenant_id = :t AND due_is_own"
        ), {"t": ids["tenant"]}).scalar_one() == 0
    with engine.begin() as conn:
        conn.execute(text("UPDATE protocol_todo SET due_is_own = true, due_date = DATE '2027-02-28' WHERE id = :id"), {"id": ids["children"][0]})
        conn.execute(text("UPDATE protocol_todo SET due_is_own = false, due_date = DATE '2027-01-31' WHERE id = :id"), {"id": ids["children"][0]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1110") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
