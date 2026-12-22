"""Deploy-naher Migrationstest für 1980_document_image_crop.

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
REVISION = "1980_document_image_crop"


def _seed(engine) -> dict:
    """Bestand: Extraktion eines Dokuments (ohne Zuschnitt)."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1970') RETURNING id")
        doc = q("INSERT INTO document (tenant_id, source_kind, display_name) VALUES (:t, 'upload', 'beleg.png') RETURNING id", t=tenant)
        version = q("INSERT INTO document_version (document_id, version_number) VALUES (:d, 1) RETURNING id", d=doc)
        extraction = q("INSERT INTO document_extraction (document_version_id, status, plain_text) VALUES (:v, 'ready', 'Quittung') "
                       "RETURNING id", v=version)
    return {"extraction": extraction}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        row = conn.execute(text("SELECT crop, plain_text FROM document_extraction WHERE id = :id"), {"id": ids["extraction"]}).first()
        assert row.crop is None and row.plain_text == "Quittung"
        conn.execute(text("UPDATE document_extraction SET crop = CAST(:c AS jsonb) WHERE id = :id"),
                     {"id": ids["extraction"], "c": '{"status": "proposed", "applied": null}'})
        savepoint = conn.begin_nested()
        try:
            conn.execute(text("UPDATE document_extraction SET crop = '{\"status\": \"kaputt\"}' WHERE id = :id"), {"id": ids["extraction"]})
            raise AssertionError("ungültiger Status angenommen")
        except Exception as exc:  # noqa: BLE001 - Check-Constraint greift
            savepoint.rollback()
            assert "ck_document_extraction_crop_status" in str(exc)
        conn.execute(text("UPDATE document_extraction SET crop = NULL WHERE id = :id"), {"id": ids["extraction"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1980") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
