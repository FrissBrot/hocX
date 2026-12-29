"""Eigene Aufgaben, Abgaben und Anmeldungen sowie der Abgaben-Stand (hocX 1.20, Analyse N11, N4, P1).

- ``obligations``: offene Pendenzen der fragenden Person (dieselbe Abfrage wie ``todos_list`` mit «nur meine»,
  Sichtbarkeit der App, nur abgeschlossene Protokolle) und Termine ab heute, zu denen sie eingeladen ist und noch
  nicht geantwortet hat (Anmeldeschluss nicht vorbei). Grundlage für das Werkzeug ``my_obligations`` und die
  Karte «Meine Woche» (P1, ohne Modell).
- ``submission_status``: Stand der Abgaben, die die Person in der App lesen darf (Reichweite von
  ``submissions.read``, von hocX vorab mit der App-Sitzung bestimmt): Frist, Anzahl Elemente offen/eingegangen und
  wer noch nicht abgegeben hat (offene Abgabe-Pendenzen). Nie Inhalte, Dateien oder Namen der Einreichenden
  (Entscheid A4 b) - Inhalte stammen von Aussenstehenden.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, lazyload

from app.claude_access.context import ToolContext
from app.claude_access.policy import register_verifier
from app.claude_access.sources import events as event_source
from app.claude_access.sources import todos as todo_source
from app.core.swiss_date import SWISS_TZ
from app.models import Event, ProtocolTodo, SubmissionAssignment, TodoStatus
from app.models.entities import EventAttendance

# Höchstens so viele eigene Pendenzen bzw. Einladungen liest hocX (eine Person hat weit weniger offen)
MAX_TODOS = 200
MAX_INVITES = 50
# Einladungen ohne Antwort: so weit voraus (Tage)
INVITE_HORIZON_DAYS = 120


@dataclass
class Obligations:
    rows: list = field(default_factory=list)
    submissions: dict[int, tuple[str, str]] = field(default_factory=dict)
    invites: list[tuple[Event, datetime | None]] = field(default_factory=list)
    total_todos: int = 0


def rsvp_deadline(event: Event) -> datetime | None:
    """Anmeldeschluss eines Termins (fester Zeitpunkt oder n Stunden vor Beginn), Schweizer Zeit."""
    if event.rsvp_deadline_at is not None:
        moment = event.rsvp_deadline_at
        return (moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)).astimezone(SWISS_TZ)
    if event.rsvp_deadline_hours is not None:
        start = datetime.combine(event.event_date, event.start_time or datetime.min.time()).replace(tzinfo=SWISS_TZ)
        return start - timedelta(hours=int(event.rsvp_deadline_hours))
    return None


def open_invites(db: Session, principal: ToolContext, today: date, *, until: date | None = None) -> list[tuple[Event, datetime | None]]:
    """Termine ab heute mit Anwesenheitserfassung, zu denen die Person eingeladen ist und noch nicht zu- oder
    abgesagt hat - nur sichtbare Termine (Leseregel von ``events_list``), ohne abgesagte und ohne «nicht mehr
    eingeladen», Anmeldeschluss noch nicht vorbei."""
    statement = event_source._query(principal, event_source.ListArgs(  # noqa: SLF001 - dieselbe Leseregel wie events_list
        date_from=today, date_to=until or today + timedelta(days=INVITE_HORIZON_DAYS), exclude_cancelled=True))
    if statement is None:
        return []
    mine = select(EventAttendance.event_id).where(
        EventAttendance.tenant_id == principal.tenant_id, EventAttendance.participant_id == principal.user.user_id,
        EventAttendance.no_longer_invited.is_(False), EventAttendance.rsvp.is_(None))
    events = list(db.scalars(statement.where(Event.attendance_enabled.is_(True), Event.id.in_(mine))
                             .order_by(Event.event_date.asc(), Event.start_time.asc().nulls_last(), Event.id.asc())
                             .limit(MAX_INVITES)))
    now = datetime.now(SWISS_TZ)
    result = []
    for event in events:
        deadline = rsvp_deadline(event)
        if deadline is not None and deadline < now:
            continue
        result.append((event, deadline))
    return result


def obligations(db: Session, principal: ToolContext, today: date, *, invites_until: date | None = None) -> Obligations:
    """Eigene offene Pendenzen (inkl. Abgaben und Sammelpendenzen) und offene Einladungen."""
    args = todo_source.ListArgs(only_mine=True, status="open", today=today)
    rows = todo_source.list_todos(db, principal, args, offset=0, limit=MAX_TODOS)
    total = todo_source.count(db, principal, args) if len(rows) >= MAX_TODOS else len(rows)
    return Obligations(rows=rows, submissions=todo_source.submission_infos(db, rows),
                       invites=open_invites(db, principal, today, until=invites_until), total_todos=total)


# ── Abgaben-Stand (N4) ─────────────────────────────────────────────────────────

OPEN_TODO_CODES = todo_source.OPEN_STATUS_CODES


@dataclass
class AssignmentStatus:
    assignment: SubmissionAssignment
    elements_total: int
    elements_submitted: int
    elements_closed: int
    open_people: list[int]
    open_people_total: int


def visible_assignments(db: Session, principal: ToolContext, scope: set[int] | None, *, active_only: bool = True,
                        limit: int = 30) -> list[SubmissionAssignment]:
    """Abgaben der Organisation, die die Person in der App lesen darf (``scope``: interne IDs, None = alle), höchstens
    bis zur Stufe des Kanals («intern»); neueste Frist zuerst ohne Frist zuletzt."""
    statement = (select(SubmissionAssignment).options(lazyload(SubmissionAssignment.links))
                 .where(SubmissionAssignment.tenant_id == principal.tenant_id, principal.clearance.allows(SubmissionAssignment)))
    if scope is not None:
        if not scope:
            return []
        statement = statement.where(SubmissionAssignment.id.in_(sorted(scope)))
    if active_only:
        statement = statement.where(SubmissionAssignment.is_active.is_(True))
    statement = statement.order_by(SubmissionAssignment.deadline.asc().nulls_last(), SubmissionAssignment.id.asc()).limit(limit)
    return list(db.scalars(statement))


def _open_people(db: Session, tenant_id: int, assignment_id: int) -> list[int]:
    """Personen mit offener Abgabe-Pendenz (je Element und Person eine Pendenz, ``sync_submission_todos``)."""
    rows = db.execute(
        select(ProtocolTodo.assigned_user_id, ProtocolTodo.assigned_participant_id)
        .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
        .where(ProtocolTodo.tenant_id == tenant_id, ProtocolTodo.submission_assignment_id == assignment_id,
               ProtocolTodo.pending_delete.is_(False), TodoStatus.code.in_(OPEN_TODO_CODES),
               or_(ProtocolTodo.assigned_user_id.is_not(None), ProtocolTodo.assigned_participant_id.is_not(None)))
    ).all()
    people = []
    for user_id, participant_id in rows:
        person = user_id if user_id is not None else participant_id
        if person is not None and int(person) not in people:
            people.append(int(person))
    return people


def assignment_status(db: Session, principal: ToolContext, assignment: SubmissionAssignment) -> AssignmentStatus:
    from app.services.submission_service import SubmissionService

    elements = SubmissionService().get_assignment_elements(db, assignment)
    people = _open_people(db, principal.tenant_id, assignment.id)
    return AssignmentStatus(
        assignment=assignment, elements_total=len(elements),
        elements_submitted=sum(1 for element in elements if element.status == "submitted"),
        elements_closed=sum(1 for element in elements if element.status == "closed"),
        open_people=people, open_people_total=len(people),
    )


def verify_status(db: Session, principal: ToolContext, ids: list) -> set:
    """Nachprüfung in ``emit`` (zweite Linie): nur Aufträge, die die Person in der App lesen darf (Scope der App-Sitzung),
    des eigenen Mandanten, bis zur Stufe des Kanals und nur mit Lesenachweis «Abgaben ansehen»."""
    from app.core.permissions import P

    if not ids or P.SUBMISSIONS_READ.value not in principal.read_proofs:
        return set()
    provider = getattr(principal, "submission_scope", None)
    scope = provider() if provider is not None else set()
    statement = select(SubmissionAssignment.public_id).where(
        SubmissionAssignment.public_id.in_(list(dict.fromkeys(ids))), SubmissionAssignment.tenant_id == principal.tenant_id,
        principal.clearance.allows(SubmissionAssignment))
    if scope is not None:
        if not scope:
            return set()
        statement = statement.where(SubmissionAssignment.id.in_(sorted(scope)))
    return set(db.scalars(statement))


register_verifier("submission_status", verify_status)
