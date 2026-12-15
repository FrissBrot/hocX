"""Deploy-naher Migrationstest für 1600_assistant_credits.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1100_protocol_classification),
Daten in allen berührten Tabellen (Plan, Mandant), dann ``alembic upgrade head`` in einer Transaktion;
danach Rückbau und erneut Upgrade.

Zweiter Test (Falle PRUEFUNG 2.2): eine gespeicherte Modelltabelle mit nur R/S und eigenen Werten
auf dem Stand vor 1600 wird ergänzt (M, L, Tarif, Preise) - eigene Werte bleiben, und das Lesen
fällt nicht still auf die Standardtabelle zurück.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.assistant import settings_service
from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1600_assistant_credits"
BEFORE = "1590_assistant_tool_role"

CUSTOM = {
    "R": {"model": "eigen/router", "fallback": None, "max_tokens": 150, "weight_in": 0.5, "weight_out": 0.7},
    "S": {"model": "eigen/hilfe", "fallback": "eigen/rueckfall", "max_tokens": 600, "weight_in": 0.2, "weight_out": 0.4},
}


def _seed(engine) -> dict:
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO plan (code, name) VALUES ('mig1600', 'Migration 1600')"))
        tenant = conn.execute(text("INSERT INTO tenant (name, plan_code) VALUES ('Migration Org 1600', 'mig1600') RETURNING id")).scalar_one()
    return {"tenant": tenant}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert conn.execute(text("SELECT included_assistant_credits FROM plan WHERE code = 'mig1600'")).scalar() is None
        platform = conn.execute(text("SELECT help_per_day, monthly_budget_chf, paused_reason, models FROM assistant_platform")).one()
        assert platform[0] == 20 and platform[1] is None and platform[2] is None
        table = settings_service.ModelTable.model_validate(platform[3])
        assert table.S.tariff == 1 and table.M.tariff == 5 and table.L.tariff == 25 and table.R.tariff == 0
        for name in ("assistant_usage_month", "assistant_credit_hold"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :n"), {"n": name}).scalar() is True
        month = conn.execute(text("SELECT date_trunc('month', now())::date")).scalar()
        conn.execute(text("INSERT INTO assistant_usage_month (tenant_id, month, booked) VALUES (:t, :m, 3)"),
                     {"t": ids["tenant"], "m": month})
        conn.execute(text("INSERT INTO assistant_credit_hold (tenant_id, month, stage, amount) VALUES (:t, :m, 'S', 1)"),
                     {"t": ids["tenant"], "m": month})
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO assistant_usage_month (tenant_id, month) VALUES (:t, '2026-12-15')"), {"t": ids["tenant"]})
        conn.execute(text("DELETE FROM assistant_usage_month WHERE tenant_id = :t"), {"t": ids["tenant"]})
        assert conn.execute(text("SELECT count(*) FROM assistant_credit_hold WHERE tenant_id = :t"), {"t": ids["tenant"]}).scalar() == 0


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1600") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)


def test_stored_model_table_is_completed_not_replaced():
    with deploy_db("m1600t") as (url, engine):
        ok(alembic(url, "downgrade", BEFORE))
        with engine.begin() as conn:
            conn.execute(text("UPDATE assistant_platform SET models = CAST(:m AS jsonb), paused = true"), {"m": json.dumps(CUSTOM)})
            # Vor 1600 fiele eine Tabelle mit Pflichtstufen M/L beim Lesen still auf den Standard zurück
        ok(alembic(url, "upgrade", "head"))
        with engine.begin() as conn:
            raw, reason = conn.execute(text("SELECT models, paused_reason FROM assistant_platform")).one()
        assert reason == "manual"
        table = settings_service.parse_models(raw)
        assert table is not settings_service.DEFAULT_MODELS
        assert table.R.model == "eigen/router" and table.R.max_tokens == 150 and table.R.tariff == 0
        assert table.S.model == "eigen/hilfe" and table.S.fallback == "eigen/rueckfall" and table.S.tariff == 1
        assert table.M.tariff == 5 and table.L.tariff == 25 and table.M.price_out == 0.75
        # Rückbau entfernt die neuen Schlüssel wieder, die eigenen Werte bleiben
        ok(alembic(url, "downgrade", BEFORE))
        with engine.begin() as conn:
            raw = conn.execute(text("SELECT models FROM assistant_platform")).scalar()
        assert raw == CUSTOM
        ok(alembic(url, "upgrade", "head"))
