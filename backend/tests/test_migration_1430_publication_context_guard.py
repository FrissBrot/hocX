"""Deploy-naher Migrationstest für 1430_publication_context_guard.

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
REVISION = "1430_publication_context_guard"


def _seed(engine) -> dict:
    """Ein abgeschlossenes Protokoll mit Bild, ein Auftrag mit Abgabe-Datei, ein Export, ein Album mit
    Foto - alle Tabellen, auf denen die Migration Trigger anlegt (Stand 1100: noch ohne published_*)."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1430') RETURNING id")
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id", t=tenant)
        protocol = q(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, title, protocol_date, status) "
            "VALUES (:t, :tpl, 1, 'M-1', 'Jahresversammlung', DATE '2026-03-01', 'abgeschlossen') RETURNING id",
            t=tenant, tpl=template,
        )
        element = q("INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot) VALUES (:p, 0, 'Bilder') RETURNING id", p=protocol)
        block = q(
            "INSERT INTO protocol_element_block (protocol_element_id, element_type_id, render_type_id, title_snapshot, "
            "is_editable_snapshot, sort_index, configuration_snapshot_json) "
            "VALUES (:e, (SELECT id FROM element_type WHERE code = 'image'), (SELECT min(id) FROM render_type), 'Bilder', "
            "true, 0, '{}'::jsonb) RETURNING id", e=element,
        )
        files = {
            name: q("INSERT INTO stored_file (tenant_id, original_name, storage_path) VALUES (:t, :n, :p) RETURNING id",
                    t=tenant, n=f"{name}.jpg", p=f"m1430/{name}.jpg")
            for name in ("image", "upload", "export_file", "photo")
        }
        q("INSERT INTO protocol_image (protocol_element_block_id, stored_file_id) VALUES (:b, :f) RETURNING id", b=block, f=files["image"])
        assignment = q(
            "INSERT INTO submission_assignment (tenant_id, title, public_slug, source_type, owner_access) "
            "VALUES (:t, 'Fotos', 'm1430-fotos', 'manual', 'off') RETURNING id", t=tenant,
        )
        upload = q("INSERT INTO submission_upload (assignment_id, status) VALUES (:a, 'submitted') RETURNING id", a=assignment)
        q("INSERT INTO submission_upload_file (upload_id, stored_file_id) VALUES (:u, :f) RETURNING id", u=upload, f=files["upload"])
        export = q(
            "INSERT INTO document_export (tenant_id, document_type, stored_file_id) VALUES (:t, 'list', :f) RETURNING id",
            t=tenant, f=files["export_file"],
        )
        album = q("INSERT INTO photo_album (id, tenant_id, name) VALUES (gen_random_uuid(), :t, 'Lager') RETURNING id", t=tenant)
        q("INSERT INTO photo_album_item (album_id, file_id) SELECT :a, public_id FROM stored_file WHERE id = :f RETURNING album_id",
          a=album, f=files["photo"])
    return {"tenant": tenant, "protocol": protocol, "assignment": assignment, "export": export, "album": str(album), **files}


def _publish(conn, table: str, key) -> None:
    conn.execute(text(f"UPDATE {table} SET classification = 0, published_at = now() WHERE id::text = :id"), {"id": str(key)})  # sql-ok: feste Tabellennamen


def _published(conn, table: str, key) -> bool:
    return conn.execute(text(f"SELECT published_at FROM {table} WHERE id::text = :id"), {"id": str(key)}).scalar() is not None  # sql-ok: feste Tabellennamen


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestand unverändert (nichts veröffentlicht); die Trigger ziehen je Zusammenhang zurück."""
    with engine.begin() as conn:
        for table, key in (("protocol", ids["protocol"]), ("stored_file", ids["image"])):
            assert not _published(conn, table, key)
    with engine.connect() as conn:
        transaction = conn.begin()
        for name in ("protocol", "image", "upload", "export_file", "photo"):
            _publish(conn, "protocol" if name == "protocol" else "stored_file", ids[name])
        for table, key in (("submission_assignment", ids["assignment"]), ("document_export", ids["export"]), ("photo_album", ids["album"])):
            conn.execute(text(f"UPDATE {table} SET classification = 0 WHERE id::text = :id"), {"id": str(key)})  # sql-ok: feste Tabellennamen
        assert all(_published(conn, "stored_file", ids[n]) for n in ("image", "upload", "export_file", "photo"))
        # Bild steigt -> abgeschlossenes Protokoll zurückgezogen, mit Audit
        conn.execute(text("UPDATE stored_file SET classification = 1 WHERE id = :id"), {"id": ids["image"]})
        assert not _published(conn, "protocol", ids["protocol"])
        assert conn.execute(text(
            "SELECT count(*) FROM audit_log WHERE action = 'protocol.unpublished' AND entity_id = :id AND tenant_id = :t"),
            {"id": ids["protocol"], "t": ids["tenant"]}).scalar() == 1
        # Auftrag, Export, Album (über «intern») steigen -> Dateien zurückgezogen
        conn.execute(text("UPDATE submission_assignment SET classification = 1 WHERE id = :id"), {"id": ids["assignment"]})
        conn.execute(text("UPDATE document_export SET classification = 1 WHERE id = :id"), {"id": ids["export"]})
        conn.execute(text("UPDATE photo_album SET classification = 2 WHERE id::text = :id"), {"id": ids["album"]})
        assert [n for n in ("upload", "export_file", "photo") if _published(conn, "stored_file", ids[n])] == []
        assert conn.execute(text(
            "SELECT count(*) FROM audit_log WHERE action = 'file.unpublished' AND tenant_id = :t"), {"t": ids["tenant"]}).scalar() == 3
        transaction.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1430") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
