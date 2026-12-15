"""«Termin dieser Pendenz» - EINE Stelle für den Bezug Pendenz → Termin (hocX 1.18).

Die Pendenzenliste und «Meine Aufgaben» fassen Pendenzen desselben Termins wie Sammelpendenzen
zusammen (Kopf mit Termin, darunter jede Pendenz mit eigener Frist und eigener Person). Welcher
Termin zu einer Pendenz gehört, entscheidet nur ``event_id_of`` bzw. ``event_ids_of``:

- **1.18 (heute):** ``protocol_todo.due_event_id`` («Frist = Termin»).
- **1.19 (Konzept «Termine mit Pendenzen und Dateien verknüpfen», Entscheid F2 = genau ein Termin
  je Pendenz):** die Verknüpfung über ``object_link``, bei der die Pendenz ihre eigene Frist behält.
  Dann wird nur diese Datei umgestellt; Schema ``TodoLinkedEvent`` und Oberfläche bleiben gleich
  (Frontend: ``lib/todos/todo-event-group.ts::todoLinkedEvent``).

Sichtbarkeit (Konzept R2): Termin-Titel und -Datum nur, wenn ``event_read_scope`` der Person den
Termin zeigt; sonst ein neutraler Kopf (``visible=False``, ohne Titel und Datum). Der Schlüssel zum
Gruppieren ist die öffentliche ID des Termins, die die Pendenz heute schon in ``due_event_id``
ausgibt - keine neue Angabe für Personen ohne Sicht auf den Termin.
"""
from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Event, ProtocolTodo
from app.schemas.protocol import TodoLinkedEvent
from app.services.event_visibility import EventReadScope

# Herkunft des Bezugs (Frontend: nur zur Erkennung eines veralteten Stands nach dem Bearbeiten)
VIA_DUE_EVENT = "due_event"


def event_id_of(todo: ProtocolTodo) -> int | None:
    """Termin dieser Pendenz (interne ID) oder None. 1.18: Fälligkeit «zum Termin»; 1.19: object_link."""
    return todo.due_event_id


def event_ids_of(todos: Iterable[ProtocolTodo]) -> dict[int, int]:
    """Termin je Pendenz (Pendenz-ID → Termin-ID) für eine ganze Liste; ohne Termin fehlt die Pendenz.
    1.19 ersetzt den Körper durch eine Sammelabfrage auf ``object_link``."""
    result: dict[int, int] = {}
    for todo in todos:
        event_id = event_id_of(todo)
        if event_id is not None:
            result[todo.id] = event_id
    return result


def linked_events(db: Session, scope: EventReadScope, todos: Iterable[ProtocolTodo]) -> dict[int, TodoLinkedEvent]:
    """Termin-Kopf je Pendenz für ``scope`` (eine Abfrage für die ganze Liste)."""
    by_todo = event_ids_of(todos)
    if not by_todo:
        return {}
    event_ids = sorted(set(by_todo.values()))
    # Nur Termine des Mandanten (RLS und scope.clause); öffentliche ID für alle, Details nur für sichtbare
    rows = {
        row.id: row
        for row in db.execute(
            select(Event.id, Event.public_id, Event.title, Event.event_date, Event.tenant_id).where(Event.id.in_(event_ids))
        ).all()
    }
    visible = set(db.scalars(select(Event.id).where(Event.id.in_(event_ids), scope.clause()))) if scope.tenant_id is not None else set()
    result: dict[int, TodoLinkedEvent] = {}
    for todo_id, event_id in by_todo.items():
        row = rows.get(event_id)
        if row is None or row.tenant_id != scope.tenant_id:
            continue
        shown = event_id in visible
        result[todo_id] = TodoLinkedEvent(
            id=row.public_id, visible=shown, title=row.title if shown else None, event_date=row.event_date if shown else None,
            via=VIA_DUE_EVENT,
        )
    return result
