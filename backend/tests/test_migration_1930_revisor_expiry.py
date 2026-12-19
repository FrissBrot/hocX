"""Deploy-naher Migrationstest für 1930_revisor_expiry.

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
REVISION = "1930_revisor_expiry"


def _seed(engine) -> dict:
    """Mandant mit einer benutzerdefinierten Rolle (Revisor) und einer Systemrolle (admin), je an
    einem Konto zugewiesen - damit der Backfill von role_system_key und die CHECK-Bedingung prüfbar sind."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Revisor-Ablauf') RETURNING id")).scalar_one()
        # Standardrollen legt der Trigger beim Anlegen des Mandanten an.
        admin_role = conn.execute(
            text("SELECT id FROM tenant_role WHERE tenant_id = :t AND system_key = 'admin'"), {"t": tenant}
        ).scalar_one()
        custom_role = conn.execute(
            text("INSERT INTO tenant_role (tenant_id, name) VALUES (:t, 'Revisor') RETURNING id"), {"t": tenant}
        ).scalar_one()
        conn.execute(text("INSERT INTO tenant_role_permission (role_id, permission_key) VALUES (:r, 'finances.read')"), {"r": custom_role})
        user = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Revisorin', 'm1930@example.com') RETURNING id"),
            {"t": tenant},
        ).scalar_one()
        conn.execute(text("INSERT INTO user_role (tenant_id, user_id, role_id) VALUES (:t, :u, :r)"), {"t": tenant, "u": user, "r": custom_role})
        conn.execute(text("INSERT INTO user_role (tenant_id, user_id, role_id) VALUES (:t, :u, :r)"), {"t": tenant, "u": user, "r": admin_role})
    return {"tenant": tenant, "user": user, "custom_role": custom_role, "admin_role": admin_role}


def _assert_upgraded(engine, ids: dict) -> None:
    tenant, user, custom_role, admin_role = ids["tenant"], ids["user"], ids["custom_role"], ids["admin_role"]
    with engine.begin() as conn:
        # Backfill: role_system_key der bestehenden Zuweisungen gefüllt (custom = NULL, admin = 'admin').
        assert conn.execute(text("SELECT role_system_key FROM user_role WHERE user_id = :u AND role_id = :r"), {"u": user, "r": custom_role}).scalar_one() is None
        assert conn.execute(text("SELECT role_system_key FROM user_role WHERE user_id = :u AND role_id = :r"), {"u": user, "r": admin_role}).scalar_one() == "admin"
        # Ablaufdatum ist zunächst NULL (unbefristet) und für die benutzerdefinierte Rolle setzbar.
        assert conn.execute(text("SELECT expires_at FROM user_role WHERE user_id = :u AND role_id = :r"), {"u": user, "r": custom_role}).scalar_one() is None
        conn.execute(text("UPDATE user_role SET expires_at = now() + interval '30 days' WHERE user_id = :u AND role_id = :r"), {"u": user, "r": custom_role})
        # Auftragstabelle Finanzarchiv existiert mit RLS.
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'finance_archive_export'")).scalar_one() is True
    # CHECK: eine Systemrolle darf nie befristet werden (eigene Transaktion, die scheitern muss).
    with pytest.raises(Exception):
        with engine.begin() as bad:
            bad.execute(text("UPDATE user_role SET expires_at = now() + interval '30 days' WHERE user_id = :u AND role_id = :r"), {"u": user, "r": admin_role})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1930") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
