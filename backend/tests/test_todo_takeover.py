"""Pendenzen aus früherem Termin übernehmen (1.20, services/todo_takeover_service.py, Migration 3040).

Entscheide Nutzer 16.12.2026:
- Erkennung: gleicher Tag > ähnlicher Titel (Jahr normalisiert) > Kategorie; nur sichtbare, frühere Termine.
- Verknüpfte Pendenzen vorausgewählt, abgeleitete (Protokoll) angeboten, aber abgewählt.
- Neuzuweisung: Funktion zum Datum des ALTEN Termins → heutige Inhaber (mehrfach besetzt → alle);
  mehrere Funktionen → Name; sonst offen. Nie raten, ohne Personen-Sicht niemand.
- Status immer offen, Frist relativ, Sammelpendenz als Kollektiv, Herkunft gemerkt, keine Doppelübernahme.
- Fremde/unsichtbare Termine und Pendenzen: dieselbe Antwort.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import todo_takeover as routes
from app.core.permissions import P
from app.core.permissions_generated import CLASSIFICATION_LEVELS
from app.models import ProtocolTodo, TodoStatus
from app.models.entities import ListAssignment, ListEntry
from app.schemas.todo_takeover import TakeoverApply, TakeoverItem
from app.services import list_profile_service, todo_event_link, todo_takeover_assign
from app.services.event_visibility import EventReadScope
from app.services.protocol_todo_service import ProtocolTodoService
from app.services.task_package_service import set_todo_assignees, todo_assignee_ids
from app.services.todo_visibility import TodoReadScope
from tests.factories import (
    make_app_user, make_current_user, make_event, make_participant, make_protocol, make_protocol_element,
    make_protocol_element_block, make_template, make_tenant,
)

EDITOR = frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT, P.PARTICIPANTS_READ, P.TODOS_READ_ALL})
INTERNAL = CLASSIFICATION_LEVELS.index("internal")
service = ProtocolTodoService()
OLD = date(2025, 3, 15)
NEW = date.today() + timedelta(days=60)


def _status(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


def _todo(db, tenant_id: int, task: str, *, event=None, people=(), status="done", due_date=None, block_id=None, created_by=None):
    todo = ProtocolTodo(tenant_id=tenant_id, task=task, todo_status_id=_status(db, status), due_date=due_date,
                        due_event_id=event.id if event is not None else None, protocol_element_block_id=block_id,
                        created_by=created_by, tags=["anlass"])
    db.add(todo)
    db.flush()
    if people:
        set_todo_assignees(db, todo, list(people))
    return todo


def _functions(db, tenant_id: int):
    definition = list_profile_service.ensure_function_list(db, tenant_id)
    db.flush()
    label = next(c for c in definition.columns if c.id == definition.label_column_id)
    people = next(c for c in definition.columns if c.id == definition.responsible_column_id)
    return definition, label.key, people.key


def _function(db, tenant_id: int, name: str, holders: list[int]):
    definition, label_key, people_key = _functions(db, tenant_id)
    entry = ListEntry(list_definition_id=definition.id, values_json={
        label_key: {"value": name}, people_key: {"participant_ids": holders},
    })
    db.add(entry)
    db.flush()
    return definition, entry, people_key


def _journal(db, tenant_id: int, definition, entry, people_key: str, person_id: int, label: str, start: date, end: date | None = None):
    db.add(ListAssignment(tenant_id=tenant_id, list_definition_id=definition.id, list_entry_id=entry.id, column_key=people_key,
                          user_id=person_id, label_text=label, valid_from=start, valid_to=end))
    db.flush()


@pytest.fixture
def club(db):
    tenant = make_tenant(db, "Organisation Übernahme")
    editor = make_app_user(db, "editor-uebernahme@example.com", tenant_id=tenant.id, first_name="Eva", last_name="Editor")
    user = make_current_user(tenant.id, user_id=editor.id, permissions=EDITOR)
    old = make_event(db, tenant.id, "Leiteranlass 2025", event_date=OLD)
    old.tag = "Leiteranlass"
    new = make_event(db, tenant.id, "Leiteranlass 2027", event_date=NEW)
    new.tag = "Leiteranlass"
    db.flush()
    return tenant, user, old, new


# ── Neuzuweisung ─────────────────────────────────────────────────────────────────────────────


def _propose(db, tenant_id, user, people, *, see=True):
    return todo_takeover_assign.propose(db, tenant_id=tenant_id, user=user, old_person_ids=people, old_date=OLD,
                                        today=date.today(), can_see_people=see)


def test_function_at_old_date_goes_to_todays_holder(db, club):
    tenant, user, *_ = club
    anna, bea = make_participant(db, tenant.id, "Anna Alt"), make_participant(db, tenant.id, "Bea Neu")
    definition, entry, key = _function(db, tenant.id, "Kassier", [bea.id])
    _journal(db, tenant.id, definition, entry, key, anna.id, "Kassier", date(2024, 1, 1), date(2026, 1, 1))
    _journal(db, tenant.id, definition, entry, key, bea.id, "Kassier", date(2026, 1, 1))

    result = _propose(db, tenant.id, user, [anna.id])
    assert result.participant_ids == [bea.id]
    assert [(r.code, r.function) for r in result.reasons] == [("function", "Kassier")]


def test_function_held_by_several_proposes_all(db, club):
    tenant, user, *_ = club
    anna, bea, carl = (make_participant(db, tenant.id, name) for name in ("Anna", "Bea", "Carl"))
    definition, entry, key = _function(db, tenant.id, "Material", [bea.id, carl.id])
    _journal(db, tenant.id, definition, entry, key, anna.id, "Material", date(2024, 1, 1), date(2025, 12, 31))

    result = _propose(db, tenant.id, user, [anna.id])
    assert result.participant_ids == [bea.id, carl.id]
    assert result.reasons[0].code == "function_multi"


def test_several_functions_fall_back_to_the_same_person(db, club):
    tenant, user, *_ = club
    anna, bea = make_participant(db, tenant.id, "Anna"), make_participant(db, tenant.id, "Bea")
    definition, kasse, key = _function(db, tenant.id, "Kassier", [bea.id])
    _, aktuar, _ = _function(db, tenant.id, "Aktuar", [bea.id])
    _journal(db, tenant.id, definition, kasse, key, anna.id, "Kassier", date(2024, 1, 1))
    _journal(db, tenant.id, definition, aktuar, key, anna.id, "Aktuar", date(2024, 1, 1))

    result = _propose(db, tenant.id, user, [anna.id])
    assert result.participant_ids == [anna.id]
    assert result.reasons[0].code == "same_person"


def test_function_only_after_old_date_does_not_count(db, club):
    """Stichtag = altes Termindatum: eine Funktion, die erst danach begann, zählt nicht."""
    tenant, user, *_ = club
    anna, bea = make_participant(db, tenant.id, "Anna"), make_participant(db, tenant.id, "Bea")
    definition, entry, key = _function(db, tenant.id, "Kassier", [bea.id])
    _journal(db, tenant.id, definition, entry, key, anna.id, "Kassier", date(2025, 6, 1))
    assert _propose(db, tenant.id, user, [anna.id]).participant_ids == [anna.id]


def test_vacant_function_and_person_gone_stays_open(db, club):
    tenant, user, *_ = club
    anna = make_participant(db, tenant.id, "Anna")
    definition, entry, key = _function(db, tenant.id, "Kassier", [])
    _journal(db, tenant.id, definition, entry, key, anna.id, "Kassier", date(2024, 1, 1), date(2025, 12, 31))
    anna.is_active = False
    db.flush()

    result = _propose(db, tenant.id, user, [anna.id])
    assert result.participant_ids == []
    assert [(r.code, r.function) for r in result.reasons] == [("vacant", "Kassier")]


def test_person_left_without_function_stays_open(db, club):
    tenant, user, *_ = club
    anna = make_participant(db, tenant.id, "Anna")
    anna.left_at = date.today() - timedelta(days=1)
    db.flush()
    result = _propose(db, tenant.id, user, [anna.id])
    assert result.participant_ids == [] and result.reasons[0].code == "gone"


def test_without_people_visibility_nobody_is_proposed(db, club):
    tenant, user, *_ = club
    anna = make_participant(db, tenant.id, "Anna")
    result = _propose(db, tenant.id, user, [anna.id], see=False)
    assert result.participant_ids == [] and result.reasons[0].code == "hidden"
    assert _propose(db, tenant.id, user, []).reasons[0].code == "none"


# ── Kandidaten ───────────────────────────────────────────────────────────────────────────────


def test_candidates_rank_tag_then_title_and_hint(db, club):
    tenant, user, old, new = club
    other_tenant = make_tenant(db, "Organisation Übernahme fremd")
    similar = make_event(db, tenant.id, "Leiteranlass 2023", event_date=date(2023, 3, 10))
    unrelated = make_event(db, tenant.id, "Papiersammlung", event_date=date(2025, 9, 1))
    future = make_event(db, tenant.id, "Leiteranlass 2029", event_date=NEW + timedelta(days=700))
    secret = make_event(db, tenant.id, "Leiteranlass geheim", event_date=date(2025, 1, 1))
    secret.tag = "Leiteranlass"
    secret.classification = INTERNAL + 1
    foreign = make_event(db, other_tenant.id, "Leiteranlass 2025", event_date=OLD)
    db.flush()
    for event in (old, similar, unrelated, future, secret):
        _todo(db, tenant.id, f"Aufgabe {event.title}", event=event)
    _todo(db, other_tenant.id, "Fremd", event=foreign)

    result = routes.takeover_candidates(new.public_id, db=db, user=user)
    assert [(c.title, c.match) for c in result.suggestions] == [("Leiteranlass 2025", "tag"), ("Leiteranlass 2023", "title")]
    assert [c.title for c in result.others] == ["Papiersammlung"]
    assert result.hint is not None and result.hint.title == "Leiteranlass 2025" and result.hint.preselect_count == 1


def test_candidates_for_foreign_or_hidden_target_are_404(db, club):
    tenant, user, old, new = club
    other = make_tenant(db, "Organisation Übernahme andere")
    foreign = make_event(db, other.id, "Fremder Termin")
    with pytest.raises(HTTPException) as exc:
        routes.takeover_candidates(foreign.public_id, db=db, user=user)
    assert exc.value.status_code == 404
    new.classification = INTERNAL + 1
    db.flush()
    with pytest.raises(HTTPException) as hidden:
        routes.takeover_candidates(new.public_id, db=db, user=user)
    assert hidden.value.status_code == 404


def test_candidates_need_edit_permission(db, club):
    tenant, _, _, new = club
    reader = make_current_user(tenant.id, permissions=frozenset({P.MEETINGS_READ}))
    with pytest.raises(HTTPException) as exc:
        routes.takeover_candidates(new.public_id, db=db, user=reader)
    assert exc.value.status_code == 403


# ── Vorschlag und Übernahme ─────────────────────────────────────────────────────────────────


def _protocol_todo(db, tenant_id: int, event, task: str):
    template = make_template(db, tenant_id, "Leiterhock")
    protocol = make_protocol(db, tenant_id, template.id, protocol_date=event.event_date)
    protocol.event_id = event.id
    db.flush()
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="todo")
    return _todo(db, tenant_id, task, block_id=block.id)


def test_proposal_preselects_linked_and_shifts_due_dates(db, club):
    tenant, user, old, new = club
    anna = make_participant(db, tenant.id, "Anna")
    linked = _todo(db, tenant.id, "Saal reservieren", event=old, people=[anna.id])
    dated = _todo(db, tenant.id, "Einladung verschicken", people=[anna.id], due_date=OLD - timedelta(days=21))
    dated.takeover_event_id = old.id
    db.flush()
    from_protocol = _protocol_todo(db, tenant.id, old, "Protokoll-Pendenz")
    cancelled = _todo(db, tenant.id, "Abgebrochen", event=old, status="cancelled")

    proposal = routes.takeover_proposal(new.public_id, source=old.public_id, db=db, user=user)
    rows = {row.task: row for row in proposal.rows}
    assert cancelled.task not in rows
    assert rows[linked.task].preselected and rows[linked.task].due_event and rows[linked.task].kind == "linked"
    assert rows[dated.task].preselected and rows[dated.task].due_date == NEW - timedelta(days=21)
    assert rows[dated.task].offset_days == -21
    assert rows[from_protocol.task].kind == "protocol" and not rows[from_protocol.task].preselected
    assert rows[linked.task].assignee_ids == [anna.public_id]


def test_apply_creates_open_todos_once_with_origin_and_audit(db, club):
    tenant, user, old, new = club
    anna, bea = make_participant(db, tenant.id, "Anna"), make_participant(db, tenant.id, "Bea")
    linked = _todo(db, tenant.id, "Saal reservieren", event=old, people=[anna.id])
    payload = TakeoverApply(source_event_id=old.public_id, items=[
        TakeoverItem(source_todo_id=linked.public_id, task="Saal reservieren (neu)", assignee_ids=[bea.public_id], due_event=True),
    ])

    result = routes.takeover_apply(new.public_id, payload, db=db, user=user)
    assert (result.created, result.skipped) == (1, 0)
    copy = db.scalar(select(ProtocolTodo).where(ProtocolTodo.takeover_event_id == new.id))
    assert copy.task == "Saal reservieren (neu)" and copy.todo_status_id == _status(db, "open") and copy.completed_at is None
    assert (copy.due_event_id, copy.takeover_source_event_id, copy.takeover_source_todo_id) == (new.id, old.id, linked.id)
    assert todo_assignee_ids(db, copy.id) == [bea.id]
    assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action = 'todo.taken_over' AND entity_id = :id"), {"id": new.id}) == 1
    # Der Termin kennt die Pendenz, der Hinweis entfällt, eine zweite Übernahme überspringt sie
    assert todo_event_link.event_id_of(copy) == new.id
    assert routes.takeover_candidates(new.public_id, db=db, user=user).hint is None
    again = routes.takeover_apply(new.public_id, payload, db=db, user=user)
    assert (again.created, again.skipped) == (0, 1)
    proposal = routes.takeover_proposal(new.public_id, source=old.public_id, db=db, user=user)
    assert proposal.rows[0].already_taken and not proposal.rows[0].preselected


def test_apply_relative_date_belongs_to_new_event_and_shows_origin(db, club):
    tenant, user, old, new = club
    linked = _todo(db, tenant.id, "Material", event=old)
    payload = TakeoverApply(source_event_id=old.public_id, items=[
        TakeoverItem(source_todo_id=linked.public_id, task="Material", due_date=NEW - timedelta(days=3)),
    ])
    routes.takeover_apply(new.public_id, payload, db=db, user=user)
    scope = EventReadScope(tenant_id=tenant.id, max_level=INTERNAL, detail_level=INTERNAL)
    items = [item for item in service.list_todos_for_tenant(db, tenant.id, todo_scope=TodoReadScope.whole_tenant(tenant.id), event_scope=scope)
             if item.task == "Material" and item.due_date is not None]
    assert items[0].linked_event.id == new.public_id and items[0].linked_event.via == "takeover"
    assert items[0].taken_over_from.title == "Leiteranlass 2025"


def test_apply_collective_stays_collective(db, club):
    tenant, user, old, new = club
    anna, bea = make_participant(db, tenant.id, "Anna"), make_participant(db, tenant.id, "Bea")
    parent = _todo(db, tenant.id, "Beitrag zahlen", event=old, people=[anna.id])
    from app.services import todo_collective_service
    todo_collective_service.make_collective(db, parent, [anna.id], repository=service.repository, actor_user_id=None)
    row = routes.takeover_proposal(new.public_id, source=old.public_id, db=db, user=user).rows[0]
    assert row.collective
    routes.takeover_apply(new.public_id, TakeoverApply(source_event_id=old.public_id, items=[
        TakeoverItem(source_todo_id=parent.public_id, task="Beitrag zahlen", assignee_ids=[anna.public_id, bea.public_id], due_event=True),
    ]), db=db, user=user)
    copy = db.scalar(select(ProtocolTodo).where(ProtocolTodo.takeover_event_id == new.id))
    assert copy.completion_mode == "individual"
    children = db.scalars(select(ProtocolTodo.assigned_participant_id).where(ProtocolTodo.parent_id == copy.id)).all()
    assert sorted(children) == sorted([anna.id, bea.id])


def test_apply_rejects_todo_of_another_event(db, club):
    tenant, user, old, new = club
    not_of_event = _todo(db, tenant.id, "Andere Pendenz")
    with pytest.raises(HTTPException) as unknown:
        routes.takeover_apply(new.public_id, TakeoverApply(source_event_id=old.public_id, items=[
            TakeoverItem(source_todo_id=not_of_event.public_id, task="x")]), db=db, user=user)
    assert unknown.value.status_code == 409 and unknown.value.detail["code"] == "takeover_todo_unavailable"


def test_apply_rejects_person_of_another_tenant(db, club):
    tenant, user, old, new = club
    other = make_tenant(db, "Organisation Übernahme Fremdperson")
    stranger = make_participant(db, other.id, "Fremd")
    linked = _todo(db, tenant.id, "Saal", event=old)
    with pytest.raises(HTTPException) as person:
        routes.takeover_apply(new.public_id, TakeoverApply(source_event_id=old.public_id, items=[
            TakeoverItem(source_todo_id=linked.public_id, task="Saal", assignee_ids=[stranger.public_id])]), db=db, user=user)
    assert person.value.status_code == 400 and person.value.detail["code"] == "todo_assignee_unavailable"


def test_invisible_source_todos_are_not_offered(db, club):
    """Ohne «Alle Pendenzen sehen» nur eigene/zugewiesene Pendenzen (kein Existenz-Orakel)."""
    tenant, _, old, new = club
    editor = make_app_user(db, "eingeschraenkt-uebernahme@example.com", tenant_id=tenant.id)
    limited = make_current_user(tenant.id, user_id=editor.id, permissions=frozenset({P.MEETINGS_READ, P.MEETINGS_EDIT}))
    _todo(db, tenant.id, "Fremde Pendenz", event=old)
    mine = _todo(db, tenant.id, "Eigene Pendenz", event=old, created_by=editor.id)
    proposal = routes.takeover_proposal(new.public_id, source=old.public_id, db=db, user=limited)
    assert [row.task for row in proposal.rows] == [mine.task]
    assert proposal.can_see_people is False and proposal.rows[0].reasons[0].code == "none"


def test_clone_keeps_takeover_origin_within_the_new_tenant(db, club):
    from app.models import Event
    from app.services.tenant_clone_service import TenantCloneService

    tenant, user, old, new = club
    linked = _todo(db, tenant.id, "Saal", event=old)
    routes.takeover_apply(new.public_id, TakeoverApply(source_event_id=old.public_id, items=[
        TakeoverItem(source_todo_id=linked.public_id, task="Saal", due_event=True)]), db=db, user=user)
    cloned = TenantCloneService().clone_full(db, tenant.id, "Übernahme (Kopie)")
    copy = db.scalar(select(ProtocolTodo).where(ProtocolTodo.tenant_id == cloned.id, ProtocolTodo.takeover_event_id.is_not(None)))
    target = db.get(Event, copy.takeover_event_id)
    source_todo = db.get(ProtocolTodo, copy.takeover_source_todo_id)
    assert target.tenant_id == cloned.id and target.title == "Leiteranlass 2027"
    assert db.get(Event, copy.takeover_source_event_id).tenant_id == cloned.id
    assert source_todo.tenant_id == cloned.id and source_todo.task == "Saal"
