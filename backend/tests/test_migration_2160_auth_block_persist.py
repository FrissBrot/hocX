"""Deploy-naher Migrationstest für 2160_auth_block_persist.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade.

2160 legt nur neue Tabellen an (keine Datenänderung): geprüft wird, dass sie im Deploy mit den
übrigen 1.19-Migrationen in einer Transaktion entstehen, RLS nur für den Systemkontext gilt und
Rückbau/erneutes Upgrade sauber laufen.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2160_auth_block_persist"


def _seed(engine) -> dict:
    """Keine Altdaten nötig (nur neue Tabellen); Vorfall-Nummer ohne Fremdschlüssel (bewusst)."""
    with engine.connect() as conn:
        assert conn.execute(text("SELECT to_regclass('public.auth_source_block')")).scalar() is None
    return {"incident": 424242}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        for table in ("auth_source_block", "auth_block_history"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :t"), {"t": table}).scalar_one()
        conn.execute(text(
            "INSERT INTO auth_source_block (subject, scope, stage, manual, reason, minutes, incident_id, created_at, until) "
            "VALUES (:s, 'net_fp', 5, true, 'Vorfall', 60, :i, now(), now() + interval '1 hour')"), {"s": "ab" * 8, "i": ids["incident"]})
        conn.execute(text("INSERT INTO auth_block_history (subject, repeat_count, expires_at) VALUES (:s, 1, now() + interval '7 days')"), {"s": "cd" * 12})
        # Prüfregeln: keine Klartext-Adresse als Subjekt, Stufe passt zu manuell
        for bad in ("198.51.100.7", "AB" * 8):
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.execute(text(
                        "INSERT INTO auth_source_block (subject, scope, stage, manual, reason, minutes, created_at, until) "
                        "VALUES (:s, 'source', 5, true, 'x', 1, now(), now() + interval '1 minute')"), {"s": bad})
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO auth_source_block (subject, scope, stage, manual, reason, minutes, created_at, until) "
                    "VALUES (:s, 'source', 4, true, 'x', 1, now(), now() + interval '1 minute')"), {"s": "ef" * 12})
        conn.execute(text("DELETE FROM auth_source_block"))
        conn.execute(text("DELETE FROM auth_block_history"))


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2160") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
