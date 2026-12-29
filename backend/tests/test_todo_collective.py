"""Sammelpendenz (1.14, Migration 0960, app/services/todo_collective_service.py).

- Erstellen «Jede Person einzeln»: Eltern-Pendenz ohne eigene Person, je Person ein Kind.
- Sichtbarkeit: wer nur sein Kind trägt, sieht nur die Zahl («x von y erledigt») - nie die Eltern-
  Pendenz, nie Namen oder Status anderer (Liste, Einzelabruf, Kalender, Statistik, Export, Connector).
- Status der Eltern-Pendenz folgt den Kindern (Trigger), «Offene abbrechen und abschliessen».
- Felder «für alle» nur an der Eltern-Pendenz, Kinder nur ihr Status.
- Umwandeln gemeinsam -> Sammelpendenz, Person hinzufügen, fremde Personen abgelehnt.
- Protokoll: Kinder keine eigenen Zeilen, Meldung erst beim Protokollabschluss.
- Statistik zählt Personen (Kinder), nie die Eltern-Pendenz.
- Document Studio: todos.read_all nur je Inhalt (Marke «todos»), die Sicht bleibt «full».
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import todos as todo_routes
from app.core.permissions import P
from app.models import Notification, ProtocolTodo, ProtocolTodoAssignee, TodoStatus
from app.schemas.protocol import (
    ProtocolTodoCreate,
    ProtocolTodoUpdate,
    TodoCollectiveCreate,
    TodoCollectiveMemberAdd,
    TodoDetailsUpdate,
)
from app.services import todo_collective_service
from app.services.access_service import AccessService
from app.services.calendar_feed_service import visible_todos
from app.services.statistics_common import fetch_todo_rows
from tests.factories import (
    make_app_user,
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_template_participant,
    make_tenant,
)
from app.core.swiss_date import swiss_today

TODAY = swiss_today()
EDITOR = frozenset({P.MEETINGS_READ, P.MEETINGS_EDIT, P.TODOS_COMPLETE_OWN})
MEMBER = frozenset({P.MEETINGS_READ, P.TODOS_COMPLETE_OWN})


def _status_id(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Organisation Sammelpendenz")
    people = {
        key: make_app_user(db, f"{key}-sammel@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Muster")
        for key in ("lea", "nico", "mia", "timo", "sara")
    }
    other = make_tenant(db, "Fremde Organisation Sammelpendenz")
    foreign = make_app_user(db, "fremd-sammel@example.com", tenant_id=other.id)
    db.flush()
    users = {
        "timo": make_current_user(tenant.id, user_id=people["timo"].id, permissions=EDITOR),
        **{key: make_current_user(tenant.id, user_id=people[key].id, permissions=MEMBER) for key in ("lea", "nico", "mia", "sara")},
        "admin": make_current_user(tenant.id, user_id=people["sara"].id, permissions=EDITOR | {P.TODOS_READ_ALL, P.MEETINGS_READ_DRAFTS}),
    }
    return SimpleNamespace(tenant=tenant, people=people, users=users, foreign=foreign)


def _create(db, org, keys=("lea", "nico", "mia"), **extra):
    payload = ProtocolTodoCreate(
        task="Erste-Hilfe-Kurs besuchen", tags=["Ausbildung"], due_date=date(2027, 1, 31),
        assigned_participant_ids=[org.people[key].public_id for key in keys], completion_mode="individual", **extra,
    )
    item = todo_routes.create_standalone_todo(payload=payload, db=db, user=org.users["timo"])
    return db.scalar(select(ProtocolTodo).where(ProtocolTodo.public_id == item.id))


def _children(db, parent) -> dict[int, ProtocolTodo]:
    return {child.assigned_participant_id: child for child in db.scalars(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id))}


def test_create_individual_builds_parent_and_one_child_per_person(db, org):
    parent = _create(db, org)
    assert parent.completion_mode == "individual"
    assert parent.assigned_participant_id is None
    assert not db.scalars(select(ProtocolTodoAssignee).where(ProtocolTodoAssignee.protocol_todo_id == parent.id)).all()
    children = _children(db, parent)
    assert set(children) == {org.people[key].id for key in ("lea", "nico", "mia")}
    for child in children.values():
        assert (child.task, child.tags, child.due_date, child.completion_mode) == (parent.task, ["Ausbildung"], date(2027, 1, 31), "shared")
        assert child.tenant_id == parent.tenant_id
    # Neue Zuweisung ohne Protokoll: jede Person bekommt ihre Meldung zu ihrer eigenen Pendenz
    notified = set(db.scalars(select(Notification.subject_id).where(Notification.kind == "todo.assigned")))
    assert {child.id for child in children.values()} <= notified
    assert parent.id not in notified


def test_individual_without_people_is_rejected(db, org):
    with pytest.raises(HTTPException) as caught:
        todo_routes.create_standalone_todo(
            payload=ProtocolTodoCreate(task="Leer", completion_mode="individual"), db=db, user=org.users["timo"],
        )
    assert caught.value.status_code == 400


def test_member_sees_only_own_child_and_the_count(db, org):
    parent = _create(db, org)
    children = _children(db, parent)
    lea = org.users["lea"]
    # Erstellerin und «Alle Pendenzen sehen»: Eltern-Pendenz mit allen Personen
    for viewer in ("timo", "admin"):
        items = {item.id: item for item in todo_routes.list_all_todos(skip=0, limit=500, db=db, user=org.users[viewer])}
        assert parent.public_id in items
        members = items[parent.public_id].collective_members
        assert {member.name for member in members} == {"Lea Muster", "Nico Muster", "Mia Muster"}
        assert items[parent.public_id].collective_total == 3
    # Lea: nur ihr Kind, mit Zahlen, ohne Eltern-Pendenz und ohne die anderen
    own = children[org.people["lea"].id]
    for listing in (
        todo_routes.list_all_todos(skip=0, limit=500, db=db, user=lea),
        todo_routes.list_my_todos(skip=0, limit=500, db=db, user=lea),
        visible_todos(db, lea, "all"),
    ):
        assert [item.id for item in listing] == [own.public_id]
        item = listing[0]
        assert (item.collective_total, item.collective_done, item.collective_members) == (3, 0, None)
        assert item.parent_id == parent.public_id
        assert "Nico" not in (item.assigned_participant_name or "")
    access = AccessService()
    for hidden in [parent, *[child for pid, child in children.items() if pid != org.people["lea"].id]]:
        assert not access.can_read_todo(db, lea, hidden.id)
        with pytest.raises(HTTPException) as caught:
            todo_routes.get_todo_details(todo_id=hidden.public_id, db=db, user=lea)
        assert caught.value.status_code == 404
    # Ein unbeteiligtes Mitglied sieht gar nichts
    assert todo_routes.list_all_todos(skip=0, limit=500, db=db, user=org.users["sara"]) == []


def test_child_details_show_notes_for_all_but_no_names(db, org):
    parent = _create(db, org)
    todo_routes.put_todo_details(todo_id=parent.public_id, payload=TodoDetailsUpdate(notes="Kosten übernimmt die Organisation."), db=db, user=org.users["timo"])
    own = _children(db, parent)[org.people["lea"].id]
    details = todo_routes.get_todo_details(todo_id=own.public_id, db=db, user=org.users["lea"])
    assert details.collective_notes == "Kosten übernimmt die Organisation."
    assert details.collective_task == "Erste-Hilfe-Kurs besuchen"
    assert "Nico" not in details.model_dump_json()


def test_status_follows_children_and_close_cancels_open(db, org):
    parent = _create(db, org)
    children = _children(db, parent)
    lea, nico = org.users["lea"], org.users["nico"]
    todo_routes.patch_todo(todo_id=children[org.people["lea"].id].public_id, payload=ProtocolTodoUpdate(todo_status_id=_status_id(db, "done")), db=db, user=lea)
    db.refresh(parent)
    assert parent.todo_status_id == _status_id(db, "in_progress") and parent.completed_at is None
    # Jede Person nur ihren eigenen Status
    with pytest.raises(HTTPException) as caught:
        todo_routes.patch_todo(todo_id=children[org.people["mia"].id].public_id, payload=ProtocolTodoUpdate(todo_status_id=_status_id(db, "done")), db=db, user=nico)
    assert caught.value.status_code == 404
    item = todo_routes.close_collective(todo_id=parent.public_id, db=db, user=org.users["timo"])
    assert item.todo_status_code == "done" and item.completed_at is not None
    codes = {m.name: m.todo_status_code for m in item.collective_members}
    assert codes == {"Lea Muster": "done", "Nico Muster": "cancelled", "Mia Muster": "cancelled"}
    # Person hinzufügen öffnet die Sammelpendenz wieder
    item = todo_routes.add_collective_members(
        todo_id=parent.public_id, payload=TodoCollectiveMemberAdd(participant_ids=[org.people["timo"].public_id]), db=db, user=org.users["timo"],
    )
    assert item.todo_status_code == "in_progress" and item.completed_at is None and item.collective_total == 4


def test_fields_for_all_only_on_parent(db, org):
    parent = _create(db, org)
    own = _children(db, parent)[org.people["lea"].id]
    timo = org.users["timo"]
    with pytest.raises(HTTPException) as caught:
        todo_routes.patch_todo(todo_id=own.public_id, payload=ProtocolTodoUpdate(task="Anders"), db=db, user=timo)
    assert caught.value.status_code == 409 and caught.value.detail["code"] == "todo_collective_child_locked"
    with pytest.raises(HTTPException) as caught:
        todo_routes.patch_todo(todo_id=parent.public_id, payload=ProtocolTodoUpdate(todo_status_id=_status_id(db, "done")), db=db, user=timo)
    assert caught.value.detail["code"] == "todo_collective_status"
    with pytest.raises(HTTPException) as caught:
        todo_routes.patch_todo(todo_id=parent.public_id, payload=ProtocolTodoUpdate(assigned_participant_ids=[org.people["sara"].public_id]), db=db, user=timo)
    assert caught.value.detail["code"] == "todo_collective_assignees"
    # Unverändert mitgeschickte Werte (das Popup schickt alles) sind am Kind erlaubt
    todo_routes.patch_todo(
        todo_id=own.public_id, payload=ProtocolTodoUpdate(task=own.task, tags=["Ausbildung"], todo_status_id=_status_id(db, "in_progress")),
        db=db, user=timo,
    )
    todo_routes.patch_todo(
        todo_id=parent.public_id, payload=ProtocolTodoUpdate(task="Kurs besuchen", due_date=date(2027, 2, 28), tags=["Kurs"]), db=db, user=timo,
    )
    for child in _children(db, parent).values():
        db.refresh(child)
        assert (child.task, child.due_date, child.tags) == ("Kurs besuchen", date(2027, 2, 28), ["Kurs"])


def test_convert_shared_todo_keeps_status_and_moves_people(db, org):
    timo = org.users["timo"]
    item = todo_routes.create_standalone_todo(payload=ProtocolTodoCreate(task="Jahresprogramm verschicken"), db=db, user=timo)
    todo = db.scalar(select(ProtocolTodo).where(ProtocolTodo.public_id == item.id))
    todo_routes.patch_todo(
        todo_id=todo.public_id,
        payload=ProtocolTodoUpdate(assigned_participant_ids=[org.people["timo"].public_id, org.people["mia"].public_id], todo_status_id=_status_id(db, "in_progress")),
        db=db, user=timo,
    )
    converted = todo_routes.convert_todo_to_collective(todo_id=todo.public_id, payload=TodoCollectiveCreate(), db=db, user=timo)
    assert converted.completion_mode == "individual" and converted.collective_total == 2
    assert {m.todo_status_code for m in converted.collective_members} == {"in_progress"}
    assert converted.assigned_participant_ids == []
    # Zweites Umwandeln und Umwandeln eines Kindes: abgelehnt
    with pytest.raises(HTTPException) as caught:
        todo_routes.convert_todo_to_collective(todo_id=todo.public_id, payload=TodoCollectiveCreate(), db=db, user=timo)
    assert caught.value.detail["code"] == "todo_collective_already"
    child = next(iter(_children(db, todo).values()))
    with pytest.raises(HTTPException) as caught:
        todo_routes.convert_todo_to_collective(todo_id=child.public_id, payload=TodoCollectiveCreate(), db=db, user=timo)
    assert caught.value.detail["code"] == "todo_collective_child"


def test_foreign_person_is_rejected_like_unknown(db, org):
    parent = _create(db, org)
    with pytest.raises(HTTPException) as caught:
        todo_routes.add_collective_members(
            todo_id=parent.public_id, payload=TodoCollectiveMemberAdd(participant_ids=[org.foreign.public_id]), db=db, user=org.users["timo"],
        )
    assert caught.value.status_code == 400
    with pytest.raises(HTTPException) as caught:
        todo_routes.create_standalone_todo(
            payload=ProtocolTodoCreate(task="X", assigned_participant_ids=[org.foreign.public_id], completion_mode="individual"),
            db=db, user=org.users["timo"],
        )
    assert caught.value.status_code == 400
    assert not db.scalar(select(ProtocolTodo.id).where(ProtocolTodo.task == "X"))


def test_member_without_edit_right_cannot_manage_collective(db, org):
    parent = _create(db, org)
    for call in (
        lambda: todo_routes.close_collective(todo_id=parent.public_id, db=db, user=org.users["lea"]),
        lambda: todo_routes.add_collective_members(todo_id=parent.public_id, payload=TodoCollectiveMemberAdd(participant_ids=[org.people["lea"].public_id]), db=db, user=org.users["lea"]),
        lambda: todo_routes.convert_todo_to_collective(todo_id=parent.public_id, payload=TodoCollectiveCreate(), db=db, user=org.users["lea"]),
    ):
        with pytest.raises(HTTPException) as caught:
            call()
        assert caught.value.status_code in (403, 404)


def test_statistics_count_people_not_the_parent(db, org):
    parent = _create(db, org)
    scope = AccessService().todo_read_scope(db, org.users["admin"])
    rows = fetch_todo_rows(db, org.tenant.id, todo_scope=scope)
    assert len(rows) == 3
    assert parent.public_id not in {item.id for item in visible_todos(db, org.users["admin"], "all")}


def test_protocol_children_are_no_block_rows_and_notify_on_close(db, org):
    from app.notifications import todos as todo_notifications

    template = make_template(db, org.tenant.id)
    for key in ("lea", "nico"):
        make_template_participant(db, template.id, org.people[key].id)
    protocol = make_protocol(db, org.tenant.id, template.id, protocol_number="VS-1", protocol_date=TODAY, status="durchgeführt")
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="todo")
    db.flush()
    created = todo_routes.create_todo(
        protocol_element_block_id=block.public_id,
        payload=ProtocolTodoCreate(task="Kurs", assigned_participant_ids=[org.people["lea"].public_id, org.people["nico"].public_id], completion_mode="individual"),
        db=db, user=org.users["admin"],
    )
    parent = db.scalar(select(ProtocolTodo).where(ProtocolTodo.public_id == created.id))
    children = _children(db, parent)
    assert all(child.protocol_element_block_id == block.id for child in children.values())
    rows = todo_routes.list_todos(protocol_element_block_id=block.public_id, db=db, user=org.users["admin"])
    assert [row.id for row in rows] == [parent.public_id]
    assert rows[0].assigned_participant_name == "Lea Muster, Nico Muster"
    # Entwurf: Lea (ohne «Entwürfe ansehen») sieht ihr Kind noch nicht, und noch keine Meldung
    assert todo_routes.list_my_todos(skip=0, limit=100, db=db, user=org.users["lea"]) == []
    child_ids = {child.id for child in children.values()}
    assert not set(db.scalars(select(Notification.subject_id).where(Notification.kind == "todo.assigned"))) & child_ids
    protocol.status = "abgeschlossen"
    db.flush()
    todo_notifications.on_protocol_closed(db, protocol.id)
    notified = set(db.scalars(select(Notification.subject_id).where(Notification.kind == "todo.assigned")))
    assert child_ids <= notified and parent.id not in notified
    assert [item.id for item in todo_routes.list_my_todos(skip=0, limit=100, db=db, user=org.users["lea"])] == [children[org.people["lea"].id].public_id]


def test_document_view_does_not_need_read_all(db, org):
    """Nutzerentscheid 9.12.2026: Vollständigkeit je Inhalt - der Export-Dialog nennt das fehlende
    Recht, die Sicht bleibt aber «full»; Pendenzen ohne Protokoll prüft die Marke «todos»."""
    from app.documents import service as document_service

    admin_all = make_current_user(org.tenant.id, user_id=org.people["sara"].id, permissions=frozenset({
        P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.REPORTS_PERSONAL, P.FINANCES_MANAGE, P.TODOS_READ_ALL,
    }))
    without = make_current_user(org.tenant.id, user_id=org.people["sara"].id, permissions=frozenset({
        P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.REPORTS_PERSONAL, P.FINANCES_MANAGE,
    }))
    assert str(P.TODOS_READ_ALL) not in document_service.missing_export_permissions(db, admin_all)
    assert str(P.TODOS_READ_ALL) in document_service.missing_export_permissions(db, without)
    assert document_service.exports_are_complete(db, without)


def test_deleting_the_parent_does_not_drop_a_running_fine_of_a_child(db, org, monkeypatch):
    """Security-Review 1.14 (MEDIUM-1): die Eltern-Pendenz hat keine Person und damit nie eine eigene
    Busse - ihr Löschen (samt Kindern) prüft darum die laufenden Bussen jedes Kindes."""
    from decimal import Decimal

    from app.services import todo_fine_service

    parent = _create(db, org)
    lea_child = _children(db, parent)[org.people["lea"].id]
    # Lea darf bearbeiten und sieht die Sammelpendenz, verwaltet aber keine Finanzen
    lea_editor = make_current_user(org.tenant.id, user_id=org.people["lea"].id, permissions=EDITOR | {P.TODOS_READ_ALL})
    monkeypatch.setattr(
        todo_fine_service, "running_amount",
        lambda db, todo, participant_id=None: Decimal("5") if todo.id == lea_child.id and participant_id in (None, org.people["lea"].id) else Decimal("0"),
    )
    with pytest.raises(HTTPException) as caught:
        todo_routes.delete_todo(todo_id=parent.public_id, db=db, user=lea_editor)
    assert caught.value.status_code == 409 and caught.value.detail["code"] == "todo_fine_running"
    assert db.get(ProtocolTodo, parent.id) is not None
    # Wer die Busse nicht selbst trägt, darf löschen; die Kinder gehen mit
    todo_routes.delete_todo(todo_id=parent.public_id, db=db, user=org.users["timo"])
    assert not db.scalars(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id)).all()


def test_close_keeps_person_completed_in_the_meantime(db, org, monkeypatch):
    """«Offene abbrechen und abschliessen»: die Liste der offenen Personen wird vor dem Schreiben
    gelesen. Wird eine Person dazwischen erledigt (parallele Anfrage), darf der Abschluss sie nicht
    auf «abgebrochen» zurücksetzen: ihre Erledigung samt Busse ginge verloren."""
    parent = _create(db, org)
    children = _children(db, parent)
    lea_child = children[org.people["lea"].id]
    stale = todo_collective_service.open_children(db, parent.id)
    assert lea_child.id in {child.id for child in stale}
    todo_routes.patch_todo(
        todo_id=lea_child.public_id, payload=ProtocolTodoUpdate(todo_status_id=_status_id(db, "done")), db=db, user=org.users["lea"],
    )
    monkeypatch.setattr(todo_collective_service, "open_children", lambda _db, _parent_id: stale)
    item = todo_routes.close_collective(todo_id=parent.public_id, db=db, user=org.users["timo"])
    codes = {m.name: m.todo_status_code for m in item.collective_members}
    assert codes == {"Lea Muster": "done", "Nico Muster": "cancelled", "Mia Muster": "cancelled"}
