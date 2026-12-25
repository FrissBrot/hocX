"""Deploy-naher Migrationstest für 1620_assistant_a2.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1350_document_language_merge),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Berührt: Rechte eigener und Standardrollen
(``assistant.data``), ``assistant_platform``/``assistant_tenant``/``assistant_question`` (neue Spalten
mit Standard «aus»), Rolle ``hocx_assistant`` mit eigenen Policies.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.16.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1350_document_language_merge"
REVISION = "1620_assistant_a2"


def _seed(engine) -> dict:
    """Mandant mit eigener Rolle (mit und ohne «Assistent nutzen»), Opt-in der Hilfe und eine Zählzeile."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1620') RETURNING id")).scalar_one()
        with_use = conn.execute(text(
            "INSERT INTO tenant_role (tenant_id, name, max_classification) VALUES (:t, 'Eigene Rolle A2', 1) RETURNING id"),
            {"t": tenant}).scalar_one()
        without = conn.execute(text(
            "INSERT INTO tenant_role (tenant_id, name, max_classification) VALUES (:t, 'Ohne Assistent', 1) RETURNING id"),
            {"t": tenant}).scalar_one()
        conn.execute(text("INSERT INTO tenant_role_permission (role_id, permission_key) VALUES (:r, 'assistant.use'), (:r, 'meetings.read')"),
                     {"r": with_use})
        conn.execute(text("INSERT INTO tenant_role_permission (role_id, permission_key) VALUES (:r, 'meetings.read')"), {"r": without})
        conn.execute(text("INSERT INTO assistant_tenant (tenant_id, enabled) VALUES (:t, true)"), {"t": tenant})
        conn.execute(text("INSERT INTO assistant_question (tenant_id, path, outcome) VALUES (:t, 'help', 'answered')"), {"t": tenant})
    return {"tenant": tenant, "with_use": with_use, "without": without}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'assistant.data'")).scalar() == 1
        keys = lambda role: set(conn.execute(text(  # noqa: E731
            "SELECT permission_key FROM tenant_role_permission WHERE role_id = :r"), {"r": role}).scalars())
        assert "assistant.data" in keys(ids["with_use"])
        assert "assistant.data" not in keys(ids["without"])
        # Freigaben: überall «aus»
        platform = conn.execute(text("SELECT data_availability, provider_confirmed_on, provider_confirmed_ref FROM assistant_platform")).one()
        assert tuple(platform) == ("none", None, None)
        row = conn.execute(text("SELECT enabled, data_enabled, data_areas, data_confidential FROM assistant_tenant WHERE tenant_id = :t"),
                           {"t": ids["tenant"]}).one()
        assert row.enabled is True and row.data_enabled is False and row.data_confidential is False
        assert sorted(row.data_areas) == ["events", "files", "protocols", "todos"]
        question = conn.execute(text("SELECT outcome, stage, tool_calls, confidential, placeholders FROM assistant_question "
                                     "WHERE tenant_id = :t"), {"t": ids["tenant"]}).one()
        assert tuple(question) == ("answered", None, 0, False, None)
        # Regeln der Datenbank: Datenfragen nur mit Bestätigung, vertraulich nur mit Datenfragen
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("UPDATE assistant_platform SET data_availability = 'all'"))
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("UPDATE assistant_tenant SET data_confidential = true WHERE tenant_id = :t"), {"t": ids["tenant"]})
        # Neue Standardrollen bekommen das Recht über die Seed-Funktion
        fresh = conn.execute(text("INSERT INTO tenant (name) VALUES ('Neue Org 1620') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": fresh})
        roles = set(conn.execute(text(
            "SELECT r.system_key FROM tenant_role r JOIN tenant_role_permission p ON p.role_id = r.id "
            "WHERE r.tenant_id = :t AND p.permission_key = 'assistant.data'"), {"t": fresh}).scalars())
        assert {"president", "writer", "kassier", "reader"} <= roles
        conn.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": fresh})
        # Rolle der Werkzeug-Phase mit eigenen Stufen-Policies (ab 1.17 zusätzlich document_extraction, Migration 1660;
        # ab 1.19 zusätzlich project_classification_assistant, Migration 2200)
        # (die Listen-Policies aus 1540 kommen erst danach dazu und zählen hier nicht)
        assert conn.execute(text("SELECT count(*) FROM pg_policies WHERE 'hocx_assistant' = ANY(roles) "
                                 "AND permissive = 'RESTRICTIVE' AND tablename NOT LIKE 'list\\_%'")).scalar() == 7


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1620") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
