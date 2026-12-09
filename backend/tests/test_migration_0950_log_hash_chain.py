"""Deploy-naher Migrationstest für 0950_log_hash_chain.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
Daten in ALLEN von der Migration berührten Tabellen (audit_log, auth_event, security_incident_activity),
dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade. Bestehende
Zeilen bleiben unverändert und unversiegelt (Altbestand); der Job versiegelt sie danach als ``legacy``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "0950_log_hash_chain"
TABLES = ("audit_log", "auth_event", "security_incident_activity")


def _seed(engine) -> dict:
    """Schema-Stand 1.13.1: Einträge in allen drei Protokollen, mit und ohne Personenbezug."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Kette') RETURNING id")).scalar_one()
        audit = conn.execute(text(
            "INSERT INTO audit_log (tenant_id, actor_email, action, details_json, ip_hash, created_at) "
            "VALUES (:t, 'alt@example.com', 'migration.alt', '{\"x\": 1}'::jsonb, 'ip-alt', now() - interval '10 days'), "
            "(NULL, NULL, 'migration.alt2', '{}'::jsonb, NULL, now()) RETURNING id"
        ), {"t": tenant}).scalars().all()
        event = conn.execute(text(
            "INSERT INTO auth_event (event_type, outcome, tenant_id, subject_hash, risk_reasons, details) "
            "VALUES ('login', 'failure', :t, :s, ARRAY['new_device'], '{\"a\": [1, 2]}'::jsonb) RETURNING id"
        ), {"t": tenant, "s": "ef" * 32}).scalar_one()
        incident = conn.execute(text(
            "INSERT INTO security_incident (rule_key, group_key, rule, rules, severity) "
            "VALUES ('auth:network:m0950', 'key:auth:network:m0950', 'network', ARRAY['network'], 'warning') RETURNING id"
        )).scalar_one()
        activity = conn.execute(text(
            "INSERT INTO security_incident_activity (incident_id, kind, to_value) VALUES (:i, 'triggered', 'warning') RETURNING id"
        ), {"i": incident}).scalar_one()
        counts = {table: conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() for table in TABLES}  # sql-ok: feste Tabellennamen
    return {"tenant": tenant, "audit": audit, "event": event, "activity": activity, "counts": counts}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        for table in TABLES:
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == ids["counts"][table]  # sql-ok: feste Tabellennamen
            # Altbestand: bis zur grössten ID beim Update, nichts in der Migration versiegelt
            state = conn.execute(text("SELECT legacy_max_id, ok FROM log_chain_state WHERE table_name = :t"), {"t": table}).one()
            assert state.ok is True
            assert state.legacy_max_id == conn.execute(text(f"SELECT coalesce(max(id), 0) FROM {table}")).scalar_one()  # sql-ok: feste Tabellennamen
            assert conn.execute(text(f"SELECT count(*) FROM {table} WHERE seal_id IS NOT NULL")).scalar_one() == 0  # sql-ok: feste Tabellennamen
        assert conn.execute(text("SELECT actor_email FROM audit_log WHERE id = :id"), {"id": ids["audit"][0]}).scalar_one() == "alt@example.com"
        assert conn.execute(text("SELECT count(*) FROM log_seal")).scalar_one() == 0


def _seal_and_verify(engine, ids: dict) -> None:
    """Der Job versiegelt den Altbestand in Stapeln; danach ist die Kette gültig. Zurückgerollt."""
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            while True:
                result = conn.execute(text("SELECT hocx_log_seal(50000, 1)")).scalar_one()
                if not any(item["legacy_pending"] for item in result.values()):
                    break
            kinds = set(conn.execute(text("SELECT DISTINCT kind FROM log_seal")).scalars())
            assert kinds == {"legacy"}
            assert conn.execute(text("SELECT seal_id IS NOT NULL FROM auth_event WHERE id = :id"), {"id": ids["event"]}).scalar_one()
            assert conn.execute(text("SELECT (hocx_log_verify(true) ->> 'ok')::boolean")).scalar_one() is True
            # Mandant löschen (FK SET NULL auf audit_log) lässt die Kette gültig
            conn.execute(text("DELETE FROM tenant WHERE id = :id"), {"id": ids["tenant"]})
            assert conn.execute(text("SELECT (hocx_log_verify(true) ->> 'ok')::boolean")).scalar_one() is True
        finally:
            tx.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m0950") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)
        _seal_and_verify(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.begin() as conn:
            for table in TABLES:
                assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == ids["counts"][table]  # sql-ok: feste Tabellennamen
            assert conn.execute(text("SELECT to_regclass('public.log_seal')")).scalar() is None
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
