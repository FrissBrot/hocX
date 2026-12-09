"""Sammelpendenz, Folge-Entscheide (Nutzer 9.12.2026).

1. Übernahme offener Pendenzen ins nächste Protokoll: eine Sammelpendenz kommt mit allen Personen
   mit, der Status jeder Person bleibt erhalten (vorher: gemeinsame Pendenz ohne Personen).
3. «Meine Notizen» der eigenen Pendenz (auch Kind einer Sammelpendenz) mit nur
   ``todos.complete_own`` - nur die Notizen, nur die eigene Pendenz, nie Dateien, nie fremde
   Mandanten. Schreiben bleibt strenger als Lesen.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import todos as todo_routes
from app.core.permissions import P
from app.models import Protocol, ProtocolElement, ProtocolElementBlock, ProtocolTodo, TodoStatus
from app.schemas.protocol import ProtocolCreateFromTemplate, ProtocolTodoCreate, TodoDetailsUpdate
from app.services.protocol_service import ProtocolService
from tests.factories import (
    element_type_id,
    make_app_user,
    make_current_user,
    make_element_definition,
    make_protocol,
    make_template,
    make_template_element,
    make_template_participant,
    make_tenant,
)

EDITOR = frozenset({P.MEETINGS_READ, P.MEETINGS_EDIT, P.TODOS_COMPLETE_OWN})
MEMBER = frozenset({P.MEETINGS_READ, P.TODOS_COMPLETE_OWN})


def _status_id(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Organisation Sammel-Folge")
    people = {
        key: make_app_user(db, f"{key}-folge@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Folge")
        for key in ("lea", "nico", "mia", "timo")
    }
    other = make_tenant(db, "Fremde Organisation Sammel-Folge")
    foreign = make_app_user(db, "fremd-folge@example.com", tenant_id=other.id)
    db.flush()
    users = {
        "timo": make_current_user(tenant.id, user_id=people["timo"].id, permissions=EDITOR),
        **{key: make_current_user(tenant.id, user_id=people[key].id, permissions=MEMBER) for key in ("lea", "nico", "mia")},
        "fremd": make_current_user(other.id, user_id=foreign.id, permissions=EDITOR | {P.TODOS_READ_ALL}),
    }
    return SimpleNamespace(tenant=tenant, people=people, users=users)


def _collective(db, org, keys=("lea", "nico", "mia")) -> ProtocolTodo:
    payload = ProtocolTodoCreate(
        task="Erste-Hilfe-Kurs besuchen", assigned_participant_ids=[org.people[key].public_id for key in keys], completion_mode="individual",
    )
    item = todo_routes.create_standalone_todo(payload=payload, db=db, user=org.users["timo"])
    return db.scalar(select(ProtocolTodo).where(ProtocolTodo.public_id == item.id))


def _child(db, parent, person) -> ProtocolTodo:
    return db.scalar(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id, ProtocolTodo.assigned_participant_id == person.id))


# --- 1. Übernahme ins nächste Protokoll ----------------------------------------------------------

def _todo_block_def(db, sort_index: int = 10) -> dict:
    return {
        "id": sort_index, "title": "Pendenzen", "description": None, "block_title": None, "default_content": "",
        "copy_from_last_protocol": False, "element_type_id": element_type_id(db, "todo"), "render_type_id": 2,
        "is_editable": True, "allows_multiple_values": False, "export_visible": True, "is_visible": True,
        "sort_index": sort_index, "render_order": sort_index, "configuration_json": {},
    }


def test_open_collective_is_carried_over_with_all_people_and_their_status(db, org):
    template = make_template(db, org.tenant.id, name="Vorstand")
    for key in ("lea", "nico", "mia"):
        make_template_participant(db, template.id, org.people[key].id)
    definition = make_element_definition(db, org.tenant.id, "Pendenzen", blocks=[_todo_block_def(db)])
    template_element = make_template_element(db, template.id, definition.id, sort_index=10, section_name="Pendenzen")
    # Früheres Protokoll direkt angelegt (pro Test höchstens ein create_from_template)
    previous = make_protocol(db, org.tenant.id, template.id, protocol_number="P-1", protocol_date=date(2026, 9, 1), status="durchgeführt")
    element = ProtocolElement(protocol_id=previous.id, template_element_id=template_element.id, sort_index=10, section_name_snapshot="Pendenzen")
    db.add(element)
    db.flush()
    block = ProtocolElementBlock(
        protocol_element_id=element.id, element_type_id=element_type_id(db, "todo"), render_type_id=2,
        title_snapshot="Pendenzen", is_editable_snapshot=True, sort_index=10, configuration_snapshot_json={},
    )
    db.add(block)
    db.flush()
    open_id, done_id, progress_id = _status_id(db, "open"), _status_id(db, "done"), _status_id(db, "in_progress")
    parent = ProtocolTodo(
        tenant_id=org.tenant.id, protocol_element_block_id=block.id, sort_index=0, task="Kurs besuchen",
        todo_status_id=open_id, completion_mode="individual", created_by=org.people["timo"].id,
    )
    db.add(parent)
    db.flush()
    statuses = {"lea": done_id, "nico": progress_id, "mia": open_id}
    for key, status_id in statuses.items():
        db.add(ProtocolTodo(
            tenant_id=org.tenant.id, protocol_element_block_id=block.id, sort_index=0, parent_id=parent.id, task="Kurs besuchen",
            assigned_participant_id=org.people[key].id, todo_status_id=status_id, completion_mode="shared",
            completed_at=datetime.now(timezone.utc) if key == "lea" else None, created_by=org.people["timo"].id,
        ))
    # Eine gewöhnliche offene Pendenz kommt wie bisher mit
    db.add(ProtocolTodo(tenant_id=org.tenant.id, protocol_element_block_id=block.id, sort_index=10, task="Einzeln", todo_status_id=open_id))
    db.flush()

    new_id = ProtocolService().create_from_template(
        db, ProtocolCreateFromTemplate(template_id=template.public_id, protocol_number="P-2", protocol_date=date(2026, 10, 1)),
        tenant_id=org.tenant.id, created_by=None,
    )
    new_block = db.scalar(
        select(ProtocolElementBlock).join(ProtocolElement).where(ProtocolElement.protocol_id == new_id, ProtocolElementBlock.element_type_id == element_type_id(db, "todo"))
    )
    rows = list(db.scalars(select(ProtocolTodo).where(ProtocolTodo.protocol_element_block_id == new_block.id, ProtocolTodo.parent_id.is_(None)).order_by(ProtocolTodo.sort_index)))
    assert [row.task for row in rows] == ["Kurs besuchen", "Einzeln"]
    copied = rows[0]
    assert copied.id != parent.id and copied.completion_mode == "individual"
    assert copied.assigned_participant_id is None and copied.tenant_id == org.tenant.id
    children = {child.assigned_participant_id: child for child in db.scalars(select(ProtocolTodo).where(ProtocolTodo.parent_id == copied.id))}
    assert {pid: child.todo_status_id for pid, child in children.items()} == {org.people[key].id: sid for key, sid in statuses.items()}
    assert all(child.protocol_element_block_id == new_block.id and child.tenant_id == org.tenant.id for child in children.values())
    # Das alte Protokoll bleibt unverändert
    assert {c.assigned_participant_id for c in db.scalars(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id))} == set(children)
    assert db.get(Protocol, new_id).tenant_id == org.tenant.id


# --- 3. «Meine Notizen» mit todos.complete_own ---------------------------------------------------

def test_member_writes_own_notes_on_own_child(db, org):
    parent = _collective(db, org)
    lea_child = _child(db, parent, org.people["lea"])
    result = todo_routes.put_todo_details(todo_id=lea_child.public_id, payload=TodoDetailsUpdate(notes="Kurs gebucht"), db=db, user=org.users["lea"])
    assert result.notes == "Kurs gebucht"
    db.refresh(lea_child)
    assert lea_child.notes == "Kurs gebucht"


def test_member_cannot_write_foreign_child_parent_or_files(db, org):
    parent = _collective(db, org)
    nico_child = _child(db, parent, org.people["nico"])
    lea_child = _child(db, parent, org.people["lea"])
    # Fremdes Kind und Eltern-Pendenz: wie unbekannt (404, kein Orakel)
    for target in (nico_child, parent):
        with pytest.raises(HTTPException) as caught:
            todo_routes.put_todo_details(todo_id=target.public_id, payload=TodoDetailsUpdate(notes="x"), db=db, user=org.users["lea"])
        assert caught.value.status_code == 404
    # Dateien nur mit «Pendenzen bearbeiten»
    with pytest.raises(HTTPException) as caught:
        todo_routes.put_todo_details(todo_id=lea_child.public_id, payload=TodoDetailsUpdate(file_ids=[]), db=db, user=org.users["lea"])
    assert caught.value.status_code == 403
    db.refresh(nico_child)
    db.refresh(parent)
    assert nico_child.notes is None and parent.notes is None


def test_reader_without_complete_own_cannot_write_notes(db, org):
    parent = _collective(db, org)
    lea_child = _child(db, parent, org.people["lea"])
    reader = make_current_user(org.tenant.id, user_id=org.people["lea"].id, permissions=frozenset({P.MEETINGS_READ}))
    with pytest.raises(HTTPException) as caught:
        todo_routes.put_todo_details(todo_id=lea_child.public_id, payload=TodoDetailsUpdate(notes="x"), db=db, user=reader)
    assert caught.value.status_code == 403


def test_foreign_tenant_cannot_write_notes(db, org):
    parent = _collective(db, org)
    lea_child = _child(db, parent, org.people["lea"])
    with pytest.raises(HTTPException) as caught:
        todo_routes.put_todo_details(todo_id=lea_child.public_id, payload=TodoDetailsUpdate(notes="x"), db=db, user=org.users["fremd"])
    assert caught.value.status_code == 404
    db.refresh(lea_child)
    assert lea_child.notes is None


def test_member_writes_notes_on_own_plain_todo(db, org):
    item = todo_routes.create_standalone_todo(
        payload=ProtocolTodoCreate(task="Schlüssel abgeben", assigned_participant_ids=[org.people["mia"].public_id]), db=db, user=org.users["timo"],
    )
    result = todo_routes.put_todo_details(todo_id=item.id, payload=TodoDetailsUpdate(notes="Erledigt am Freitag"), db=db, user=org.users["mia"])
    assert result.notes == "Erledigt am Freitag"
