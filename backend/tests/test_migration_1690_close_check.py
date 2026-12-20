"""Deploy-naher Migrationstest für 1690_close_check.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1350_document_language_merge),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Prüft RLS und Trigger (Mandant aus dem Protokoll),
CHECKs, CASCADE/SET NULL und dass die Zähler nur über ``hocx_close_check_count`` geschrieben werden.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.16.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1350_document_language_merge"
REVISION = "1690_close_check"


def _seed(engine) -> dict:
    """Organisation mit Person, Vorlage und offenem Protokoll (Stand des Releases)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1690') RETURNING id")).scalar_one()
        user = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Person 1690', FALSE) RETURNING id"
        ), {"t": tenant}).scalar_one()
        template = conn.execute(text("INSERT INTO template (tenant_id, name) VALUES (:t, 'Sitzung 1690') RETURNING id"), {"t": tenant}).scalar_one()
        protocol = conn.execute(text(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date) "
            "VALUES (:t, :tpl, 1, 'M-1690', '2026-12-15') RETURNING id"
        ), {"t": tenant, "tpl": template}).scalar_one()
    return {"tenant": tenant, "user": user, "protocol": protocol}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'protocol_check_decision'")).scalar() is True
        assert conn.execute(text("SELECT count(*) FROM pg_policies WHERE tablename = 'protocol_check_decision'")).scalar() == 1
        # Mandant kommt aus dem Protokoll, nicht aus der Anfrage
        conn.execute(text(
            "INSERT INTO protocol_check_decision (tenant_id, protocol_id, finding_key, content_hash, decision, decided_by) "
            "VALUES (0, :p, 'todo_no_due:abc', :h, 'ignored', :u)"
        ), {"p": ids["protocol"], "h": "a" * 32, "u": ids["user"]})
        assert conn.execute(text("SELECT tenant_id FROM protocol_check_decision WHERE protocol_id = :p"), {"p": ids["protocol"]}).scalar() == ids["tenant"]
        for statement in (
            # derselbe Schlüssel zweimal
            "INSERT INTO protocol_check_decision (tenant_id, protocol_id, finding_key, content_hash, decision) VALUES (0, :p, 'todo_no_due:abc', :h, 'ignored')",
            # ungültiger Entscheid, Schlüssel und Hash
            "INSERT INTO protocol_check_decision (tenant_id, protocol_id, finding_key, content_hash, decision) VALUES (0, :p, 'todo_no_due:x', :h, 'maybe')",
            "INSERT INTO protocol_check_decision (tenant_id, protocol_id, finding_key, content_hash, decision) VALUES (0, :p, 'Bad Key', :h, 'ignored')",
            "INSERT INTO protocol_check_decision (tenant_id, protocol_id, finding_key, content_hash, decision) VALUES (0, :p, 'todo_no_due:y', 'xyz', 'ignored')",
        ):
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.execute(text(statement), {"p": ids["protocol"], "h": "b" * 32})
        # Person gelöscht: Entscheid bleibt ohne Person
        helper = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Helfer 1690', FALSE) RETURNING id"
        ), {"t": ids["tenant"]}).scalar_one()
        conn.execute(text("UPDATE protocol_check_decision SET decided_by = :u WHERE protocol_id = :p"), {"u": helper, "p": ids["protocol"]})
        conn.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": helper})
        assert conn.execute(text("SELECT decided_by FROM protocol_check_decision WHERE protocol_id = :p"), {"p": ids["protocol"]}).scalar() is None
        # Zähler nur über die Funktion; die Laufzeitrolle darf nicht direkt schreiben
        conn.execute(text("SELECT public.hocx_close_check_count(ARRAY['todo_no_due', 'todo_no_due', 'Bad Rule'], 'local', 'shown')"))
        assert conn.execute(text("SELECT count FROM close_check_rule_stat WHERE rule = 'todo_no_due' AND outcome = 'shown'")).scalar() == 2
        assert conn.execute(text("SELECT count(*) FROM close_check_rule_stat WHERE rule = 'Bad Rule'")).scalar() == 0
        assert conn.execute(text("SELECT has_table_privilege('hocx_app', 'close_check_rule_stat', 'INSERT')")).scalar() is False
        assert conn.execute(text("SELECT has_table_privilege('hocx_app', 'close_check_rule_stat', 'SELECT')")).scalar() is True
        assert conn.execute(text("SELECT has_function_privilege('hocx_app', 'public.hocx_close_check_count(text[], text, text)', 'EXECUTE')")).scalar() is True
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO close_check_rule_state (rule, mode, mode_reason) VALUES ('todo_no_due', 'loud', 'auto')"))
        # Protokoll gelöscht: Entscheide mit (CASCADE)
        template = conn.execute(text("SELECT template_id FROM protocol WHERE id = :p"), {"p": ids["protocol"]}).scalar()
        temporary = conn.execute(text(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date) "
            "VALUES (:t, :tpl, 1, 'M-1690-x', '2026-12-16') RETURNING id"
        ), {"t": ids["tenant"], "tpl": template}).scalar_one()
        conn.execute(text(
            "INSERT INTO protocol_check_decision (tenant_id, protocol_id, finding_key, content_hash, decision) VALUES (0, :p, 'agenda_empty:x', :h, 'accepted')"
        ), {"p": temporary, "h": "c" * 32})
        conn.execute(text("DELETE FROM protocol WHERE id = :p"), {"p": temporary})
        assert conn.execute(text("SELECT count(*) FROM protocol_check_decision WHERE protocol_id = :p"), {"p": temporary}).scalar() == 0
        # Aufräumen für Rückbau und erneutes Upgrade
        conn.execute(text("DELETE FROM protocol_check_decision"))
        conn.execute(text("DELETE FROM close_check_rule_stat"))


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1690") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
