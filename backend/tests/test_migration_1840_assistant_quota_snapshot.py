"""Deploy-naher Migrationstest für 1840_assistant_quota_snapshot.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1660_connector_extraction_level), Daten in der berührten Tabelle (assistant_usage_month mit einer
Bestandszeile), dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut
Upgrade. Prüft: die neue Spalte ``quota`` ist nullbar, Bestandszeilen bleiben NULL (kein Backfill,
Anzeige fällt auf das aktuelle Kontingent zurück), ab jetzt ist ein Wert setzbar, und der Rückbau
entfernt die Spalte wieder (sauberes down()).
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.17.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1660_connector_extraction_level"
BEFORE = "1830_finance_account_book_fixed"
REVISION = "1840_assistant_quota_snapshot"


def _seed(engine) -> dict:
    """Mandant mit einer Monatszeile (Verbrauch vorhanden, Kontingent noch nicht historisch)."""
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO plan (code, name) VALUES ('mig1840', 'Migration 1840')"))
        tenant = conn.execute(text(
            "INSERT INTO tenant (name, plan_code) VALUES ('Migration Org 1840', 'mig1840') RETURNING id"
        )).scalar_one()
        conn.execute(text(
            "INSERT INTO assistant_usage_month (tenant_id, month, booked, questions_data) "
            "VALUES (:t, date_trunc('month', (now() AT TIME ZONE 'Europe/Zurich')::date), 3, 3)"
        ), {"t": tenant})
    return {"tenant": tenant}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        # Nullbare Spalte, Bestandszeile ohne Snapshot (kein Backfill -> Fallback aktuelles Kontingent)
        assert conn.execute(text(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'assistant_usage_month' AND column_name = 'quota'"
        )).scalar() == "YES"
        assert conn.execute(text(
            "SELECT quota FROM assistant_usage_month WHERE tenant_id = :t"
        ), {"t": ids["tenant"]}).scalar() is None
        # Ab jetzt ist der geltende Wert setzbar und der Verbrauch der Bestandszeile unverändert
        conn.execute(text("UPDATE assistant_usage_month SET quota = 500 WHERE tenant_id = :t"), {"t": ids["tenant"]})
        row = conn.execute(text(
            "SELECT quota, booked FROM assistant_usage_month WHERE tenant_id = :t"
        ), {"t": ids["tenant"]}).one()
        assert tuple(row) == (500, 3)
        # Für Rückbau/erneutes Upgrade wieder in den Ausgangszustand bringen
        conn.execute(text("UPDATE assistant_usage_month SET quota = NULL WHERE tenant_id = :t"), {"t": ids["tenant"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1840") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        # Rückbau nur dieser Migration: Spalte muss verschwinden, Verbrauch bleibt erhalten
        ok(alembic(url, "downgrade", BEFORE))
        with engine.begin() as conn:
            assert conn.execute(text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'assistant_usage_month' AND column_name = 'quota'"
            )).scalar() == 0
            assert conn.execute(text(
                "SELECT booked FROM assistant_usage_month WHERE tenant_id = :t"
            ), {"t": ids["tenant"]}).scalar() == 3

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
