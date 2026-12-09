"""Todo-Notizen und verknüpfte Dateien (Migration 0128).

Nur über GET/PUT /protocol-todos/{id}/details erreichbar - Liste, Übersicht und Exporte
(ProtocolTodoRead/TodoListItem) enthalten sie bewusst nicht.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import todos as todos_route
from app.models.entities import GalleryImage, StoredFile
from app.schemas.protocol import ProtocolTodoCreate, TodoDetailsUpdate
from app.services.protocol_todo_service import ProtocolTodoService

from tests.factories import make_current_user, make_tenant, system_role_permissions


def _user(tenant_id: int, role: str = "writer", *, permissions=None):
    """Konto mit «Alle Pendenzen sehen» (1.14): hier geht es um Notizen/Dateien, nicht um Sichtbarkeit."""
    base = permissions if permissions is not None else system_role_permissions(role)
    return make_current_user(tenant_id, permissions=frozenset(base) | {"todos.read_all"})
from app.services.todo_visibility import TodoReadScope

service = ProtocolTodoService()


def _todo(db, tenant_id: int):
    todo = service.create_standalone_todo(db, tenant_id, ProtocolTodoCreate(task="Mit Notiz", todo_status_id=1))
    db.flush()
    return todo


def _file(db, tenant_id: int, name: str = "plan.pdf") -> StoredFile:
    row = StoredFile(tenant_id=tenant_id, original_name=name, mime_type="application/pdf", storage_path=f"test-todo/{name}")
    db.add(row)
    db.flush()
    # Wie ein Upload der Ablage: erst damit erscheint die Datei in der Dateisuche (GET /files),
    # und nur solche Dateien lassen sich neu verknüpfen.
    db.add(GalleryImage(tenant_id=tenant_id, stored_file_id=row.id))
    db.flush()
    return row


def test_notes_and_files_round_trip(db):
    tenant = make_tenant(db, "Tenant Details")
    todo = _todo(db, tenant.id)
    first, second = _file(db, tenant.id, "a.pdf"), _file(db, tenant.id, "b.pdf")
    writer = _user(tenant.id)

    saved = todos_route.put_todo_details(
        todo.public_id, TodoDetailsUpdate(notes="**Wichtig**\n\n- Punkt", file_ids=[second.public_id, first.public_id]),
        db=db, user=writer,
    )

    assert saved.notes == "**Wichtig**\n\n- Punkt"
    assert [item.original_name for item in saved.files] == ["b.pdf", "a.pdf"]
    assert saved.files[0].content_url == f"/api/stored-files/{second.public_id}/content"

    loaded = todos_route.get_todo_details(todo.public_id, db=db, user=_user(tenant.id, role="reader"))
    assert loaded == saved

    # Teil-Update: nur Notizen ändern lässt die Dateien stehen
    notes_only = todos_route.put_todo_details(todo.public_id, TodoDetailsUpdate(notes="  "), db=db, user=writer)
    assert notes_only.notes == ""
    assert len(notes_only.files) == 2


def test_details_stay_out_of_list_items(db):
    tenant = make_tenant(db, "Tenant Liste")
    todo = _todo(db, tenant.id)
    todos_route.put_todo_details(
        todo.public_id, TodoDetailsUpdate(notes="Geheim", file_ids=[_file(db, tenant.id).public_id]),
        db=db, user=_user(tenant.id),
    )

    item = next(row for row in service.list_todos_for_tenant(db, tenant.id, todo_scope=TodoReadScope.whole_tenant(tenant.id)) if row.id == todo.public_id)
    dumped = item.model_dump()
    assert "notes" not in dumped
    assert "files" not in dumped


def test_foreign_tenant_file_is_rejected(db):
    tenant = make_tenant(db, "Tenant Eigen")
    other = make_tenant(db, "Tenant Fremd")
    todo = _todo(db, tenant.id)

    with pytest.raises(HTTPException) as error:
        todos_route.put_todo_details(
            todo.public_id, TodoDetailsUpdate(file_ids=[_file(db, other.id).public_id]), db=db, user=_user(tenant.id),
        )

    assert error.value.status_code == 400


def test_reader_cannot_write_and_foreign_tenant_cannot_read(db):
    tenant = make_tenant(db, "Tenant Rechte")
    other = make_tenant(db, "Tenant Andere")
    todo = _todo(db, tenant.id)

    with pytest.raises(HTTPException) as write_error:
        todos_route.put_todo_details(todo.public_id, TodoDetailsUpdate(notes="x"), db=db, user=_user(tenant.id, role="reader"))
    with pytest.raises(HTTPException) as read_error:
        todos_route.get_todo_details(todo.public_id, db=db, user=_user(other.id))

    # Leser mit «Eigene Pendenzen erledigen» schreibt nur Notizen eigener Pendenzen (Nutzerentscheid
    # 9.12.2026); eine fremde Pendenz ergibt 404 wie unbekannt (wie der Status in patch_todo)
    assert write_error.value.status_code == 404
    assert read_error.value.status_code == 404
    with pytest.raises(HTTPException) as no_complete_own:
        todos_route.put_todo_details(
            todo.public_id, TodoDetailsUpdate(notes="x"), db=db,
            user=make_current_user(tenant.id, permissions=frozenset({"meetings.read"})),
        )
    assert no_complete_own.value.status_code == 403


def test_deleting_file_removes_link(db):
    tenant = make_tenant(db, "Tenant Löschen")
    todo = _todo(db, tenant.id)
    stored = _file(db, tenant.id)
    writer = _user(tenant.id)
    todos_route.put_todo_details(todo.public_id, TodoDetailsUpdate(file_ids=[stored.public_id]), db=db, user=writer)

    db.query(GalleryImage).filter_by(stored_file_id=stored.id).delete()
    db.delete(stored)
    db.flush()

    assert todos_route.get_todo_details(todo.public_id, db=db, user=writer).files == []


def test_new_link_requires_file_visible_in_file_search(db):
    """Nur Foto-Leserecht: ein Dokument der Ablage ist unsichtbar und lässt sich nicht neu
    verknüpfen (gleiche Antwort wie eine unbekannte Datei). Bereits verknüpfte bleiben erhalten."""
    tenant = make_tenant(db)
    todo = _todo(db, tenant.id)
    stored = _file(db, tenant.id)
    photos_only = _user(tenant.id, permissions=frozenset({"meetings.read", "meetings.edit", "photos.read"}))

    with pytest.raises(HTTPException) as error:
        todos_route.put_todo_details(todo.public_id, TodoDetailsUpdate(file_ids=[stored.public_id]), db=db, user=photos_only)
    assert error.value.status_code == 400

    todos_route.put_todo_details(todo.public_id, TodoDetailsUpdate(file_ids=[stored.public_id]), db=db, user=_user(tenant.id))
    kept = todos_route.put_todo_details(
        todo.public_id, TodoDetailsUpdate(notes="Notiz", file_ids=[stored.public_id]), db=db, user=photos_only,
    )
    assert [file.id for file in kept.files] == [stored.public_id]
