"""Excel/CSV aus «Dateien» → hocX-Liste (hocX 1.20, Konzept Dokument-Editor §14, Entscheide O1-O10 vom 24.12.2026):
Blattwahl, Kopfzeile, Verlust-Hinweise (T2), Übernahme aus einer abgelegten Datei mit Rechten, Stufe und Tag (T1),
Zielvorschlag (T3), .xls/.ods über die Tabellenfassung (T4), Hinweis (T5), Stapel und Rückgängig (T6), Mandant, Audit,
Export/Klon."""
from __future__ import annotations

import asyncio
import io
import json

import pytest
from fastapi import HTTPException, UploadFile
from openpyxl import Workbook
from sqlalchemy import select, text
from starlette.datastructures import Headers

from app.api.routes import files as file_routes
from app.api.routes import lists as list_routes
from app.models import ImportBatch, ListDefinition, ListEntry
from app.services import import_target, list_import_batch_service, tabular_import, ui_preference_service
from tests.document_support import document_storage, gallery_document, put_stored_file  # noqa: F401 - Fixture
from tests.factories import make_app_user, make_current_user, make_tenant

pytestmark = pytest.mark.usefixtures("document_storage")


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    """Wie test_list_from_file: prepare_import beendet die Transaktion vor dem Lesen; im db-Fixture nur flushen."""
    real = tabular_import.prepare_import

    class _NoCommit:
        def __init__(self, inner):
            self._db = inner

        def commit(self):
            self._db.flush()

    monkeypatch.setattr(tabular_import, "prepare_import", lambda session, user: real(_NoCommit(session), user))
    monkeypatch.setattr(db, "rollback", db.expire_all)


def _xlsx(sheets: dict[str, list[list]], *, formats: dict | None = None, merge: str | None = None) -> bytes:
    workbook = Workbook()
    first = True
    for title, rows in sheets.items():
        sheet = workbook.active if first else workbook.create_sheet(title)
        sheet.title = title
        first = False
        for row in rows:
            sheet.append(row)
        for cell, number_format in (formats or {}).items() if title == next(iter(sheets)) else ():
            sheet[cell].number_format = number_format
        if merge and title == next(iter(sheets)):
            sheet.merge_cells(merge)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


MATERIAL = _xlsx(
    {
        "Material": [["Materialliste 2026"], [], ["Artikel", "Anzahl", "Preis", "Summe"], ["Zelt", 3, 12.5, "=B4*C4"], ["Kocher", 2, 40, "=B5*C5"]],
        "Helfer": [["Name", "Tag"], ["Anna", "Mo"]],
    },
    formats={"C4": "#,##0.00 [$CHF]", "C5": "#,##0.00 [$CHF]"},
    merge="A7:A8",
)


def _audit(db, tenant_id: int, action: str) -> list[dict]:
    return [row[0] for row in db.execute(
        text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"), {"t": tenant_id, "a": action},
    )]


def _writer(db, tenant, email="liste@example.org", **kwargs):
    account = make_app_user(db, email, tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=account.id, **kwargs)


def _preview(db, user, **kwargs):
    kwargs.setdefault("file", None)
    return asyncio.run(list_routes._preview_list_from_file_impl(spec=json.dumps(kwargs.pop("spec", {})), db=db, user=user, **kwargs))


def _create(db, user, spec, **kwargs):
    kwargs.setdefault("file", None)
    return asyncio.run(list_routes._create_list_from_file_impl(spec=json.dumps(spec), db=db, user=user, **kwargs))


def _spec(preview, name="Material"):
    return {"name": name, "columns": [column.model_dump(exclude={"key"}) for column in preview.columns]}


# ── T2: Blatt, Kopfzeile, Hinweise ─────────────────────────────────────────────────────────


def test_reading_suggests_header_below_title_and_reports_losses():
    reading = tabular_import.read_tabular(MATERIAL, "material.xlsx")
    assert reading.table.headers == ["Artikel", "Anzahl", "Preis", "Summe"]
    assert reading.header_row == reading.suggested_header_row == 3
    assert [sheet["name"] for sheet in reading.sheets] == ["Material", "Helfer"] and reading.sheet_index == 0
    codes = {note["code"]: note for note in reading.notes}
    assert codes["header_skipped"]["count"] == 1
    # openpyxl speichert kein Ergebnis: Formeln ohne Wert werden genannt, nie ihr Inhalt
    assert codes["formulas_empty"]["columns"] == ["Summe"] and codes["formulas_empty"]["count"] == 2
    assert codes["currency"]["columns"] == ["Preis"]
    assert codes["merged_vertical"]["count"] == 1
    assert all("=B4" not in json.dumps(note) for note in reading.notes)


def test_reading_other_sheet_and_chosen_header_row():
    other = tabular_import.read_tabular(MATERIAL, "material.xlsx", sheet=1)
    assert other.table.headers == ["Name", "Tag"] and other.table.rows == [["Anna", "Mo"]] and other.sheet_index == 1
    chosen = tabular_import.read_tabular(MATERIAL, "material.xlsx", header_row=1)
    assert chosen.table.headers == ["Materialliste 2026"]
    with pytest.raises(tabular_import.TabularImportError) as missing:
        tabular_import.read_tabular(MATERIAL, "material.xlsx", sheet=5)
    assert missing.value.code == "tabular_no_such_sheet"
    with pytest.raises(tabular_import.TabularImportError) as empty_row:
        tabular_import.read_tabular(MATERIAL, "material.xlsx", header_row=2)
    assert empty_row.value.code == "tabular_header_row_invalid"


def test_csv_header_suggestion_and_grid_limits():
    reading = tabular_import.read_tabular("Ämtliliste\nStand Januar\nAmt;Wer;Bis\nKasse;Anna;2027\n".encode(), "x.csv")
    assert reading.table.headers == ["Amt", "Wer", "Bis"] and reading.table.rows == [["Kasse", "Anna", "2027"]]
    grid = tabular_import.read_grid([["Artikel", "Anzahl"], ["Zelt", "3"]])
    assert grid.table.format == "rows" and grid.table.rows == [["Zelt", "3"]]
    for bad in ([["a"] * 51], [[{"x": 1}]], "text", [[True]]):
        with pytest.raises(tabular_import.TabularImportError):
            tabular_import.read_grid(bad)
    with pytest.raises(Exception):
        tabular_import.read_grid([["a"]] * 2100)


def test_formula_cells_stay_text():
    """Zellen, die mit = beginnen, sind Text (Excel liefert nur Werte); gespeichert wird Text, nie eine Formel."""
    reading = tabular_import.read_tabular("Name;Wert\n=HYPERLINK(\"x\");@SUM(1)\n".encode(), "x.csv")
    assert reading.table.rows == [['=HYPERLINK("x")', "@SUM(1)"]]


# ── T3: Zielvorschlag ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("headers", "target"), [
    (["Datum", "Anlass", "Ort"], "events"),
    (["Vorname", "Nachname", "E-Mail"], "participants"),
    (["Name", "Geburtsdatum"], "participants"),
    (["Datum", "Betrag", "Konto"], "finance"),
    (["Artikel", "Anzahl", "Lagerort"], "list"),
])
def test_target_suggestion(headers, target):
    assert import_target.suggest(headers)["target"] == target


# ── T1: aus «Dateien» übernehmen ───────────────────────────────────────────────────────────


def test_create_list_from_stored_file_links_tags_and_audits(db):
    tenant = make_tenant(db, "Excel-Liste")
    user = _writer(db, tenant)
    stored = gallery_document(db, tenant.id, "material.xlsx", MATERIAL)
    preview = _preview(db, user, stored_file_id=stored.public_id)
    assert [column.source for column in preview.columns] == ["Artikel", "Anzahl", "Preis", "Summe"]
    assert preview.preview.reading.header_row == 3 and preview.preview.source_file.name == "material.xlsx"
    assert preview.preview.source_file.imported_lists == [] and preview.target_suggestion.target == "list"
    assert preview.classification == 1

    result = _create(db, user, _spec(preview), stored_file_id=stored.public_id)
    definition = db.scalar(select(ListDefinition).where(ListDefinition.public_id == result.list_id))
    entries = list(db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id)))
    assert result.created == 2 and len(entries) == 2
    batch = db.scalar(select(ImportBatch).where(ImportBatch.public_id == result.batch_id))
    assert batch.target == "list" and batch.source == "stored_file" and batch.source_stored_file_id == stored.id
    assert {entry.import_batch_id for entry in entries} == {batch.id}
    db.refresh(stored)
    assert "In hocX übernommen" in stored.tags
    (details,) = _audit(db, tenant.id, "list.created_from_file")
    assert details["source"] == "stored_file" and details["stored_file_id"] == str(stored.public_id)
    assert "material" not in json.dumps(details).lower()

    # Rückverweis in beide Richtungen; erneute Übernahme nennt die Liste
    assert [item["name"] for item in list_import_batch_service.lists_from_files(db, user, [stored.id])] == ["Material"]
    assert [item["id"] for item in list_routes.list_source_files(list_definition_id=definition.public_id, db=db, user=user)] == [stored.public_id]
    again = _preview(db, user, stored_file_id=stored.public_id)
    assert [item.name for item in again.preview.source_file.imported_lists] == ["Material"]


def test_stored_file_rights_tenant_scan_and_trash(db):
    tenant = make_tenant(db, "Excel-Rechte")
    other = make_tenant(db, "Excel-Fremd")
    user = _writer(db, tenant)
    foreign = gallery_document(db, other.id, "fremd.xlsx", MATERIAL)
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, stored_file_id=foreign.public_id)
    assert caught.value.status_code == 404

    pending = gallery_document(db, tenant.id, "neu.xlsx", MATERIAL, scan_status="pending")
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, stored_file_id=pending.public_id)
    assert caught.value.detail["code"] == "tabular_scan_pending"

    text = gallery_document(db, tenant.id, "notiz.txt", b"Hallo")
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, stored_file_id=text.public_id)
    assert caught.value.detail["code"] == "tabular_unsupported_format"

    from datetime import UTC, datetime

    trashed = gallery_document(db, tenant.id, "alt.xlsx", MATERIAL)
    trashed.deleted_at = datetime.now(UTC)
    db.flush()
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, stored_file_id=trashed.public_id)
    assert caught.value.status_code == 404

    reader = make_current_user(tenant.id, role="reader", user_id=user.user_id)
    with pytest.raises(HTTPException) as caught:
        _preview(db, reader, stored_file_id=gallery_document(db, tenant.id, "ok.xlsx", MATERIAL).public_id)
    assert caught.value.status_code == 403


def test_exactly_one_source(db):
    tenant = make_tenant(db, "Excel-Quelle")
    user = _writer(db, tenant)
    stored = gallery_document(db, tenant.id, "material.xlsx", MATERIAL)
    upload = UploadFile(file=io.BytesIO(MATERIAL), filename="m.xlsx", headers=Headers({"content-type": "application/octet-stream"}))
    for kwargs in ({}, {"file": upload, "stored_file_id": stored.public_id}):
        with pytest.raises(HTTPException) as caught:
            _preview(db, user, **kwargs)
        assert caught.value.detail["code"] == "list_import_source_invalid"


def test_confidential_file_gives_confidential_list_and_blocks_lower_list(db):
    tenant = make_tenant(db, "Excel-Stufe")
    user = _writer(db, tenant, max_classification=2)
    stored = gallery_document(db, tenant.id, "geheim.xlsx", MATERIAL)
    stored.classification = 2
    db.flush()
    preview = _preview(db, user, stored_file_id=stored.public_id)
    assert preview.classification == 2 and preview.preview.source_file.level == 2
    result = _create(db, user, _spec(preview, "Geheim"), stored_file_id=stored.public_id)
    assert result.classification == 2
    definition = db.scalar(select(ListDefinition).where(ListDefinition.public_id == result.list_id))
    assert definition.classification == 2

    internal = db.scalar(select(ListDefinition).where(ListDefinition.public_id == _create(
        db, user, _spec(_preview(db, user, rows=json.dumps([["Artikel"], ["Zelt"]])), "Intern"), rows=json.dumps([["Artikel"], ["Zelt"]]),
    ).list_id))
    assert internal.classification == 1
    with pytest.raises(HTTPException) as caught:
        asyncio.run(list_routes._preview_list_import_impl(
            list_definition_id=internal.public_id, file=None, column_map="", options="", db=db, user=user, stored_file_id=stored.public_id,
        ))
    assert caught.value.detail["code"] == "list_import_classification_blocked"
    # Fehlerzeilen einer vertraulichen Datei gehen nie unverschlüsselt hinaus
    with pytest.raises(HTTPException) as caught:
        asyncio.run(list_routes._list_from_file_errors_impl(file=None, spec="{}", format="csv", db=db, user=user, stored_file_id=stored.public_id))
    assert caught.value.detail["code"] == "list_import_errors_confidential"

    # Ohne Stufe «vertraulich» ist die Datei unsichtbar (404 wie unbekannt)
    plain = make_current_user(tenant.id, role="admin", user_id=user.user_id, max_classification=1)
    with pytest.raises(HTTPException) as caught:
        _preview(db, plain, stored_file_id=stored.public_id)
    assert caught.value.status_code == 404


def test_xls_ods_reads_the_converted_table_or_waits(db):
    from app.models.document_entities import FILE_ROLE_XLSX, DocumentFile
    from app.services import document_service

    tenant = make_tenant(db, "Excel-Alt")
    user = _writer(db, tenant)
    old = gallery_document(db, tenant.id, "alt.ods", b"PK\x03\x04 ods-platzhalter")
    document = document_service.register_upload(db, old)
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, stored_file_id=old.public_id)
    assert caught.value.status_code == 409 and caught.value.detail["code"] == "tabular_conversion_pending"

    converted = put_stored_file(db, tenant.id, "alt.xlsx", MATERIAL)
    db.add(DocumentFile(document_version_id=document.current_version_id, stored_file_id=converted.id, role=FILE_ROLE_XLSX, is_generated=True))
    db.flush()
    preview = _preview(db, user, stored_file_id=old.public_id)
    assert [column.source for column in preview.columns] == ["Artikel", "Anzahl", "Preis", "Summe"]
    assert preview.preview.source_file.name == "alt.ods"


# ── T6: Stapel und Rückgängig ──────────────────────────────────────────────────────────────


def test_append_import_batch_and_undo_keeps_changed_entries(db):
    tenant = make_tenant(db, "Excel-Undo")
    user = _writer(db, tenant)
    rows = json.dumps([["Artikel", "Anzahl"], ["Zelt", "3"], ["Kocher", "2"], ["Plane", "1"]])
    preview = _preview(db, user, rows=rows)
    created = _create(db, user, _spec(preview), rows=rows, origin="assistant")
    definition = db.scalar(select(ListDefinition).where(ListDefinition.public_id == created.list_id))
    batch = db.scalar(select(ImportBatch).where(ImportBatch.public_id == created.batch_id))
    assert batch.source == "assistant" and batch.created_count == 3

    appended = asyncio.run(list_routes._import_list_impl(
        list_definition_id=definition.public_id, file=None, column_map="", options="", db=db, user=user,
        rows=json.dumps([["Artikel", "Anzahl"], ["Seil", "5"], ["Hammer", "1"]]),
    ))
    assert appended.created == 2 and appended.batch_id is not None
    entries = {(entry.values_json or {}).get(definition.columns[0].key, {}).get("text_value"): entry
               for entry in db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id))}
    # «Seil» wird danach von Hand geändert: bleibt beim Rückgängig
    # Der Trigger setzt updated_at = now() (im Test dieselbe Transaktion wie das Anlegen): created_at zurückdatieren
    db.execute(text("UPDATE list_entry SET created_at = created_at - interval '1 minute' WHERE id = :id"), {"id": entries["Seil"].id})
    db.expire_all()

    plan = list_routes.preview_list_import_undo(batch_id=appended.batch_id, db=db, user=user)
    assert plan["delete_count"] == 1 and plan["kept_count"] == 1 and plan["kept"][0]["label"] == "Seil"
    done = list_routes.undo_list_import(batch_id=appended.batch_id, db=db, user=user)
    assert done["deleted_count"] == 1 and done["kept_count"] == 1
    names = {(entry.values_json or {}).get(definition.columns[0].key, {}).get("text_value")
             for entry in db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id))}
    assert names == {"Zelt", "Kocher", "Plane", "Seil"}
    with pytest.raises(HTTPException) as caught:
        list_routes.undo_list_import(batch_id=appended.batch_id, db=db, user=user)
    assert caught.value.status_code == 409
    listed = list_routes.list_list_import_batches(list_definition_id=definition.public_id, db=db, user=user)
    assert [item["status"] for item in listed] == ["undone", "active"]
    assert _audit(db, tenant.id, "list.import_undone")


def test_undo_keeps_linked_entries_and_is_tenant_scoped(db):
    from tests.factories import make_protocol, make_protocol_element, make_protocol_element_block, make_template

    tenant = make_tenant(db, "Excel-Verknüpft")
    other = make_tenant(db, "Excel-Andere")
    user = _writer(db, tenant)
    stranger = _writer(db, other, "fremd-liste@example.org")
    rows = json.dumps([["Amt"], ["Kasse"], ["Aktuar"]])
    created = _create(db, user, _spec(_preview(db, user, rows=rows), "Ämtli"), rows=rows)
    definition = db.scalar(select(ListDefinition).where(ListDefinition.public_id == created.list_id))
    entry = db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.sort_index)).first()
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    element = make_protocol_element(db, protocol.id)
    make_protocol_element_block(db, element.id, {"assignments": [{"list_definition_id": definition.id, "list_entry_id": str(entry.public_id)}]})

    for call in (list_routes.preview_list_import_undo, list_routes.undo_list_import):
        with pytest.raises(HTTPException) as caught:
            call(batch_id=created.batch_id, db=db, user=stranger)
        assert caught.value.status_code == 404
    done = list_routes.undo_list_import(batch_id=created.batch_id, db=db, user=user)
    assert done["deleted_count"] == 1 and done["kept"][0]["reason"] == "linked"


# ── T5: Hinweis im Datei-Detail ────────────────────────────────────────────────────────────


def test_file_metadata_offers_list_import_until_hidden_or_imported(db):
    tenant = make_tenant(db, "Excel-Hinweis")
    user = _writer(db, tenant)
    stored = gallery_document(db, tenant.id, "material.xlsx", MATERIAL)
    metadata = file_routes._with_list_import(db, user, stored, _metadata(db, user, stored))
    assert metadata.list_import is not None and metadata.list_import.show_hint is True
    ui_preference_service.save(db, user, ui_preference_service.LIST_IMPORT_HINT_KEY, {"hidden": True})
    assert file_routes._with_list_import(db, user, stored, _metadata(db, user, stored)).list_import.show_hint is False
    reader = make_current_user(tenant.id, role="reader", user_id=user.user_id)
    assert file_routes._with_list_import(db, reader, stored, _metadata(db, user, stored)).list_import is None
    text = gallery_document(db, tenant.id, "notiz.txt", b"Hallo")
    assert file_routes._with_list_import(db, user, text, _metadata(db, user, text)).list_import is None


def _metadata(db, user, stored):
    from app.core.config import settings
    from app.services.file_service import FileService

    return FileService().get_stored_file_metadata(db, stored, settings.storage_root, user.current_tenant_id)


# ── Export und Klon ───────────────────────────────────────────────────────────────────────


def test_tenant_clone_drops_list_import_batch(db):
    from app.services.tenant_clone_service import TenantCloneService

    tenant = make_tenant(db, "Excel-Klon")
    user = _writer(db, tenant)
    rows = json.dumps([["Artikel"], ["Zelt"], ["Plane"]])
    _create(db, user, _spec(_preview(db, user, rows=rows), "Klonliste"), rows=rows)
    cloned = TenantCloneService().clone_full(db, tenant.id, "Klon Excel")
    definition = db.scalar(select(ListDefinition).where(ListDefinition.tenant_id == cloned.id, ListDefinition.name == "Klonliste"))
    assert {entry.import_batch_id for entry in db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id))} == {None}


def test_tenant_export_import_drops_list_import_batch(db):
    from tests.test_tenant_export_import import _export_import

    tenant = make_tenant(db, "Excel-Export")
    user = _writer(db, tenant)
    rows = json.dumps([["Artikel"], ["Zelt"]])
    _create(db, user, _spec(_preview(db, user, rows=rows), "Exportliste"), rows=rows)
    new_tenant, _warnings = _export_import(db, tenant.id, "full")
    definition = db.scalar(select(ListDefinition).where(ListDefinition.tenant_id == new_tenant.id, ListDefinition.name == "Exportliste"))
    assert {entry.import_batch_id for entry in db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id))} == {None}
