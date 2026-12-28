"""Deploy-naher Migrationstest für 3020_list_import_batch (1.20: Listen-Import mit Stapel, Quelldatei, Tabellenfassung).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen (Liste mit Einträgen, Dokument mit Version und Datei), dann
``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "3020_list_import_batch"

COLUMNS = SeedColumns()
_ENTRIES = "SELECT e.* FROM list_entry e JOIN list_definition d ON d.id = e.list_definition_id WHERE d.tenant_id = :t"
_FILES = "SELECT f.* FROM document_file f JOIN document_version v ON v.id = f.document_version_id JOIN document d ON d.id = v.document_id WHERE d.tenant_id = :t"
_DROP = ("import_batch_id", "updated_at")


def _seed(engine) -> dict:
    """Mandant mit einer Liste (zwei Einträge) und einem Dokument (Original + PDF) auf dem Stand v1.18.0."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name) VALUES ('T6 Altdaten') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        definition = conn.execute(text("INSERT INTO list_definition (tenant_id, name) VALUES (:t, 'Material') RETURNING id"), {"t": t}).scalar_one()
        for index in (1, 2):
            conn.execute(text("INSERT INTO list_entry (list_definition_id, sort_index, values_json) VALUES (:d, :s, '{}'::jsonb)"),
                         {"d": definition, "s": index * 10})
        files = [
            conn.execute(text(
                "INSERT INTO stored_file (tenant_id, original_name, storage_path, mime_type, scan_status) "
                "VALUES (:t, :n, :p, :m, 'clean') RETURNING id"
            ), {"t": t, "n": name, "p": f"uploads/t6/{name}", "m": mime}).scalar_one()
            for name, mime in (("alt.ods", "application/vnd.oasis.opendocument.spreadsheet"), ("alt.pdf", "application/pdf"))
        ]
        document = conn.execute(text("INSERT INTO document (tenant_id, source_kind, display_name) VALUES (:t, 'upload', 'alt.ods') RETURNING id"),
                                {"t": t}).scalar_one()
        version_id = conn.execute(text("INSERT INTO document_version (document_id, version_number) VALUES (:d, 1) RETURNING id"),
                                  {"d": document}).scalar_one()
        for stored, role in zip(files, ("original", "pdf"), strict=True):
            conn.execute(text("INSERT INTO document_file (document_version_id, stored_file_id, role, is_generated) VALUES (:v, :f, :r, :g)"),
                         {"v": version_id, "f": stored, "r": role, "g": role == "pdf"})
        ids = {"tenant": t, "definition": definition, "version": version_id, "original": files[0],
               "entries_hash": COLUMNS.row_hash(conn, "list_entry", _ENTRIES, {"t": t}, drop=_DROP),
               "files_hash": COLUMNS.row_hash(conn, "document_file", _FILES, {"t": t})}
    return ids


def _assert_upgraded(engine, ids: dict) -> None:
    t = ids["tenant"]
    with engine.begin() as conn:
        assert COLUMNS.row_hash(conn, "list_entry", _ENTRIES, {"t": t}, drop=_DROP) == ids["entries_hash"]
        assert COLUMNS.row_hash(conn, "document_file", _FILES, {"t": t}) == ids["files_hash"]
        assert conn.execute(text(f"SELECT count(*) FROM ({_ENTRIES}) x WHERE import_batch_id IS NOT NULL"), {"t": t}).scalar_one() == 0  # sql-ok: feste Abfrage
        # Neue Regeln greifen: Listen-Stapel mit Quelldatei, Eintrag im Stapel, Tabellenfassung als Rolle
        batch = conn.execute(text(
            "INSERT INTO import_batch (tenant_id, target, source, list_definition_id, source_stored_file_id, created_count) "
            "VALUES (:t, 'list', 'stored_file', :d, :f, 2) RETURNING id"
        ), {"t": t, "d": ids["definition"], "f": ids["original"]}).scalar_one()
        conn.execute(text("UPDATE list_entry SET import_batch_id = :b WHERE list_definition_id = :d"), {"b": batch, "d": ids["definition"]})
        conn.execute(text("INSERT INTO document_file (document_version_id, stored_file_id, role, is_generated) VALUES (:v, :f, 'xlsx', true)"),
                     {"v": ids["version"], "f": ids["original"]})
        other = conn.execute(text("INSERT INTO tenant (name) VALUES ('T6 Fremd') RETURNING id")).scalar_one()
        foreign_list = conn.execute(text("INSERT INTO list_definition (tenant_id, name) VALUES (:t, 'Fremd') RETURNING id"), {"t": other}).scalar_one()
        foreign_file = conn.execute(text(
            "INSERT INTO stored_file (tenant_id, original_name, storage_path, scan_status) VALUES (:t, 'f.xlsx', 'uploads/f.xlsx', 'clean') RETURNING id"
        ), {"t": other}).scalar_one()
        for statement, params in (
            # Liste eines anderen Mandanten
            ("INSERT INTO import_batch (tenant_id, target, list_definition_id) VALUES (:t, 'list', :x)", {"t": t, "x": foreign_list}),
            # Quelldatei eines anderen Mandanten (Trigger)
            ("INSERT INTO import_batch (tenant_id, target, list_definition_id, source_stored_file_id) VALUES (:t, 'list', :d, :x)",
             {"t": t, "d": ids["definition"], "x": foreign_file}),
            # Listen-Stapel ohne Liste, Termin-Stapel mit Liste
            ("INSERT INTO import_batch (tenant_id, target) VALUES (:t, 'list')", {"t": t}),
            ("INSERT INTO import_batch (tenant_id, target, list_definition_id) VALUES (:t, 'event', :d)", {"t": t, "d": ids["definition"]}),
            # Eintrag einer anderen Liste im Stapel
            ("INSERT INTO list_entry (list_definition_id, import_batch_id) VALUES (:d, :x)",
             {"x": batch, "d": conn.execute(text("INSERT INTO list_definition (tenant_id, name) VALUES (:t, 'Zweite') RETURNING id"), {"t": t}).scalar_one()}),
            ("INSERT INTO document_file (document_version_id, stored_file_id, role) VALUES (:v, :f, 'docx')", {"v": ids["version"], "f": ids["original"]}),
        ):
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.execute(text(statement), params)
        # Stapel löschen setzt nur den Bezug zurück; Liste löschen nimmt den Stapel mit
        conn.execute(text("DELETE FROM import_batch WHERE id = :b"), {"b": batch})
        assert conn.execute(text(f"SELECT count(*) FROM ({_ENTRIES}) x"), {"t": t}).scalar_one() == 2  # sql-ok: feste Abfrage
        conn.execute(text("DELETE FROM list_definition WHERE tenant_id = :t AND name = 'Zweite'"), {"t": t})
        conn.execute(text("DELETE FROM document_file WHERE role = 'xlsx' AND document_version_id = :v"), {"v": ids["version"]})
        conn.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": other})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m3020") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
