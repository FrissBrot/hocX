"""Protokoll-PDF: Pendenz mit mehreren Verantwortlichen (Bug-Bounty 2026-12-03, dokumente/logik).

`documents/repository.py::_todo_query` (Pendenzen-Bausteine eines offenen Protokolls) las nur
`protocol_todo.assigned_participant_id` - die erste Person. Pendenzen-Liste, Board und der beim
Abschluss eingefrorene Stand zeigen alle Verantwortlichen («Anna, Ben»). Dasselbe Protokoll nannte
im PDF also vor dem Abschluss eine Person, danach zwei; im Entwurf fehlte die zweite ganz."""
from __future__ import annotations

from app.documents.repository import ProtocolContent, list_block_todos, list_todos_by_tag
from app.services import task_package_service
from app.services.protocol_todo_service import ProtocolTodoService
from tests.factories import (
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)


def _protocol_with_shared_todo(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="todo")
    shared = make_protocol_todo(db, block.id, task="Zelt aufbauen", sort_index=0)
    shared.tags = ["Lager"]
    single = make_protocol_todo(db, block.id, task="Einkaufen", sort_index=1)
    unassigned = make_protocol_todo(db, block.id, task="Offen", sort_index=2)
    ben = make_participant(db, tenant.id, "Ben")
    anna = make_participant(db, tenant.id, "Anna")
    # Reihenfolge wie gewählt (sort_index), nicht alphabetisch
    task_package_service.set_todo_assignees(db, shared, [ben.id, anna.id])
    # Altbestand: nur das Einzelfeld, keine Zeile in protocol_todo_assignee
    single.assigned_participant_id = anna.id
    db.flush()
    return protocol, block, unassigned


def _names(rows) -> dict[str, str | None]:
    return {row.ProtocolTodo.task: row.assigned_participant_name for row in rows}


def test_open_protocol_lists_all_assignees_of_a_todo(db):
    protocol, block, _ = _protocol_with_shared_todo(db)
    expected = {"Zelt aufbauen": "Ben, Anna", "Einkaufen": "Anna", "Offen": None}

    assert _names(list_block_todos(db, protocol, block.id)) == expected
    assert _names(ProtocolContent(db, protocol).block_todos(block.id)) == expected
    assert _names(list_todos_by_tag(db, protocol, "Lager")) == {"Zelt aufbauen": "Ben, Anna"}


def test_open_protocol_shows_the_same_assignees_as_the_frozen_snapshot(db):
    protocol, block, _ = _protocol_with_shared_todo(db)

    snapshot = ProtocolTodoService().build_protocol_snapshot(db, protocol)
    frozen = {item["task"]: item["assigned_participant_name"] for item in snapshot["blocks"][str(block.id)]}

    assert frozen == _names(list_block_todos(db, protocol, block.id))
