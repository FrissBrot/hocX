"""Pendenz eines «Pro Pendenz»-Blocks (repeat_source_type «todo»): lesen für die Zeilen «aus der
Pendenz» im Tabellenblock (Protokoll-Editor ProtocolElementBlockRead.linked_todo, PDF), schreiben für
den Text-Abgleich (sync_target_field, block_field_sync) und prüfen beim Verknüpfen (Block-PATCH).

Alle drei Wege folgen der Sichtbarkeitsregel der Pendenzen (todo_visibility, 1.14):

- Lesen: nur aus dem eigenen Mandanten (ProtocolTodo.tenant_id, Migration 0131) und nur, wenn die
  betrachtende Person die Pendenz sehen darf. Sonst dieselbe Antwort wie für eine gelöschte oder
  unbekannte Pendenz (None, die Zeilen fallen weg) - kein Existenz-Orakel. Ein Kind einer
  Sammelpendenz zeigt Person und Status nur, wer die Eltern-Pendenz sieht oder das Kind selbst trägt
  (wie die Pendenzenliste: Namen hängen nur an der Eltern-Zeile).
- Schreiben: derselbe Weg wie PATCH /protocol-todos/{id} (Leserecht, ProtocolTodoService.update_todo
  mit Kind-Sperre der Sammelpendenz, Bussen-Prüfung und -Neubewertung, Audit, Live-Abgleich).
- Verknüpfen: nur mit sichtbaren Pendenzen aus Protokollen derselben Vorlage im selben Mandanten -
  so entstehen «Pro Pendenz»-Blöcke auch beim Erstellen aus der Vorlage
  (ProtocolService._todo_repeat_contexts)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import exists, literal, select
from sqlalchemy.orm import Session, aliased

from app.models import Participant, Protocol, ProtocolElement, ProtocolElementBlock, ProtocolTodo, ProtocolTodoAssignee
from app.models.entities import TodoStatus
from app.services.todo_visibility import TodoReadScope, can_read_todo

# Reihenfolge im Editor und im PDF
TODO_FIELDS = ("task", "description", "participant", "due_date", "status", "origin")


@dataclass(frozen=True)
class LinkedTodo:
    task: str
    description: str | None
    participant: str | None
    due_date: date | None
    due_marker: str | None
    status_code: str | None
    protocol_number: str | None
    block_title: str | None
    # Ohne Protokoll: ein Dokument mit dieser Pendenz braucht das Datenrecht «todos» (documents)
    standalone: bool = False

    @property
    def origin(self) -> str:
        return " · ".join(part for part in (self.protocol_number, self.block_title) if part)


def _is_id(value) -> bool:
    text = str(value or "")
    return text.isascii() and text.isdigit()


def linked_todo_id(config: dict | None) -> int | None:
    config = config or {}
    if config.get("repeat_source_type") != "todo" or not _is_id(config.get("repeat_source_id")):
        return None
    return int(config["repeat_source_id"])


# Beim Erstellen aus der Vorlage merkt sich ein «Pro Pendenz»-Block Werte der Pendenz (Platzhalter
# {task}, {participant} …, Herkunftstitel). Gelesen werden sie danach nirgends mehr; die API gibt sie
# nicht aus, sonst sähe man sie auch ohne Sichtbarkeit der Pendenz (auch über Live-Meldungen an alle
# offenen Editoren). Der nächste PATCH des Editors speichert die Konfiguration ohne sie.
_TODO_SNAPSHOT_KEYS = ("repeat_context", "repeat_source_label")


def public_config(config: dict) -> dict:
    """Konfiguration eines Blocks für API-Antworten und Live-Meldungen (ohne Pendenzwerte und ohne
    die interne Rückgängig-Marke «created_event», 1.17)."""
    if "created_event" in config:
        config = {key: value for key, value in config.items() if key != "created_event"}
    if config.get("repeat_source_type") != "todo" or not any(key in config for key in _TODO_SNAPSHOT_KEYS):
        return config
    return {key: value for key, value in config.items() if key not in _TODO_SNAPSHOT_KEYS}


def _sees_member_details(db: Session, scope: TodoReadScope, todo: ProtocolTodo) -> bool:
    """Person und Status eines Kindes einer Sammelpendenz: nur wer die Eltern-Pendenz sieht (dort
    stehen ohnehin alle Personen) oder das Kind selbst trägt. Alle anderen erfahren über das Kind
    nichts über andere Personen (todo_visibility, «nur Zahlen»)."""
    if todo.parent_id is None or scope.sees_everything:
        return True
    uid = scope.user_id
    if uid is not None and (
        uid in (todo.assigned_user_id, todo.assigned_participant_id)
        or db.scalar(select(exists().where(ProtocolTodoAssignee.protocol_todo_id == todo.id, ProtocolTodoAssignee.participant_id == uid)))
    ):
        return True
    return can_read_todo(db, scope, todo.parent_id)


def load_linked_todo(db: Session, config: dict | None, tenant_id: int | None, *, scope: TodoReadScope) -> LinkedTodo | None:
    """Pendenz des Blocks für ``scope`` (todo_read_scope der betrachtenden Person bzw.
    TodoReadScope.whole_tenant für Systemläufe ohne Person). Nicht sichtbar = None."""
    todo_id = linked_todo_id(config)
    if todo_id is None or tenant_id is None or scope.tenant_id != tenant_id:
        return None
    row = db.execute(
        select(
            ProtocolTodo,
            TodoStatus.code,
            Participant.display_name,
            Protocol.protocol_number,
            ProtocolElementBlock.block_title_snapshot,
        )
        .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
        .outerjoin(Participant, (Participant.id == ProtocolTodo.assigned_participant_id) & (Participant.tenant_id == tenant_id))
        .outerjoin(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
        .outerjoin(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .outerjoin(Protocol, (Protocol.id == ProtocolElement.protocol_id) & (Protocol.tenant_id == tenant_id))
        .where(ProtocolTodo.id == todo_id, ProtocolTodo.tenant_id == tenant_id, scope.clause())
    ).first()
    if row is None:
        return None
    todo, status_code, participant_name, protocol_number, block_title = row
    member_details = _sees_member_details(db, scope, todo)
    return LinkedTodo(
        task=todo.task,
        description=todo.reference_link,
        participant=participant_name if member_details else None,
        due_date=todo.due_date,
        due_marker=todo.due_marker,
        status_code=status_code if member_details else None,
        protocol_number=protocol_number,
        block_title=block_title,
        standalone=todo.protocol_element_block_id is None,
    )


def linkable(db: Session, scope: TodoReadScope, *, protocol: Protocol, todo_id: int) -> bool:
    """Darf ein Block in ``protocol`` mit der Pendenz ``todo_id`` verknüpft werden (Block-PATCH)?
    Nur eine für die Person sichtbare Pendenz (keine Kind-Pendenz) aus einem Protokoll derselben
    Vorlage im selben Mandanten. Fremde, unsichtbare und unbekannte IDs ergeben dasselbe False."""
    if protocol.template_id is None or scope.tenant_id != protocol.tenant_id:
        return False
    source = aliased(Protocol)
    block = aliased(ProtocolElementBlock)
    element = aliased(ProtocolElement)
    return bool(db.scalar(select(exists(
        select(literal(1))
        .select_from(ProtocolTodo)
        .join(block, block.id == ProtocolTodo.protocol_element_block_id)
        .join(element, element.id == block.protocol_element_id)
        .join(source, source.id == element.protocol_id)
        .where(
            ProtocolTodo.id == todo_id,
            ProtocolTodo.tenant_id == protocol.tenant_id,
            ProtocolTodo.parent_id.is_(None),
            source.tenant_id == protocol.tenant_id,
            source.template_id == protocol.template_id,
            scope.clause(),
        )
    ))))


def write_linked_todo_field(db: Session, user, *, tenant_id: int, todo_id: int, field: str, content: str) -> None:
    """Text eines «Pro Pendenz»-Blocks in ``field`` der verknüpften Pendenz schreiben - derselbe Weg
    wie PATCH /protocol-todos/{id} (routes/todos.py::patch_todo) mit ``meetings.edit`` (prüft die
    Text-Route vorher):

    - eigener Mandant und Leserecht (todo_read_scope), sonst stillschweigend nichts - wie bei einer
      gelöschten Pendenz (kein Existenz-Orakel, die Antwort des Text-Speicherns bleibt gleich);
    - ProtocolTodoService.update_todo: Kind-Sperre der Sammelpendenz (CollectiveError), Übernahme in
      die Kinder, laufende eigene Busse (TodoFineError), Bussen-Neubewertung, Änderungsmodus des
      Protokolls der Pendenz;
    - Audit wie PATCH bei bussenrelevanten Änderungen (due_marker) und Live-Abgleich der Pendenzen.

    Ein ungültiger Verweis (reference_link ohne http(s)://) wird nicht übernommen (die Pendenz behält
    ihren Wert): der Block speichert beim Tippen laufend, ein halber Link ist kein Fehler des Texts.
    CollectiveError, TodoFineError und ValueError gehen an die Route."""
    from pydantic import ValidationError

    from app.core.permissions import P
    from app.schemas.protocol import ProtocolTodoUpdate
    from app.services import todo_status_service
    from app.services.access_service import AccessService
    from app.services.audit_service import AuditService
    from app.services.protocol_todo_service import ProtocolTodoService

    access = AccessService()
    todo = db.get(ProtocolTodo, todo_id)
    if todo is None or todo.tenant_id != tenant_id or user.current_tenant_id != tenant_id:
        return
    if not access.can_read_todo(db, user, todo.id):
        return
    if (getattr(todo, field) or "") == content:
        return
    try:
        payload = ProtocolTodoUpdate.model_validate({field: content})
    except ValidationError:
        return
    protocol_id = access.repository.protocol_id_for_todo(db, todo_id=todo.id)
    protocol = db.get(Protocol, protocol_id) if protocol_id else None
    track_changes_active = bool(protocol and protocol.status == "geplant" and protocol.track_changes_enabled)
    todo_status_service.note_todos_change(db, protocol_id, todo.protocol_element_block_id, user)
    fine_changes: dict = {}
    updated = ProtocolTodoService().update_todo(
        db, todo.id, payload, track_changes_active=track_changes_active, actor_user_id=user.user_id,
        can_manage_fines=user.can(P.FINES_MANAGE), fine_changes=fine_changes,
    )
    if updated is None:
        return
    if fine_changes:
        AuditService().log(
            db, action="todo.fine_relevant_changed", actor=user, entity_type="protocol_todo", entity_id=todo.id,
            details={**fine_changes, "origin": "block_text"},
        )
    todo_status_service.broadcast_block_todos(db, protocol_id, updated.protocol_element_block_id, user)
