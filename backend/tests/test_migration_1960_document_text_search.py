"""Deploy-naher Migrationstest für 1960_document_text_search.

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
REVISION = "1960_document_text_search"


def _seed(engine) -> dict:
    """Bestand vor 1.19: Dokument mit fertigem Text, eines ohne Text, offener und erledigter Auftrag."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1960') RETURNING id")

        def document(name: str, body: str | None, status: str) -> tuple[int, int, int]:
            file_id = q("INSERT INTO stored_file (tenant_id, original_name, storage_path, mime_type) "
                        "VALUES (:t, :n, :p, 'text/markdown') RETURNING id", t=tenant, n=name, p=f"uploads/tenant-{tenant}/documents/{name}")
            doc = q("INSERT INTO document (tenant_id, source_kind, display_name) VALUES (:t, 'upload', :n) RETURNING id", t=tenant, n=name)
            version = q("INSERT INTO document_version (document_id, version_number) VALUES (:d, 1) RETURNING id", d=doc)
            q("UPDATE document SET current_version_id = :v WHERE id = :d RETURNING id", v=version, d=doc)
            q("INSERT INTO document_file (document_version_id, stored_file_id, role, is_generated) VALUES (:v, :f, 'original', false) RETURNING id",
              v=version, f=file_id)
            extraction = q("INSERT INTO document_extraction (document_version_id, status, plain_text) VALUES (:v, :s, :b) RETURNING id",
                           v=version, s=status, b=body)
            job = q("INSERT INTO document_job (tenant_id, document_version_id, kind, status) VALUES (:t, :v, 'extract', :s) RETURNING id",
                    t=tenant, v=version, s="done" if body else "queued")
            return extraction, job, version

        with_text, done_job, _v1 = document("reglement.md", "Nachtruhe ab 22 Uhr", "ready")
        without_text, queued_job, _v2 = document("leer.md", None, "empty")
    return {"with_text": with_text, "without_text": without_text, "done_job": done_job, "queued_job": queued_job}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        def one(sql: str, **params):
            return conn.execute(text(sql), params).first()

        # Bestand bleibt unverändert und ohne Index (Backfill holt ihn in document_sync nach)
        row = one("SELECT plain_text, search_vector, search_indexed_at FROM document_extraction WHERE id = :id", id=ids["with_text"])
        assert row.plain_text == "Nachtruhe ab 22 Uhr" and row.search_vector is None and row.search_indexed_at is None
        assert one("SELECT priority FROM document_job WHERE id = :id", id=ids["queued_job"]).priority == 0
        assert one("SELECT status FROM document_job WHERE id = :id", id=ids["done_job"]).status == "done"
        # Trigger aktiv: Text neu setzen (wie der Backfill) erzeugt den Vektor
        conn.execute(text("UPDATE document_extraction SET plain_text = plain_text WHERE id IN (:a, :b)"),
                     {"a": ids["with_text"], "b": ids["without_text"]})
        assert one("SELECT search_vector @@ to_tsquery('simple', 'nachtr:*') AS hit FROM document_extraction WHERE id = :id",
                   id=ids["with_text"]).hit
        assert one("SELECT search_indexed_at IS NOT NULL AS done, search_vector IS NULL AS empty FROM document_extraction "
                   "WHERE id = :id", id=ids["without_text"]) == (True, True)
        # Zurück auf den Stand vor dem Upgrade (Rückbau-Lauf prüft dasselbe erneut)
        conn.execute(text("ALTER TABLE document_extraction DISABLE TRIGGER trg_document_extraction_search_vector"))
        conn.execute(text("UPDATE document_extraction SET search_vector = NULL, search_indexed_at = NULL WHERE id IN (:a, :b)"),
                     {"a": ids["with_text"], "b": ids["without_text"]})
        conn.execute(text("ALTER TABLE document_extraction ENABLE TRIGGER trg_document_extraction_search_vector"))
        assert one("SELECT 1 AS x FROM pg_indexes WHERE indexname = 'idx_document_extraction_search'").x == 1
        conn.execute(text("UPDATE document_job SET priority = 1 WHERE id = :id"), {"id": ids["queued_job"]})
        conn.execute(text("UPDATE document_job SET priority = 0 WHERE id = :id"), {"id": ids["queued_job"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1960") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
