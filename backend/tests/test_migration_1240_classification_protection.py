"""Deploy-naher Migrationstest für 1240_classification_protection.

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
REVISION = "1240_classification_protection"


def _seed(engine) -> dict:
    """Protokoll mit Pendenz und Busse, Busse ohne Pendenz, PDF im Register (Prüfseite)."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1240') RETURNING id")
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id", t=tenant)
        protocol = q(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, title, protocol_date, status) "
            "VALUES (:t, :tpl, 1, 'M-1', 'Personalsitzung', DATE '2026-03-01', 'abgeschlossen') RETURNING id",
            t=tenant, tpl=template,
        )
        element = q("INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot) VALUES (:p, 0, 'A') RETURNING id", p=protocol)
        block = q(
            "INSERT INTO protocol_element_block (protocol_element_id, element_type_id, render_type_id, title_snapshot, "
            "is_editable_snapshot, sort_index) VALUES (:e, (SELECT min(id) FROM element_type), (SELECT min(id) FROM render_type), "
            "'Pendenzen', false, 0) RETURNING id",
            e=element,
        )
        todo = q(
            "INSERT INTO protocol_todo (tenant_id, protocol_element_block_id, sort_index, task, todo_status_id) "
            "VALUES (:t, :b, 0, 'Pendenz', (SELECT id FROM todo_status WHERE code = 'open')) RETURNING id",
            t=tenant, b=block,
        )
        fine_sql = (
            "INSERT INTO todo_fine (tenant_id, protocol_todo_id, participant_name_snapshot, task_snapshot, due_date, completed_on, "
            "days_late, amount) VALUES (:t, :todo, 'Anna', 'Pendenz', DATE '2026-03-01', DATE '2026-03-03', 2, 5) RETURNING id"
        )
        fine = q(fine_sql, t=tenant, todo=todo)
        orphan = q(fine_sql, t=tenant, todo=None)
        sha = "ab" * 32
        q(
            "INSERT INTO document_registry (tenant_id, sha256, document_type, title, status_code, version_label, source_public_id) "
            "SELECT :t, :sha, 'protocol', 'Personalsitzung', 'abgeschlossen', '1.0', public_id FROM protocol WHERE id = :p RETURNING id",
            t=tenant, sha=sha, p=protocol,
        )
    return {"tenant": tenant, "protocol": protocol, "todo": todo, "fine": fine, "orphan": orphan, "sha": sha}


def _assert_upgraded(engine, ids: dict) -> None:
    """Bussen mit Stufe (ohne Pendenz «vertraulich»), Register mit Stufe; Prüfseite blendet bei
    Hochstufung die Angaben aus; Löschen der Pendenz überträgt deren Stufe auf die Busse."""
    with engine.begin() as conn:
        levels = dict(conn.execute(text("SELECT id, classification FROM todo_fine WHERE id IN (:a, :b)"), {"a": ids["fine"], "b": ids["orphan"]}).all())
        assert levels == {ids["fine"]: 1, ids["orphan"]: 2}
        row = conn.execute(text("SELECT title, confidential FROM verify_document(:h)"), {"h": ids["sha"]}).one()
        assert row.title == "Personalsitzung" and row.confidential is False
    with engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(text("UPDATE protocol SET classification = 2 WHERE id = :id"), {"id": ids["protocol"]})
        row = conn.execute(text("SELECT title, version_label, confidential FROM verify_document(:h)"), {"h": ids["sha"]}).one()
        assert row.title is None and row.version_label is None and row.confidential is True
        conn.execute(text("DELETE FROM protocol_todo WHERE id = :id"), {"id": ids["todo"]})
        assert conn.execute(text("SELECT classification FROM todo_fine WHERE id = :id"), {"id": ids["fine"]}).scalar() == 2
        transaction.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1240") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
