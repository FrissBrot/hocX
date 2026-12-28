"""Deploy-naher Migrationstest für 2420_swiss_date_defaults.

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
REVISION = "2420_swiss_date_defaults"


def _seed(engine) -> dict:
    """Die Migration ändert nur Vorgaben, Funktionen und Ansichten, keine Daten: nichts zu säen."""
    return {}


SWISS = "Europe/Zurich"


def _assert_upgraded(engine, ids: dict) -> None:
    """Kein ``current_date`` mehr in Spaltenvorgaben, Funktionen und Ansichten im Schema public."""
    with engine.connect() as conn:
        defaults = dict(conn.execute(text(
            "SELECT table_name, column_default FROM information_schema.columns WHERE table_schema = 'public' "
            "AND ((table_name = 'partner_payer_link' AND column_name = 'valid_from') "
            "OR (table_name = 'todo_fine_rule' AND column_name = 'applies_from'))")).all())
        assert len(defaults) == 2 and all(SWISS in d for d in defaults.values()), defaults
        funcs = conn.execute(text(
            "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.prokind = 'f' AND p.prosrc ~* '\\mcurrent_date\\M'")).scalars().all()
        views = conn.execute(text(
            "SELECT viewname FROM pg_views WHERE schemaname = 'public' AND definition ~* '\\mcurrent_date\\M'")).scalars().all()
        assert funcs == [] and views == [], (funcs, views)
        # Auto-Enddatierung und Ansichten rechnen mit dem Schweizer Tag
        body = conn.execute(text("SELECT prosrc FROM pg_proc WHERE proname = 'hocx_partner_payer_partner_closed'")).scalar_one()
        assert SWISS in body and "GREATEST" in body


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2420") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
