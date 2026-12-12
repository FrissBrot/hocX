"""Deploy-naher Migrationstest für 1210_circle_freeze.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach eingefrorene Kopie mit gleichem Namen anlegen, Rückbau auf 1200 (Kopie bleibt,
Name eindeutig), erneut Upgrade, Rückbau auf den Release-Stand und erneut Upgrade.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1210_circle_freeze"


PREVIOUS = "1200_event_attendance"


def _seed(engine) -> dict:
    """Mandant mit Person und Vorlage auf dem Release-Stand (circle/circle_member entstehen erst in
    1070; die Kopien folgen nach dem Upgrade in ``_freeze``)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1210') RETURNING id")).scalar_one()
        person = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Mitglied 1210', FALSE) RETURNING id"), {"t": tenant}
        ).scalar_one()
        template = conn.execute(text("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorlage 1210') RETURNING id"), {"t": tenant}).scalar_one()
    return {"tenant": tenant, "person": person, "template": template}


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestand unverändert; Spalte, Prüfung und Teilindex vorhanden."""
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM app_user WHERE id = :id"), {"id": ids["person"]}).scalar() == 1
        assert conn.execute(text(
            "SELECT count(*) FROM information_schema.columns WHERE table_name = 'circle_member' AND column_name = 'frozen'"
        )).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM pg_constraint WHERE conname = 'ck_circle_member_frozen'")).scalar() == 1
        index = conn.execute(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_circle_tenant_name'")).scalar()
        assert "frozen_from_id IS NULL" in index
        assert conn.execute(text("SELECT count(*) FROM circle_member WHERE frozen")).scalar() == 0


def _freeze(engine, ids: dict) -> dict:
    """Ursprungskreis + eingefrorene Kopie gleichen Namens mit fester Person, Protokoll darauf."""
    with engine.begin() as conn:
        t = ids["tenant"]
        circle = conn.execute(text("INSERT INTO circle (tenant_id, name) VALUES (:t, 'TK') RETURNING id"), {"t": t}).scalar_one()
        frozen = conn.execute(
            text("INSERT INTO circle (tenant_id, name, frozen_from_id, frozen_at, member_hash) VALUES (:t, 'TK', :c, now(), 'h') RETURNING id"),
            {"t": t, "c": circle},
        ).scalar_one()
        conn.execute(text("INSERT INTO circle_member (tenant_id, circle_id, kind, user_id, frozen) VALUES (:t, :c, 'user', :u, TRUE)"),
                     {"t": t, "c": frozen, "u": ids["person"]})
        protocol = conn.execute(
            text("INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status, reading_circle_id) "
                 "VALUES (:t, :tpl, 1, 'M-1210', DATE '2026-12-01', 'abgeschlossen', :c) RETURNING id"),
            {"t": t, "tpl": ids["template"], "c": frozen},
        ).scalar_one()
        # Ein zweiter nicht eingefrorener Kreis gleichen Namens bleibt verboten
        failed = False
        try:
            with conn.begin_nested():
                conn.execute(text("INSERT INTO circle (tenant_id, name) VALUES (:t, 'tk ')"), {"t": t})
        except Exception:  # noqa: BLE001 - erwartet: eindeutiger Name
            failed = True
        assert failed
    return {"circle": circle, "frozen": frozen, "protocol": protocol}


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1210") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        frozen = _freeze(engine, ids)
        ok(alembic(url, "downgrade", PREVIOUS))
        assert version(engine) == PREVIOUS
        with engine.begin() as conn:
            # Kopie bleibt samt Person (Zugriff unverändert), Name jetzt eindeutig
            name = conn.execute(text("SELECT name FROM circle WHERE id = :c"), {"c": frozen["frozen"]}).scalar()
            assert name == f"TK ({frozen['frozen']})"
            assert conn.execute(text("SELECT count(*) FROM circle_member WHERE circle_id = :c"), {"c": frozen["frozen"]}).scalar() == 1
            assert conn.execute(text("SELECT reading_circle_id FROM protocol WHERE id = :p"), {"p": frozen["protocol"]}).scalar() == frozen["frozen"]
            conn.execute(text("UPDATE protocol SET reading_circle_id = NULL WHERE id = :p"), {"p": frozen["protocol"]})
            conn.execute(text("DELETE FROM circle WHERE id IN (:a, :b)"), {"a": frozen["frozen"], "b": frozen["circle"]})

        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
