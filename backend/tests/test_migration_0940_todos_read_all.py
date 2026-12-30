"""Deploy-naher Migrationstest für 0940_todos_read_all.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
Daten in ALLEN von der Migration berührten Tabellen (permission, tenant_role_permission über Standard- und
selbst erstellte Rollen), dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade.

Erwartet: das Recht existiert, keine Rolle bekommt eine Einzelzeile (nur ``admin`` hat es - über
«alle Rechte»), bestehende Rollenrechte bleiben unverändert.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core.permissions import ADMIN_ROLE_KEY, P, effective_permissions
from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "0940_todos_read_all"


# Die Standardrolle «Präsident» (1020_classification_foundation, 1.15) entsteht erst nach 0940 und
# bekommt «Alle Pendenzen sehen» bewusst mit; 0940 selbst gibt keiner bestehenden Rolle eine Zeile.
# Ebenso «Assistent nutzen» (1170_assistant_a1) und «Anwesenheit erfassen» (1200_event_attendance), 1.16,
# sowie die Geschäftspartner-Rechte (1970_business_partner, 1.19).
_NOT_PRESIDENT = (
    "role_id NOT IN (SELECT id FROM tenant_role WHERE system_key = 'president') AND permission_key NOT IN ('assistant.use', 'assistant.data', 'attendance.manage', 'partners.read', 'partners.manage', 'projects.read', 'projects.manage', 'time.track', 'time.approve', 'time.read_all', 'time.manage', 'participants.read', 'participants.contact_details', 'billing.manage', 'expenses.submit', 'expenses.decide')"  # participants.*: Kassier ab 2030; billing.manage: 2390
)


def _role_rows(conn) -> list[tuple]:
    return [tuple(row) for row in conn.execute(text(
        f"SELECT role_id, permission_key FROM tenant_role_permission WHERE {_NOT_PRESIDENT} "  # sql-ok: feste Bedingung
        "ORDER BY role_id, permission_key"
    ))]


def _seed(engine) -> dict:
    """Mandant mit Standardrollen (Trigger) und einer eigenen Rolle mit allen Writer-Rechten."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Pendenzen') RETURNING id")).scalar_one()
        role = conn.execute(
            text("INSERT INTO tenant_role (tenant_id, name) VALUES (:t, 'Vorstand eigen') RETURNING id"), {"t": tenant}
        ).scalar_one()
        conn.execute(
            text("INSERT INTO tenant_role_permission (role_id, permission_key) "
                 "SELECT :r, p.permission_key FROM tenant_role_permission p JOIN tenant_role w ON w.id = p.role_id "
                 "WHERE w.tenant_id = :t AND w.system_key = 'writer'"),
            {"r": role, "t": tenant},
        )
        rows = _role_rows(conn)
        assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'todos.read_all'")).scalar_one() == 0
    return {"tenant": tenant, "role": role, "rows": rows}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'todos.read_all'")).scalar_one() == 1
        # Keine Rolle bekommt eine Einzelzeile - auch keine selbst erstellte mit allen Writer-Rechten
        assert conn.execute(
            text(f"SELECT count(*) FROM tenant_role_permission WHERE permission_key = 'todos.read_all' AND {_NOT_PRESIDENT}")  # sql-ok: feste Bedingung
        ).scalar_one() == 0
        assert _role_rows(conn) == ids["rows"]
        system_keys = dict(conn.execute(
            text("SELECT id, system_key FROM tenant_role WHERE tenant_id = :t AND system_key IS DISTINCT FROM 'president'"),
            {"t": ids["tenant"]},
        ).all())
        for role_id, system_key in system_keys.items():
            keys = [key for rid, key in ids["rows"] if rid == role_id]
            has_it = P.TODOS_READ_ALL in effective_permissions(keys, [system_key])
            # Nur die Standardrolle admin sieht alle Pendenzen (Nutzerentscheid 5.12.2026)
            assert has_it is (system_key == ADMIN_ROLE_KEY), (system_key, has_it)


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m0940") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'todos.read_all'")).scalar_one() == 0
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
