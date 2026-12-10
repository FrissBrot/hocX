"""Deploy-naher Migrationstest für 0970_user_ui_preference.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
Daten in den berührten Tabellen (Konto, Mandant), dann ``alembic upgrade head`` in einer Transaktion;
danach Rückbau und erneut Upgrade. Die Migration legt nur eine neue Tabelle an.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "0970_user_ui_preference"


def _seed(engine) -> dict:
    """Schema-Stand 1.13.1: Mandant und Konto (die Tabelle gibt es noch nicht)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration UI A') RETURNING id")).scalar_one()
        user = conn.execute(
            text(
                "INSERT INTO app_user (tenant_id, first_name, last_name, display_name, email, password_hash) "
                "VALUES (:t, 'Ida', 'Muster', 'Ida Muster', 'ida-0970@example.com', 'x') RETURNING id"
            ),
            {"t": tenant},
        ).scalar_one()
    return {"tenant": tenant, "user": user}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.user_ui_preference'::regclass")).scalar_one()
        assert conn.execute(text("SELECT count(*) FROM pg_policy WHERE polrelid = 'public.user_ui_preference'::regclass")).scalar_one() == 1
        conn.execute(
            text("INSERT INTO user_ui_preference (user_id, tenant_id, key, value) VALUES (:u, :t, 'document_studio.panels', CAST(:v AS jsonb))"),
            {"u": ids["user"], "t": ids["tenant"], "v": '{"left": true, "right": false}'},
        )
        conn.execute(text("DELETE FROM user_ui_preference"))
    # Schlüsselformat und Grösse begrenzt die Datenbank selbst
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text("INSERT INTO user_ui_preference (user_id, tenant_id, key, value) VALUES (:u, :t, 'Bad Key', '{}'::jsonb)"),
            {"u": ids["user"], "t": ids["tenant"]},
        )
    # Nicht komprimierbarer Wert über 2 KB (md5-Werte)
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO user_ui_preference (user_id, tenant_id, key, value) "
                "SELECT :u, :t, 'document_studio.panels', jsonb_agg(md5(g::text)) FROM generate_series(1, 200) g"
            ),
            {"u": ids["user"], "t": ids["tenant"]},
        )


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m0970") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
