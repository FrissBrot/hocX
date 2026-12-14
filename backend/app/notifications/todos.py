"""Benachrichtigungen zu Aufgaben (Todos).

Wann eine Aufgabe «freigegeben» ist und gemeldet wird (Vorgabe 2026-11-11):
- Aufgaben ohne Protokoll (auch aus Aufgabenpaketen und der Abgabebox): beim Erstellen bzw. wenn
  jemand neu verantwortlich wird.
- Aufgaben aus einem Protokoll: erst wenn das Protokoll abgeschlossen wird, dann alle offenen auf
  einmal. Danach (Aufgaben bleiben bearbeitbar) wie Aufgaben ohne Protokoll.

Erinnerungen (Loop todo_reminders, einmal täglich ab 07:00): «fällig in 3 Tagen» und «seit gestern
überfällig», je Aufgabe, Person und Fälligkeit nur einmal (dedupe). Wer sich selbst eine Aufgabe
gibt, bekommt dafür keine Mail.

Von Hand erinnert (todo.reminder_manual, 1.16): services/todo_reminder_service.py legt die
Benachrichtigung an; beim Versand gilt sie, solange die Pendenz offen ist und die Person noch
verantwortlich ist (unabhängig von der Fälligkeit).

Abgabe eingegangen (todo.submission_done): schliesst eine Einreichung in der Abgabebox die
Abgabe-Aufgabe, bekommen alle Verantwortlichen der Aufgabe eine Mail. Die Abgabebox schliesst über
den Datenbank-Trigger ``trg_sync_todo_status`` (Migration 0164), ohne Python-Code im Backend; der
Versand-Loop holt diese Fälle mit ``scan_submission_done`` nach. Von Hand erledigte Aufgaben lösen
keine Mail aus (es braucht eine passende Einreichung).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime, Text, case, cast, exists, literal, select
from sqlalchemy.orm import Session

from app.models import (
    Event,
    ListEntry,
    Notification,
    Protocol,
    ProtocolElement,
    ProtocolElementBlock,
    ProtocolTodo,
    ProtocolTodoAssignee,
    SubmissionManualElement,
    SubmissionUpload,
    TodoStatus,
)
from app.notifications import deferred, publish
from app.notifications.catalog import DUE_SOON_DAYS

TZ = ZoneInfo("Europe/Zurich")
OPEN_STATUS_CODES = ("open", "in_progress")
REMINDER_HOUR = 7


def _protocol_status(db: Session, todo: ProtocolTodo) -> str | None:
    if todo.protocol_element_block_id is None:
        return None
    return db.scalar(
        select(Protocol.status)
        .join(ProtocolElement, ProtocolElement.protocol_id == Protocol.id)
        .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
        .where(ProtocolElementBlock.id == todo.protocol_element_block_id)
    )


def released(db: Session, todo: ProtocolTodo) -> bool:
    """Ohne Protokoll immer, sonst erst ab «abgeschlossen»."""
    return todo.protocol_element_block_id is None or _protocol_status(db, todo) == "abgeschlossen"


def assignee_ids(db: Session, todo: ProtocolTodo) -> list[int]:
    ids = list(
        db.scalars(
            select(ProtocolTodoAssignee.participant_id)
            .where(ProtocolTodoAssignee.protocol_todo_id == todo.id)
            .order_by(ProtocolTodoAssignee.sort_index)
        )
    )
    return ids or ([todo.assigned_participant_id] if todo.assigned_participant_id else [])


def _is_open(db: Session, todo: ProtocolTodo) -> bool:
    return db.scalar(select(TodoStatus.code).where(TodoStatus.id == todo.todo_status_id)) in OPEN_STATUS_CODES


def on_assignees_added(db: Session, todo: ProtocolTodo, participant_ids: Iterable[int], *, actor_user_id: int | None = None) -> int:
    """Neue Verantwortliche einer Aufgabe melden - nur wenn die Aufgabe freigegeben und offen ist."""
    recipients = [pid for pid in participant_ids if pid is not None and pid != actor_user_id]
    if not recipients or todo.pending_delete or not _is_open(db, todo) or not released(db, todo):
        return 0
    return publish(db, kind="todo.assigned", tenant_id=todo.tenant_id, recipient_ids=recipients, subject_id=todo.id, dedupe=str(todo.id))


def on_protocol_closed(db: Session, protocol_id: int, *, actor_user_id: int | None = None) -> int:
    """Alle offenen Aufgaben des Protokolls an ihre Verantwortlichen melden (eine Sammelmail je Person)."""
    todos = db.scalars(
        select(ProtocolTodo)
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
        .where(ProtocolElement.protocol_id == protocol_id, TodoStatus.code.in_(OPEN_STATUS_CODES), ProtocolTodo.pending_delete.is_(False))
    ).all()
    created = 0
    for todo in todos:
        recipients = [pid for pid in assignee_ids(db, todo) if pid != actor_user_id]
        if recipients:
            created += publish(db, kind="todo.assigned", tenant_id=todo.tenant_id, recipient_ids=recipients, subject_id=todo.id, dedupe=str(todo.id))
    # Pendenzen-Bussen, die schon vor dem Abschluss entstanden sind (Aufgabe aus dem Entwurf
    # überfällig): «Busse erhalten» erst jetzt - gleicher dedupe-Schlüssel wie
    # fines.on_todo_fines_frozen, darum nach Wiedereröffnen und erneutem Abschluss keine zweite Mail.
    from app.models import TodoFine
    from app.notifications import fines as fine_notifications

    pending_fines = db.scalars(
        select(TodoFine)
        .join(ProtocolTodo, ProtocolTodo.id == TodoFine.protocol_todo_id)
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .where(ProtocolElement.protocol_id == protocol_id, TodoFine.status == "pending")
    ).all()
    created += fine_notifications.on_todo_fines_frozen(db, pending_fines)
    return created


# Einreichung und Abschluss liegen im selben Moment (Trigger) oder die Aufgabe übernimmt den
# Zeitpunkt der Einreichung (submission_service); etwas Spielraum für langsame Transaktionen.
SUBMISSION_MATCH_SLACK = timedelta(minutes=5)
# So weit zurück holt der Versand-Loop verpasste Abschlüsse nach (Loop gestoppt, Versand aus).
SUBMISSION_SCAN_WINDOW = timedelta(hours=24)


def on_submission_done(db: Session, todo: ProtocolTodo) -> int:
    """Abgabe eingegangen: alle Verantwortlichen der (jetzt erledigten) Abgabe-Aufgabe melden.
    Einmal je Abschluss (dedupe über completed_at); erneut nach Wiedereröffnen und neuer Abgabe."""
    if todo.submission_assignment_id is None or todo.completed_at is None or todo.pending_delete:
        return 0
    # Aufgaben aus einem noch nicht abgeschlossenen Protokoll: keine Mail (1.12.2, Entscheid B-5 -
    # die Aufgabe ist für Personen ohne «Entwürfe ansehen» noch gar nicht sichtbar).
    if not released(db, todo):
        return 0
    completed = todo.completed_at.astimezone(timezone.utc).isoformat()
    return publish(
        db, kind="todo.submission_done", tenant_id=todo.tenant_id, recipient_ids=assignee_ids(db, todo),
        subject_id=todo.id, payload={"completed": completed}, dedupe=f"{todo.id}:{completed}",
    )


def _matching_submission():
    """Gibt es eine Einreichung zum Element der Aufgabe, die zum Abschluss passt?"""
    element_ref = case(
        (SubmissionUpload.event_id.is_not(None), literal("event-") + cast(Event.public_id, Text)),
        (SubmissionUpload.list_entry_id.is_not(None), literal("entry-") + cast(ListEntry.public_id, Text)),
        # Weitere Elemente einer Einzelabgabe (0198); das Standard-Element bleibt «manual»
        (SubmissionUpload.manual_element_id.is_not(None), literal("manual-") + cast(SubmissionManualElement.public_id, Text)),
        else_=literal("manual"),
    )
    return exists(
        select(SubmissionUpload.id)
        .outerjoin(Event, Event.id == SubmissionUpload.event_id)
        .outerjoin(ListEntry, ListEntry.id == SubmissionUpload.list_entry_id)
        .outerjoin(SubmissionManualElement, SubmissionManualElement.id == SubmissionUpload.manual_element_id)
        .where(
            SubmissionUpload.assignment_id == ProtocolTodo.submission_assignment_id,
            SubmissionUpload.status == "submitted",
            SubmissionUpload.submitted_at.is_not(None),
            SubmissionUpload.submitted_at <= ProtocolTodo.completed_at + SUBMISSION_MATCH_SLACK,
            element_ref == ProtocolTodo.element_ref,
        )
    )


def scan_submission_done(db: Session, *, now: datetime | None = None) -> int:
    """Versand-Loop: von der Abgabebox (Trigger) erledigte Abgabe-Aufgaben melden, die noch keine
    Mail haben. Ohne Commit (der Loop committet)."""
    now = now or datetime.now(timezone.utc)
    already = exists(
        select(Notification.id).where(
            Notification.kind == "todo.submission_done",
            Notification.subject_id == ProtocolTodo.id,
            Notification.tenant_id == ProtocolTodo.tenant_id,
            # gleicher Abschluss (payload «completed», siehe on_submission_done)
            cast(Notification.payload["completed"].astext, DateTime(timezone=True)) == ProtocolTodo.completed_at,
        )
    )
    todos = db.scalars(
        select(ProtocolTodo)
        .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
        .where(
            ProtocolTodo.submission_assignment_id.is_not(None),
            ProtocolTodo.pending_delete.is_(False),
            TodoStatus.code == "done",
            ProtocolTodo.completed_at >= now - SUBMISSION_SCAN_WINDOW,
            ~already,
            _matching_submission(),
        )
    ).all()
    return sum(on_submission_done(db, todo) for todo in todos)


def now_local() -> datetime:
    return datetime.now(TZ)


def scan_reminders(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Loop todo_reminders: Erinnerungen für heute anlegen (ab 07:00 Ortszeit, idempotent)."""
    from app.repositories.protocol_todo_repository import ProtocolTodoRepository

    now = now or now_local()
    if now.timetz().replace(tzinfo=None) < time(REMINDER_HOUR):
        return {"due_soon": 0, "overdue": 0, "fine_upcoming": 0}
    today = now.date()
    due_soon, overdue = today + timedelta(days=DUE_SOON_DAYS), today - timedelta(days=1)
    query, *_ = ProtocolTodoRepository()._base_todo_query()
    query = query.where(
        ProtocolTodo.pending_delete.is_(False),
        TodoStatus.code.in_(OPEN_STATUS_CODES),
        ProtocolTodo.due_date.in_((due_soon, overdue)) | ProtocolTodo.due_event_id.is_not(None) | ProtocolTodo.due_marker.is_not(None),
        ProtocolTodo.protocol_element_block_id.is_(None) | (Protocol.status == "abgeschlossen"),
    )
    from app.notifications.dispatch import preference_enabled
    from app.notifications.fines import UpcomingCalculator

    counts = {"due_soon": 0, "overdue": 0, "fine_upcoming": 0}
    calculator = UpcomingCalculator(db)
    for row in db.execute(query):
        todo: ProtocolTodo = row[0]
        due: date | None = row.resolved_due_date
        kind = "todo.due_soon" if due == due_soon else "todo.overdue" if due == overdue else None
        if kind is None:
            continue
        recipients = list(row.assignee_ids or []) or ([todo.assigned_participant_id] if todo.assigned_participant_id else [])
        if kind == "todo.due_soon":
            # Droht bei Verspätung eine Busse, ersetzt «Busse droht» die normale Erinnerung (nichts
            # doppelt) - nur bei Personen, die Bussen-Mails nicht abgeschaltet haben.
            fined = [pid for pid in recipients if preference_enabled(db, pid, "fines") and calculator.steps(todo, pid)[0]]
            if fined:
                counts["fine_upcoming"] += publish(
                    db, kind="fine.upcoming", tenant_id=todo.tenant_id, recipient_ids=fined, subject_id=todo.id,
                    payload={"due": due.isoformat()}, dedupe=f"{todo.id}:{due.isoformat()}",
                )
                recipients = [pid for pid in recipients if pid not in fined]
        counts[kind.split(".")[1]] += publish(
            db, kind=kind, tenant_id=todo.tenant_id, recipient_ids=recipients, subject_id=todo.id,
            payload={"due": due.isoformat()}, dedupe=f"{todo.id}:{due.isoformat()}",
        ) if recipients else 0
    db.commit()
    return counts


# ── Beim Versand ─────────────────────────────────────────────────────


def _submission_links(db: Session, rows: dict, recipient_id: int, base_url: str | None) -> dict[int, tuple[str, str]]:
    """Persönlicher Abgabe-Link je Abgabe-Aufgabe (submission_access_service): erst beim Versand
    erzeugt, nur im URL-Fragment. Auch für Personen ohne Login - es ist ihr einziger Weg."""
    from app.models import SubmissionAssignment
    from app.services import submission_access_service

    links: dict[int, tuple[str, str]] = {}
    if not base_url:
        return links
    for todo_id, row in rows.items():
        todo = row[0]
        if not todo.submission_assignment_id or not todo.element_ref:
            continue
        assignment = db.get(SubmissionAssignment, todo.submission_assignment_id)
        if assignment is None or assignment.tenant_id != todo.tenant_id:
            continue
        token = submission_access_service.issue(db, assignment=assignment, element_ref=todo.element_ref, participant_id=recipient_id)
        if token:
            links[todo_id] = (f"{base_url}/abgabe/verwalten#{token}", assignment.owner_access)
    return links


# Erinnerungen mit festem Text gelten nur am Tag, für den der Text stimmt: «in 3 Tagen fällig» am
# dritten Tag vor, «seit gestern überfällig» am Tag nach der Fälligkeit. Lagen sie länger in der
# Warteschlange (Versand aus, SMTP-Störung), standen sonst beide für dieselbe Aufgabe in einer Mail.
_REMINDER_DAY_OFFSET = {"todo.due_soon": -DUE_SOON_DAYS, "todo.overdue": 1}
# Von Hand erinnert (1.16, todo_reminder_service): gilt unabhängig von der Fälligkeit
MANUAL_REMINDER_KIND = "todo.reminder_manual"


def items_for(db: Session, notifications: list, recipient_id: int, *, base_url: str | None = None, **_) -> dict[int, dict]:
    """Aktuelle Daten der Aufgaben je Benachrichtigung. Fehlt eine Benachrichtigung im Ergebnis,
    ist sie überholt (gelöscht, erledigt, nicht mehr verantwortlich, Fälligkeit geändert,
    Erinnerungstext stimmt nicht mehr)."""
    from app.repositories.protocol_todo_repository import ProtocolTodoRepository

    todo_ids = {n.subject_id for n in notifications if n.subject_id}
    if not todo_ids:
        return {}
    query, *_ = ProtocolTodoRepository()._base_todo_query()
    rows = {row[0].id: row for row in db.execute(query.where(ProtocolTodo.id.in_(todo_ids)))}
    today = now_local().date()
    items: dict[int, dict] = {}
    for notification in notifications:
        row = rows.get(notification.subject_id)
        if row is None:
            continue
        todo: ProtocolTodo = row[0]
        # Wieder geöffnetes Protokoll (Mail wartet auf das Bündelungsfenster): die Aufgabe ist
        # wieder ein Entwurf - zurückstellen, bis das Protokoll erneut abgeschlossen ist
        if not released(db, todo):
            items[notification.id] = deferred()
            continue
        assignees = list(row.assignee_ids or []) or ([todo.assigned_participant_id] if todo.assigned_participant_id else [])
        if notification.kind == "todo.submission_done":
            # Noch erledigt, Person noch verantwortlich, und derselbe Abschluss (nicht wieder geöffnet)
            completed = todo.completed_at.astimezone(timezone.utc).isoformat() if todo.completed_at else None
            if (
                todo.tenant_id == notification.tenant_id and not todo.pending_delete and row.todo_status_code == "done"
                and recipient_id in assignees and completed == notification.payload.get("completed")
            ):
                items[notification.id] = {"kind": notification.kind, "task": todo.task, "due": None, "submitted": todo.completed_at, "source": None, "ref": str(todo.public_id)}
            continue
        if (
            todo.tenant_id != notification.tenant_id or todo.pending_delete or row.todo_status_code not in OPEN_STATUS_CODES
            or recipient_id not in assignees
        ):
            continue
        due = row.resolved_due_date
        if notification.kind not in ("todo.assigned", MANUAL_REMINDER_KIND) and (due is None or due.isoformat() != notification.payload.get("due")):
            continue
        offset = _REMINDER_DAY_OFFSET.get(notification.kind)
        if offset is not None and today != due + timedelta(days=offset):
            continue
        items[notification.id] = {
            "ref": str(todo.public_id),
            "kind": notification.kind,
            "task": todo.task,
            "due": due,
            "source": row.task_package_name or (row.protocol_number if row.protocol_id else None),
        }
    # Persönlicher Abgabe-Link nur für Aufgaben, die in der Mail stehen und noch die Person betreffen
    listed = {notification.subject_id for notification in notifications if notification.id in items}
    links = _submission_links(db, {todo_id: rows[todo_id] for todo_id in listed if todo_id in rows}, recipient_id, base_url)
    for notification in notifications:
        item = items.get(notification.id)
        if item is not None and notification.subject_id in links:
            item["submission_link"], item["submission_level"] = links[notification.subject_id]
    return items
