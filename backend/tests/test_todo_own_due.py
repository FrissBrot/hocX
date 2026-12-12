"""Eigene Frist je Person einer Sammelpendenz (1.16 T1, Migration 1110, Entscheid 9 vom 12.12.2026).

- Bearbeitende setzen einer Person ein eigenes Datum bzw. setzen es zurück; nur offene Personen
  einer manuellen Sammelpendenz, nicht bei Abgaben, nie fremde Mandanten.
- Die gemeinsame Frist überschreibt eine eigene Frist nicht mehr (``propagate``), wohl aber die
  übrigen Personen; Übernahme ins nächste Protokoll behält die eigene Frist.
- F: Busse und Erinnerung folgen der eigenen Frist (Beginn verschoben, Zahl «laufen» stimmt, Bussen-
  Schalter aus = keine Spur).
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import todo_fines as fine_routes
from app.api.routes import todos as todo_routes
from app.core.permissions import P
from app.models import Notification, ProtocolTodo, TodoFine, TodoStatus
from app.notifications import todos as todo_notifications
from app.schemas.protocol import ProtocolTodoUpdate, TodoCollectiveCreate, TodoOwnDueUpdate
from app.schemas.todo_fines import TodoFineSettings
from app.services import todo_collective_service
from app.services import todo_fine_service as fines
from app.services.protocol_todo_service import ProtocolTodoService
from app.services.submission_service import local_today
from app.services.task_package_service import set_todo_assignees
from app.services.todo_visibility import TodoReadScope
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_finance_account,
    make_participant,
    make_tenant,
)

FEATURES = DEFAULT_TEST_FEATURES | {"todo_fines"}


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Organisation eigene Frist", features=GRANDFATHERED_FEATURES + ("finance", "todo_fines"))
    make_finance_account(db, tenant.id, "Bussenkasse")
    people = {name: make_participant(db, tenant.id, display_name=name) for name in ("Lea", "Nico", "Mia")}
    other = make_tenant(db, "Fremde Organisation eigene Frist")
    db.flush()
    return {
        "tenant": tenant, **people,
        "admin": make_current_user(tenant.id, role="admin", features=FEATURES),
        "reader": make_current_user(tenant.id, user_id=people["Mia"].id, permissions=frozenset({P.MEETINGS_READ, P.TODOS_COMPLETE_OWN})),
        "foreign": make_current_user(other.id, role="admin", features=FEATURES),
    }


def _status_id(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


def _collective(db, org, due_days: int = 10) -> ProtocolTodo:
    todo = ProtocolTodo(
        tenant_id=org["tenant"].id, protocol_element_block_id=None, sort_index=0, task="Kurs",
        todo_status_id=_status_id(db, "open"), due_date=local_today() + timedelta(days=due_days),
    )
    db.add(todo)
    db.flush()
    set_todo_assignees(db, todo, [org["Lea"].id, org["Nico"].id, org["Mia"].id])
    todo_routes.convert_todo_to_collective(todo.public_id, TodoCollectiveCreate(), db=db, user=org["admin"])
    db.expire_all()
    return db.get(ProtocolTodo, todo.id)


def _child(db, parent, person) -> ProtocolTodo:
    return db.scalar(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id, ProtocolTodo.assigned_participant_id == person.id))


def _set_own(db, org, child, days: int | None, user="admin"):
    due = local_today() + timedelta(days=days) if days is not None else None
    result = todo_routes.set_todo_own_due(child.public_id, TodoOwnDueUpdate(due_date=due), db=db, user=org[user])
    db.expire_all()
    return result


def _members(db, org, parent) -> dict[str, object]:
    items = ProtocolTodoService().list_todos_for_tenant(db, org["tenant"].id, limit=500, todo_scope=TodoReadScope.whole_tenant(org["tenant"].id))
    item = next(item for item in items if item.id == parent.public_id)
    return {member.name: member for member in item.collective_members}


def _running(db, org) -> set[int]:
    return {item.facts.id for item in fines.open_items(db, org["tenant"].id)}


def _set_parent_fine(db, org, parent, amount="5") -> None:
    fine_routes.put_todo_fine(
        parent.public_id, TodoFineSettings(fine_mode="fixed", fine_fixed_amount=Decimal(amount), fine_split_mode="each"),
        db=db, user=org["admin"],
    )
    db.expire_all()


# --- H: Frist je Person setzen und zurücksetzen ----------------------------------------------------------


def test_own_due_is_set_shown_and_survives_parent_due_change(db, org):
    parent = _collective(db, org)
    lea = _child(db, parent, org["Lea"])
    own = local_today() + timedelta(days=30)
    response = _set_own(db, org, lea, 30)
    assert response.id == parent.public_id
    members = {member.name: member for member in response.collective_members}
    assert (members["Lea"].due, members["Lea"].due_is_own) == (own, True)
    assert (members["Nico"].due_is_own, members["Nico"].due) == (False, local_today() + timedelta(days=10))

    # Gemeinsame Frist ändern: Nico und Mia folgen, Lea behält ihr Datum
    ProtocolTodoService().update_todo(db, parent.id, ProtocolTodoUpdate(due_date=local_today() + timedelta(days=20)), actor_user_id=None)
    db.expire_all()
    assert _child(db, parent, org["Lea"]).due_date == own
    assert _child(db, parent, org["Nico"]).due_date == local_today() + timedelta(days=20)

    # Zurücksetzen: wieder die gemeinsame Frist, folgt danach wieder
    _set_own(db, org, lea, None)
    reset = _child(db, parent, org["Lea"])
    assert (reset.due_date, reset.due_is_own) == (local_today() + timedelta(days=20), False)
    assert db.get(ProtocolTodo, parent.id).due_is_own is False


def test_own_due_only_for_open_members_of_manual_collectives(db, org):
    parent = _collective(db, org)
    for target in (parent,):
        with pytest.raises(HTTPException) as caught:
            _set_own(db, org, target, 5)
        assert caught.value.status_code == 409
        assert caught.value.detail["code"] == "todo_own_due_not_member"
    nico = _child(db, parent, org["Nico"])
    nico.todo_status_id = _status_id(db, "done")
    db.flush()
    with pytest.raises(HTTPException) as caught:
        _set_own(db, org, nico, 5)
    assert caught.value.detail["code"] == "todo_own_due_closed"
    # Ohne Bearbeitungsrecht: 403; fremder Mandant: 404 wie unbekannt
    with pytest.raises(HTTPException) as caught:
        _set_own(db, org, _child(db, parent, org["Lea"]), 5, user="reader")
    assert caught.value.status_code == 403
    with pytest.raises(HTTPException) as caught:
        _set_own(db, org, _child(db, parent, org["Lea"]), 5, user="foreign")
    assert caught.value.status_code == 404
    assert _child(db, parent, org["Lea"]).due_is_own is False


def test_submission_children_keep_their_field_due(db, org):
    parent = _collective(db, org)
    lea = _child(db, parent, org["Lea"])
    with db.no_autoflush, pytest.raises(todo_collective_service.CollectiveError) as caught:
        lea.submission_assignment_id = -1  # nur die Prüfung, ohne zu speichern
        todo_collective_service.ensure_own_due_allowed(db, lea)
    assert caught.value.code == "todo_collective_submission_parent"
    db.expire(lea)


def test_copy_to_next_protocol_keeps_own_due(db, org):
    parent = _collective(db, org)
    _set_own(db, org, _child(db, parent, org["Lea"]), 40)
    target = ProtocolTodo(
        tenant_id=org["tenant"].id, protocol_element_block_id=None, sort_index=1, task="Kurs",
        todo_status_id=_status_id(db, "open"), due_date=parent.due_date,
    )
    db.add(target)
    db.flush()
    copies = {child.assigned_participant_id: child for child in todo_collective_service.copy_members(db, db.get(ProtocolTodo, parent.id), target)}
    assert (copies[org["Lea"].id].due_date, copies[org["Lea"].id].due_is_own) == (local_today() + timedelta(days=40), True)
    assert (copies[org["Nico"].id].due_date, copies[org["Nico"].id].due_is_own) == (parent.due_date, False)


# --- F: Busse und Erinnerung folgen der eigenen Frist ------------------------------------------------------


def test_fine_follows_own_due(db, org):
    # Gemeinsame Frist vorbei: bei allen läuft eine Busse
    parent = _collective(db, org, due_days=-3)
    _set_parent_fine(db, org, parent)
    lea, nico = _child(db, parent, org["Lea"]), _child(db, parent, org["Nico"])
    assert {lea.id, nico.id} <= _running(db, org)
    assert sum(1 for member in _members(db, org, parent).values() if member.fine_running) == 3

    # Eigene Frist in der Zukunft: Beginn verschoben, keine laufende Busse; die Zahl «laufen» stimmt
    _set_own(db, org, lea, 7)
    assert lea.id not in _running(db, org) and nico.id in _running(db, org)
    members = _members(db, org, parent)
    assert members["Lea"].fine_running is False and members["Nico"].fine_running is True
    assert sum(1 for member in members.values() if member.fine_running) == 2

    # Eigene Frist früher als die gemeinsame: Busse nach der eigenen Frist, beim Erledigen eingefroren
    _set_own(db, org, lea, -5)
    ProtocolTodoService().update_todo(db, lea.id, ProtocolTodoUpdate(todo_status_id=_status_id(db, "done")), actor_user_id=None)
    db.expire_all()
    [fine] = db.scalars(select(TodoFine).where(TodoFine.protocol_todo_id == lea.id)).all()
    assert (fine.due_date, fine.days_late, fine.amount) == (local_today() - timedelta(days=5), 5, Decimal("5.00"))


def test_fine_switch_off_leaves_no_trace_with_own_due(db, org):
    parent = _collective(db, org, due_days=-3)
    _set_parent_fine(db, org, parent)
    _set_own(db, org, _child(db, parent, org["Lea"]), -10)
    org["tenant"].fines_enabled = False
    db.flush()
    assert _running(db, org) == set()
    assert {member.fine_running for member in _members(db, org, parent).values()} == {None}


def test_automatic_reminder_follows_own_due(db, org):
    parent = _collective(db, org, due_days=10)
    lea = _child(db, parent, org["Lea"])
    _set_own(db, org, lea, 3)  # 3 Tage: «bald fällig» nur für Lea
    db.flush()
    now = todo_notifications.now_local().replace(hour=8)
    todo_notifications.scan_reminders(db, now=now)
    kinds = {
        (row.subject_id, row.kind)
        for row in db.scalars(select(Notification).where(Notification.tenant_id == org["tenant"].id, Notification.kind.in_(("todo.due_soon", "fine.upcoming"))))
    }
    subjects = {subject for subject, _ in kinds}
    assert lea.id in subjects
    assert _child(db, parent, org["Nico"]).id not in subjects
    # Text der Erinnerung nennt keinen Betrag (keine Busse eingestellt: normale Erinnerung)
    assert (lea.id, "todo.due_soon") in kinds


def test_own_person_cannot_move_her_own_due_without_fines_manage(db, org):
    parent = _collective(db, org)
    lea = _child(db, parent, org["Lea"])
    editor = make_current_user(org["tenant"].id, user_id=org["Lea"].id, permissions=frozenset({P.MEETINGS_READ, P.MEETINGS_EDIT}))
    with pytest.raises(HTTPException) as caught:
        todo_routes.set_todo_own_due(lea.public_id, TodoOwnDueUpdate(due_date=local_today() + timedelta(days=60)), db=db, user=editor)
    assert (caught.value.status_code, caught.value.detail["code"]) == (409, "todo_own_due_self")
    with pytest.raises(HTTPException) as caught:
        _set_own(db, org, lea, 5000)
    assert caught.value.detail["code"] == "todo_own_due_invalid"
    assert _child(db, parent, org["Lea"]).due_is_own is False


def test_answer_without_other_names_when_parent_is_not_readable(db, org, monkeypatch):
    parent = _collective(db, org)
    nico = _child(db, parent, org["Nico"])
    real = todo_routes.access_service.can_read_todo
    monkeypatch.setattr(todo_routes.access_service, "can_read_todo", lambda db, user, todo_id: todo_id != parent.id and real(db, user, todo_id))
    response = _set_own(db, org, nico, 30)
    assert response.id == nico.public_id and response.collective_members is None
