"""Deploy-naher Migrationstest für 1630_assistant_history.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1350_document_language_merge),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Berührt: ``assistant_tenant.history_days`` (Standard 0),
``assistant_platform.history_max_days`` (Standard 30), neue Tabellen ``assistant_conversation``/``assistant_message``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.16.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1350_document_language_merge"
REVISION = "1630_assistant_history"


def _seed(engine) -> dict:
    """Mandant mit Assistent-Zeile, Person und Zählzeile auf dem Stand des letzten Release-Tags."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1630') RETURNING id")).scalar_one()
        user = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Mitglied 1630', FALSE) RETURNING id"
        ), {"t": tenant}).scalar_one()
        conn.execute(text("INSERT INTO assistant_tenant (tenant_id, enabled) VALUES (:t, true)"), {"t": tenant})
        conn.execute(text("INSERT INTO assistant_platform (id) VALUES (true) ON CONFLICT DO NOTHING"))
        question = conn.execute(text("INSERT INTO assistant_question (tenant_id, user_id, path, outcome) VALUES (:t, :u, 'help', 'answered') "
                                     "RETURNING id"), {"t": tenant, "u": user}).scalar_one()
    return {"tenant": tenant, "user": user, "question": question}


def _assert_upgraded(engine, ids: dict) -> None:
    """Standard «aus» bzw. Obergrenze 30, Tabellen mit RLS, Bindung Nachricht -> Unterhaltung derselben
    Person, Kaskade mit der Person, keine Rechte für die Werkzeug-Rollen."""
    with engine.begin() as conn:
        assert conn.execute(text("SELECT history_days FROM assistant_tenant WHERE tenant_id = :t"), {"t": ids["tenant"]}).scalar() == 0
        assert conn.execute(text("SELECT history_max_days FROM assistant_platform")).scalar() == 30
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("UPDATE assistant_tenant SET history_days = 14 WHERE tenant_id = :t"), {"t": ids["tenant"]})
        for table in ("assistant_conversation", "assistant_message"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :n"), {"n": table}).scalar() is True
            assert conn.execute(text("SELECT count(*) FROM pg_policies WHERE tablename = :n"), {"n": table}).scalar() == 1
            for role in ("hocx_connector", "hocx_assistant"):
                assert conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar() == 1, role
                assert conn.execute(text("SELECT has_table_privilege(:r, :n, 'SELECT, INSERT, UPDATE, DELETE')"),
                                    {"r": role, "n": table}).scalar() is False
        other = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Andere 1630', FALSE) RETURNING id"
        ), {"t": ids["tenant"]}).scalar_one()
        conversation = conn.execute(text("INSERT INTO assistant_conversation (tenant_id, user_id) VALUES (:t, :u) RETURNING id"),
                                    {"t": ids["tenant"], "u": ids["user"]}).scalar_one()
        conn.execute(text(
            "INSERT INTO assistant_message (conversation_id, tenant_id, user_id, kind, question, answer, objects, tools, question_id) "
            "VALUES (:c, :t, :u, 'data_answer', 'Was ist offen?', '{\"kind\": \"data_answer\"}'::jsonb, "
            "'[[\"todos\", \"00000000-0000-0000-0000-000000000001\"]]'::jsonb, ARRAY['todos_list'], :q)"),
            {"c": conversation, "t": ids["tenant"], "u": ids["user"], "q": ids["question"]})
        # Eine Nachricht kann nie in der Unterhaltung einer anderen Person liegen
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO assistant_message (conversation_id, tenant_id, user_id, kind, question, answer) "
                                  "VALUES (:c, :t, :u, 'answer', 'Fremd?', '{}'::jsonb)"),
                             {"c": conversation, "t": ids["tenant"], "u": other})
        # Zählzeile gelöscht -> Verweis leer, Nachricht bleibt
        conn.execute(text("DELETE FROM assistant_question WHERE id = :q"), {"q": ids["question"]})
        assert conn.execute(text("SELECT question_id FROM assistant_message WHERE conversation_id = :c"), {"c": conversation}).scalar() is None
        # Person gelöscht -> Verlauf weg
        conn.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": other})
        person = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Wegwerf 1630', FALSE) RETURNING id"
        ), {"t": ids["tenant"]}).scalar_one()
        throwaway = conn.execute(text("INSERT INTO assistant_conversation (tenant_id, user_id) VALUES (:t, :u) RETURNING id"),
                                 {"t": ids["tenant"], "u": person}).scalar_one()
        conn.execute(text("INSERT INTO assistant_message (conversation_id, tenant_id, user_id, kind, question, answer) "
                          "VALUES (:c, :t, :u, 'answer', 'Wie?', '{}'::jsonb)"), {"c": throwaway, "t": ids["tenant"], "u": person})
        conn.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": person})
        assert conn.execute(text("SELECT count(*) FROM assistant_message WHERE user_id = :u"), {"u": person}).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM assistant_conversation WHERE user_id = :u"), {"u": person}).scalar() == 0
        # Aufräumen für Rückbau/erneutes Upgrade (Zählzeile wieder anlegen)
        conn.execute(text("DELETE FROM assistant_conversation WHERE tenant_id = :t"), {"t": ids["tenant"]})
        ids["question"] = conn.execute(text(
            "INSERT INTO assistant_question (tenant_id, user_id, path, outcome) VALUES (:t, :u, 'help', 'answered') RETURNING id"
        ), {"t": ids["tenant"], "u": ids["user"]}).scalar_one()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1630") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
