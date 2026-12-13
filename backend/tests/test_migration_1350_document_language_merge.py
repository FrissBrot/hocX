"""Deploy-naher Migrationstest für 1350_document_language_merge.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1100_protocol_classification),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1350_document_language_merge"


# (Name, Sprache der Organisation, Dokumentsprache, erwartete Dokumentsprache nach dem Update)
CASES = {
    "gleich": ("fr", "fr", None),
    "abweichend": ("fr", "it", "it"),
    "standard_gleich": (None, "de", None),
    "standard_abweichend": (None, "en", "en"),
    "ohne": ("it", None, None),
}


def _seed(engine) -> dict:
    """Je ein Mandant für jeden Fall (gleich, abweichend, Standard, ohne Dokumentsprache)."""
    ids = {}
    with engine.begin() as conn:
        for key, (default_language, document_language, _expected) in CASES.items():
            ids[key] = conn.execute(
                text("INSERT INTO tenant (name, default_language, document_language) VALUES (:name, :d, :doc) RETURNING id"),
                {"name": f"Migration 1350 {key}", "d": default_language, "doc": document_language},
            ).scalar_one()
    return ids


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        for key, (default_language, _document_language, expected) in CASES.items():
            row = conn.execute(text("SELECT default_language, document_language FROM tenant WHERE id = :id"), {"id": ids[key]}).one()
            assert row.default_language == default_language, key
            assert row.document_language == expected, key


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1350") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
