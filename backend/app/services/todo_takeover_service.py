"""Pendenzen eines früheren, ähnlichen Termins übernehmen (hocX 1.20).

Konzept ``2026-12-16-termin-todo-uebernahme-KONZEPT.md`` mit den Entscheiden vom 16.12.2026:

- **Erkennung:** manuell wählbarer früherer Termin plus automatische Vorschläge, Rang gleicher Tag >
  ähnlicher Titel (Jahreszahlen entfernt, ``public.similarity`` ≥ 0.4) > gleiche Kategorie/Gremium;
  neuester zuerst. Nur Termine, die die Person sieht, vor dem neuen Termin, mit sichtbaren Pendenzen.
- **Pendenzen eines Termins:** «zugehörig» nach ``todo_event_link`` (Frist = Termin, früher übernommen)
  sind vorausgewählt; abgeleitete (aus dem Protokoll des Termins, Aufgabenpaket für den Termin, Abgabe)
  werden angeboten, aber abgewählt. Nur sichtbare (``todo_read_scope``), keine abgebrochenen, keine zum
  Löschen markierten; Sammelpendenzen als Ganzes (Eltern-Pendenz, Kinder nie einzeln).
- **Übernahme:** neue, lose Kopie (Snapshot): Text, Tags, Verweis-Link (nicht aus Abgaben), neu
  zugewiesene Verantwortliche (``todo_takeover_assign``), Frist relativ zum neuen Termindatum, Status
  immer offen. Keine Dateien (nur Verweis über ``takeover_source_todo_id``), keine Bussen, keine
  Paket-/Abgabe-/Protokoll-Herkunft. Herkunft dauerhaft (Migration 3030), dieselbe frühere Pendenz
  höchstens einmal je Termin (Teil-Unique-Index). Alles in einer Transaktion, nur auf ausdrückliches
  «Übernehmen».
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import and_, case, func, literal, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.swiss_date import swiss_today
from app.models import Event, Participant, ProtocolTodo
from app.models.entities import (
    Protocol, ProtocolElement, ProtocolElementBlock, ProtocolTodoFile, TodoStatus,
)
from app.notifications import todos as todo_notifications
from app.repositories.protocol_todo_repository import ProtocolTodoRepository
from app.schemas.todo_takeover import (
    TakeoverApply, TakeoverCandidate, TakeoverCandidates, TakeoverEventRef, TakeoverProposal, TakeoverReason, TakeoverRow,
)
from app.services import public_id_service, todo_collective_service, todo_event_link, todo_takeover_assign
from app.services.event_visibility import event_read_scope
from app.services.task_package_service import set_todo_assignees, todo_assignee_ids
from app.services.todo_visibility import TodoReadScope, todo_read_scope

KIND_LINKED = "linked"
KIND_PROTOCOL = "protocol"
KIND_PACKAGE = "package"
KIND_SUBMISSION = "submission"

TITLE_SIMILARITY_MIN = 0.4
SUGGESTIONS_MAX = 5
OTHERS_MAX = 50
# Kandidaten, die vor dem Zählen der Pendenzen betrachtet werden (je Liste)
_SCAN_MAX = 60


class TakeoverError(ValueError):
    """Erwarteter, kuratierter Fehler (Route: 400/404/409 mit Code)."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass
class _Ctx:
    tenant_id: int
    todo_scope: TodoReadScope
    today: date


def _ctx(db: Session, user) -> _Ctx:
    return _Ctx(tenant_id=user.current_tenant_id, todo_scope=todo_read_scope(db, user), today=swiss_today())


def kind_of(todo: ProtocolTodo) -> str:
    if todo.submission_assignment_id is not None:
        return KIND_SUBMISSION
    if todo.task_package_item_id is not None:
        return KIND_PACKAGE
    if todo.protocol_element_block_id is not None:
        return KIND_PROTOCOL
    return KIND_LINKED


def _closed_status_ids(db: Session) -> list[int]:
    return list(db.scalars(select(TodoStatus.id).where(TodoStatus.code == "cancelled")))


def _protocol_block_ids(event_ids):
    """Blöcke der Protokolle dieser Termine (Protocol.event_id ist Pflicht seit 1.16)."""
    return (
        select(ProtocolElementBlock.id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
        .where(Protocol.event_id.in_(event_ids))
    )


def _base_filters(db: Session, ctx: _Ctx) -> list:
    cancelled = _closed_status_ids(db)
    filters = [
        ProtocolTodo.tenant_id == ctx.tenant_id,
        ProtocolTodo.parent_id.is_(None),
        ProtocolTodo.pending_delete.is_(False),
        ctx.todo_scope.clause(),
    ]
    if cancelled:
        filters.append(ProtocolTodo.todo_status_id.not_in(cancelled))
    return filters


def source_todos(db: Session, ctx: _Ctx, event: Event) -> list[ProtocolTodo]:
    """Übernehmbare, für die Person sichtbare Pendenzen eines Termins (älteste zuerst)."""
    belongs = or_(
        todo_event_link.event_todo_clause(event.id),
        ProtocolTodo.protocol_element_block_id.in_(_protocol_block_ids([event.id])),
        and_(ProtocolTodo.task_package_item_id.is_not(None), ProtocolTodo.occurrence_key == f"event:{event.id}"),
    )
    return list(db.scalars(
        select(ProtocolTodo).where(belongs, *_base_filters(db, ctx)).order_by(ProtocolTodo.created_at, ProtocolTodo.id)
    ))


def _todo_counts(db: Session, ctx: _Ctx, event_ids: list[int], target_id: int) -> dict[int, tuple[int, int]]:
    """(übernehmbar, vorausgewählt) je Termin in wenigen Abfragen. Vorausgewählt = zugehörig (nicht
    abgeleitet) und noch nicht in den Zieltermin übernommen."""
    if not event_ids:
        return {}
    filters = _base_filters(db, ctx)
    pairs: dict[int, dict[int, bool]] = {}

    def add(rows):
        for event_id, todo_id, linked in rows:
            pairs.setdefault(event_id, {})
            pairs[event_id][todo_id] = pairs[event_id].get(todo_id, False) or bool(linked)

    linked_expr = and_(
        ProtocolTodo.protocol_element_block_id.is_(None), ProtocolTodo.task_package_item_id.is_(None),
        ProtocolTodo.submission_assignment_id.is_(None),
    )
    add(db.execute(select(ProtocolTodo.due_event_id, ProtocolTodo.id, linked_expr).where(ProtocolTodo.due_event_id.in_(event_ids), *filters)))
    add(db.execute(select(ProtocolTodo.takeover_event_id, ProtocolTodo.id, linked_expr).where(ProtocolTodo.takeover_event_id.in_(event_ids), *filters)))
    add(db.execute(
        select(Protocol.event_id, ProtocolTodo.id, literal(False))
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
        .where(Protocol.event_id.in_(event_ids), *filters)
    ))
    keys = {f"event:{event_id}": event_id for event_id in event_ids}
    add((keys[key], todo_id, False) for key, todo_id in db.execute(
        select(ProtocolTodo.occurrence_key, ProtocolTodo.id).where(
            ProtocolTodo.task_package_item_id.is_not(None), ProtocolTodo.occurrence_key.in_(list(keys)), *filters)
    ))
    all_ids = {todo_id for todos in pairs.values() for todo_id in todos}
    taken = _already_taken(db, target_id, all_ids)
    return {
        event_id: (len(todos), sum(1 for todo_id, linked in todos.items() if linked and todo_id not in taken))
        for event_id, todos in pairs.items()
    }


def _already_taken(db: Session, target_id: int, source_ids) -> set[int]:
    ids = sorted(set(source_ids))
    if not ids:
        return set()
    return set(db.scalars(select(ProtocolTodo.takeover_source_todo_id).where(
        ProtocolTodo.takeover_event_id == target_id, ProtocolTodo.takeover_source_todo_id.in_(ids), ProtocolTodo.parent_id.is_(None),
    )))


def _norm_title(value):
    """Titel ohne Ziffernfolgen (Jahreszahlen), gefaltet (Gross/klein, Akzente)."""
    return func.hocx_search_fold(func.btrim(func.regexp_replace(value, "[0-9]+", " ", "g")))


def readable_event(db: Session, user, event_public_id: uuid.UUID) -> Event:
    event = public_id_service.get_by_public_id(db, Event, event_public_id, tenant_id=user.current_tenant_id)
    if event is None or not event_read_scope(user).can_read(event):
        raise TakeoverError("event_not_found", "Termin nicht gefunden", 404)
    return event


def candidates(db: Session, user, target: Event) -> TakeoverCandidates:
    """Vorschläge (Tag/Titel) und weitere frühere Termine mit übernehmbaren Pendenzen."""
    ctx = _ctx(db, user)
    scope = event_read_scope(user)
    tag_match = (
        case((func.lower(func.coalesce(Event.tag, "")) == target.tag.lower(), 1), else_=0) if target.tag else literal(0)
    )
    similarity = func.public.similarity(_norm_title(Event.title), _norm_title(literal(target.title)))
    same_category = case((Event.event_category_id == target.event_category_id, 1), else_=0)
    same_group = case((Event.group_id == target.group_id, 1), else_=0) if target.group_id else literal(0)
    base = select(Event, tag_match.label("tag_match"), similarity.label("sim")).where(
        Event.tenant_id == ctx.tenant_id, scope.clause(), Event.id != target.id, Event.event_date < target.event_date,
    )
    matched = db.execute(
        base.where(or_(tag_match == 1, similarity >= TITLE_SIMILARITY_MIN))
        .order_by(tag_match.desc(), (similarity >= TITLE_SIMILARITY_MIN).desc(), same_category.desc(), same_group.desc(),
                  Event.event_date.desc(), Event.id.desc())
        .limit(_SCAN_MAX)
    ).all()
    recent = db.execute(base.order_by(Event.event_date.desc(), Event.id.desc()).limit(_SCAN_MAX * 2)).all()
    events = {row.Event.id: row for row in [*matched, *recent]}
    counts = _todo_counts(db, ctx, list(events), target.id)

    def item(row, match) -> TakeoverCandidate:
        todo_count, preselect = counts.get(row.Event.id, (0, 0))
        return TakeoverCandidate(id=row.Event.public_id, title=row.Event.title, event_date=row.Event.event_date, tag=row.Event.tag,
                                 todo_count=todo_count, preselect_count=preselect, match=match)

    suggestions = [
        item(row, "tag" if row.tag_match else "title") for row in matched if counts.get(row.Event.id, (0, 0))[0] > 0
    ][:SUGGESTIONS_MAX]
    suggested = {candidate.id for candidate in suggestions}
    others = [
        item(row, None) for row in recent if counts.get(row.Event.id, (0, 0))[0] > 0 and row.Event.public_id not in suggested
    ][:OTHERS_MAX]
    hint = next((candidate for candidate in suggestions[:1] if candidate.preselect_count > 0), None)
    return TakeoverCandidates(suggestions=suggestions, others=others, hint=hint)


def _old_people(db: Session, todo: ProtocolTodo) -> list[int]:
    if todo.completion_mode == todo_collective_service.INDIVIDUAL:
        return todo_collective_service.member_ids(db, todo.id)
    ids = todo_assignee_ids(db, todo.id)
    if not ids and todo.assigned_participant_id is not None:
        ids = [todo.assigned_participant_id]
    return list(dict.fromkeys(ids))


@dataclass
class _Due:
    due_date: date | None = None
    due_event: bool = False
    due_marker: str | None = None
    offset_days: int | None = None


def _due(db: Session, todo: ProtocolTodo, source: Event, target: Event) -> _Due:
    """Frist relativ zum neuen Termin: «= Termin» bleibt «= Termin», ein Datum behält den Abstand zum
    Termin, ein Marker bleibt, ohne Frist keine Frist."""
    if todo.due_event_id == source.id:
        return _Due(due_event=True, offset_days=0)
    if todo.due_marker:
        return _Due(due_marker=todo.due_marker)
    old = todo.due_date
    if old is None and todo.due_event_id is not None:
        old = db.scalar(select(Event.event_date).where(Event.id == todo.due_event_id, Event.tenant_id == todo.tenant_id))
    if old is None:
        return _Due()
    offset = (old - source.event_date).days
    return _Due(due_date=target.event_date + timedelta(days=offset), offset_days=offset)


def proposal(db: Session, user, source: Event, target: Event) -> TakeoverProposal:
    if source.id == target.id:
        raise TakeoverError("takeover_same_event", "Quelle und Ziel sind derselbe Termin.")
    ctx = _ctx(db, user)
    todos = source_todos(db, ctx, source)
    can_see_people = user.can(P.PARTICIPANTS_READ)
    fctx = todo_takeover_assign.function_context(db, ctx.tenant_id, user)
    taken = _already_taken(db, target.id, [todo.id for todo in todos])
    files = dict(db.execute(
        select(ProtocolTodoFile.protocol_todo_id, func.count()).where(ProtocolTodoFile.protocol_todo_id.in_([t.id for t in todos]))
        .group_by(ProtocolTodoFile.protocol_todo_id)
    ).all()) if todos else {}
    proposals = {
        todo.id: todo_takeover_assign.propose(
            db, tenant_id=ctx.tenant_id, user=user, old_person_ids=_old_people(db, todo), old_date=source.event_date,
            today=ctx.today, can_see_people=can_see_people, function_ctx=fctx,
        )
        for todo in todos
    }
    people = public_id_service.resolve_public_ids(db, Participant, sorted({pid for p in proposals.values() for pid in p.participant_ids}))
    rows: list[TakeoverRow] = []
    for todo in todos:
        kind = kind_of(todo)
        due = _due(db, todo, source, target)
        proposed = proposals[todo.id]
        rows.append(TakeoverRow(
            source_todo_id=todo.public_id, task=todo.task, kind=kind,
            preselected=kind == KIND_LINKED and todo.id not in taken, already_taken=todo.id in taken,
            collective=todo.completion_mode == todo_collective_service.INDIVIDUAL,
            assignee_ids=[people[pid] for pid in proposed.participant_ids if pid in people],
            reasons=[TakeoverReason(code=reason.code, function=reason.function) for reason in proposed.reasons],
            due_date=due.due_date, due_event=due.due_event, due_marker=due.due_marker, offset_days=due.offset_days,
            due_in_past=(due.due_date is not None and due.due_date < ctx.today) or (due.due_event and target.event_date < ctx.today),
            file_count=int(files.get(todo.id, 0)), tags=[str(tag) for tag in (todo.tags or [])],
        ))
    return TakeoverProposal(
        source=TakeoverEventRef(id=source.public_id, title=source.title, event_date=source.event_date),
        target=TakeoverEventRef(id=target.public_id, title=target.title, event_date=target.event_date),
        can_see_people=can_see_people, rows=rows,
    )


def _open_status_id(db: Session) -> int:
    return int(db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open")))


def apply(db: Session, user, source: Event, target: Event, payload: TakeoverApply) -> tuple[list[ProtocolTodo], int]:
    """Ausgewählte Pendenzen anlegen (ohne Commit; die Route committet nach dem Audit-Eintrag).
    Gibt die neuen Pendenzen und die Zahl der übersprungenen (schon übernommenen) zurück."""
    if source.id == target.id:
        raise TakeoverError("takeover_same_event", "Quelle und Ziel sind derselbe Termin.")
    ctx = _ctx(db, user)
    by_public = {todo.public_id: todo for todo in source_todos(db, ctx, source)}
    items = list({item.source_todo_id: item for item in payload.items}.values())
    unknown = [item for item in items if item.source_todo_id not in by_public]
    if unknown:
        # Unbekannte, fremde und unsichtbare Pendenzen: dieselbe Antwort (kein Existenz-Orakel)
        raise TakeoverError("takeover_todo_unavailable", "Eine Pendenz ist nicht (mehr) übernehmbar.", 409)
    people = public_id_service.resolve_internal_ids(
        db, Participant, [pid for item in items for pid in item.assignee_ids], tenant_id=ctx.tenant_id,
    )
    if any(pid not in people for item in items for pid in item.assignee_ids):
        raise TakeoverError("todo_assignee_unavailable", "Eine gewählte Person ist in dieser Organisation nicht verfügbar.")
    # Ziel-Zeilen sperren (gleichzeitige Übernahme in denselben Termin): der Teil-Unique-Index fängt den Rest
    db.scalar(select(Event.id).where(Event.id == target.id).with_for_update())
    taken = _already_taken(db, target.id, [by_public[item.source_todo_id].id for item in items])
    open_id = _open_status_id(db)
    sort_index = ProtocolTodoRepository().next_sort_index(db, None)
    created: list[ProtocolTodo] = []
    skipped = 0
    for item in items:
        old = by_public[item.source_todo_id]
        if old.id in taken:
            skipped += 1
            continue
        assignees = list(dict.fromkeys(people[pid] for pid in item.assignee_ids))
        collective = old.completion_mode == todo_collective_service.INDIVIDUAL and bool(assignees)
        due_event_id = target.id if item.due_event else None
        due_date = None if item.due_event else item.due_date
        due_marker = old.due_marker if (item.keep_marker and not item.due_event and item.due_date is None) else None
        todo = ProtocolTodo(
            tenant_id=ctx.tenant_id, protocol_element_block_id=None, sort_index=sort_index + len(created), task=item.task,
            todo_status_id=open_id, due_date=due_date, due_event_id=due_event_id, due_marker=due_marker,
            # Verweis-Link nur, wenn er nicht der Link einer früheren Abgabe ist
            reference_link=old.reference_link if old.submission_assignment_id is None else None,
            tags=list(old.tags or []), created_by=user.user_id,
            completion_mode=todo_collective_service.INDIVIDUAL if collective else todo_collective_service.SHARED,
            takeover_event_id=target.id, takeover_source_event_id=source.id, takeover_source_todo_id=old.id,
        )
        db.add(todo)
        db.flush()
        if collective:
            children = [todo_collective_service._new_child(todo, pid, status_id=open_id, completed_at=None) for pid in assignees]
            db.add_all(children)
            db.flush()
            for child in children:
                todo_notifications.on_assignees_added(db, child, [child.assigned_participant_id], actor_user_id=user.user_id)
        elif assignees:
            set_todo_assignees(db, todo, assignees)
            todo_notifications.on_assignees_added(db, todo, assignees, actor_user_id=user.user_id)
        created.append(todo)
    return created, skipped


def audit_details(source: Event, created: list[Any], skipped: int) -> dict:
    return {"source_event_id": str(source.public_id), "created": len(created), "skipped": skipped}
