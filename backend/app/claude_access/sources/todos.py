"""Pendenzen für den Claude-Zugriff (1.10, Plan 2.3/5; Bussen nie, Entwürfe nie).

Grundlage ist die Pendenzenliste der App (``ProtocolTodoRepository._base_todo_query``) mit dem
gekürzten Benutzer:

- Pendenzen aus Protokollen nur, wenn das Protokoll abgeschlossen und für die Person lesbar ist
  (``protocol_scope_for_user``: dieselbe Regel wie der Bereich Protokolle - auch eingeschränkte Leser
  sehen nie Entwürfe). Die App zeigt Pendenzen aus Entwürfen; über Claude bewusst nicht
  (Entscheid 11 sinngemäss: was in einem Entwurf steht, ist noch nicht beschlossen).
- Pendenzen ohne Protokoll: wie in der App (``AccessService.todo_read_scope``, 1.14): mit «Alle
  Pendenzen sehen» alle, sonst zugewiesene, selbst erstellte und automatische aus verwalteten
  Abgaben/Aufgabenpaketen - immer mit den Rechten des gekürzten Benutzers.
- Filter der Verbindung: nur eigene, nur offene, Tags (ODER).
- Sammelpendenz (1.14): je Person eine Zeile (Kind-Pendenz) mit der Zahl «x von y erledigt»; die
  Eltern-Pendenz ohne eigene Person entfällt. Wer nur sein Kind sieht, erfährt keine Namen anderer.

Bussen (Pendenzen-Bussen, Tarife, Beträge) sind nie Teil der Ausgabe - das Werkzeug baut die Felder
selbst und übernimmt nichts Fines-bezogenes (Plan 0.2, «Bussen nie»).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import String, cast, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.claude_access.policy import NotFound, Principal, register_verifier
from app.models import Participant, Protocol, ProtocolTodo, TodoStatus
from app.repositories.protocol_todo_repository import ProtocolTodoRepository, _assigned_to_participant
from app.services.access_service import AccessService
from app.services.todo_collective_service import counts_as_work

OPEN_STATUS_CODES = ("open", "in_progress")


@dataclass(frozen=True)
class ListArgs:
    status: str | None = None  # "open" (offen + in Arbeit) | "done" | None
    only_mine: bool = False
    due_before: date | None = None
    tag: str | None = None


def _mine(principal: Principal):
    user_id = principal.user.user_id
    linked = select(Participant.id).where(Participant.id == user_id, Participant.tenant_id == principal.tenant_id).limit(1).scalar_subquery()
    return or_(ProtocolTodo.assigned_user_id == user_id, _assigned_to_participant(linked))


def _tag_clause(tag: str):
    import json

    return ProtocolTodo.tags.op("@>")(cast(literal(json.dumps([tag]), type_=String), JSONB))


def _query(db: Session, principal: Principal, args: ListArgs | None = None):
    """Select der sichtbaren Pendenzen (mit den Spalten der App-Liste) oder None."""
    from app.claude_access.sources.photos import protocol_scope_for_user

    filters = principal.config.todos
    # 1.11: ohne Freigabe («nur meine», Tags oder «alle») zeigt der Bereich nichts
    if filters is None or not filters.has_release() or principal.area_denial("todos") is not None:
        return None
    args = args or ListArgs()
    scope = protocol_scope_for_user(db, principal.user)
    query, *_ = ProtocolTodoRepository()._base_todo_query()  # noqa: SLF001 - dieselbe Abfrage wie die Pendenzenliste
    query = query.where(
        ProtocolTodo.tenant_id == principal.tenant_id,
        ProtocolTodo.pending_delete.is_(False),
        # Dieselbe Sichtbarkeit wie die App (todo_read_scope) ...
        AccessService().todo_read_scope(db, principal.user).clause(),
        # ... und aus Protokollen zusätzlich nur abgeschlossene (über Claude nie Entwürfe)
        or_(ProtocolTodo.protocol_element_block_id.is_(None), scope.readable(Protocol.id)),
        # Harte Grenze K4: Pendenzen erben die Stufe ihres Protokolls - höchstens «intern»
        or_(ProtocolTodo.protocol_element_block_id.is_(None), principal.clearance.allows(Protocol)),
        # Sammelpendenz: je Person eine Zeile (Kind), die Eltern-Pendenz ohne Person entfällt
        counts_as_work(ProtocolTodo),
    )
    if filters.only_mine or args.only_mine:
        query = query.where(_mine(principal))
    if filters.only_open and args.status == "done":
        # Verbindung zeigt nur offene: «erledigte» ergibt eine leere Liste, nicht die offenen
        return query.where(literal(False))
    if filters.only_open or args.status == "open":
        query = query.where(TodoStatus.code.in_(OPEN_STATUS_CODES))
    elif args.status == "done":
        query = query.where(TodoStatus.code == "done")
    if filters.tags_any:
        query = query.where(or_(*[_tag_clause(tag) for tag in filters.tags_any]))
    if args.tag:
        query = query.where(_tag_clause(args.tag))
    if args.due_before is not None:
        query = query.where(ProtocolTodo.due_date <= args.due_before)
    return query


def list_todos(db: Session, principal: Principal, args: ListArgs, *, offset: int, limit: int) -> list:
    query = _query(db, principal, args)
    if query is None:
        return []
    return list(db.execute(query.order_by(
        ProtocolTodo.todo_status_id.asc(), Protocol.protocol_date.desc().nulls_last(), ProtocolTodo.sort_index.asc(), ProtocolTodo.id.asc(),
    ).offset(offset).limit(limit)).all())


def count(db: Session, principal: Principal) -> int:
    from sqlalchemy import func

    query = _query(db, principal)
    if query is None:
        return 0
    return int(db.scalar(select(func.count()).select_from(query.with_only_columns(ProtocolTodo.id).subquery())) or 0)


def verify(db: Session, principal: Principal, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    query = _query(db, principal)
    if query is None or not ids:
        return set()
    return set(db.scalars(query.with_only_columns(ProtocolTodo.public_id).where(ProtocolTodo.public_id.in_(list(dict.fromkeys(ids))))))


register_verifier("todos", verify)


def get_todo(db: Session, principal: Principal, todo_id: uuid.UUID):
    query = _query(db, principal)
    if query is None:
        raise NotFound()
    row = db.execute(query.where(ProtocolTodo.public_id == todo_id)).first()
    if row is None:
        raise NotFound()
    return row


def assignee_ids(row) -> list[int]:
    """Personen-IDs der Zuständigen (gleiche Reihenfolge wie ``assignee_names``) - für die
    Maskierung über ``Masker.label`` statt über die Namen."""
    ids = getattr(row, "assignee_ids", None)
    if ids:
        return [int(value) for value in ids if value is not None]
    participant_id = row.ProtocolTodo.assigned_participant_id
    return [int(participant_id)] if participant_id is not None else []


def assignee_names(row) -> list[str]:
    names = getattr(row, "assignee_names", None)
    if names:
        return [str(name) for name in names if name]
    return [row.assigned_participant_name] if row.assigned_participant_name else []
