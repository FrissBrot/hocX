"""«Termin dieser Pendenz» (1.18, services/todo_event_link.py): Gruppenkopf der Pendenzenliste.

- Heute über die Fälligkeit «zum Termin» (due_event_id); 1.19 stellt nur event_id_of/event_ids_of um.
- Titel und Datum nur, wenn event_read_scope der Person den Termin zeigt, sonst neutral.
- Fremde Mandanten: kein Kopf (der Scope gehört zu einem anderen Mandanten).
"""
from __future__ import annotations

from datetime import date

from app.core.permissions_generated import CLASSIFICATION_LEVELS
from app.schemas.protocol import ProtocolTodoCreate
from app.services import todo_event_link
from app.services.event_visibility import EventReadScope
from app.services.protocol_todo_service import ProtocolTodoService
from app.services.todo_visibility import TodoReadScope
from tests.factories import make_event, make_tenant

service = ProtocolTodoService()
INTERNAL = CLASSIFICATION_LEVELS.index("internal")


def _scope(tenant_id: int, level: int = INTERNAL) -> EventReadScope:
    return EventReadScope(tenant_id=tenant_id, max_level=level, detail_level=level)


def _todo(db, tenant_id: int, task: str, event_id: int | None):
    todo = service.create_standalone_todo(db, tenant_id, ProtocolTodoCreate(task=task, todo_status_id=1))
    todo.due_event_id = event_id
    db.flush()
    return todo


def _items(db, tenant_id: int, scope):
    return {
        item.task: item
        for item in service.list_todos_for_tenant(db, tenant_id, todo_scope=TodoReadScope.whole_tenant(tenant_id), event_scope=scope)
    }


def test_todos_of_the_same_event_share_the_head(db):
    tenant = make_tenant(db, "Organisation Termingruppe")
    camp = make_event(db, tenant.id, "Sommerlager", event_date=date(2027, 7, 10))
    _todo(db, tenant.id, "Zelte bestellen", camp.id)
    _todo(db, tenant.id, "Menüplan", camp.id)
    _todo(db, tenant.id, "Ohne Termin", None)

    items = _items(db, tenant.id, _scope(tenant.id))
    head = items["Zelte bestellen"].linked_event
    assert head is not None and head.id == camp.public_id and head.visible
    assert (head.title, head.event_date, head.via) == ("Sommerlager", date(2027, 7, 10), "due_event")
    assert items["Menüplan"].linked_event == head
    assert items["Ohne Termin"].linked_event is None


def test_hidden_event_gives_a_neutral_head(db):
    tenant = make_tenant(db, "Organisation Termingruppe vertraulich")
    secret = make_event(db, tenant.id, "Geheime Sitzung")
    secret.classification = INTERNAL + 1
    db.flush()
    _todo(db, tenant.id, "Unterlagen", secret.id)

    head = _items(db, tenant.id, _scope(tenant.id))["Unterlagen"].linked_event
    assert head is not None and not head.visible
    assert head.title is None and head.event_date is None
    # Mit genügend Freigabe wieder mit Titel
    assert _items(db, tenant.id, _scope(tenant.id, INTERNAL + 1))["Unterlagen"].linked_event.title == "Geheime Sitzung"


def test_without_scope_no_head_and_foreign_scope_no_head(db):
    tenant = make_tenant(db, "Organisation Termingruppe eigen")
    other = make_tenant(db, "Organisation Termingruppe fremd")
    camp = make_event(db, tenant.id, "Lager")
    todo = _todo(db, tenant.id, "Packliste", camp.id)

    assert _items(db, tenant.id, None)["Packliste"].linked_event is None
    assert todo_event_link.linked_events(db, _scope(other.id), [todo]) == {}


def test_single_function_decides_the_event(db):
    tenant = make_tenant(db, "Organisation Termingruppe Funktion")
    camp = make_event(db, tenant.id, "Lager")
    todo = _todo(db, tenant.id, "Packliste", camp.id)
    assert todo_event_link.event_id_of(todo) == camp.id
    assert todo_event_link.event_ids_of([todo]) == {todo.id: camp.id}
