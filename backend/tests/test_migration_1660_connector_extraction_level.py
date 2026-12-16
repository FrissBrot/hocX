"""Deploy-naher Migrationstest für 1660_connector_extraction_level.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags, dann
``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade. Die Migration ändert
keine Daten (nur zwei RESTRICTIVE-Policies auf ``document_extraction``) - geprüft wird, dass sie im
Deploy sauber durchläuft, die Policies entstehen und der Rückbau sie wieder entfernt. Die
Wirkung (der Connector liest keinen vertraulichen Text) prüft ``tests/test_connector_db_role.py``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1350_document_language_merge"
REVISION = "1660_connector_extraction_level"
_POLICIES = ("document_extraction_classification_connector", "document_extraction_classification_assistant")


def _seed(engine) -> dict:
    # Policy-only: keine Daten nötig. Die Migration legt keine Zeilen an und füllt nichts nach.
    return {}


def _policy_count(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND tablename = 'document_extraction' AND policyname = ANY(:names)"),
            {"names": list(_POLICIES)},
        ).scalar_one()


def _assert_upgraded(engine, ids: dict) -> None:
    assert _policy_count(engine) == len(_POLICIES)


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1660") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        assert _policy_count(engine) == 0
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
