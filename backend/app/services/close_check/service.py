"""Abschluss-Check: Prüfung eines Protokolls (hocX 1.18, D1/D2; Konzept 2026-12-15 §1-11).

``run(db, user, protocol)`` liefert die Hinweise im festen Format (``model.Finding``): zuerst die
Datenprüfungen (§10, lesen hocX-Daten, praktisch ohne Fehlalarm), dann die Textregeln Stufe 1
(``text_rules``, Deutsch, lokal). Keine KI, nichts verlässt den Server.

Sichtbarkeit (Ausrichtung «lieber übersehen als falsch melden»):

- Modus je Regel (``store.modes``): ``active`` zeigen, ``quiet`` nur eingeklappt, ``shadow`` nur
  zählen, ``off`` gar nicht rechnen.
- «Diese Art nicht mehr vorschlagen» je Person (UI-Einstellung ``close_check.muted``): nicht zeigen.
- Ignoriert/übernommen je Protokoll (``protocol_check_decision``): gleicher Schlüssel und gleicher
  Hash → nur in der Liste ``decided`` (eingeklappte Zeile «n ignoriert»); anderer Hash → wieder normal.

Lesegrenzen: Hinweise nennen nur, was die Person ohnehin sieht. Vergleichs-Pendenzen und frühere
Sitzungen nur aus Protokollen, die sie lesen darf (``protocol_read_scope``), Termine nur nach
``event_read_scope``. Alles im eigenen Mandanten (RLS zusätzlich).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models.entities import (
    CircleMember, ElementType, Event, EventAttendance, Participant, Protocol, ProtocolElement, ProtocolElementBlock,
    ProtocolImage, ProtocolText, ProtocolTodo, ProtocolTodoAssignee, ProtocolTodoFile, Template, TenantOrganizationDetails,
    TodoStatus, UserRole,
)
from app.services import content_access
from app.services.access_service import AccessService
from app.services.close_check import store, text_rules
from app.services.close_check.model import Finding, content_hash, finding_key
from app.services.close_check.rules import MAX_FINDINGS, RULES
from app.services.event_visibility import event_read_scope

TZ = ZoneInfo("Europe/Zurich")
OPEN_TODO_CODES = ("open", "in_progress")
TEXT_TYPES = ("text", "bullet_list")
# Typen, deren Inhalt «leer» sein kann; alle anderen Blöcke zählen als Inhalt (Anwesenheit, Termine …)
EMPTY_CAPABLE_TYPES = ("text", "bullet_list", "todo")
SESSION_NOTES = "sitzungsnotizen"
MAX_COMPARE_TODOS = 500
MAX_NOT_DISCUSSED = 20
MAX_EVENTS = 3000
SESSION_NOTES_REF = "session-notes"

access_service = AccessService()


def today() -> date:
    return datetime.now(TZ).date()


@dataclass
class BlockRow:
    id: int
    public_id: str
    element_id: int
    element_public_id: str
    element_title: str
    element_visible: bool
    element_origin: str
    visible: bool
    type_code: str
    config: dict
    text: str


@dataclass
class TodoRow:
    id: int
    public_id: str
    block_public_id: str | None
    element_public_id: str | None
    task: str
    due_date: date | None
    due_event_id: int | None
    due_marker: str | None
    assignees: list[int] = field(default_factory=list)
    completion_mode: str = "shared"


def _is_session_notes(title: str | None) -> bool:
    return re.sub(r"\s*\(.*\)$", "", (title or "").strip()).lower() == SESSION_NOTES


def _block_text(type_code: str, content: str | None, config: dict) -> str:
    if type_code == "text":
        return content or ""
    if type_code == "bullet_list":
        items = config.get("bullet_items") if isinstance(config, dict) else None
        return "\n".join(str(item) for item in items if isinstance(item, str)) if isinstance(items, list) else ""
    return ""


def _load_blocks(db: Session, protocol: Protocol) -> list[BlockRow]:
    rows = db.execute(
        select(
            ProtocolElement.id.label("element_id"), ProtocolElement.public_id.label("element_public_id"),
            ProtocolElement.section_name_snapshot, ProtocolElement.element_title_snapshot,
            ProtocolElement.is_visible_snapshot.label("element_visible"), ProtocolElement.origin.label("element_origin"),
            ProtocolElementBlock.id, ProtocolElementBlock.public_id, ProtocolElementBlock.is_visible_snapshot,
            ProtocolElementBlock.configuration_snapshot_json, ElementType.code, ProtocolText.content,
        )
        .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
        .join(ElementType, ElementType.id == ProtocolElementBlock.element_type_id)
        .outerjoin(ProtocolText, ProtocolText.protocol_element_block_id == ProtocolElementBlock.id)
        .where(ProtocolElement.protocol_id == protocol.id)
        .order_by(ProtocolElement.sort_index, func.coalesce(ProtocolElementBlock.render_order, ProtocolElementBlock.sort_index), ProtocolElementBlock.id)
    ).all()
    blocks: list[BlockRow] = []
    for row in rows:
        config = row.configuration_snapshot_json if isinstance(row.configuration_snapshot_json, dict) else {}
        hidden = str(config.get("manually_hidden", "false")).lower() == "true"
        blocks.append(BlockRow(
            id=row.id, public_id=str(row.public_id), element_id=row.element_id, element_public_id=str(row.element_public_id),
            element_title=(row.element_title_snapshot or row.section_name_snapshot or ""), element_visible=bool(row.element_visible),
            element_origin=row.element_origin or "template", visible=bool(row.is_visible_snapshot) and not hidden,
            type_code=row.code, config=config, text=_block_text(row.code, row.content, config),
        ))
    return blocks


def _load_todos(db: Session, blocks: list[BlockRow]) -> list[TodoRow]:
    block_by_id = {block.id: block for block in blocks}
    if not block_by_id:
        return []
    rows = db.execute(
        select(ProtocolTodo)
        .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
        .where(
            ProtocolTodo.protocol_element_block_id.in_(list(block_by_id)), ProtocolTodo.parent_id.is_(None),
            ProtocolTodo.pending_delete.is_(False), TodoStatus.code.in_(OPEN_TODO_CODES),
        )
        .order_by(ProtocolTodo.protocol_element_block_id, ProtocolTodo.sort_index, ProtocolTodo.id)
    ).scalars().all()
    extra: dict[int, list[int]] = {}
    if rows:
        for todo_id, participant_id in db.execute(
            select(ProtocolTodoAssignee.protocol_todo_id, ProtocolTodoAssignee.participant_id)
            .where(ProtocolTodoAssignee.protocol_todo_id.in_([todo.id for todo in rows]))
        ):
            extra.setdefault(todo_id, []).append(participant_id)
    result: list[TodoRow] = []
    for todo in rows:
        block = block_by_id.get(todo.protocol_element_block_id)
        assignees = [value for value in (todo.assigned_participant_id, todo.assigned_user_id) if value is not None]
        assignees += [value for value in extra.get(todo.id, []) if value not in assignees]
        result.append(TodoRow(
            id=todo.id, public_id=str(todo.public_id), block_public_id=block.public_id if block else None,
            element_public_id=block.element_public_id if block else None, task=todo.task or "", due_date=todo.due_date,
            due_event_id=todo.due_event_id, due_marker=todo.due_marker, assignees=assignees, completion_mode=todo.completion_mode,
        ))
    return result


@dataclass
class People:
    by_id: dict[int, Any]

    def public(self, person_id: int) -> str | None:
        row = self.by_id.get(person_id)
        return str(row.public_id) if row is not None else None

    def name(self, person_id: int) -> str:
        row = self.by_id.get(person_id)
        if row is None:
            return ""
        return row.display_name or f"{row.first_name or ''} {row.last_name or ''}".strip()


def _load_people(db: Session, tenant_id: int) -> People:
    rows = db.execute(
        select(
            Participant.id, Participant.public_id, Participant.first_name, Participant.last_name, Participant.display_name,
            Participant.nickname, Participant.left_at, Participant.is_active, Participant.login_enabled,
        ).where(Participant.tenant_id == tenant_id)
    ).all()
    return People({row.id: row for row in rows})


# ── Datenprüfungen ────────────────────────────────────────────────────────


def _todo_finding(rule: str, todo: TodoRow, *hash_parts: Any, params: dict | None = None) -> Finding:
    rule_def = RULES[rule]
    return Finding(
        rule=rule, key=finding_key(rule, todo.public_id), content_hash=content_hash(todo.task, *hash_parts),
        excerpt=text_rules.excerpt(todo.task), confidence=0.98, action=rule_def.action, block_id=todo.block_public_id,
        element_id=todo.element_public_id, object_ref={"type": "todo", "id": todo.public_id}, reason_params=params or {},
        prefill={"todo_id": todo.public_id} if rule_def.action == "open_todo" else {},
    )


def _todo_checks(todos: list[TodoRow], protocol: Protocol, people: People, absent: set[int]) -> list[Finding]:
    found: list[Finding] = []
    current = today()
    for todo in todos:
        if todo.due_date is None and todo.due_event_id is None and not (todo.due_marker or "").strip():
            found.append(_todo_finding("todo_no_due", todo))
        if not todo.assignees and todo.completion_mode != "individual":
            found.append(_todo_finding("todo_no_assignee", todo))
        if todo.due_date is not None and todo.due_date < protocol.protocol_date:
            found.append(_todo_finding("todo_due_past", todo, todo.due_date.isoformat(), params={"due_date": todo.due_date.isoformat()}))
        for person_id in todo.assignees:
            row = people.by_id.get(person_id)
            if row is None:
                continue
            if (row.left_at is not None and row.left_at < current) or not row.is_active:
                found.append(_todo_finding("todo_assignee_left", todo, person_id, params={"person": people.name(person_id)}))
                break
        for person_id in todo.assignees:
            if person_id in absent:
                found.append(_todo_finding("todo_assignee_absent", todo, person_id, params={"person": people.name(person_id)}))
                break
    return found


def _readable_protocol_condition(db: Session, user: CurrentUser):
    scope = access_service.protocol_read_scope(db, user)
    return None if scope is None else scope.condition(Protocol)


def _other_open_todos(db: Session, user: CurrentUser, protocol: Protocol, *, limit: int) -> list[Any]:
    """Offene Pendenzen anderer, lesbarer Protokolle des Mandanten (neueste zuerst)."""
    statement = (
        select(ProtocolTodo.id, ProtocolTodo.public_id, ProtocolTodo.task, ProtocolTodo.due_date, ProtocolTodo.closed_in_protocol_id,
               Protocol.id.label("protocol_id"), Protocol.template_id, Protocol.protocol_date)
        .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
        .where(
            Protocol.tenant_id == protocol.tenant_id, Protocol.id != protocol.id, ProtocolTodo.parent_id.is_(None),
            ProtocolTodo.pending_delete.is_(False), TodoStatus.code.in_(OPEN_TODO_CODES),
        )
        .order_by(Protocol.protocol_date.desc(), ProtocolTodo.id.desc())
        .limit(limit)
    )
    condition = _readable_protocol_condition(db, user)
    if condition is not None:
        statement = statement.where(condition)
    return db.execute(statement).all()


def _duplicate_checks(todos: list[TodoRow], others: list[Any]) -> list[Finding]:
    found: list[Finding] = []
    other_words = [(row, text_rules.content_words(row.task or "")) for row in others]
    for todo in todos:
        words = text_rules.content_words(todo.task)
        if len(words) < 2:
            continue
        for row, candidate in other_words:
            if text_rules.similar(words, candidate, threshold=0.8):
                found.append(_todo_finding("todo_duplicate", todo, str(row.public_id), params={"other_task": text_rules.excerpt(row.task or "")}))
                break
    return found


def _not_discussed(protocol: Protocol, blocks: list[BlockRow], others: list[Any], texts: str) -> list[Finding]:
    """Fällige offene Pendenzen früherer Sitzungen derselben Vorlage, die hier nicht vorkommen."""
    # Ein Block «je offene Pendenz» (Wiederholung aus Pendenzen) zeigt sie im Protokoll: besprochen
    if any(block.config.get("repeat_source") == "todo" for block in blocks):
        return []
    text_words = text_rules.content_words(texts)
    due = [
        row for row in others
        if row.template_id == protocol.template_id and row.protocol_date < protocol.protocol_date
        and row.due_date is not None and row.due_date <= protocol.protocol_date and row.closed_in_protocol_id != protocol.id
        and not (len(text_rules.content_words(row.task or "")) >= 2 and text_rules.content_words(row.task or "") <= text_words)
    ]
    if not due:
        return []
    due = due[:MAX_NOT_DISCUSSED]
    ids = sorted(str(row.public_id) for row in due)
    return [Finding(
        rule="todos_not_discussed", key=finding_key("todos_not_discussed", str(protocol.public_id)),
        content_hash=content_hash(*ids), excerpt=text_rules.excerpt("; ".join(row.task or "" for row in due[:3])),
        confidence=0.95, action="none", object_ref={"type": "protocol", "id": str(protocol.public_id)},
        reason_params={"count": len(due)}, prefill={"todo_ids": ids},
    )]


def _event_checks(db: Session, user: CurrentUser, protocol: Protocol) -> list[Finding]:
    scope = event_read_scope(user)
    events = db.execute(
        select(Event).where(Event.origin_protocol_id == protocol.id, Event.is_cancelled.is_(False), scope.clause(Event))
    ).scalars().all()
    found: list[Finding] = []
    for event in events:
        public = str(event.public_id)
        if event.start_time is None:
            found.append(Finding(
                rule="event_no_time", key=finding_key("event_no_time", public),
                content_hash=content_hash(event.title, event.event_date.isoformat(), event.start_time), excerpt=text_rules.excerpt(event.title or ""),
                confidence=0.98, action="open_event", object_ref={"type": "event", "id": public},
                reason_params={"event_date": event.event_date.isoformat()}, prefill={"event_id": public},
            ))
            continue
        if event.group_id is None:
            continue
        start = datetime.combine(event.event_date, event.start_time)
        end = datetime.combine(event.event_date, event.end_time) if event.end_time and event.end_time > event.start_time else start + timedelta(hours=1)
        others = db.execute(
            select(Event).where(
                Event.tenant_id == protocol.tenant_id, Event.group_id == event.group_id, Event.id != event.id,
                Event.event_date == event.event_date, Event.is_cancelled.is_(False), Event.start_time.is_not(None), scope.clause(Event),
            ).limit(20)
        ).scalars().all()
        for other in others:
            other_start = datetime.combine(other.event_date, other.start_time)
            other_end = (datetime.combine(other.event_date, other.end_time) if other.end_time and other.end_time > other.start_time
                         else other_start + timedelta(hours=1))
            if other_start < end and start < other_end:
                found.append(Finding(
                    rule="event_overlap", key=finding_key("event_overlap", public, str(other.public_id)),
                    content_hash=content_hash(event.event_date.isoformat(), event.start_time, event.end_time, other.start_time, other.end_time),
                    excerpt=text_rules.excerpt(event.title or ""), confidence=0.9, action="open_event",
                    object_ref={"type": "event", "id": public},
                    reason_params={"other_title": other.title or "", "event_date": event.event_date.isoformat()},
                    prefill={"event_id": public, "other_event_id": str(other.public_id)},
                ))
                break
    return found


def _attendance(db: Session, protocol: Protocol) -> tuple[int, int, set[int]]:
    """(Zeilen, Zeilen mit Status, abwesende/entschuldigte Personen) der Anwesenheit des Sitzungstermins."""
    rows = db.execute(
        select(EventAttendance.participant_id, EventAttendance.status).where(
            EventAttendance.tenant_id == protocol.tenant_id, EventAttendance.event_id == protocol.event_id,
            EventAttendance.no_longer_invited.is_(False),
        )
    ).all()
    with_status = sum(1 for row in rows if row.status is not None)
    absent = {row.participant_id for row in rows if row.status in ("absent", "excused") and row.participant_id is not None}
    return len(rows), with_status, absent


def _attendance_check(blocks: list[BlockRow], counts: tuple[int, int, set[int]]) -> list[Finding]:
    block = next((block for block in blocks if block.type_code == "attendance" and block.visible and block.element_visible), None)
    total, with_status, _absent = counts
    if block is None or total == 0 or with_status > 0:
        return []
    return [Finding(
        rule="attendance_missing", key=finding_key("attendance_missing", block.public_id), content_hash=content_hash(total, with_status),
        excerpt=text_rules.excerpt(block.element_title), confidence=0.97, action="open_block", block_id=block.public_id,
        element_id=block.element_public_id, reason_params={"count": total}, prefill={"block_id": block.public_id},
    )]


def _agenda_checks(blocks: list[BlockRow], todos: list[TodoRow]) -> list[Finding]:
    by_element: dict[int, list[BlockRow]] = {}
    for block in blocks:
        by_element.setdefault(block.element_id, []).append(block)
    blocks_with_todos = {todo.block_public_id for todo in todos}
    found: list[Finding] = []
    for element_blocks in by_element.values():
        first = element_blocks[0]
        if not first.element_visible or first.element_origin == "session" or _is_session_notes(first.element_title):
            continue
        visible = [block for block in element_blocks if block.visible]
        if not visible or any(block.type_code not in EMPTY_CAPABLE_TYPES or block.config.get("repeat_source") in ("event", "todo") for block in visible):
            continue
        if any(block.text.strip() or block.public_id in blocks_with_todos for block in visible):
            continue
        found.append(Finding(
            rule="agenda_empty", key=finding_key("agenda_empty", first.element_public_id), content_hash=content_hash(first.element_title),
            excerpt=text_rules.excerpt(first.element_title), confidence=0.9, action="open_block", block_id=first.public_id,
            element_id=first.element_public_id, reason_params={"title": first.element_title}, prefill={"block_id": first.public_id},
        ))
    return found


def _series_check(db: Session, user: CurrentUser, protocol: Protocol, template: Template | None) -> list[Finding]:
    if template is None or not template.auto_create_next_protocol:
        return []
    next_date = db.scalar(
        select(Event.event_date).where(Event.id == template.next_event_id, event_read_scope(user).clause(Event))
    ) if template.next_event_id else None
    if next_date is not None and next_date > protocol.protocol_date:
        return []
    return [Finding(
        rule="series_no_next_event", key=finding_key("series_no_next_event", str(protocol.public_id)),
        content_hash=content_hash(next_date.isoformat() if next_date else ""), excerpt=text_rules.excerpt(template.name or ""),
        confidence=0.85, action="none", object_ref={"type": "protocol", "id": str(protocol.public_id)},
    )]


def _circle_members(db: Session, protocol: Protocol) -> set[int]:
    roles = select(CircleMember.role_id).where(
        CircleMember.tenant_id == protocol.tenant_id, CircleMember.circle_id == protocol.reading_circle_id, CircleMember.kind == "role",
    )
    direct = select(CircleMember.user_id).where(
        CircleMember.tenant_id == protocol.tenant_id, CircleMember.circle_id == protocol.reading_circle_id, CircleMember.kind == "user",
    )
    via_role = select(UserRole.user_id).where(UserRole.tenant_id == protocol.tenant_id, UserRole.role_id.in_(roles))
    return set(db.scalars(direct)) | set(db.scalars(via_role))


def _circle_checks(db: Session, user: CurrentUser, protocol: Protocol, people: People, mentioned: set[int]) -> list[Finding]:
    if protocol.reading_circle_id is None:
        return []
    members = _circle_members(db, protocol)
    current = today()
    active = {
        person_id for person_id in members
        if (row := people.by_id.get(person_id)) is not None and row.is_active and row.login_enabled
        and (row.left_at is None or row.left_at >= current)
    }
    found: list[Finding] = []
    if not (active - {user.user_id}):
        found.append(Finding(
            rule="reading_circle_empty", key=finding_key("reading_circle_empty", str(protocol.public_id)),
            content_hash=content_hash(protocol.reading_circle_id, len(active)), excerpt="", confidence=0.97,
            action="choose_reading_circle", object_ref={"type": "protocol", "id": str(protocol.public_id)},
        ))
    for person_id in sorted(mentioned - members):
        public = people.public(person_id)
        if public is None:
            continue
        found.append(Finding(
            rule="person_not_in_circle", key=finding_key("person_not_in_circle", public),
            content_hash=content_hash(protocol.reading_circle_id, public), excerpt=people.name(person_id), confidence=0.6,
            action="none", object_ref={"type": "person", "id": public}, reason_params={"person": people.name(person_id)},
        ))
    return found


# ── Textregeln einbinden ──────────────────────────────────────────────────


def _known_event_dates(db: Session, user: CurrentUser, protocol: Protocol, template: Template | None, blocks: list[BlockRow]) -> frozenset[date]:
    linked_ids = {protocol.event_id}
    if template is not None and template.next_event_id:
        linked_ids.add(template.next_event_id)
    for block in blocks:
        value = block.config.get("repeat_source_id")
        if isinstance(value, int):
            linked_ids.add(value)
    dates = set(db.scalars(select(Event.event_date).where(
        event_read_scope(user).clause(Event), or_(Event.id.in_(linked_ids), Event.origin_protocol_id == protocol.id),
    )))
    return frozenset(dates)


def _events_by_date(db: Session, user: CurrentUser, protocol: Protocol) -> dict[date, tuple[str, ...]]:
    scope = event_read_scope(user)
    rows = db.execute(
        select(Event.event_date, Event.public_id).where(
            scope.clause(Event), Event.is_cancelled.is_(False),
            Event.event_date > protocol.protocol_date, Event.event_date <= protocol.protocol_date + timedelta(days=text_rules.MAX_FUTURE_DAYS),
        ).order_by(Event.event_date, Event.id).limit(MAX_EVENTS)
    ).all()
    result: dict[date, list[str]] = {}
    for row in rows:
        result.setdefault(row.event_date, []).append(str(row.public_id))
    return {day: tuple(ids) for day, ids in result.items()}


def _has_attachments(db: Session, blocks: list[BlockRow], todos: list[TodoRow], session_notes: str | None) -> bool:
    block_ids = [block.id for block in blocks]
    if block_ids and db.scalar(select(ProtocolImage.id).where(ProtocolImage.protocol_element_block_id.in_(block_ids)).limit(1)) is not None:
        return True
    if todos and db.scalar(select(ProtocolTodoFile.protocol_todo_id).where(ProtocolTodoFile.protocol_todo_id.in_([t.id for t in todos])).limit(1)) is not None:
        return True
    return any(text_rules.has_link(block.text) for block in blocks) or text_rules.has_link(session_notes)


def _org_contacts(db: Session, tenant_id: int) -> frozenset[str]:
    details = db.get(TenantOrganizationDetails, tenant_id)
    if details is None:
        return frozenset()
    return text_rules.org_contact_keys(details.email, details.phone, details.iban, f"{details.street} {details.house_number}".strip())


def _text_findings(hits: list[text_rules.TextHit], people_by_public: dict[str, int], people: People) -> list[Finding]:
    found: list[Finding] = []
    for hit in hits:
        prefill = dict(hit.prefill)
        params: dict[str, Any] = {"signals": list(hit.signals)}
        if hit.rule == "text_todo" and prefill.get("assignee_id"):
            params["person"] = people.name(people_by_public.get(prefill["assignee_id"], -1))
            prefill["assignee_name"] = params["person"]
        if hit.rule == "contacts_in_text":
            params["kinds"] = prefill.get("kinds", [])
        sentence_hash = content_hash(hit.sentence)
        block_ref = hit.block_ref
        found.append(Finding(
            rule=hit.rule, key=finding_key(hit.rule, block_ref, sentence_hash[:12]), content_hash=sentence_hash,
            excerpt=text_rules.excerpt(hit.sentence), confidence=hit.confidence, action=hit.action,
            block_id=None if block_ref == SESSION_NOTES_REF else block_ref, element_id=hit.element_ref,
            object_ref={"type": "session_notes", "id": SESSION_NOTES_REF} if block_ref == SESSION_NOTES_REF else None,
            reason_params=params, prefill=prefill,
        ))
    return found


# ── Ablauf ────────────────────────────────────────────────────────────────


def compute(db: Session, user: CurrentUser, protocol: Protocol, *, modes: dict[str, str]) -> list[Finding]:
    """Alle Hinweise der Regeln, die nicht ``off`` sind (inkl. Schatten), sortiert: Daten vor Text,
    dann nach Sicherheit."""
    wanted = {rule for rule, mode in modes.items() if mode != "off"}
    template = db.get(Template, protocol.template_id)
    blocks = _load_blocks(db, protocol)
    todos = _load_todos(db, blocks)
    people = _load_people(db, protocol.tenant_id)
    counts = _attendance(db, protocol)
    findings: list[Finding] = []

    findings += _todo_checks(todos, protocol, people, counts[2])
    text_blocks = [
        text_rules.TextBlock(block.public_id, block.text, block.element_public_id)
        for block in blocks if block.type_code in TEXT_TYPES and block.visible and block.element_visible and block.text.strip()
    ]
    if (protocol.session_notes or "").strip():
        text_blocks.append(text_rules.TextBlock(SESSION_NOTES_REF, protocol.session_notes or "", None))
    all_text = "\n".join(block.text for block in text_blocks)
    if wanted & {"todo_duplicate", "todos_not_discussed", "text_todo"}:
        others = _other_open_todos(db, user, protocol, limit=MAX_COMPARE_TODOS)
    else:
        others = []
    if "todo_duplicate" in wanted:
        findings += _duplicate_checks(todos, others)
    if "todos_not_discussed" in wanted:
        findings += _not_discussed(protocol, blocks, others, all_text)
    if wanted & {"event_no_time", "event_overlap"}:
        findings += _event_checks(db, user, protocol)
    findings += _attendance_check(blocks, counts)
    findings += _agenda_checks(blocks, todos)
    if "series_no_next_event" in wanted:
        findings += _series_check(db, user, protocol, template)

    person_rows = [row for row in people.by_id.values()]
    text_people = tuple(
        text_rules.Person(str(row.public_id), row.first_name or "", row.last_name or "", row.display_name or "", row.nickname or "")
        for row in person_rows
    )
    people_by_public = {str(row.public_id): row.id for row in person_rows}
    if wanted & {"reading_circle_empty", "person_not_in_circle"}:
        mentioned: set[int] = set()
        if "person_not_in_circle" in wanted and protocol.reading_circle_id is not None:
            mentioned = {people_by_public[ref] for ref in text_rules.mentioned_people(text_blocks, text_people) if ref in people_by_public}
        findings += _circle_checks(db, user, protocol, people, mentioned)

    text_wanted = wanted & {"text_event", "text_todo", "text_confidential", "contacts_in_text", "placeholder_text", "attachment_missing"}
    if text_wanted and text_blocks:
        ctx = text_rules.TextContext(
            protocol_date=protocol.protocol_date,
            people=text_people,
            existing_todos=tuple(todo.task for todo in todos) + tuple(row.task or "" for row in others),
            known_event_dates=_known_event_dates(db, user, protocol, template, blocks) if "text_event" in text_wanted else frozenset(),
            events_by_date=_events_by_date(db, user, protocol) if "text_event" in text_wanted else {},
            level=content_access.effective_level(protocol.classification, protocol.classification_min),
            org_contacts=_org_contacts(db, protocol.tenant_id) if "contacts_in_text" in text_wanted else frozenset(),
            has_attachments=_has_attachments(db, blocks, todos, protocol.session_notes) if "attachment_missing" in text_wanted else True,
        )
        findings += _text_findings(text_rules.analyse(text_blocks, ctx, rules=text_wanted), people_by_public, people)

    unique: dict[str, Finding] = {}
    for finding in findings:
        if finding.rule in wanted and finding.key not in unique:
            unique[finding.key] = finding
    ordered = sorted(unique.values(), key=lambda item: (RULES[item.rule].group != "data", -item.confidence))
    return ordered[:MAX_FINDINGS]


def run(db: Session, user: CurrentUser, protocol: Protocol) -> dict[str, Any]:
    """Prüfung für die Antwort der API (zählt Anzeige und Schatten, ohne Inhalt)."""
    modes = store.modes(db)
    findings = compute(db, user, protocol, modes=modes)
    muted = store.muted_rules(db, user)
    decisions = store.decisions(db, protocol.id)
    visible: list[dict[str, Any]] = []
    decided: list[dict[str, Any]] = []
    shown_rules: list[str] = []
    shadow_rules: list[str] = []
    for finding in findings:
        mode = modes.get(finding.rule, "off")
        if mode == "shadow":
            shadow_rules.append(finding.rule)
            continue
        decision = decisions.get(finding.key)
        if decision is not None and decision["content_hash"] == finding.content_hash:
            decided.append({
                "key": finding.key, "rule": finding.rule, "excerpt": finding.excerpt, "decision": decision["decision"],
                "decided_by": decision["decided_by"], "decided_at": decision["decided_at"], "content_hash": finding.content_hash,
            })
            continue
        if finding.rule in muted:
            continue
        visible.append(finding.as_dict(presentation="collapsed" if mode == "quiet" else "normal"))
        shown_rules.append(finding.rule)
    store.count(db, shown_rules, "shown")
    store.count(db, shadow_rules, "shadow")
    return {
        "protocol_id": str(protocol.public_id),
        "checked_at": datetime.now(TZ).isoformat(),
        "findings": visible,
        "decided": decided,
        "ignored_count": sum(1 for item in decided if item["decision"] == "ignored"),
        "counts": {
            "incomplete": sum(1 for item in visible if item["group"] == "incomplete"),
            "suggestion": sum(1 for item in visible if item["group"] == "suggestion"),
        },
    }


def find(db: Session, user: CurrentUser, protocol: Protocol, key: str) -> Finding | None:
    """Aktueller Hinweis mit diesem Schlüssel (für Ignorieren/Übernehmen), nur sichtbare Regeln."""
    modes = store.modes(db)
    for finding in compute(db, user, protocol, modes=modes):
        if finding.key == key and modes.get(finding.rule) in ("active", "quiet"):
            return finding
    return None
