"""Übernahme offener Pendenzen ins nächste Protokoll: eine im Vorgänger mit «Änderungen nachverfolgen»
zur Löschung vorgemerkte Pendenz (pending_delete) ist für alle Listen schon weg und darf nicht kopiert
werden (sonst bleibt sie im Folgeprotokoll stehen, obwohl sie im Vorgänger mit dem Durchführen gelöscht wird)."""
from __future__ import annotations

from datetime import date

from sqlalchemy import select

from app.models import ProtocolElement, ProtocolElementBlock, ProtocolTodo, TodoStatus
from app.schemas.protocol import ProtocolCreateFromTemplate
from app.services.protocol_service import ProtocolService
from tests.factories import (
    element_type_id,
    make_element_definition,
    make_protocol,
    make_template,
    make_template_element,
    make_tenant,
)


def _todo_block_def(db) -> dict:
    return {
        "id": 10, "title": "Pendenzen", "description": None, "block_title": None, "default_content": "",
        "copy_from_last_protocol": False, "element_type_id": element_type_id(db, "todo"), "render_type_id": 2,
        "is_editable": True, "allows_multiple_values": False, "export_visible": True, "is_visible": True,
        "sort_index": 10, "render_order": 10, "configuration_json": {},
    }


def test_pending_delete_todo_is_not_carried_over(db):
    tenant = make_tenant(db, "Organisation Übernahme gelöscht")
    template = make_template(db, tenant.id, name="Vorstand")
    definition = make_element_definition(db, tenant.id, "Pendenzen", blocks=[_todo_block_def(db)])
    template_element = make_template_element(db, template.id, definition.id, sort_index=10, section_name="Pendenzen")
    previous = make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2026, 9, 1), status="geplant")
    element = ProtocolElement(protocol_id=previous.id, template_element_id=template_element.id, sort_index=10, section_name_snapshot="Pendenzen")
    db.add(element)
    db.flush()
    block = ProtocolElementBlock(
        protocol_element_id=element.id, element_type_id=element_type_id(db, "todo"), render_type_id=2,
        title_snapshot="Pendenzen", is_editable_snapshot=True, sort_index=10, configuration_snapshot_json={},
    )
    db.add(block)
    db.flush()
    open_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open"))
    db.add(ProtocolTodo(tenant_id=tenant.id, protocol_element_block_id=block.id, sort_index=0, task="Bleibt", todo_status_id=open_id))
    db.add(ProtocolTodo(tenant_id=tenant.id, protocol_element_block_id=block.id, sort_index=10, task="Gelöscht", todo_status_id=open_id, pending_delete=True))
    db.flush()

    new_id = ProtocolService().create_from_template(
        db, ProtocolCreateFromTemplate(template_id=template.public_id, protocol_number="P-2", protocol_date=date(2026, 10, 1)),
        tenant_id=tenant.id, created_by=None,
    )
    new_block = db.scalar(
        select(ProtocolElementBlock).join(ProtocolElement).where(
            ProtocolElement.protocol_id == new_id, ProtocolElementBlock.element_type_id == element_type_id(db, "todo")
        )
    )
    tasks = list(db.scalars(select(ProtocolTodo.task).where(ProtocolTodo.protocol_element_block_id == new_block.id).order_by(ProtocolTodo.sort_index)))
    assert tasks == ["Bleibt"]
