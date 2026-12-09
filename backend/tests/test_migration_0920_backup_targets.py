"""Deploy-naher Migrationstest für 0920_backup_targets.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade.

Berührt: backup_settings (Zustand zieht nach backup_target), backup_set, backup_job,
backup_restore_job, backup_pool_archive, backup_content (target_id, Schlüssel je Ziel). Der
Rückbau entfernt Zeilen weiterer Ziele und stellt den Zustand von Ziel 1 in backup_settings wieder her.
"""
from __future__ import annotations

import pytest
import json
import uuid

from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "0920_backup_targets"


SHA_A = "a" * 64
SHA_B = "b" * 64
STATUS = {"ok": True, "repository_id": "c" * 64, "stored_bytes": 1234, "last_gc_at": "2026-12-01T00:00:00+00:00"}
WORKER = {"repository": "ssh://u1@u1.example.net:23/./hocx-borg", "host_key_pinned": True}


def _seed(engine) -> dict:
    """Backup-Historie auf Stand v1.13.1: Zustand in backup_settings, zwei Punkte, Aufträge, Index."""
    ids = {"set": uuid.uuid4(), "pruned": uuid.uuid4(), "job": uuid.uuid4(), "restore": uuid.uuid4(), "pool": f"hocx-pool-{uuid.uuid4()}-0001"}
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE backup_settings SET repository_status = CAST(:status AS jsonb), worker_config = CAST(:worker AS jsonb),
                   repository_checked_at = NOW(), probe_requested_at = NOW(), probe_requested_by_email = 'owner@example.com',
                   probe_result = '{"ok": true}'::jsonb WHERE id = 1
        """), {"status": json.dumps(STATUS), "worker": json.dumps(WORKER)})
        for set_id, state in ((ids["set"], "completed"), (ids["pruned"], "pruned")):
            conn.execute(text("INSERT INTO backup_set (id, archive_name, state, snapshot_at) VALUES (:id, :name, :state, NOW())"),
                         {"id": set_id, "name": f"hocx-rp-20261201T000000Z-{set_id}", "state": state})
        conn.execute(text("INSERT INTO backup_job (id, kind, trigger, state, backup_set_id, idempotency_key) "
                          "VALUES (:id, 'backup', 'schedule', 'completed', :set, 'schedule:2026-12-01T00:00:00+00:00')"),
                     {"id": ids["job"], "set": ids["set"]})
        # offener Auftrag: der Index «ein offener Auftrag je Art» gilt danach je Ziel
        conn.execute(text("INSERT INTO backup_job (kind, trigger, state) VALUES ('retention', 'schedule', 'queued')"))
        conn.execute(text("INSERT INTO backup_restore_job (id, kind, state, archive_name, backup_set_id) "
                          "VALUES (:id, 'tenant_copy', 'completed', 'x', :set)"), {"id": ids["restore"], "set": ids["set"]})
        conn.execute(text("INSERT INTO backup_pool_archive (name, archive_id, backup_set_id) VALUES (:n, 'aid', :set)"),
                     {"n": ids["pool"], "set": ids["set"]})
        for sha in (SHA_A, SHA_B):
            conn.execute(text("INSERT INTO backup_content (sha256, size_bytes, pool_archive) VALUES (:s, 10, :p)"), {"s": sha, "p": ids["pool"]})
    return ids


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        target = conn.execute(text("SELECT repository_status, worker_config, probe_requested_by_email, probe_result, configured, immutable "
                                   "FROM backup_target WHERE id = 1")).one()
        assert target.repository_status == STATUS and target.worker_config == WORKER
        assert target.probe_requested_by_email == "owner@example.com" and target.probe_result == {"ok": True}
        assert target.configured is True and target.immutable is False
        for table in ("backup_set", "backup_job", "backup_restore_job", "backup_pool_archive", "backup_content"):
            values = conn.execute(text(f"SELECT DISTINCT target_id FROM {table}")).scalars().all()  # sql-ok: feste Tabellennamen
            assert values == [1], (table, values)
        assert conn.execute(text("SELECT count(*) FROM backup_content WHERE pool_archive = :p"), {"p": ids["pool"]}).scalar_one() == 2
        assert conn.execute(text("SELECT count(*) FROM backup_set")).scalar_one() == 2


def _add_second_target(engine, ids: dict) -> None:
    """Nach dem Upgrade: Ziel 2 mit derselben Archiv-/Pool-/Inhaltskennung (Repository-Kopie)."""
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO backup_target (id, name) VALUES (2, 'Konto 2')"))
        conn.execute(text("INSERT INTO backup_set (id, target_id, archive_name, state, snapshot_at) "
                          "SELECT gen_random_uuid(), 2, archive_name, state, snapshot_at FROM backup_set WHERE id = :id"), {"id": ids["set"]})
        conn.execute(text("INSERT INTO backup_pool_archive (target_id, name) VALUES (2, :n)"), {"n": ids["pool"]})
        conn.execute(text("INSERT INTO backup_content (target_id, sha256, size_bytes, pool_archive) VALUES (2, :s, 10, :p)"),
                     {"s": SHA_A, "p": ids["pool"]})
        # je Ziel ein offener Auftrag derselben Art
        conn.execute(text("INSERT INTO backup_job (target_id, kind, trigger, state) VALUES (2, 'retention', 'schedule', 'queued')"))
        conn.execute(text("INSERT INTO backup_restore_job (target_id, kind, state, archive_name) VALUES (2, 'full', 'failed', 'y')"))


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m0920") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)
        _add_second_target(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.connect() as conn:
            # Zustand von Ziel 1 zurück in backup_settings, Zeilen von Ziel 2 entfernt
            assert conn.execute(text("SELECT repository_status FROM backup_settings WHERE id = 1")).scalar_one() == STATUS
            assert conn.execute(text("SELECT count(*) FROM backup_set")).scalar_one() == 2
            assert conn.execute(text("SELECT count(*) FROM backup_content")).scalar_one() == 2
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
