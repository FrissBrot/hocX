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
from datetime import date, timedelta

from sqlalchemy import Date, String, and_, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.policy import NotFound, register_verifier
from app.core.swiss_date import swiss_today
from app.models import Event, Participant, Protocol, ProtocolTodo, Template, TodoStatus
from app.models.entities import ProtocolTodoAssignee
from app.repositories.protocol_todo_repository import ProtocolTodoRepository, _assigned_to_participant
from app.services.access_service import AccessService
from app.services.content_access import INTERNAL as INTERNAL_LEVEL
from app.services.todo_collective_service import counts_as_work

OPEN_STATUS_CODES = ("open", "in_progress")


@dataclass(frozen=True)
class ListArgs:
    status: str | None = None  # "open" (offen + in Arbeit) | "done" | None
    only_mine: bool = False
    due_before: date | None = None
    tag: str | None = None
    # Textsuche (1.17): alle Wörter in Aufgabe, Beschreibung oder Tags (Gross/klein und Akzente egal)
    words: tuple[str, ...] = ()
    # Zuständige Person (Personen-ID, serverseitig aus dem Platzhalter aufgelöst); -1 = nichts
    assignee_id: int | None = None
    # Relative Zeiträume (1.18): hocX rechnet ab ``today`` (Schweizer Datum), nie das Modell
    overdue: bool = False
    due_within_days: int | None = None
    completed_within_days: int | None = None
    today: date | None = None
    # Nächste Sitzung (1.19): offen und fällig bis und mit ``next_session`` (inkl. überfälliger) oder
    # Fälligkeit «nächste Sitzung»; ``at_next_session`` nur die mit Fälligkeit «nächste Sitzung»
    # (= Gruppe «Bis nächste Sitzung» der App, todo-overview-utils.ts ``dueInfo``)
    until_next_session: bool = False
    at_next_session: bool = False
    next_session: date | None = None
    # 1.19 (QW10): nur Pendenzen aus Abgaben (ein Abgabefeld je Termin/Listeneintrag und Person)
    only_submissions: bool = False
    # 1.20 (F2): nur Pendenzen ohne zuständige Person; (F1) erfasst ab diesem Datum (z. B. seit der letzten Sitzung)
    unassigned: bool = False
    created_from: date | None = None

    @property
    def by_due(self) -> bool:
        return self.overdue or self.due_within_days is not None or self.until_next_session or self.at_next_session


def _mine(principal: ToolContext):
    user_id = principal.user.user_id
    linked = select(Participant.id).where(Participant.id == user_id, Participant.tenant_id == principal.tenant_id).limit(1).scalar_subquery()
    return or_(ProtocolTodo.assigned_user_id == user_id, _assigned_to_participant(linked))


def _assigned_to(person_id: int):
    return or_(ProtocolTodo.assigned_user_id == person_id, _assigned_to_participant(person_id))


def _unassigned():
    """Ohne zuständige Person: weder Haupt-Zuständige noch eine von mehreren (``protocol_todo_assignee``)."""
    return and_(ProtocolTodo.assigned_user_id.is_(None), ProtocolTodo.assigned_participant_id.is_(None),
                ~ProtocolTodo.id.in_(select(ProtocolTodoAssignee.protocol_todo_id)))


def last_session_date(db: Session, principal: ToolContext, today: date) -> date | None:
    """Datum der letzten abgeschlossenen, lesbaren Sitzung (Protokoll) bis heute - für «seit der letzten Sitzung»."""
    from app.claude_access.sources import protocols as protocol_source

    base = protocol_source._base(db, principal)  # noqa: SLF001 - dieselbe Leseregel wie protocols_list
    if base is None:
        return None
    readable = base.where(Protocol.protocol_date <= today).with_only_columns(Protocol.protocol_date).subquery()
    return db.scalar(select(func.max(readable.c.protocol_date)))


def per_person_open(db: Session, principal: ToolContext, args: ListArgs, *, today: date, limit: int) -> tuple[list[tuple[int, int, int]], int]:
    """Offene und überfällige Pendenzen je zuständiger Person (dieselbe Abfrage wie ``todos_list``), absteigend nach
    offenen; dazu die Anzahl offener ohne zuständige Person. Liefert ([(Person, offen, überfällig)], ohne_zustaendige)."""
    base = _query(db, principal, ListArgs(only_mine=args.only_mine, tag=args.tag, status="open"))
    if base is None:
        return [], 0
    due = cast(base.selected_columns.resolved_due_date, Date)
    rows = base.with_only_columns(ProtocolTodo.id.label("todo_id"), ProtocolTodo.assigned_participant_id.label("main"),
                                  ProtocolTodo.assigned_user_id.label("user_id"), due.label("due")).subquery()
    extra = select(ProtocolTodoAssignee.protocol_todo_id.label("todo_id"), ProtocolTodoAssignee.participant_id.label("person"))
    main = select(rows.c.todo_id, func.coalesce(rows.c.main, rows.c.user_id).label("person"))
    people = main.union(extra.where(ProtocolTodoAssignee.protocol_todo_id.in_(select(rows.c.todo_id)))).subquery()
    joined = (select(people.c.person, func.count(func.distinct(people.c.todo_id)),
                     func.count(func.distinct(people.c.todo_id)).filter(rows.c.due < today))
              .select_from(people).join(rows, rows.c.todo_id == people.c.todo_id)
              .where(people.c.person.is_not(None)).group_by(people.c.person)
              .order_by(func.count(func.distinct(people.c.todo_id)).desc(), people.c.person.asc()).limit(limit))
    result = [(int(person), int(open_count), int(overdue)) for person, open_count, overdue in db.execute(joined)]
    unassigned = int(db.scalar(select(func.count()).select_from(
        base.where(_unassigned()).with_only_columns(ProtocolTodo.id).subquery())) or 0)
    return result, unassigned


def _words_clause(words: tuple[str, ...]):
    """Jedes Wort in Aufgabe, Beschreibung (Notizen) oder Tags - wie die Volltextsuche der Dateien."""
    from app.core.sql_like import LIKE_ESCAPE, escape_like

    haystack = func.hocx_search_fold(func.concat_ws(
        " ", ProtocolTodo.task, func.coalesce(ProtocolTodo.notes, ""), cast(ProtocolTodo.tags, String)))
    return and_(*[haystack.like(func.concat("%", func.hocx_search_fold(escape_like(word)), "%"), escape=LIKE_ESCAPE)
                  for word in words])


def _tag_clause(tag: str):
    import json

    return ProtocolTodo.tags.op("@>")(cast(literal(json.dumps([tag]), type_=String), JSONB))


def _query(db: Session, principal: ToolContext, args: ListArgs | None = None):
    """Select der sichtbaren Pendenzen (mit den Spalten der App-Liste) oder None."""
    from app.claude_access.sources.photos import protocol_scope_for_user

    filters = principal.filters("todos")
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
        # ... freie Pendenzen sind fest «intern» (F8, wie policy.classification_allowed): Zählungen
        # (todo_stats) sehen so genau, was die Nachprüfung in emit durchliesse
        or_(ProtocolTodo.protocol_element_block_id.is_not(None),
            literal(principal.clearance.can_see(INTERNAL_LEVEL, tenant_id=principal.tenant_id))),
        # Sammelpendenz: je Person eine Zeile (Kind), die Eltern-Pendenz ohne Person entfällt
        counts_as_work(ProtocolTodo),
    )
    if filters.only_mine or args.only_mine:
        query = query.where(_mine(principal))
    if args.only_submissions:
        query = query.where(ProtocolTodo.submission_assignment_id.is_not(None))
    if args.unassigned:
        query = query.where(_unassigned())
    if args.created_from is not None:
        query = query.where(cast(ProtocolTodo.created_at, Date) >= args.created_from)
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
        # «bis» inklusive, auf dem aufgelösten Datum (1.19: vorher nur das eigene Datum - Pendenzen mit
        # Fälligkeit «nächste Sitzung» oder «zum Termin» fielen heraus)
        query = query.where(cast(query.selected_columns.resolved_due_date, Date) <= args.due_before)
    if args.words:
        query = query.where(_words_clause(args.words))
    if args.assignee_id is not None:
        query = query.where(_assigned_to(args.assignee_id))
    if args.overdue or args.due_within_days is not None or args.completed_within_days is not None:
        # Fällig wie todo_stats: das aufgelöste Datum der App-Liste (Datum, Termin, nächste/letzte Sitzung)
        today = args.today or swiss_today()
        due = cast(query.selected_columns.resolved_due_date, Date)
        if args.overdue:
            query = query.where(TodoStatus.code.in_(OPEN_STATUS_CODES), due < today)
        if args.due_within_days is not None:
            query = query.where(TodoStatus.code.in_(OPEN_STATUS_CODES), due >= today,
                                due <= today + timedelta(days=args.due_within_days))
        if args.completed_within_days is not None:
            query = query.where(TodoStatus.code == "done", ProtocolTodo.completed_at.is_not(None),
                                cast(ProtocolTodo.completed_at, Date) >= today - timedelta(days=args.completed_within_days))
    if args.until_next_session or args.at_next_session:
        marker = ProtocolTodo.due_marker == "next_session"
        if args.at_next_session:
            query = query.where(TodoStatus.code.in_(OPEN_STATUS_CODES), marker)
        if args.until_next_session:
            due = cast(query.selected_columns.resolved_due_date, Date)
            within = or_(marker, due <= args.next_session) if args.next_session is not None else marker
            query = query.where(TodoStatus.code.in_(OPEN_STATUS_CODES), within)
    return query


def next_session_date(db: Session, principal: ToolContext, today: date) -> date | None:
    """Datum der nächsten Sitzung: frühester Termin «nächste Sitzung» einer Vorlage (``template.next_event_id``,
    dieselbe Quelle wie die Fälligkeit «nächste Sitzung» der App) ab heute, nur Termine bis zur Stufe der
    Verbindung. None = keine nächste Sitzung erfasst."""
    return db.scalar(
        select(func.min(Event.event_date))
        .select_from(Template)
        .join(Event, Event.id == Template.next_event_id)
        .where(Template.tenant_id == principal.tenant_id, Event.tenant_id == principal.tenant_id,
               Event.event_date >= today, principal.clearance.allows(Event))
    )


def list_todos(db: Session, principal: ToolContext, args: ListArgs, *, offset: int, limit: int) -> list:
    query = _query(db, principal, args)
    if query is None:
        return []
    if args.by_due:
        # Überfällig / bald fällig: älteste Fälligkeit zuerst («am längsten überfällig» steht oben)
        order = (cast(query.selected_columns.resolved_due_date, Date).asc().nulls_last(), ProtocolTodo.id.asc())
    elif args.completed_within_days is not None:
        order = (ProtocolTodo.completed_at.desc().nulls_last(), ProtocolTodo.id.asc())
    else:
        order = (ProtocolTodo.todo_status_id.asc(), Protocol.protocol_date.desc().nulls_last(), ProtocolTodo.sort_index.asc(),
                 ProtocolTodo.id.asc())
    return list(db.execute(query.order_by(*order).offset(offset).limit(limit)).all())


def count(db: Session, principal: ToolContext, args: ListArgs | None = None) -> int:
    query = _query(db, principal, args)
    if query is None:
        return 0
    return int(db.scalar(select(func.count()).select_from(query.with_only_columns(ProtocolTodo.id).subquery())) or 0)


# Zeitfenster der Statistik (Tage ab heute)
STATS_WINDOWS = (7, 30)
STATS_PER_DAY_MAX = 60


def stats(db: Session, principal: ToolContext, args: ListArgs, *, today: date, per_day_days: int = 0, window_days: int = 0) -> dict:
    """Zahlen zu den Pendenzen, die ``todos_list`` mit denselben Argumenten (ohne Status/Fälligkeit)
    liefern würde - dieselbe Abfrage ``_query`` (Sichtbarkeit der App, nur abgeschlossene Protokolle,
    K4, Sammelpendenzen je Person, Filter der Verbindung). Nur Zahlen, keine Objekte, keine Namen.
    Fällig ist das aufgelöste Datum der App-Liste (Datum, Termin, nächste/letzte Sitzung)."""
    base = _query(db, principal, ListArgs(only_mine=args.only_mine, tag=args.tag))
    empty = {"gesamt": 0, "offen": 0, "in_arbeit": 0, "erledigt": 0, "abgebrochen": 0, "ueberfaellig": 0,
             "ohne_faelligkeit": 0, "erledigt_letzte_30_tage": 0, **{f"faellig_{days}_tage": 0 for days in STATS_WINDOWS}}
    window = {"fenster_tage": window_days, "faellig_im_fenster": 0, "erledigt_im_fenster": 0} if window_days else {}
    if base is None:
        return {**empty, **window, "je_tag": [] if per_day_days else None}
    columns = base.selected_columns
    rows = base.with_only_columns(
        ProtocolTodo.id.label("todo_id"), TodoStatus.code.label("status_code"),
        cast(columns.resolved_due_date, Date).label("due"), ProtocolTodo.completed_at.label("completed_at"),
    ).subquery()
    is_open = rows.c.status_code.in_(OPEN_STATUS_CODES)

    def counted(condition):
        return func.count().filter(condition)

    selects = [
        func.count().label("gesamt"),
        counted(is_open).label("offen"),
        counted(rows.c.status_code == "in_progress").label("in_arbeit"),
        counted(rows.c.status_code == "done").label("erledigt"),
        counted(rows.c.status_code == "cancelled").label("abgebrochen"),
        counted(and_(is_open, rows.c.due < today)).label("ueberfaellig"),
        counted(and_(is_open, rows.c.due.is_(None))).label("ohne_faelligkeit"),
        counted(and_(rows.c.status_code == "done", rows.c.completed_at.is_not(None),
                     cast(rows.c.completed_at, Date) >= today - timedelta(days=30))).label("erledigt_letzte_30_tage"),
    ] + [counted(and_(is_open, rows.c.due >= today, rows.c.due <= today + timedelta(days=days))).label(f"faellig_{days}_tage")
         for days in STATS_WINDOWS]
    if window_days:
        # Frei gewählter Zeitraum (1.18): fällig in den nächsten n Tagen bzw. erledigt in den letzten n Tagen
        selects += [
            counted(and_(is_open, rows.c.due >= today, rows.c.due <= today + timedelta(days=window_days))).label("faellig_im_fenster"),
            counted(and_(rows.c.status_code == "done", rows.c.completed_at.is_not(None),
                         cast(rows.c.completed_at, Date) >= today - timedelta(days=window_days))).label("erledigt_im_fenster"),
        ]
    result = {key: int(value or 0) for key, value in db.execute(select(*selects).select_from(rows)).one()._mapping.items()}
    per_day = None
    if per_day_days:
        end = today + timedelta(days=min(per_day_days, STATS_PER_DAY_MAX))
        per_day = [{"datum": due.isoformat(), "offen": int(number)} for due, number in db.execute(
            select(rows.c.due, func.count()).where(is_open, rows.c.due >= today, rows.c.due <= end)
            .group_by(rows.c.due).order_by(rows.c.due))]
    if window_days:
        result = {**{key: value for key, value in result.items() if key not in ("faellig_im_fenster", "erledigt_im_fenster")},
                  "fenster_tage": window_days, "faellig_im_fenster": result["faellig_im_fenster"],
                  "erledigt_im_fenster": result["erledigt_im_fenster"]}
    return {**result, "je_tag": per_day}


def verify(db: Session, principal: ToolContext, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    query = _query(db, principal)
    if query is None or not ids:
        return set()
    return set(db.scalars(query.with_only_columns(ProtocolTodo.public_id).where(ProtocolTodo.public_id.in_(list(dict.fromkeys(ids))))))


register_verifier("todos", verify)


def get_todo(db: Session, principal: ToolContext, todo_id: uuid.UUID):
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


_SUBMISSION_KIND = {"list": "Listeneintrag", "events": "Termin", "manual": "Abgabe"}


def submission_infos(db: Session, rows) -> dict[int, tuple[str, str]]:
    """(Titel der Abgabe, Art des Anlasses) je Abgabe der gelieferten Pendenzen (1.19, QW10) - nur Abgaben des
    Mandanten der Pendenz (die Pendenz ist schon sichtbar; der Titel steht ohnehin in ihrer Aufgabe)."""
    from app.models.entities import SubmissionAssignment

    keys = {(row.ProtocolTodo.tenant_id, row.ProtocolTodo.submission_assignment_id) for row in rows
            if getattr(row.ProtocolTodo, "submission_assignment_id", None) is not None}
    if not keys:
        return {}
    result: dict[int, tuple[str, str]] = {}
    for tenant_id in {tenant for tenant, _ in keys}:
        ids = [assignment_id for tenant, assignment_id in keys if tenant == tenant_id]
        for row in db.execute(select(SubmissionAssignment.id, SubmissionAssignment.title, SubmissionAssignment.source_type)
                              .where(SubmissionAssignment.tenant_id == tenant_id, SubmissionAssignment.id.in_(ids))):
            result[row.id] = (row.title or "", _SUBMISSION_KIND.get(row.source_type, "Abgabe"))
    return result



def takeover_infos(db: Session, principal: ToolContext, rows) -> dict[int, tuple[str, date]]:
    """«Übernommen aus Termin …» (1.20, Todo-Übernahme): Titel und Datum des früheren Termins je Pendenz, nur
    wenn diese Verbindung den Termin zeigt (dieselbe Regel wie events_list: Freigabe, Zeitraum, Tags, Stufe)."""
    from app.claude_access.sources import events as event_source
    from app.models import Event

    ids = {row.ProtocolTodo.takeover_source_event_id for row in rows if getattr(row.ProtocolTodo, "takeover_source_event_id", None)}
    statement = event_source._query(principal) if ids else None
    if statement is None:
        return {}
    shown = {
        row.id: (row.title, row.event_date)
        for row in db.execute(statement.with_only_columns(Event.id, Event.title, Event.event_date).where(Event.id.in_(sorted(ids))))
    }
    return {
        row.ProtocolTodo.id: shown[row.ProtocolTodo.takeover_source_event_id]
        for row in rows if getattr(row.ProtocolTodo, "takeover_source_event_id", None) in shown
    }
