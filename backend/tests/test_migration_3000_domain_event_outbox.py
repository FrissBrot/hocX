"""Deploy-naher Migrationstest für 3000_domain_event_outbox.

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
REVISION = "3000_domain_event_outbox"


def _seed(engine) -> dict:
    """Bestand v1.18.0: eine Organisation mit Person und einer Benachrichtigung (die Outbox berührt keine
    bestehende Tabelle; geprüft wird, dass der Bestand gleich bleibt und die neuen Tabellen leer und geschützt sind)."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name) VALUES ('Outbox Bestand') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        u = conn.execute(text("INSERT INTO app_user (tenant_id, email, display_name) VALUES (:t, 'outbox-bestand@example.test', 'Bestand') "
                              "RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("INSERT INTO notification (tenant_id, recipient_id, kind, group_key) VALUES (:t, :u, 'todo.new', 'todo')"),
                     {"t": t, "u": u})
    return {"t": t, "u": u, "fingerprint": _fingerprint(engine, t)}


def _fingerprint(engine, tenant_id: int) -> tuple:
    with engine.connect() as conn:
        return tuple(map(tuple, conn.execute(text(
            "SELECT kind, status, recipient_id FROM notification WHERE tenant_id = :t ORDER BY id"), {"t": tenant_id}).all()))


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids["t"]) == ids["fingerprint"]
    with engine.connect() as conn:
        for table in ("domain_event", "domain_event_delivery"):
            assert conn.execute(text(f"SELECT count(*) FROM public.{table}")).scalar_one() == 0  # sql-ok: feste Namen
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :n"), {"n": table}).scalar_one() is True
    with engine.begin() as conn:
        event = conn.execute(text(
            "INSERT INTO domain_event (tenant_id, event_type, resource_type, resource_id, actor_user_id) "
            "VALUES (:t, 'test.probe', 'probe', '1', :u) RETURNING id"), ids).scalar_one()
        conn.execute(text("INSERT INTO domain_event_delivery (tenant_id, event_id, consumer) VALUES (:t, :e, 'test.consumer')"),
                     {"t": ids["t"], "e": event})
    with engine.connect() as conn:
        with pytest.raises(Exception):
            conn.execute(text("UPDATE domain_event SET resource_id = '2' WHERE id = :e"), {"e": event})
    with engine.begin() as conn:
        conn.execute(text("UPDATE domain_event SET actor_user_id = NULL WHERE id = :e"), {"e": event})  # ON DELETE SET NULL erlaubt
        conn.execute(text("DELETE FROM domain_event WHERE id = :e"), {"e": event})
        assert conn.execute(text("SELECT count(*) FROM domain_event_delivery")).scalar_one() == 0
    assert _fingerprint(engine, ids["t"]) == ids["fingerprint"]


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m3000") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
