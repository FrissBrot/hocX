"""Deploy-naher Migrationstest für 2090_event_import_batch.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2090_event_import_batch"

COLUMNS = SeedColumns()
_EVENTS = "SELECT * FROM event WHERE tenant_id = :t"


def _seed(engine) -> dict:
    """Mandant mit Terminen (einer mehrtägig, einer abgesagt, einer mit Uhrzeit) auf dem Stand v1.18.0."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name) VALUES ('I1 Altdaten') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        for title, start, end, cancelled in (
            ("Waldtag", "2026-03-14", None, False), ("Lager", "2026-07-12", "2026-07-18", False), ("Höck", "2026-04-02", None, True),
        ):
            conn.execute(text(
                "INSERT INTO event (tenant_id, event_date, event_end_date, event_category_id, title, is_cancelled, start_time) "
                "VALUES (:t, CAST(:s AS date), CAST(:e AS date), 1, :title, :c, '18:30')"
            ), {"t": t, "s": start, "e": end, "title": title, "c": cancelled})
        # updated_at ohne: die Prüfung nach dem Upgrade ändert Termine (Trigger setzt updated_at)
        events_hash = COLUMNS.row_hash(conn, "event", _EVENTS, {"t": t}, drop=("updated_at",))
    return {"tenant": t, "events_hash": events_hash}


def _assert_upgraded(engine, ids: dict) -> None:
    t = ids["tenant"]
    with engine.begin() as conn:
        assert COLUMNS.row_hash(conn, "event", _EVENTS, {"t": t}, drop=("updated_at",)) == ids["events_hash"]
        assert conn.execute(text("SELECT count(*) FROM event WHERE tenant_id = :t AND import_batch_id IS NOT NULL"), {"t": t}).scalar_one() == 0
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.import_batch'::regclass")).scalar_one() is True
        assert conn.execute(text("SELECT count(*) FROM import_batch")).scalar_one() == 0
        # Neue Regeln greifen: Stapel anlegen, Termin zuordnen; Stapel löschen setzt nur den Bezug zurück
        batch = conn.execute(text("INSERT INTO import_batch (tenant_id, created_count) VALUES (:t, 1) RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("UPDATE event SET import_batch_id = :b WHERE tenant_id = :t AND title = 'Waldtag'"), {"b": batch, "t": t})
        other = conn.execute(text("INSERT INTO tenant (name) VALUES ('I1 Fremd') RETURNING id")).scalar_one()
        foreign = conn.execute(text("INSERT INTO import_batch (tenant_id) VALUES (:t) RETURNING id"), {"t": other}).scalar_one()
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("UPDATE event SET import_batch_id = :b WHERE tenant_id = :t AND title = 'Lager'"), {"b": foreign, "t": t})
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO import_batch (tenant_id, source) VALUES (:t, 'mail')"), {"t": t})
        conn.execute(text("DELETE FROM import_batch WHERE id = :b"), {"b": batch})
        assert conn.execute(text("SELECT count(*) FROM event WHERE tenant_id = :t"), {"t": t}).scalar_one() == 3
        conn.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": other})
        # Für den Rückbau: Zustand wie nach dem Upgrade (Hash bleibt, keine Stapel)
        conn.execute(text("UPDATE event SET import_batch_id = NULL WHERE tenant_id = :t"), {"t": t})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2090") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
