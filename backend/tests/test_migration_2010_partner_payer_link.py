"""Deploy-naher Migrationstest für 2010_partner_payer_link.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1660_connector_extraction_level),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.17.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1660_connector_extraction_level"
REVISION = "2010_partner_payer_link"


def _seed(engine) -> dict:
    """Realistische Daten auf dem Schema-Stand BASE_REVISION in ALLEN berührten Tabellen."""
    # Gerüst ausfüllen: Mandant, abhängige Tabellen, Randfälle (leer, NULL, abgeschlossen), IDs zurückgeben.
    # Eine Migration ohne Daten braucht diesen Test nicht (scripts/new-migration.py --no-test).
    raise NotImplementedError("_seed und _assert_upgraded ausfüllen")


def _assert_upgraded(engine, ids: dict) -> None:
    """Ergebnis der Migration prüfen (Spalten, Backfill, Trigger wieder aktiv, Zähler unverändert)."""
    raise NotImplementedError("_seed und _assert_upgraded ausfüllen")


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2010") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
