"""Deploy-naher Migrationstest für 1010_log_chain_verify_batches.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(0850_font_license_confirm), Einträge in den drei Protokollen, dann ``alembic upgrade head`` in einer
Transaktion (0950 und 1010 zusammen, wie beim Update auf 1.14). Danach versiegeln, in Stapeln prüfen,
Rückbau auf 0980 (alte Prüffunktion, Daten und Siegel bleiben gültig) und erneut Upgrade.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1
BASE_REVISION = "0850_font_license_confirm"
PREVIOUS = "0980_submission_access_mode"
REVISION = "1010_log_chain_verify_batches"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        audit = conn.execute(text(
            "INSERT INTO audit_log (actor_email, action, details_json) "
            "SELECT 'm1010@example.com', 'migration.m1010', jsonb_build_object('i', g) FROM generate_series(1, 25) g RETURNING id"
        )).scalars().all()
        conn.execute(text("INSERT INTO auth_event (event_type, outcome) VALUES ('login', 'failure')"))
    return {"audit": audit}


def _seal_all(conn) -> None:
    while True:
        result = conn.execute(text("SELECT hocx_log_seal(50000, 5)")).scalar_one()
        if not any(item["legacy_pending"] for item in result.values()):
            return


def _assert_batched(engine) -> None:
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            _seal_all(conn)
            columns = set(conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'log_chain_state'"
            )).scalars())
            assert {"full_next_seq", "full_started_at", "full_problems"} <= columns
            calls = 0
            while True:
                result = conn.execute(text("SELECT hocx_log_verify(true, 1)")).scalar_one()
                calls += 1
                assert result["ok"] is True
                if result["complete"]:
                    break
                assert calls < 100
            assert calls > 1  # Altbestand in Stapeln zu 5 Zeilen: mehrere Abschnitte, ein Abschnitt je Aufruf
            assert conn.execute(text(
                "SELECT bool_and(full_verified_at IS NOT NULL AND full_next_seq IS NULL AND ok) FROM log_chain_state"
            )).scalar_one() is True
            assert conn.execute(text("SELECT (hocx_log_verify(true) ->> 'ok')::boolean")).scalar_one() is True
        finally:
            tx.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1010") as (url, engine):
        head = version(engine)
        deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_batched(engine)

        ok(alembic(url, "downgrade", PREVIOUS))
        assert version(engine) == PREVIOUS
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                _seal_all(conn)
                # Alte Signatur (nur boolean) wieder da und gültig
                assert conn.execute(text("SELECT (hocx_log_verify(true) ->> 'ok')::boolean")).scalar_one() is True
                assert conn.execute(text("SELECT to_regprocedure('public.hocx_log_verify(boolean, integer)')")).scalar() is None
            finally:
                tx.rollback()
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_batched(engine)
