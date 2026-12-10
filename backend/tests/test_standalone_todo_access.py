"""Zugriff auf Standalone-Todos (POST /todos, ohne Protokollblock).

AccessService.ensure_can_read_todo lehnte bisher jedes Todo ohne Protokoll mit 404 ab,
obwohl patch_todo/delete_todo Standalone-Todos ausdruecklich als bearbeitbar behandeln -
Abhaken in der Todo-Liste (Desktop und Mobile), Bearbeiten und Loeschen schlugen fehl.
Jetzt entscheidet der Mandant; fremde Mandanten bekommen weiterhin 404. Seit 1.14 sieht eine
Pendenz ohne Protokoll nur, wer sie erstellt hat, ihr zugewiesen ist oder «Alle Pendenzen sehen» hat
(test_todo_visibility_matrix.py) - die Tests handeln darum als Erstellerin.

Routen werden wie in den uebrigen Route-Tests direkt als Funktionen aufgerufen.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import todos as todos_route
from app.schemas.protocol import ProtocolTodoCreate, ProtocolTodoUpdate
from app.services.protocol_todo_service import ProtocolTodoService

from tests.factories import make_app_user, make_current_user, make_tenant

service = ProtocolTodoService()


def _standalone_todo(db, tenant_id: int):
    todo = service.create_standalone_todo(db, tenant_id, ProtocolTodoCreate(task="Standalone", todo_status_id=1), actor_user_id=_creator(db, tenant_id))
    db.flush()
    return todo


def _creator(db, tenant_id: int) -> int:
    from app.models import AppUser
    from sqlalchemy import select

    existing = db.scalar(select(AppUser.id).where(AppUser.tenant_id == tenant_id, AppUser.email == f"ersteller-{tenant_id}@example.com"))
    return existing or make_app_user(db, f"ersteller-{tenant_id}@example.com", tenant_id=tenant_id, role_code="writer").id


def _user(db, tenant_id: int, role: str = "writer"):
    """Die Erstellerin der Pendenz (mit den Rechten von ``role``)."""
    return make_current_user(tenant_id, role=role, user_id=_creator(db, tenant_id))


def test_writer_can_complete_own_tenant_standalone_todo(db):
    tenant = make_tenant(db, "Tenant Standalone")
    todo = _standalone_todo(db, tenant.id)

    result = todos_route.patch_todo(todo.public_id, ProtocolTodoUpdate(todo_status_id=3), db=db, user=_user(db, tenant.id))

    assert result.todo_status_id == 3


def test_due_events_work_for_own_tenant_standalone_todo(db):
    tenant = make_tenant(db, "Tenant Standalone")
    todo = _standalone_todo(db, tenant.id)

    result = todos_route.get_todo_due_events(todo.public_id, db=db, user=_user(db, tenant.id, role="reader"))

    assert result["tag_filter"] is None
    assert "events" in result


def test_foreign_tenant_cannot_touch_standalone_todo(db):
    tenant_a = make_tenant(db, "Tenant A")
    tenant_b = make_tenant(db, "Tenant B")
    todo = _standalone_todo(db, tenant_a.id)
    user_b = make_current_user(tenant_b.id)

    with pytest.raises(HTTPException) as patch_error:
        todos_route.patch_todo(todo.public_id, ProtocolTodoUpdate(todo_status_id=3), db=db, user=user_b)
    with pytest.raises(HTTPException) as delete_error:
        todos_route.delete_todo(todo.public_id, db=db, user=user_b)

    assert patch_error.value.status_code == 404
    assert delete_error.value.status_code == 404


def test_unavailable_assignee_returns_specific_error(db):
    """Validierungsfehler kommen mit Code und lesbarer Meldung statt «Todo could not be updated»."""
    from tests.factories import make_participant

    tenant = make_tenant(db, "Tenant Fehlermeldung")
    other = make_tenant(db, "Tenant Fremdperson")
    foreign_person = make_participant(db, other.id)
    todo = _standalone_todo(db, tenant.id)

    with pytest.raises(HTTPException) as excinfo:
        todos_route.patch_todo(
            todo.public_id, ProtocolTodoUpdate(assigned_participant_ids=[foreign_person.public_id]), db=db, user=_user(db, tenant.id)
        )
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail["code"] == "todo_assignee_unavailable"
