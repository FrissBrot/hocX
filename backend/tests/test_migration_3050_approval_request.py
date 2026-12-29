"""Deploy-naher Migrationstest für 3050_approval_request.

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
REVISION = "3050_approval_request"


def _seed(engine) -> dict:
    """Bestand v1.18.0: eine Organisation mit Person; die Migration legt nur neue Tabellen an."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name) VALUES ('Freigabe Bestand') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        u = conn.execute(text("INSERT INTO app_user (tenant_id, email, display_name) VALUES (:t, 'freigabe-bestand@example.test', 'A') "
                              "RETURNING id"), {"t": t}).scalar_one()
        v = conn.execute(text("INSERT INTO app_user (tenant_id, email, display_name) VALUES (:t, 'freigabe-kasse@example.test', 'B') "
                              "RETURNING id"), {"t": t}).scalar_one()
    return {"t": t, "u": u, "v": v}


def _assert_upgraded(engine, ids: dict) -> None:
    h = "a" * 64
    with engine.connect() as conn:
        for table in ("approval_request", "approval_request_entry"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :n"), {"n": table}).scalar_one() is True
    with engine.begin() as conn:
        r = conn.execute(text("INSERT INTO approval_request (tenant_id, kind, subject_type, subject_id, subject_hash, title, requested_by, "
                              "requester_user_id, submitted_by) VALUES (:t, 'probe', 'probe', 1, :h, 'Probe', :u, :u, :u) RETURNING id"), {**ids, "h": h}).scalar_one()
        conn.execute(text("INSERT INTO approval_request_entry (tenant_id, request_id, action, revision, actor_user_id) "
                          "VALUES (:t, :r, 'submitted', 1, :u)"), {**ids, "r": r})
    with engine.connect() as conn:
        with pytest.raises(Exception):
            conn.execute(text("UPDATE approval_request SET status = 'approved', decided_by = :u, decided_at = now() WHERE id = :r"),
                         {**ids, "r": r})
    with engine.begin() as conn:
        conn.execute(text("UPDATE approval_request SET status = 'approved', decided_by = :v, decided_at = now() WHERE id = :r"),
                     {**ids, "r": r})
    with engine.connect() as conn:
        with pytest.raises(Exception):
            conn.execute(text("UPDATE approval_request SET title = 'neu' WHERE id = :r"), {"r": r})
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM approval_request WHERE id = :r"), {"r": r})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m3050") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
