"""Deploy-naher Migrationstest für 1230_classified_search.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1230_classified_search"


def _seed(engine) -> dict:
    """Foto als Protokollbild und in einem Album (Suchtext mit beiden Titeln), dazu eine Abgabe."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1230') RETURNING id")
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id", t=tenant)
        protocol = q(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, title, protocol_date, status) "
            "VALUES (:t, :tpl, 1, 'M-1', 'Krisensitzung', DATE '2026-03-01', 'abgeschlossen') RETURNING id",
            t=tenant, tpl=template,
        )
        element = q("INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot) VALUES (:p, 0, 'A') RETURNING id", p=protocol)
        type_id = q("SELECT min(id) FROM element_type")
        render_id = q("SELECT min(id) FROM render_type")
        block = q(
            "INSERT INTO protocol_element_block (protocol_element_id, element_type_id, render_type_id, title_snapshot, "
            "is_editable_snapshot, sort_index) VALUES (:e, :et, :rt, 'Bilder', false, 0) RETURNING id",
            e=element, et=type_id, rt=render_id,
        )
        stored = q("INSERT INTO stored_file (tenant_id, original_name, storage_path) VALUES (:t, 'foto.jpg', 'm1230/foto.jpg') RETURNING id", t=tenant)
        q("INSERT INTO protocol_image (protocol_element_block_id, stored_file_id) VALUES (:b, :f) RETURNING id", b=block, f=stored)
        album = q("INSERT INTO photo_album (id, tenant_id, name) VALUES (gen_random_uuid(), :t, 'Sommerlager') RETURNING id", t=tenant)
        q("INSERT INTO photo_album_item (album_id, file_id) SELECT :a, public_id FROM stored_file WHERE id = :f RETURNING album_id", a=album, f=stored)
    return {"tenant": tenant, "protocol": protocol, "stored": stored, "album": str(album)}


def _haystack(conn, stored: int) -> str:
    return conn.execute(text("SELECT lower(haystack) FROM photo_search_doc WHERE stored_file_id = :id"), {"id": stored}).scalar() or ""


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestand bleibt «intern» und auffindbar; ein Stufenwechsel nimmt den Titel aus dem Suchtext."""
    with engine.begin() as conn:
        haystack = _haystack(conn, ids["stored"])
        assert "krisensitzung" in haystack and "sommerlager" in haystack
    with engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(text("UPDATE protocol SET classification = 2 WHERE id = :id"), {"id": ids["protocol"]})
        conn.execute(text("UPDATE photo_album SET classification = 2 WHERE id = CAST(:id AS uuid)"), {"id": ids["album"]})
        haystack = _haystack(conn, ids["stored"])
        assert "krisensitzung" not in haystack and "sommerlager" not in haystack
        transaction.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1230") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
