"""Sammelpendenz aus Abgaben: Fristen je Person und Bussen (1.15, Nutzer 11.12.).

- Liste: die Eltern-Pendenz trägt die nächste offene Frist ihrer Personen, die Zahl der
  überfälligen und ob die Personen Abgabefelder haben; jede Person ihre eigene Frist.
- Bussen: neue Kinder aus dem Abgleich erben die Bussen-Einstellung der Eltern-Pendenz (auch der
  Bestand wird beim Abgleich angeglichen, nie ein bewertetes Kind); jede Person wird nach ihrer
  eigenen Frist gebüsst (zu spät, rechtzeitig, Frist verschoben), keine Doppelbussen.
- Bussen-Schalter aus: keine laufenden Bussen in der Liste, nichts eingefroren.
- «Person hinzufügen» an einer eingesammelten Sammelpendenz: Feld mit der üblichen Frist, Kind mit
  der Frist seines Felds und der Bussen-Einstellung der Sammelpendenz.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.api.routes import submission_assignments as assignment_routes
from app.api.routes import todo_fines as fine_routes
from app.api.routes import todos as todo_routes
from app.models import ProtocolTodo, SubmissionAssignment, SubmissionManualElement, TodoFine, TodoStatus
from app.schemas.protocol import TodoCollectiveCreate, TodoCollectiveMemberAdd
from app.schemas.submission import SubmissionAssignmentCreate, SubmissionManualElementWrite
from app.schemas.todo_fines import TodoFineSettings
from app.services import submission_link_service
from app.services import todo_fine_service as fines
from app.services.protocol_todo_service import ProtocolTodoService
from app.services.submission_service import SubmissionService, local_today
from app.services.task_package_service import set_todo_assignees
from app.services.todo_visibility import TodoReadScope
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_event,
    make_finance_account,
    make_participant,
    make_tenant,
)
from tests.test_submission_internal import _upload_event

FEATURES = DEFAULT_TEST_FEATURES | {"todo_fines"}


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Organisation Fristen", features=GRANDFATHERED_FEATURES + ("finance", "todo_fines", "abgabebox"))
    make_finance_account(db, tenant.id, "Bussenkasse")
    people = {name: make_participant(db, tenant.id, display_name=name) for name in ("Lea", "Nico", "Mia", "Anna")}
    submission_link_service.create_default_link(db, tenant.id, commit=False)
    db.flush()
    return {"tenant": tenant, **people, "admin": make_current_user(tenant.id, role="admin", features=FEATURES)}


def _status_id(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


def _event(db, org, person, days: int):
    event = make_event(db, org["tenant"].id, title=f"Anlass {person.display_name}", event_date=local_today() + timedelta(days=days))
    event.tag = "Bericht"
    event.leadership_ids = [person.id]
    db.flush()
    return event


def _event_submission(db, org) -> SubmissionAssignment:
    """Termin-Abgabe: Frist = Termin (offset 0), nach dem Ende offen (sonst bräche die Frist ab)."""
    payload = SubmissionAssignmentCreate(
        title="Anlassberichte", public_slug="anlassberichte", source_type="events", tag_filter="Bericht",
        offset_days_before=30, offset_days_after=0, keep_open_after_end=True,
        responsible_participant_source="leadership_ids", access_mode="internal",
    )
    read = assignment_routes.create_assignment(payload, db=db, user=org["admin"])
    return db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == read.id))


def _sync(db, assignment) -> None:
    SubmissionService().sync_submission_todos(db, db.get(SubmissionAssignment, assignment.id))
    db.expire_all()


def _parent(db, assignment) -> ProtocolTodo:
    return db.scalar(select(ProtocolTodo).where(ProtocolTodo.submission_assignment_id == assignment.id, ProtocolTodo.element_ref.is_(None)))


def _child(db, parent, person) -> ProtocolTodo:
    return db.scalar(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id, ProtocolTodo.assigned_participant_id == person.id))


def _list_item(db, org, todo_id: int):
    items = ProtocolTodoService().list_todos_for_tenant(db, org["tenant"].id, limit=500, todo_scope=TodoReadScope.whole_tenant(org["tenant"].id))
    public_id = db.get(ProtocolTodo, todo_id).public_id
    return next(item for item in items if item.id == public_id)


def _fines_of(db, todo) -> list[TodoFine]:
    return list(db.scalars(select(TodoFine).where(TodoFine.protocol_todo_id == todo.id)))


def _set_parent_fine(db, org, parent, amount="5") -> None:
    fine_routes.put_todo_fine(
        parent.public_id, TodoFineSettings(fine_mode="fixed", fine_fixed_amount=Decimal(amount), fine_split_mode="each"),
        db=db, user=org["admin"],
    )
    db.expire_all()


# --- Liste: nächste Frist der Eltern-Pendenz, Frist je Person ------------------------------------------


def test_parent_shows_next_open_due_and_each_member_its_own_due(db, org):
    today = local_today()
    late_event = _event(db, org, org["Lea"], -3)
    _event(db, org, org["Nico"], 5)
    assignment = _event_submission(db, org)
    parent = _parent(db, assignment)

    item = _list_item(db, org, parent.id)
    assert item.resolved_due_date is None  # die Eltern-Pendenz hat kein eigenes Datum
    assert (item.collective_next_due, item.collective_overdue, item.collective_with_submission) == (today - timedelta(days=3), 1, True)
    assert {member.name: member.due for member in item.collective_members} == {"Lea": today - timedelta(days=3), "Nico": today + timedelta(days=5)}

    # Lea reicht ein: massgebend ist jetzt Nico, nichts mehr überfällig
    _upload_event(db, org, assignment, late_event)
    _sync(db, assignment)
    item = _list_item(db, org, parent.id)
    assert (item.collective_next_due, item.collective_overdue) == (today + timedelta(days=5), 0)

    # Kinder tragen die Felder nicht (keine Namen oder Fristen anderer)
    child = _list_item(db, org, _child(db, parent, org["Nico"]).id)
    assert child.collective_members is None and child.collective_next_due is None and child.collective_overdue is None


def test_collective_without_submission_follows_its_own_due(db, org):
    due = local_today() + timedelta(days=4)
    todo = ProtocolTodo(tenant_id=org["tenant"].id, protocol_element_block_id=None, sort_index=0, task="Kurs", todo_status_id=_status_id(db, "open"), due_date=due)
    db.add(todo)
    db.flush()
    set_todo_assignees(db, todo, [org["Lea"].id, org["Nico"].id])
    todo_routes.convert_todo_to_collective(todo.public_id, TodoCollectiveCreate(), db=db, user=org["admin"])
    db.expire_all()
    item = _list_item(db, org, todo.id)
    assert (item.collective_next_due, item.collective_overdue, item.collective_with_submission) == (due, 0, False)
    assert [member.due for member in item.collective_members] == [due, due]


# --- Bussen je Person nach eigener Frist --------------------------------------------------------------


def test_new_children_inherit_parent_fine_and_are_fined_by_their_own_due(db, org):
    _event(db, org, org["Lea"], 5)
    assignment = _event_submission(db, org)
    parent = _parent(db, assignment)
    _set_parent_fine(db, org, parent)
    assert _child(db, parent, org["Lea"]).fine_mode == "fixed"

    # Person kommt später dazu (neuer Termin): erbt die Einstellung der Sammelpendenz
    nico_event = _event(db, org, org["Nico"], -2)
    mia_event = _event(db, org, org["Mia"], 3)
    _sync(db, assignment)
    nico, mia = _child(db, parent, org["Nico"]), _child(db, parent, org["Mia"])
    for child in (nico, mia):
        assert (child.fine_mode, child.fine_fixed_amount, child.fine_split_mode) == ("fixed", Decimal("5.00"), "each")

    # Läuft bei Nico (eigene Frist vorbei), nicht bei Lea und Mia
    running = {item.facts.id for item in fines.open_items(db, org["tenant"].id)}
    assert nico.id in running and mia.id not in running and _child(db, parent, org["Lea"]).id not in running

    # Zu spät eingereicht: Busse nach der eigenen Frist; rechtzeitig: keine
    _upload_event(db, org, assignment, nico_event)
    _upload_event(db, org, assignment, mia_event)
    _sync(db, assignment)
    [nico_fine] = _fines_of(db, nico)
    assert (nico_fine.amount, nico_fine.days_late, nico_fine.due_date) == (Decimal("5.00"), 2, local_today() - timedelta(days=2))
    assert _fines_of(db, mia) == []
    assert _fines_of(db, parent) == []

    # Erneuter Abgleich (Job): keine Doppelbusse
    _sync(db, assignment)
    assert len(_fines_of(db, nico)) == 1


def test_existing_default_children_are_aligned_but_never_evaluated_ones(db, org):
    _event(db, org, org["Lea"], -1)
    done_event = _event(db, org, org["Nico"], 2)
    assignment = _event_submission(db, org)
    parent = _parent(db, assignment)
    _upload_event(db, org, assignment, done_event)
    _sync(db, assignment)
    nico = _child(db, parent, org["Nico"])
    assert nico.fine_evaluated_at is not None
    # Bestand vor 1.15: Eltern-Pendenz mit Fixbetrag, Kinder noch auf dem Standard
    parent.fine_mode, parent.fine_fixed_amount, parent.fine_split_mode = "fixed", Decimal("3"), "each"
    db.flush()

    _sync(db, assignment)
    assert _child(db, parent, org["Lea"]).fine_mode == "fixed"
    nico = _child(db, parent, org["Nico"])
    assert (nico.fine_mode, nico.fine_fixed_amount) == ("auto", None)


def test_moved_due_counts_for_the_child(db, org):
    event = _event(db, org, org["Lea"], -4)
    assignment = _event_submission(db, org)
    parent = _parent(db, assignment)
    _set_parent_fine(db, org, parent)
    lea = _child(db, parent, org["Lea"])
    assert lea.id in {item.facts.id for item in fines.open_items(db, org["tenant"].id)}

    # Frist verschoben (Termin später): keine laufende Busse mehr, die Liste zeigt die neue Frist
    db.get(type(event), event.id).event_date = local_today() + timedelta(days=6)
    db.flush()
    _sync(db, assignment)
    assert _child(db, parent, org["Lea"]).due_date == local_today() + timedelta(days=6)
    assert lea.id not in {item.facts.id for item in fines.open_items(db, org["tenant"].id)}
    assert _list_item(db, org, parent.id).collective_next_due == local_today() + timedelta(days=6)


def test_switched_off_no_running_fines_and_nothing_frozen(db, org):
    event = _event(db, org, org["Lea"], -3)
    assignment = _event_submission(db, org)
    parent = _parent(db, assignment)
    _set_parent_fine(db, org, parent)
    org["tenant"].fines_enabled = False
    db.flush()
    assert fines.open_items(db, org["tenant"].id) == []
    _upload_event(db, org, assignment, event)
    _sync(db, assignment)
    assert _fines_of(db, _child(db, parent, org["Lea"])) == []


# --- «Person hinzufügen» an einer eingesammelten Sammelpendenz -----------------------------------------


def test_added_person_gets_usual_window_and_parent_fine(db, org):
    today = local_today()
    todo = ProtocolTodo(tenant_id=org["tenant"].id, protocol_element_block_id=None, sort_index=0, task="Kursbestätigung", todo_status_id=_status_id(db, "open"), due_date=today + timedelta(days=5))
    db.add(todo)
    db.flush()
    set_todo_assignees(db, todo, [org["Lea"].id, org["Nico"].id, org["Mia"].id])
    todo_routes.convert_todo_to_collective(todo.public_id, TodoCollectiveCreate(), db=db, user=org["admin"])
    db.expire_all()
    parent = db.get(ProtocolTodo, todo.id)
    result = todo_routes.create_submission_from_todo(parent.public_id, db=db, user=org["admin"])
    assignment = db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == result.assignment_id))
    _set_parent_fine(db, org, parent)

    # Leas Feld (das erste) verlängert: die neue Person bekommt trotzdem die übliche Frist
    service = SubmissionService()
    current = service.manual_elements_read(db, assignment)
    service._sync_manual_elements(db, assignment, [
        SubmissionManualElementWrite(
            id=element.id, name=element.name, window_start=element.window_start,
            window_end=today + timedelta(days=20) if index == 0 else element.window_end,
            responsible_participant_ids=element.responsible_participant_ids,
        )
        for index, element in enumerate(current)
    ])
    db.commit()
    service.sync_todos_if_tracked(db, assignment)
    db.expire_all()
    assert _child(db, parent, org["Lea"]).due_date == today + timedelta(days=20)

    todo_routes.add_collective_members(parent.public_id, TodoCollectiveMemberAdd(participant_ids=[org["Anna"].public_id]), db=db, user=org["admin"])
    db.expire_all()
    anna = _child(db, parent, org["Anna"])
    element = db.scalar(select(SubmissionManualElement).where(SubmissionManualElement.assignment_id == assignment.id, SubmissionManualElement.name == "Anna"))
    assert element.window_end == today + timedelta(days=5) and anna.due_date == today + timedelta(days=5)
    assert (anna.fine_mode, anna.fine_fixed_amount) == ("fixed", Decimal("5.00"))
    assert db.scalar(select(func.count()).select_from(SubmissionManualElement).where(SubmissionManualElement.assignment_id == assignment.id)) == 4
