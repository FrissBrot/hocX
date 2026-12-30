"""Deploy-naher Migrationstest für 3110_expense_link.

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
REVISION = "3110_expense_link"


def _seed(engine) -> dict:
    """Bestand v1.18.0: eine Organisation mit Person; die Migration legt nur eine neue Tabelle an."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name) VALUES ('Link Bestand') RETURNING id")).scalar_one()
        u = conn.execute(text("INSERT INTO app_user (tenant_id, email, display_name) VALUES (:t, 'link-bestand@example.test', 'L') "
                              "RETURNING id"), {"t": t}).scalar_one()
    return {"t": t, "u": u}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'expense_link_token'")).scalar_one() is True
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO expense_link_token (tenant_id, user_id, token_hash, expires_at) "
                          "VALUES (:t, :u, :h, now() + interval '1 day')"), {**ids, "h": "b" * 64})
        conn.execute(text("DELETE FROM expense_link_token WHERE tenant_id = :t"), ids)


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m3110") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
