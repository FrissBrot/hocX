"""Status einer Pendenz ändern - gemeinsamer Weg für die App (PATCH /protocol-todos/{id}) und die
Kalender-Apps (CalDAV, services/caldav): dieselbe Rechteprüfung, dieselbe Service-Funktion
(``ProtocolTodoService.update_todo`` mit Bussen, Erledigt-Zeitpunkt, Benachrichtigungen),
dieselben Collaboration-Meldungen an offene Editoren.

Wer darf erledigen/wieder öffnen?
- mit ``meetings.edit``: jede Pendenz, die die Person lesen darf (wie PATCH),
- sonst mit ``todos.complete_own``: nur Pendenzen, für die sie verantwortlich ist.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models.entities import Protocol, ProtocolElementBlock, ProtocolTodo, TodoStatus
from app.schemas.protocol import ProtocolTodoUpdate
from app.services import collab_events
from app.services.access_service import AccessService
from app.services.audit_service import AuditService
from app.services.protocol_todo_service import ProtocolTodoService

_service = ProtocolTodoService()
_access = AccessService()
_audit = AuditService()


def is_assignee(db: Session, user: CurrentUser, todo: ProtocolTodo) -> bool:
    return user.user_id in _access._todo_assignee_user_ids(db, todo)


def may_change_status(db: Session, user: CurrentUser, todo: ProtocolTodo) -> bool:
    """Gleiche Regel wie patch_todo (routes/todos.py) für eine reine Statusänderung."""
    if todo.tenant_id != user.current_tenant_id:
        return False
    try:
        _access.ensure_can_read_todo(db, user, todo.id)
    except HTTPException:
        return False
    if user.can(P.MEETINGS_EDIT):
        return True
    return user.can(P.TODOS_COMPLETE_OWN) and is_assignee(db, user, todo)


def note_todos_change(
    db: Session, protocol_id: int | None, block_id: int | None, user: CurrentUser, *, writes_content: bool = True
) -> None:
    """Pendenzenliste eines Protokollblocks ändert sich (Revision + Verlauf, collab_events).
    ``writes_content=False`` bei blossem Abhaken (Status erledigt/offen): macht die Person nicht
    zur Schreibenden des Protokolls (Vier-Augen, E2), analog zu Statuswechseln des Protokolls."""
    if protocol_id is None or block_id is None:
        return
    block = db.get(ProtocolElementBlock, block_id)
    collab_events.note_change(
        db, protocol_id, "todos", actor_user_id=user.user_id,
        element_id=block.protocol_element_id if block is not None else None, block_id=block_id,
        writes_content=writes_content,
    )


def broadcast_block_todos(db: Session, protocol_id: int | None, block_id: int | None, user: CurrentUser) -> None:
    """Pendenzen des Blocks nach dem Commit aus der Datenbank an alle offenen Editoren (F-08: vorher
    schickte der Client seine eigene, evtl. unvollständige Liste und verdeckte fremde Neueinträge).
    Abgeschlossene Protokolle zeigen die eingefrorene Momentaufnahme: dort nichts senden."""
    if protocol_id is None or block_id is None:
        return
    protocol = db.get(Protocol, protocol_id)
    block = db.get(ProtocolElementBlock, block_id)
    if protocol is None or block is None or protocol.status == "abgeschlossen":
        return
    todos = _service.list_todos(db, block_id)
    collab_events.publish(db, protocol_id, {
        "type": "field_update",
        "field_key": f"block-{block.public_id}-todos",
        "patch": [todo.model_dump(mode="json") for todo in todos],
        "user_id": str(user.user_public_id),
        "display_name": user.display_name,
    })


def status_id_for(db: Session, code: str) -> int | None:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


def change_status(db: Session, user: CurrentUser, todo: ProtocolTodo, status_code: str, *, audit_action: str, audit_details: dict | None = None) -> ProtocolTodo:
    """Setzt den Status (``done``/``open``) über ProtocolTodoService.update_todo. Der Aufrufer hat
    ``may_change_status`` geprüft. TodoFineError (laufende eigene Busse) und ValueError gehen an den
    Aufrufer."""
    status_id = status_id_for(db, status_code)
    if status_id is None:
        raise ValueError("Unknown todo status")
    previous_status_id = todo.todo_status_id
    protocol_id = _access.repository.protocol_id_for_todo(db, todo_id=todo.id)
    protocol = db.get(Protocol, protocol_id) if protocol_id else None
    track_changes_active = bool(protocol and protocol.status == "geplant" and protocol.track_changes_enabled)
    note_todos_change(db, protocol_id, todo.protocol_element_block_id, user, writes_content=False)
    updated = _service.update_todo(
        db, todo.id, ProtocolTodoUpdate(todo_status_id=status_id), track_changes_active=track_changes_active,
        actor_user_id=user.user_id, can_manage_fines=user.can(P.FINES_MANAGE),
    )
    if updated is None:
        raise ValueError("Todo not found")
    if status_id != previous_status_id:
        _audit.log(
            db, action=audit_action, actor=user, entity_type="protocol_todo", entity_id=todo.id,
            details={"from_status_id": previous_status_id, "to_status_id": status_id, **(audit_details or {})},
        )
    broadcast_block_todos(db, protocol_id, updated.protocol_element_block_id, user)
    return updated
