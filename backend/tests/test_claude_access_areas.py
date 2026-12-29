"""Claude-Zugriff Schritt 2 (1.10) mit Datenbank: Bereiche Pendenzen, Termine, Dateien, Abgaben
(Policy, Filter, Maskierung, keine Bussen/Entwürfe/Personenlisten, Cloud-Importe nur freigegeben, Fremd-Mandant,
Orakel), REST-Prüfungen, Mails, Tageslimit-Alarm, Personenexport."""
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.api.routes import claude_access as routes
from app.claude_access import cleanup, metrics
from app.claude_access.connections import ClaudeAccessError
from app.models import ClaudeAccessLog, Notification, ProtocolTodo, StoredFile, SubmissionAssignment, SubmissionUpload, SubmissionUploadFile, TodoStatus
from app.models.document_entities import Document, DocumentExtraction, DocumentFile, DocumentVersion
from app.models.entities import GalleryImage
from app.models.import_entities import ImportItem, ImportJob
from tests.factories import confirmed, unconfirmed  # noqa: F401 (1.13 Faktor-Bestätigung)
from tests.factories import grant_tenant_feature, make_app_user, make_event, make_protocol_element, make_protocol_element_block, make_protocol_todo
from app.claude_access.config_schema import explicit_legacy
from tests.test_claude_access import _call, _connection, _payload, _photo, _user, club, connector_settings, jpeg, legacy_payload  # noqa: F401 - Fixtures
from app.core.swiss_date import swiss_today

ALL_AREAS_ON = "UPDATE claude_access_tenant SET area_todos = true, area_events = true, area_files = true, area_submissions = true"


@pytest.fixture
def areas(db, club):  # noqa: F811 - Fixture aus test_claude_access
    """club + Daten für die Bereiche von Schritt 2."""
    tenant, other = club["tenant"], club["other"]
    grant_tenant_feature(db, tenant.id, "abgabebox")
    grant_tenant_feature(db, other.id, "abgabebox")
    db.execute(text(ALL_AREAS_ON))
    # Pendenzen: abgeschlossenes Protokoll, Entwurf, ohne Protokoll, fremder Mandant
    element = make_protocol_element(db, club["final"].id, sort_index=5, section_name="Pendenzen")
    block = make_protocol_element_block(db, element.id, {}, element_type_code="todo")
    todo_final = make_protocol_todo(db, block.id, task="Anna Muster bestellt das Zelt")
    todo_final.assigned_participant_id = club["anna"].id
    todo_final.tags = ["Lager"]
    draft_element = make_protocol_element(db, club["draft"].id, sort_index=5, section_name="Pendenzen")
    draft_block = make_protocol_element_block(db, draft_element.id, {}, element_type_code="todo")
    todo_draft = make_protocol_todo(db, draft_block.id, task="ENTWURF-AUFGABE")
    todo_free = make_protocol_todo(db, None, task="Kasse prüfen", tenant_id=tenant.id)
    todo_done = make_protocol_todo(db, None, task="Erledigtes", sort_index=1, tenant_id=tenant.id)
    todo_done.todo_status_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "done"))
    # Seit 1.14 sieht eine Pendenz ohne Protokoll nur, wer sie trägt, erstellt hat oder alle sieht:
    # Anna (Schreiberin) hat beide freien Pendenzen erstellt
    todo_free.created_by = club["anna"].id
    todo_done.created_by = club["anna"].id
    todo_foreign = make_protocol_todo(db, None, task="FREMDE-AUFGABE", tenant_id=other.id)
    # Termine
    camp = make_event(db, tenant.id, title="Sommerlager mit Anna Muster", event_date=date(2026, 7, 10), event_end_date=date(2026, 7, 20))
    camp.tag = "lager"
    camp.location = "Zeltplatz"
    camp.leadership_ids = [club["anna"].id, club["admin"].id]
    old_event = make_event(db, tenant.id, title="Altes Treffen", event_date=date(2025, 1, 5))
    foreign_event = make_event(db, other.id, title="FREMDER-TERMIN", event_date=date(2026, 7, 11))
    # Dateien: Dokument mit Text, Cloud-Import, Protokoll-Export wird nie gewählt
    document = _document(db, tenant.id, "bericht-anna.pdf", "Bericht von Anna Muster über das Lager.")
    cloud = _document(db, tenant.id, "google.pdf", "AUS-GOOGLE")
    job = ImportJob(tenant_id=tenant.id, source="google_drive", status="done")
    db.add(job)
    db.flush()
    db.add(ImportItem(tenant_id=tenant.id, job_id=job.id, path="drive/google.pdf", kind="document", status="imported", stored_file_id=cloud.id))
    dropbox = _document(db, tenant.id, "dropbox.pdf", "AUS-DROPBOX")
    dropbox_job = ImportJob(tenant_id=tenant.id, source="dropbox", status="done")
    db.add(dropbox_job)
    db.flush()
    db.add(ImportItem(tenant_id=tenant.id, job_id=dropbox_job.id, path="d/dropbox.pdf", kind="document", status="imported",
                      stored_file_id=dropbox.id))
    foreign_document = _document(db, other.id, "fremd.pdf", "FREMD")
    # Abgaben
    assignment, upload_file = _submission(db, tenant.id, "Lagerberichte", "abgabe.pdf", "Text der Abgabe von Anna Muster")
    second, _ = _submission(db, tenant.id, "Andere Abgabe", "andere.pdf", "ANDERE")
    foreign_assignment, foreign_upload = _submission(db, other.id, "Fremde Abgabe", "fremd-abgabe.pdf", "FREMD")
    db.flush()
    return {**club, "todo_final": todo_final, "todo_draft": todo_draft, "todo_free": todo_free, "todo_done": todo_done,
            "todo_foreign": todo_foreign, "camp": camp, "old_event": old_event, "foreign_event": foreign_event, "document": document,
            "cloud": cloud, "dropbox": dropbox, "foreign_document": foreign_document, "assignment": assignment, "upload_file": upload_file, "second": second,
            "foreign_assignment": foreign_assignment, "foreign_upload": foreign_upload}


def _document(db, tenant_id: int, name: str, content: str, *, gallery: bool = True) -> StoredFile:
    stored = StoredFile(tenant_id=tenant_id, original_name=name, mime_type="application/pdf", storage_path=f"uploads/{uuid.uuid4().hex}.pdf")
    db.add(stored)
    db.flush()
    if gallery:
        db.add(GalleryImage(tenant_id=tenant_id, stored_file_id=stored.id))
    _extraction(db, stored, content)
    return stored


def _extraction(db, stored: StoredFile, content: str) -> None:
    document = Document(tenant_id=stored.tenant_id, source_kind="upload", display_name=stored.original_name)
    db.add(document)
    db.flush()
    version = DocumentVersion(document_id=document.id, version_number=1)
    db.add(version)
    db.flush()
    document.current_version_id = version.id
    db.add(DocumentFile(document_version_id=version.id, stored_file_id=stored.id, role="original"))
    db.add(DocumentExtraction(document_version_id=version.id, status="ready", plain_text=content, char_count=len(content)))
    db.flush()


def _submission(db, tenant_id: int, title: str, name: str, content: str):
    event = make_event(db, tenant_id, title=f"Termin {title}", event_date=swiss_today())
    event.tag = f"tag-{uuid.uuid4().hex[:6]}"
    assignment = SubmissionAssignment(tenant_id=tenant_id, title=title, public_slug=f"s-{uuid.uuid4().hex[:10]}", source_type="events",
                                      tag_filter=event.tag)
    db.add(assignment)
    db.flush()
    upload = SubmissionUpload(assignment_id=assignment.id, event_id=event.id, status="submitted", submitted_at=datetime.now(UTC))
    db.add(upload)
    db.flush()
    stored = StoredFile(tenant_id=tenant_id, original_name=name, mime_type="application/pdf", storage_path=f"uploads/{uuid.uuid4().hex}.pdf")
    db.add(stored)
    db.flush()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=stored.id, sort_index=0))
    _extraction(db, stored, content)
    return assignment, stored


# ── Pendenzen ──────────────────────────────────────────────────────────────


def test_todos_only_visible_no_drafts_no_fines_masked(db, areas):
    _row, access, _ = _connection(db, areas["anna"], {"todos": {"only_open": False}})
    result = _call(db, access, "todos_list", {"limit": 50})
    assert not result.is_error, result.text
    data = _payload(result)
    tasks = [item["aufgabe"] for item in data["pendenzen"]]
    assert "ENTWURF-AUFGABE" not in result.text and "FREMDE-AUFGABE" not in result.text
    assert "Kasse prüfen" in tasks and "Erledigtes" in tasks
    zelt = next(item for item in data["pendenzen"] if "Zelt" in item["aufgabe"])
    # Maskierung (Standard an): Aufgabe und Zuständige als Platzhalter
    assert "Anna" not in zelt["aufgabe"] and zelt["zustaendig"] and all(name.startswith("Person") for name in zelt["zustaendig"])
    assert zelt["protokoll"]["nummer"] == "V-1/2026" and zelt["tags"] == ["Lager"]
    assert not any("busse" in key or "fine" in key for item in data["pendenzen"] for key in item)


def test_todos_filters_open_mine_tags(db, areas):
    _r1, only_open, _ = _connection(db, areas["anna"], {"todos": {}})
    tasks = [item["aufgabe"] for item in _payload(_call(db, only_open, "todos_list"))["pendenzen"]]
    assert "Erledigtes" not in tasks and "Kasse prüfen" in tasks
    _r2, tagged, _ = _connection(db, areas["admin"], {"todos": {"tags_any": ["Lager"], "mask_names": False}})
    tasks = [item["aufgabe"] for item in _payload(_call(db, tagged, "todos_list"))["pendenzen"]]
    assert tasks == ["Anna Muster bestellt das Zelt"]
    _r3, mine, _ = _connection(db, areas["anna"], {"todos": {"only_mine": True}})
    tasks = [item["aufgabe"] for item in _payload(_call(db, mine, "todos_list"))["pendenzen"]]
    assert len(tasks) == 1 and "Zelt" in tasks[0]


# ── Termine ────────────────────────────────────────────────────────────────


def test_events_without_person_lists_filtered_and_masked(db, areas):
    _row, access, _ = _connection(db, areas["anna"], {"events": {"date_from": "2026-01-01", "tags_any": ["LAGER"]}})
    data = _payload(_call(db, access, "events_list", {"date_from": "2026-01-01"}))
    assert [item["ort"] for item in data["termine"]] == ["Zeltplatz"]
    camp = data["termine"][0]
    assert camp["personen_anzahl"] == 2 and "Anna" not in camp["titel"]
    assert not any(key in camp for key in ("leitung", "teilnehmende", "leadership_ids", "participant_ids"))
    # Zeitraum der Verbindung gilt immer, auch wenn Claude früher fragt
    data = _payload(_call(db, access, "events_list", {"date_from": "2024-01-01", "date_to": "2025-12-31"}))
    assert data["termine"] == []
    # Fremde Termine nie
    _r2, everything, _ = _connection(db, areas["admin"], {"events": {"mask_names": False}})
    result = _call(db, everything, "events_list", {"date_from": "2020-01-01"})
    assert "FREMDER-TERMIN" not in result.text and "Sommerlager mit Anna Muster" in result.text


# ── Dateien ────────────────────────────────────────────────────────────────


def test_files_text_only_cloud_imports_blocked_unless_released(db, areas):
    """1.10.2: Cloud-Importe standardmässig blockiert (kein Orakel), Freigabe nur per Schalter."""
    ids = {key: areas[key].public_id for key in ("document", "cloud", "dropbox", "foreign_document", "in_album")}
    _row, access, _ = _connection(db, areas["anna"], {"files": {"mask_names": False}})
    listed = _payload(_call(db, access, "files_search"))
    names = [item["name"] for item in listed["dateien"]]
    assert "bericht-anna.pdf" in names and "google.pdf" not in names and "dropbox.pdf" not in names and "fremd.pdf" not in names
    assert "lager.jpg" not in names  # Bilder: Bereich Fotos
    text_result = _call(db, access, "file_get_text", {"file_id": str(ids["document"])})
    assert not text_result.is_error and "Bericht von Anna Muster" in text_result.text
    assert _payload(text_result)["status"] == "ok"
    cloud = _call(db, access, "file_get_text", {"file_id": str(ids["cloud"])})
    foreign = _call(db, access, "file_get_text", {"file_id": str(ids["foreign_document"])})
    unknown = _call(db, access, "file_get_text", {"file_id": str(uuid.uuid4())})
    assert cloud.text == foreign.text == unknown.text and cloud.is_error
    assert "Dateien: Cloud-Importe (Google, Microsoft, Dropbox, WebDAV) blockiert." in _payload(_call(db, access, "hocx_overview"))["hinweise"]
    # Ausdrücklich freigegeben: Microsoft/Dropbox/WebDAV ja, Google nie (gleiche Antwort wie fremd)
    _row2, released, _ = _connection(db, areas["anna"], {"files": {"mask_names": False, "exclude_cloud_imports": False}})
    names = [item["name"] for item in _payload(_call(db, released, "files_search"))["dateien"]]
    assert "bericht-anna.pdf" in names and "dropbox.pdf" in names and "google.pdf" not in names
    assert not _call(db, released, "file_get_text", {"file_id": str(ids["dropbox"])}).is_error
    google = _call(db, released, "file_get_text", {"file_id": str(ids["cloud"])})
    assert google.is_error and google.text == _call(db, released, "file_get_text", {"file_id": str(uuid.uuid4())}).text
    hints = _payload(_call(db, released, "hocx_overview"))["hinweise"]
    assert ("Dateien: Cloud-Importe aus Microsoft, Dropbox und WebDAV von der Verbindung freigegeben; "
            "Google-Importe sind nie dabei.") in hints


def test_files_masking_disables_name_search_and_masks_text(db, areas):
    _row, access, _ = _connection(db, areas["anna"], {"files": {}})
    data = _payload(_call(db, access, "files_search", {"query": "anna"}))
    assert data["namen_maskiert"] and "hinweis" in data
    assert all("anna" not in item["name"].lower() for item in data["dateien"])
    got = _call(db, access, "file_get_text", {"file_id": str(areas["document"].public_id)})
    assert "Anna" not in got.text and "Person 1" in got.text


def test_files_selected_ids_and_offsets(db, areas):
    extra = _document(db, areas["tenant"].id, "lang.pdf", "x" * 60_000)
    _row, access, _ = _connection(db, areas["anna"], {"files": {"file_ids": [str(extra.public_id)], "mask_names": False}})
    listed = _payload(_call(db, access, "files_search"))
    assert [item["name"] for item in listed["dateien"]] == ["lang.pdf"]
    first = _payload(_call(db, access, "file_get_text", {"file_id": str(extra.public_id)}))
    assert first["next_offset"] == 50_000 and first["zeichen_gesamt"] == 60_000
    second = _payload(_call(db, access, "file_get_text", {"file_id": str(extra.public_id), "offset": 50_000}))
    assert second["next_offset"] is None
    assert _call(db, access, "file_get_text", {"file_id": str(areas["document"].public_id)}).is_error


def test_cloud_imported_photo_blocked_unless_released(db, areas, jpeg):  # noqa: F811
    photo = _photo(db, areas["tenant"].id, "aus-google-fotos.jpg")
    job = ImportJob(tenant_id=areas["tenant"].id, source="google_photos", status="done")
    db.add(job)
    db.flush()
    db.add(ImportItem(tenant_id=areas["tenant"].id, job_id=job.id, path="p/1.jpg", kind="image", status="imported", stored_file_id=photo.id))
    db.flush()
    # Standard (auch gespeicherte Verbindungen ohne das Feld): blockiert, gleiche Antwort wie unbekannt
    _row, access, _ = _connection(db, areas["anna"], {"photos": {}})
    names = [item["dateiname"] for item in _payload(_call(db, access, "photos_search"))["fotos"]]
    assert "aus-google-fotos.jpg" not in names and "lager.jpg" in names
    blocked = _call(db, access, "photo_get_image", {"photo_id": str(photo.public_id)})
    unknown = _call(db, access, "photo_get_image", {"photo_id": str(uuid.uuid4())})
    assert blocked.is_error and blocked.text == unknown.text
    other = _photo(db, areas["tenant"].id, "aus-onedrive.jpg")
    other_job = ImportJob(tenant_id=areas["tenant"].id, source="microsoft", status="done")
    db.add(other_job)
    db.flush()
    db.add(ImportItem(tenant_id=areas["tenant"].id, job_id=other_job.id, path="o/1.jpg", kind="image", status="imported",
                      stored_file_id=other.id))
    db.flush()
    _row2, released, _ = _connection(db, areas["anna"], {"photos": {"exclude_cloud_imports": False}})
    names = [item["dateiname"] for item in _payload(_call(db, released, "photos_search"))["fotos"]]
    assert "aus-onedrive.jpg" in names and "lager.jpg" in names and "aus-google-fotos.jpg" not in names
    assert not _call(db, released, "photo_get_image", {"photo_id": str(other.public_id)}).is_error
    # Google nie, auch mit Freigabe - gleiche Antwort wie unbekannt
    google = _call(db, released, "photo_get_image", {"photo_id": str(photo.public_id)})
    assert google.is_error and google.text == unknown.text


# ── Abgaben ────────────────────────────────────────────────────────────────


def test_submissions_only_selected_assignments(db, areas):
    ids = {key: areas[key].public_id for key in ("assignment", "second", "foreign_assignment", "upload_file", "foreign_upload")}
    _row, access, _ = _connection(db, areas["anna"], {"submissions": {"assignment_ids": [str(ids["assignment"])]}})
    listed = _payload(_call(db, access, "submissions_list"))
    assert [item["titel"] for item in listed["abgaben"]] == ["Lagerberichte"]
    got = _call(db, access, "submission_get", {"assignment_id": str(ids["assignment"])})
    assert not got.is_error, got.text
    files = [file for element in _payload(got)["elemente"] for file in element["dateien"]]
    assert [file["id"] for file in files] == [str(ids["upload_file"])]
    text_result = _call(db, access, "submission_file_get", {"file_id": str(ids["upload_file"])})
    assert not text_result.is_error and "Text der Abgabe von Person 1" in text_result.text
    other = _call(db, access, "submission_get", {"assignment_id": str(ids["second"])})
    foreign = _call(db, access, "submission_get", {"assignment_id": str(ids["foreign_assignment"])})
    assert other.text == foreign.text and other.is_error
    assert _call(db, access, "submission_file_get", {"file_id": str(ids["foreign_upload"])}).is_error


def test_submissions_need_permission(db, areas):
    # Leser neuer Vereine haben kein submissions.read: hier die Rolle des Lesers entziehen
    db.execute(text("DELETE FROM tenant_role_permission WHERE permission_key = 'submissions.read' AND role_id IN "
                    "(SELECT id FROM tenant_role WHERE tenant_id = :t AND system_key = 'reader')"), {"t": areas["tenant"].id})
    db.flush()
    _row, access, _ = _connection(db, areas["reader"], {"submissions": {"assignment_ids": [str(areas["assignment"].public_id)]}})
    assert _call(db, access, "submissions_list").reason == "permission_missing"


# ── Bereich aus, Obergrenze ────────────────────────────────────────────────


@pytest.mark.parametrize(("tool", "area"), [("todos_list", "todos"), ("events_list", "events"), ("files_search", "files"), ("submissions_list", "submissions")])
def test_new_tools_respect_connection_and_cap(db, areas, tool, area):
    _r1, without, _ = _connection(db, areas["anna"], {"protocols": {}})
    assert _call(db, without, tool).reason == "area_not_in_connection"
    config = {area: {"assignment_ids": [str(areas["assignment"].public_id)]} if area == "submissions" else {}}
    _r2, access, _ = _connection(db, areas["admin"], config)
    assert not _call(db, access, tool).is_error
    db.execute(text(f"UPDATE claude_access_tenant SET area_{area} = false WHERE tenant_id = :t"), {"t": areas["tenant"].id})  # sql-ok: fester Bereichsname aus dem Test
    db.flush()
    assert _call(db, access, tool).reason == "area_capped"


# ── REST, Mails ────────────────────────────────────────────────────────────


def test_create_validates_references_and_sends_mail(db, areas):
    anna = _user(db, areas["anna"])
    foreign = {"name": "X", "expires_in_days": 30, "acknowledged": True,
               "config": {"schema_version": 1, "submissions": {"assignment_ids": [str(areas["foreign_assignment"].public_id)]}}}
    with pytest.raises(Exception) as caught:
        routes.create_my_connection(routes.ConnectionCreate(**legacy_payload(foreign)), db=db, user=anna, confirmation=confirmed("claude_access.connection_create"))
    assert getattr(caught.value, "detail", {}).get("code") == "claude_invalid_reference"
    cloud = {**foreign, "config": {"schema_version": 1, "files": {"file_ids": [str(areas["cloud"].public_id)]}}}
    with pytest.raises(Exception) as caught:
        routes.create_my_connection(routes.ConnectionCreate(**legacy_payload(cloud)), db=db, user=anna, confirmation=confirmed("claude_access.connection_create"))
    assert getattr(caught.value, "detail", {}).get("code") == "claude_invalid_reference"
    # 1.10.2: einzeln wählbar nur mit Freigabe und nie aus Google
    from app.claude_access.rights import cut_user
    from app.claude_access.sources import files as file_source

    assert not file_source.all_selectable(db, cut_user(anna), [areas["dropbox"].public_id])
    assert file_source.all_selectable(db, cut_user(anna), [areas["dropbox"].public_id], exclude_cloud_imports=False)
    assert not file_source.all_selectable(db, cut_user(anna), [areas["cloud"].public_id], exclude_cloud_imports=False)
    from app.claude_access import connections as connection_service
    from app.claude_access.config_schema import ConnectionConfig

    cloud_photo = _photo(db, areas["tenant"].id, "aus-dropbox.jpg")
    job = ImportJob(tenant_id=areas["tenant"].id, source="dropbox", status="done")
    db.add(job)
    db.flush()
    db.add(ImportItem(tenant_id=areas["tenant"].id, job_id=job.id, path="d/1.jpg", kind="image", status="imported",
                      stored_file_id=cloud_photo.id))
    db.flush()
    blocked_photo = ConnectionConfig.model_validate({"photos": {"file_ids": [str(cloud_photo.public_id)]}})
    with pytest.raises(connection_service.ClaudeAccessError) as caught:
        connection_service.validate_references(db, anna, blocked_photo)
    assert caught.value.code == "claude_invalid_reference"
    released_photo = ConnectionConfig.model_validate({"photos": {"file_ids": [str(cloud_photo.public_id)], "exclude_cloud_imports": False}})
    connection_service.validate_references(db, anna, released_photo)
    google_photo = _photo(db, areas["tenant"].id, "aus-google.jpg")
    google_job = ImportJob(tenant_id=areas["tenant"].id, source="google_photos", status="done")
    db.add(google_job)
    db.flush()
    db.add(ImportItem(tenant_id=areas["tenant"].id, job_id=google_job.id, path="g/1.jpg", kind="image", status="imported",
                      stored_file_id=google_photo.id))
    db.flush()
    with pytest.raises(connection_service.ClaudeAccessError) as caught:
        connection_service.validate_references(db, anna, ConnectionConfig.model_validate(
            {"photos": {"file_ids": [str(google_photo.public_id)], "exclude_cloud_imports": False}}))
    assert caught.value.code == "claude_invalid_reference"
    empty = {**foreign, "config": {"schema_version": 1, "submissions": {"assignment_ids": []}}}
    with pytest.raises(Exception) as caught:
        routes.create_my_connection(routes.ConnectionCreate(**legacy_payload(empty)), db=db, user=anna, confirmation=confirmed("claude_access.connection_create"))
    assert getattr(caught.value, "detail", {}).get("code") == "claude_invalid_config"
    good = {**foreign, "config": {"schema_version": 1, "todos": {}, "events": {},
                                  "submissions": {"assignment_ids": [str(areas["assignment"].public_id)]}}}
    created = routes.create_my_connection(routes.ConnectionCreate(**legacy_payload(good)), db=db, user=anna, confirmation=confirmed("claude_access.connection_create"))
    assert set(created["summary"]["areas"]) == {"todos", "events", "submissions"}
    assert created["summary"]["submissions"]["assignments"] == ["Lagerberichte"]
    kinds = list(db.scalars(select(Notification.kind).where(Notification.recipient_id == areas["anna"].id)))
    assert "claude.connection_created" in kinds
    # Erweitern (Bereich Dateien neu) -> Mail; Einschränken nicht
    widened = {"schema_version": 1, "todos": {}, "events": {}, "files": {},
               "submissions": {"assignment_ids": [str(areas["assignment"].public_id)]}}
    routes.update_my_connection(uuid.UUID(str(created["id"])), routes.ConnectionUpdate(config=explicit_legacy(widened)), db=db, user=_user(db, areas["anna"]), confirmation=confirmed("claude_access.connection_widen"))
    kinds = list(db.scalars(select(Notification.kind).where(Notification.recipient_id == areas["anna"].id)))
    assert kinds.count("claude.connection_widened") == 1


def test_force_masking_applies_to_new_areas(db, areas):
    db.execute(text("UPDATE claude_access_tenant SET force_name_masking = true WHERE tenant_id = :t"), {"t": areas["tenant"].id})
    db.flush()
    payload = {"name": "X", "expires_in_days": 30, "acknowledged": True, "config": {"schema_version": 1, "todos": {"mask_names": False}}}
    with pytest.raises(Exception) as caught:
        routes.create_my_connection(routes.ConnectionCreate(**legacy_payload(payload)), db=db, user=_user(db, areas["anna"]), confirmation=confirmed("claude_access.connection_create"))
    assert getattr(caught.value, "detail", {}).get("code") == "claude_masking_forced"
    _row, access, _ = _connection(db, areas["admin"], {"events": {"mask_names": False}})
    assert "Anna Muster" not in _call(db, access, "events_list", {"date_from": "2026-01-01"}).text


def test_admin_revoke_sends_mail_once(db, areas):
    row, _a, _r = _connection(db, areas["anna"], {"todos": {}})
    boss = _user(db, make_app_user(db, "boss-areas@example.com", tenant_id=areas["tenant"].id, role_code="admin"))
    routes.revoke_tenant_connection(row.public_id, db=db, user=boss)
    routes.revoke_tenant_connection(row.public_id, db=db, user=boss)
    kinds = list(db.scalars(select(Notification.kind).where(Notification.recipient_id == areas["anna"].id)))
    assert kinds.count("claude.connection_revoked") == 1


def test_preview_counts_new_areas(db, areas):
    config = {"schema_version": 1, "todos": {"only_open": False}, "events": {}, "files": {},
              "submissions": {"assignment_ids": [str(areas["assignment"].public_id)]}}
    result = routes.preview_my_connection(routes.PreviewRequest(config=explicit_legacy(config)), db=db, user=_user(db, areas["anna"]))
    assert result["counts"]["todos"] >= 3 and result["counts"]["events"] >= 2
    assert result["counts"]["files"] >= 1 and result["counts"]["submissions"] == 1


def test_options_list_new_area_values(db, areas):
    options = routes.get_my_options(db=db, user=_user(db, areas["anna"]))
    assert "Lagerberichte" in [item["name"] for item in options["assignments"]]
    assert "Fremde Abgabe" not in [item["name"] for item in options["assignments"]]
    assert "lager" in options["event_tags"] and "Lager" in options["todo_tags"]
    assert "protocol_export" not in options["file_sources"]


# ── Tageslimit, Ablauf, Wiederverwendung ───────────────────────────────────


def test_daily_limit_alarm_and_admin_mail(db, areas, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "claude_limit_calls_per_day", 1)
    boss = make_app_user(db, "boss-limit@example.com", tenant_id=areas["tenant"].id, role_code="admin")
    row, access, _ = _connection(db, areas["anna"], {"todos": {}})
    assert not _call(db, access, "todos_list").is_error
    limited = _call(db, access, "todos_list")
    assert limited.outcome == "limited" and limited.reason == "calls_per_day"
    assert metrics.alert_signals(db)["daily_limit_today"] >= 1
    result = cleanup.notify(db, now=datetime.now(UTC))
    assert result["limit_notices"] >= 1
    assert "claude.daily_limit" in list(db.scalars(select(Notification.kind).where(Notification.recipient_id == boss.id)))
    # Konten ohne settings.manage (Rolle writer) bekommen nichts
    assert "claude.daily_limit" not in list(db.scalars(select(Notification.kind).where(Notification.recipient_id == areas["admin"].id)))
    # Zweiter Lauf am selben Tag: keine zweite Mail
    assert cleanup.notify(db, now=datetime.now(UTC))["limit_notices"] == 0


def test_expiring_and_reuse_notices(db, areas):
    soon, _a, _r = _connection(db, areas["anna"], {"todos": {}})
    db.execute(text("UPDATE claude_connection SET expires_at = now() + interval '6 days 12 hours' WHERE id = :c"), {"c": soon.id})
    reused, _a2, _r2 = _connection(db, areas["anna"], {"events": {}})
    db.execute(text("UPDATE claude_connection SET status = 'revoked', revoke_reason = 'reuse_detected', revoked_at = now() WHERE id = :c"),
               {"c": reused.id})
    db.flush()
    db.expire_all()
    result = cleanup.notify(db, now=datetime.now(UTC))
    assert result["expiring_notices"] == 1 and result["reuse_notices"] == 1
    kinds = sorted(db.scalars(select(Notification.kind).where(Notification.recipient_id == areas["anna"].id)))
    assert kinds == ["claude.connection_expiring", "claude.connection_revoked"]


def test_mail_rendering_all_kinds(db, areas):
    from app.notifications import claude as claude_mail
    from app.notifications.render import render

    row, _a, _r = _connection(db, areas["anna"], {"todos": {}, "files": {}})
    items = [{"kind": kind, "name": row.name, "areas": ["todos", "files"], "expires_at": row.expires_at,
              "reason": "reuse_detected" if kind.endswith("revoked") else None} for kind in claude_mail.PERSON_KINDS]
    for lang in ("de", "en", "fr", "it"):
        rendered = render(group="claude.connection", lang=lang, items=items, recipient_name="Anna", tenant_name="Verein",
                          base_url="https://app.example.test", can_login=True)
        assert "email.claude" not in rendered.html and "email.claude" not in rendered.subject
        admin = render(group="claude.admin", lang=lang, items=[{"kind": "claude.daily_limit", "name": "Test", "person": "Anna", "limit": "calls_per_day"}],
                       recipient_name="Vera", tenant_name="Verein", base_url="https://app.example.test", can_login=True)
        assert "email.claude" not in admin.html and "/tenant-settings/claude" in admin.html


# ── Personenexport ─────────────────────────────────────────────────────────


def test_personal_export_contains_own_connections_and_log(db, areas):
    from app.services.data_export import personal

    row, access, _ = _connection(db, areas["anna"], {"todos": {}})
    _call(db, access, "todos_list")
    other, other_access, _ = _connection(db, areas["admin"], {"events": {}})
    _call(db, other_access, "events_list")
    data = personal.collect(db, areas["anna"])
    assert [item["areas"] for item in data["claude_connections"]] == ["todos"]
    assert all(item["tool"] == "todos_list" for item in data["claude_access_log"]) and data["claude_access_log"]
    assert "config" not in data["claude_connections"][0]


def test_rls_counts_unchanged_for_foreign_tokens(db, areas):
    """Token des fremden Vereins sieht in den neuen Bereichen nur eigene Daten."""
    db.execute(text(ALL_AREAS_ON + " WHERE tenant_id = :t"), {"t": areas["other"].id})
    db.flush()
    _r, token, _ = _connection(db, areas["stranger"], {"todos": {}, "events": {}, "files": {}})
    assert "Kasse prüfen" not in _call(db, token, "todos_list").text
    assert "Sommerlager" not in _call(db, token, "events_list", {"date_from": "2020-01-01"}).text
    assert "bericht-anna" not in _call(db, token, "files_search").text
    assert ClaudeAccessLog is not None and ProtocolTodo is not None


def test_masking_before_offset_and_submission_source_needs_area(db, areas):
    _row, access, _ = _connection(db, areas["anna"], {"files": {}})
    for offset in range(10, 20):
        got = _call(db, access, "file_get_text", {"file_id": str(areas["document"].public_id), "offset": offset})
        assert "Muster" not in got.text and "uster" not in got.text and "Anna" not in got.text
    # Quelle Abgabebox ohne Bereich Abgaben: keine Einreichungen
    _r2, only_files, _ = _connection(db, areas["admin"], {"files": {"sources": ["submission_upload"], "mask_names": False}})
    names = [item["name"] for item in _payload(_call(db, only_files, "files_search"))["dateien"]]
    assert names == []
    # Mit Bereich Abgaben: nur die dort gewählten Aufträge
    config = {"files": {"sources": ["submission_upload"], "mask_names": False},
              "submissions": {"assignment_ids": [str(areas["assignment"].public_id)], "mask_names": False}}
    _r3, with_area, _ = _connection(db, areas["admin"], config)
    names = [item["name"] for item in _payload(_call(db, with_area, "files_search"))["dateien"]]
    assert names == ["abgabe.pdf"]


# ── Security-Review Schritt 2: Kontaktangaben, Tag-Filter, Zuständige, Abgabe-Bilder ──────────

CONTACTS = "Anna Muster, anna.muster@beispiel.ch, 079 123 45 67, +41 44 123 45 67, CH93 0076 2011 6238 5295 7, 756.1234.5678.97"


def test_masking_hides_contact_details_in_files_and_submissions(db, areas):
    document = _document(db, areas["tenant"].id, "kontakte.pdf", f"Kontakt: {CONTACTS}. Datum 01.02.2026.")
    assignment, upload_file = _submission(db, areas["tenant"].id, "Kontakte", "kontakt-abgabe.pdf", f"Abgabe: {CONTACTS}")
    _row, masked, _ = _connection(db, areas["anna"], {"files": {}, "submissions": {"assignment_ids": [str(assignment.public_id)]}})
    for tool, args in (("file_get_text", {"file_id": str(document.public_id)}),
                       ("submission_file_get", {"file_id": str(upload_file.public_id)})):
        got = _call(db, masked, tool, args)
        assert not got.is_error, got.text
        for secret in ("beispiel.ch", "079 123", "44 123", "CH93", "756.1234"):
            assert secret not in got.text, (tool, secret)
        for placeholder in ("[E-Mail]", "[Telefon]", "[IBAN]", "[AHV-Nr.]"):
            assert placeholder in got.text, (tool, placeholder)
    # Offsets gelten im maskierten Text: kein Teilstück einer Adresse an einer Schnittstelle
    for offset in range(8, 40):
        got = _call(db, masked, "file_get_text", {"file_id": str(document.public_id), "offset": offset})
        # Die Umrahmung trägt ein Zufallszeichen; dessen Hex-Ziffern können zufällig «6238» ergeben
        body = re.sub(r"\[[0-9a-f]{12}\]", "", got.text)
        assert "beispiel" not in body and "6238" not in body
    # Ohne Maskierung bleibt der Text unverändert
    _r2, plain, _ = _connection(db, areas["admin"], {"files": {"mask_names": False}})
    assert "anna.muster@beispiel.ch" in _call(db, plain, "file_get_text", {"file_id": str(document.public_id)}).text


def test_masking_ignores_tag_filters_for_todos_and_events(db, areas):
    _row, masked, _ = _connection(db, areas["anna"], {"todos": {"only_open": False}, "events": {}})
    data = _payload(_call(db, masked, "todos_list", {"tag": "gibt-es-nicht", "limit": 50}))
    assert "hinweis" in data and "Kasse prüfen" in [item["aufgabe"] for item in data["pendenzen"]]
    # Termine (1.19, QW2): der Tag läuft wie die Titelsuche über resolve_query - Namen werden abgelehnt, Themen filtern
    data = _payload(_call(db, masked, "events_list", {"date_from": "2026-01-01", "tag": "gibt-es-nicht"}))
    assert data["termine"] == []
    data = _payload(_call(db, masked, "events_list", {"date_from": "2026-01-01", "tag": "Lager"}))
    assert [item["tag"] for item in data["termine"]] == ["lager"]
    assert _call(db, masked, "events_list", {"date_from": "2026-01-01", "tag": "Anna"}).reason == "query_names"
    # Ohne Maskierung filtert der Tag wie bisher
    _r2, plain, _ = _connection(db, areas["admin"], {"todos": {"only_open": False, "mask_names": False}, "events": {"mask_names": False}})
    data = _payload(_call(db, plain, "todos_list", {"tag": "gibt-es-nicht"}))
    assert data["pendenzen"] == [] and "hinweis" not in data
    data = _payload(_call(db, plain, "events_list", {"date_from": "2026-01-01", "tag": "gibt-es-nicht"}))
    assert data["termine"] == [] and "hinweis" not in data


def test_masked_assignees_use_person_ids_also_for_short_names(db, areas):
    short = make_app_user(db, email=f"li-{uuid.uuid4().hex[:6]}@example.com", first_name="Li", last_name="Bo", tenant_id=areas["tenant"].id)
    short.display_name = "Li"
    todo = make_protocol_todo(db, None, task="Kurzer Name", tenant_id=areas["tenant"].id)
    todo.assigned_participant_id = short.id
    todo.created_by = areas["admin"].id  # 1.14: sichtbar für die Erstellerin (Schreiberin ohne «Alle Pendenzen sehen»)
    db.flush()
    _row, masked, _ = _connection(db, areas["admin"], {"todos": {"only_open": False}})
    items = _payload(_call(db, masked, "todos_list", {"limit": 50}))["pendenzen"]
    item = next(entry for entry in items if entry["aufgabe"] == "Kurzer Name")
    assert item["zustaendig"] and item["zustaendig"][0].startswith("Person ") and "Li" not in item["zustaendig"]
    zelt = next(entry for entry in items if "Zelt" in entry["aufgabe"])
    # Dieselbe Person hat in Aufgabe und Zuständigen denselben Platzhalter
    assert zelt["zustaendig"][0] in zelt["aufgabe"]


def test_submission_image_read_from_abgabebox_namespace(db, areas, monkeypatch):
    import io

    from PIL import Image

    from app.core import storage
    from app.services.stored_file_location import namespace_for_stored_file

    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 20, 30)).save(buffer, format="JPEG")
    jpeg = buffer.getvalue()
    assignment, upload_file = _submission(db, areas["tenant"].id, "Bilder", "bild.jpg", "")
    upload_file.mime_type = "image/jpeg"
    db.flush()
    seen: list[str] = []

    class FakeStore:
        def get_bytes(self, namespace, key, *, max_bytes=None):
            seen.append(namespace)
            if namespace != storage.ABGABEBOX:
                raise storage.ObjectNotFound(key)
            return jpeg

    monkeypatch.setattr(storage, "get_object_store", lambda: FakeStore())
    _row, access, _ = _connection(db, areas["anna"], {"submissions": {"assignment_ids": [str(assignment.public_id)]}})
    got = _call(db, access, "submission_file_get", {"file_id": str(upload_file.public_id)})
    assert not got.is_error, got.text
    assert seen == [storage.ABGABEBOX]
    # Galerie-Fotos bleiben im Haupt-Namensraum
    assert namespace_for_stored_file(db, areas["in_album"]) == storage.MAIN


# ── 1.11: Standard «nichts» (leere Filter geben nichts frei) ───────────────


EMPTY_EXPLICIT = {
    "protocols": {"all_templates": False},
    "photos": {"all_photos": False, "sources": ["gallery_upload", "protocol_image"]},
    "todos": {"all_todos": False, "only_open": False},
    "events": {"all_events": False, "date_from": "2020-01-01"},
    "files": {"all_files": False, "sources": ["gallery_upload", "protocol_image"]},
}


def test_empty_filters_release_nothing_in_every_tool(db, areas):
    """Ein gewählter Bereich ohne Auswahl zeigt in jedem Werkzeug nichts - auch nicht über eine
    bekannte ID (dieselbe Antwort wie für fremde/unbekannte IDs)."""
    _row, access, _ = _connection(db, areas["anna"], {"schema_version": 1, **EMPTY_EXPLICIT}, legacy=False)
    assert _payload(_call(db, access, "protocols_list"))["protokolle"] == []
    assert _payload(_call(db, access, "photos_search"))["fotos"] == []
    assert _payload(_call(db, access, "photos_list_albums"))["alben"] == []
    assert _payload(_call(db, access, "todos_list", {"limit": 50}))["pendenzen"] == []
    assert _payload(_call(db, access, "events_list", {"date_from": "2020-01-01"}))["termine"] == []
    assert _payload(_call(db, access, "files_search"))["dateien"] == []
    unknown = _call(db, access, "protocol_get", {"protocol_id": str(uuid.uuid4())})
    known = _call(db, access, "protocol_get", {"protocol_id": str(areas["final"].public_id)})
    assert known.is_error and known.text == unknown.text
    assert _call(db, access, "photo_get_image", {"photo_id": str(areas["in_album"].public_id)}).is_error
    assert _call(db, access, "file_get_text", {"file_id": str(areas["document"].public_id)}).is_error
    # Übersicht und Vorschau zählen 0
    preview = routes.preview_my_connection(routes.PreviewRequest(config={"schema_version": 1, **EMPTY_EXPLICIT}, counts_only=True),
                                           db=db, user=_user(db, areas["anna"]))
    assert all(preview["counts"][area] == 0 for area in EMPTY_EXPLICIT), preview


@pytest.mark.parametrize(("area", "release", "tool", "key", "args"), [
    ("protocols", {"all_templates": True}, "protocols_list", "protokolle", {}),
    ("photos", {"all_photos": True}, "photos_search", "fotos", {}),
    ("todos", {"all_todos": True, "only_open": False}, "todos_list", "pendenzen", {"limit": 50}),
    ("events", {"all_events": True}, "events_list", "termine", {"date_from": "2020-01-01"}),
    ("files", {"all_files": True}, "files_search", "dateien", {}),
])
def test_explicit_all_releases_area(db, areas, area, release, tool, key, args):
    _r1, closed, _ = _connection(db, areas["anna"], {area: {}}, legacy=False)
    assert _payload(_call(db, closed, tool, args))[key] == []
    _r2, opened, _ = _connection(db, areas["admin"], {area: release}, legacy=False)
    assert _payload(_call(db, opened, tool, args))[key] != []


def test_selected_values_release_only_those(db, areas):
    _row, access, _ = _connection(db, areas["anna"], {
        "protocols": {"template_ids": [str(areas["template_b"].public_id)], "mask_names": False},
        "photos": {"album_ids": [str(areas["album"].id)]},
        "events": {"tags_any": ["lager"], "mask_names": False},
    }, legacy=False)
    assert [item["nummer"] for item in _payload(_call(db, access, "protocols_list"))["protokolle"]] == ["L-1/2026"]
    assert [item["dateiname"] for item in _payload(_call(db, access, "photos_search"))["fotos"]] == ["lager.jpg"]
    assert [item["ort"] for item in _payload(_call(db, access, "events_list", {"date_from": "2020-01-01"}))["termine"]] == ["Zeltplatz"]


def test_create_and_update_require_a_release_per_area(db, areas):
    anna = _user(db, areas["anna"])
    payload = {"name": "Leer", "expires_in_days": 30, "acknowledged": True, "config": {"schema_version": 1, "protocols": {}}}
    with pytest.raises(Exception) as caught:
        routes.create_my_connection(routes.ConnectionCreate(**payload), db=db, user=anna, confirmation=confirmed("claude_access.connection_create"))
    assert caught.value.detail == {"code": "claude_area_without_release", "message": "Bereich gibt nichts frei", "params": {"area": "protocols"}}
    created = routes.create_my_connection(routes.ConnectionCreate(**{**payload, "config": {"schema_version": 1, "protocols": {"all_templates": True}}}),
                                          db=db, user=anna, confirmation=confirmed("claude_access.connection_create"))
    assert created["summary"]["wide_open"] == ["protocols"] and created["summary"]["protocols"]["all_templates"] is True
    with pytest.raises(Exception) as caught:
        routes.update_my_connection(uuid.UUID(str(created["id"])), routes.ConnectionUpdate(config={"schema_version": 1, "protocols": {}, "events": {}}),
                                    db=db, user=anna, confirmation=confirmed("claude_access.connection_widen"))
    assert caught.value.detail["code"] == "claude_area_without_release"
    narrowed = routes.update_my_connection(uuid.UUID(str(created["id"])), routes.ConnectionUpdate(
        config={"schema_version": 1, "protocols": {"template_ids": [str(areas["template"].public_id)]}}), db=db, user=anna, confirmation=confirmed("claude_access.connection_widen"))
    assert narrowed["summary"]["wide_open"] == []


def _migration_statements(direction: str) -> list[str]:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0550_claude_default_deny.py"
    spec = importlib.util.spec_from_file_location("migration_0550", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    statements: list[str] = []

    class _Op:
        @staticmethod
        def execute(sql: str) -> None:
            statements.append(sql)

    module.op = _Op()
    getattr(module, direction)()
    return statements


def test_migration_0550_keeps_existing_connections_unchanged(db, areas):
    """Bestehende Verbindungen (Format bis 1.10, «leer = alles») bleiben nach der Migration gleich
    wirksam und werden als «weit offen» erkennbar; das SQL entspricht explicit_legacy."""
    legacy = {
        "schema_version": 1, "protocols": {"mask_names": False}, "photos": {"album_ids": [str(areas["album"].id)]},
        "todos": {"only_open": False, "mask_names": False}, "events": {"mask_names": False}, "files": {"mask_names": False},
    }
    row, access, _ = _connection(db, areas["anna"], legacy)  # Python-Regel (wie Migration)
    before = {tool: _payload(_call(db, access, tool, args))[key] for tool, key, args in (
        ("protocols_list", "protokolle", {}), ("photos_search", "fotos", {}), ("todos_list", "pendenzen", {"limit": 50}),
        ("events_list", "termine", {"date_from": "2020-01-01"}), ("files_search", "dateien", {}))}
    assert all(before.values()), before
    # Gespeicherten Stand auf das alte Format zurücksetzen (ohne all_…-Schlüssel), dann migrieren
    raw = {area: {key: value for key, value in filters.items() if not key.startswith("all_")} if isinstance(filters, dict) else filters
           for area, filters in row.config.items()}
    db.execute(text("UPDATE claude_connection SET config = CAST(:config AS jsonb) WHERE id = :id"), {"config": json.dumps(raw), "id": row.id})
    for sql in _migration_statements("upgrade"):
        db.execute(text(sql))
    db.refresh(row)
    assert row.config == explicit_legacy(raw)
    assert row.config["protocols"]["all_templates"] and row.config["events"]["all_events"] and row.config["files"]["all_files"]
    assert row.config["todos"]["all_todos"] and "all_photos" not in row.config["photos"]
    after = {tool: _payload(_call(db, access, tool, args))[key] for tool, key, args in (
        ("protocols_list", "protokolle", {}), ("photos_search", "fotos", {}), ("todos_list", "pendenzen", {"limit": 50}),
        ("events_list", "termine", {"date_from": "2020-01-01"}), ("files_search", "dateien", {}))}
    assert after == before
    summary = routes.list_my_connections(db, _user(db, areas["anna"]))[0]["summary"]
    assert set(summary["wide_open"]) == {"protocols", "todos", "events", "files"}
    # Zweiter Lauf ändert nichts; Downgrade entfernt die Schlüssel wieder
    for sql in _migration_statements("upgrade"):
        db.execute(text(sql))
    db.refresh(row)
    assert row.config == explicit_legacy(raw)
    for sql in _migration_statements("downgrade"):
        db.execute(text(sql))
    db.refresh(row)
    assert not any(key.startswith("all_") for filters in row.config.values() if isinstance(filters, dict) for key in filters)
