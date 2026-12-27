"""Deploy-naher Migrationstest für 2360_assistant_import_ai.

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
REVISION = "2360_assistant_import_ai"


COLUMNS = SeedColumns()
_TENANTS = "SELECT tenant_id AS id, * FROM assistant_tenant WHERE tenant_id = ANY(:t)"
_QUESTIONS = "SELECT * FROM assistant_question WHERE tenant_id = ANY(:t)"
_PLATFORM = "SELECT * FROM assistant_platform"
# Die Modelltabelle stellt eine spätere Migration der Kette um (2210 Gemma), nicht diese
_PLATFORM_CHANGED = ("models", "updated_at")


def _seed(engine) -> dict:
    """Plattform mit Bestätigung und Datenfragen, zwei Organisationen (eine mit Assistent und Import-Vorstufe aus 1.18
    noch ohne Import-Schalter) und gezählte Fragen."""
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO assistant_platform (id, availability, data_availability, provider_confirmed_on, provider_confirmed_ref) "
            "VALUES (true, 'all', 'pilot', DATE '2026-12-01', 'Test') ON CONFLICT (id) DO UPDATE SET availability = 'all', "
            "data_availability = 'pilot', provider_confirmed_on = DATE '2026-12-01', provider_confirmed_ref = 'Test'"
        ))
        tenants = []
        for name in ("I5 An", "I5 Aus"):
            t = conn.execute(text("INSERT INTO tenant (name) VALUES (:n) RETURNING id"), {"n": name}).scalar_one()
            conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
            tenants.append(t)
        conn.execute(text(
            "INSERT INTO assistant_tenant (tenant_id, enabled, data_enabled, history_days) VALUES (:a, true, true, 7), (:b, false, false, 0)"
        ), {"a": tenants[0], "b": tenants[1]})
        conn.execute(text(
            "INSERT INTO assistant_question (tenant_id, path, outcome, stage) VALUES (:a, 'help', 'answered', 'S'), (:a, 'data', 'answered', 'M')"
        ), {"a": tenants[0]})
        ids = {
            "tenants": tenants,
            "tenant_hash": COLUMNS.row_hash(conn, "assistant_tenant", _TENANTS, {"t": tenants}),
            "question_hash": COLUMNS.row_hash(conn, "assistant_question", _QUESTIONS, {"t": tenants}),
            "platform_hash": COLUMNS.row_hash(conn, "assistant_platform", _PLATFORM, {}, drop=_PLATFORM_CHANGED),
        }
    return ids


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert COLUMNS.row_hash(conn, "assistant_tenant", _TENANTS, {"t": ids["tenants"]}) == ids["tenant_hash"]
        assert COLUMNS.row_hash(conn, "assistant_question", _QUESTIONS, {"t": ids["tenants"]}) == ids["question_hash"]
        assert COLUMNS.row_hash(conn, "assistant_platform", _PLATFORM, {}, drop=_PLATFORM_CHANGED) == ids["platform_hash"]
        # Standard aus auf Plattform und Organisation
        assert conn.execute(text("SELECT import_ai_availability FROM assistant_platform")).scalar_one() == "none"
        values = conn.execute(text("SELECT import_ai_enabled FROM assistant_tenant WHERE tenant_id = ANY(:t)"), {"t": ids["tenants"]}).scalars().all()
        assert values == [False, False]
        # Zählzeile einer KI-Deutung (Pfad import, Stufe I) passt in die neuen CHECKs; in einer Unter-Transaktion
        nested = conn.begin_nested()
        conn.execute(text("INSERT INTO assistant_question (tenant_id, path, outcome, stage) VALUES (:a, 'import', 'answered', 'I')"),
                     {"a": ids["tenants"][0]})
        nested.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2360") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
