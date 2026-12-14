"""Blöcke im Protokoll-Editor (hocX 1.16, Migration 1320): hinzufügen, löschen, sortieren,
einstellen, auf Vorlage zurücksetzen; Vorlagen-Abgleich, Abweichungen beim Abschliessen und
Übernahme in die Vorlage; PDF-Titel ohne Doppelung; Rechte und Mandantentrennung.

Wichtigste Regel wie bei den Traktanden: Änderungen im Protokoll ändern NIE die Vorlage - nur die
ausdrückliche Übernahme (templates.edit)."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import protocol_elements as element_routes
from app.api.routes import protocols as protocol_routes
from app.core.element_types import element_type_code
from app.models import ElementDefinition, Protocol, ProtocolElement, ProtocolElementBlock, Template, TemplateElement
from app.schemas.protocol import (
    ProtocolCreateFromTemplate,
    ProtocolElementBlockCreate,
    ProtocolElementBlockOrderUpdate,
    ProtocolElementBlockSettingsUpdate,
    ProtocolElementBlockUpdate,
    ProtocolElementCreate,
    ProtocolTemplateChangesApply,
    ProtocolTextUpdate,
)
from app.services.protocol_service import ProtocolService

from tests.factories import (
    element_type_id,
    make_current_user,
    make_element_definition,
    make_protocol,
    make_template,
    make_template_element,
    make_tenant,
)

RENDER_TYPE_PARAGRAPH = 2


def _definition_block(db, title: str, code: str = "text", sort_index: int = 10) -> dict:
    return {
        "id": sort_index, "title": title, "description": None, "block_title": None,
        "default_content": "", "copy_from_last_protocol": False,
        "element_type_id": element_type_id(db, code), "render_type_id": RENDER_TYPE_PARAGRAPH,
        "is_editable": True, "allows_multiple_values": False, "export_visible": True, "is_visible": True,
        "sort_index": sort_index, "render_order": sort_index, "configuration_json": {},
    }


def _setup(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id, name="Vorstand")
    for index, title in enumerate(("Begrüssung", "Termine")):
        blocks = [_definition_block(db, title)]
        if title == "Termine":
            blocks = [_definition_block(db, "Nächste Termine", "todo")]
        definition = make_element_definition(db, tenant.id, title, blocks=blocks)
        make_template_element(db, template.id, definition.id, sort_index=(index + 1) * 10, section_name=title)
    db.flush()
    protocol_id = ProtocolService().create_from_template(
        db,
        ProtocolCreateFromTemplate(template_id=template.public_id, protocol_number="P-1", protocol_date=date(2026, 10, 1)),
        tenant_id=tenant.id,
        created_by=None,
    )
    admin = make_current_user(tenant.id, role="admin")
    return tenant, template, db.get(Protocol, protocol_id), admin


def _elements(db, protocol_id: int) -> list[ProtocolElement]:
    return list(db.scalars(
        select(ProtocolElement).where(ProtocolElement.protocol_id == protocol_id).order_by(ProtocolElement.sort_index)
    ))


def _blocks(db, element_id: int) -> list[ProtocolElementBlock]:
    return list(db.scalars(
        select(ProtocolElementBlock).where(ProtocolElementBlock.protocol_element_id == element_id).order_by(ProtocolElementBlock.sort_index)
    ))


def _add(db, element: ProtocolElement, user, code: str, title: str | None = None, after=None):
    return element_routes.create_protocol_element_block(
        element.public_id,
        ProtocolElementBlockCreate(element_type=code, title=title, after_block_id=after.public_id if after else None),
        db=db, user=user,
    )


def _status(call) -> int:
    with pytest.raises(HTTPException) as exc_info:
        call()
    return exc_info.value.status_code


def _code(call) -> str:
    with pytest.raises(HTTPException) as exc_info:
        call()
    return exc_info.value.detail["code"]


# ── Hinzufügen ──────────────────────────────────────────────────────────────────────────────


def test_add_blocks_of_allowed_types_only_in_protocol(db):
    _tenant, template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    template_block = _blocks(db, begr.id)[0]
    version = db.get(Template, template.id).version

    for code in ("text", "todo", "image", "event_list"):
        read = _add(db, begr, admin, code, title=f"Neu {code}")
        assert read.origin == "protocol" and read.config_customized is False
        assert element_type_code(read.element_type_id) == code
    first = _add(db, begr, admin, "text", title="Gleich danach", after=template_block)

    blocks = _blocks(db, begr.id)
    assert blocks[0].id == template_block.id and blocks[1].public_id == first.id
    assert [block.sort_index for block in blocks] == [10, 20, 30, 40, 50, 60]
    event_list = next(block for block in blocks if element_type_code(block.element_type_id) == "event_list")
    assert event_list.configuration_snapshot_json["event_filter"]["range"]["mode"] == "window"
    assert db.get(Template, template.id).version == version  # Vorlage unverändert


def test_add_rejects_template_only_types_closed_protocol_and_missing_permission(db):
    tenant, template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    assert _code(lambda: _add(db, begr, admin, "attendance")) == "block_type_not_allowed"
    assert _status(lambda: _add(db, begr, admin, "text", title="x" * 201)) == 422
    reader = make_current_user(tenant.id, permissions=frozenset({"meetings.read"}))
    assert _status(lambda: _add(db, begr, reader, "text")) == 403
    # Vorgänger aus einem anderen Traktandum: wie unbekannt
    other_block = _blocks(db, _elements(db, protocol.id)[1].id)[0]
    assert _status(lambda: _add(db, begr, admin, "text", after=other_block)) == 404
    protocol.status = "abgeschlossen"
    db.flush()
    assert _status(lambda: _add(db, begr, admin, "text")) == 409


def test_foreign_tenant_ids_answer_404(db):
    _tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    block = _blocks(db, begr.id)[0]
    attacker = make_current_user(make_tenant(db).id, role="admin")
    assert _status(lambda: _add(db, begr, attacker, "text")) == 404
    assert _status(lambda: element_routes.put_protocol_element_block_order(
        begr.public_id, ProtocolElementBlockOrderUpdate(block_ids=[block.public_id], expected_block_ids=[block.public_id]), db=db, user=attacker,
    )) == 404
    assert _status(lambda: element_routes.patch_protocol_element_block_settings(
        block.public_id, ProtocolElementBlockSettingsUpdate(block_title="x"), db=db, user=attacker,
    )) == 404
    assert _status(lambda: element_routes.reset_protocol_element_block_to_template(block.public_id, db=db, user=attacker)) == 404
    assert _status(lambda: element_routes.delete_protocol_element_block(block.public_id, db=db, user=attacker)) == 404


# ── Löschen, Sortieren ──────────────────────────────────────────────────────────────────────


def test_delete_only_blocks_created_in_protocol(db):
    _tenant, _template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    template_block = _blocks(db, begr.id)[0]
    added = _add(db, begr, admin, "text", title="Weg damit")

    assert _code(lambda: element_routes.delete_protocol_element_block(template_block.public_id, db=db, user=admin)) == "template_block"
    element_routes.delete_protocol_element_block(added.id, db=db, user=admin)
    assert [block.id for block in _blocks(db, begr.id)] == [template_block.id]


def test_reorder_is_atomic_and_detects_stale_order(db):
    _tenant, _template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    template_block = _blocks(db, begr.id)[0]
    added = _add(db, begr, admin, "todo")
    current = [template_block.public_id, added.id]

    result = element_routes.put_protocol_element_block_order(
        begr.public_id, ProtocolElementBlockOrderUpdate(block_ids=current[::-1], expected_block_ids=current), db=db, user=admin,
    )
    assert result.block_ids == current[::-1]
    assert [block.public_id for block in _blocks(db, begr.id)] == current[::-1]
    with pytest.raises(HTTPException) as exc_info:
        element_routes.put_protocol_element_block_order(
            begr.public_id, ProtocolElementBlockOrderUpdate(block_ids=current, expected_block_ids=current), db=db, user=admin,
        )
    assert exc_info.value.status_code == 409 and exc_info.value.detail["block_ids"] == [str(i) for i in current[::-1]]


# ── Einstellen, zurücksetzen ────────────────────────────────────────────────────────────────


def test_settings_customize_template_block_and_reset(db):
    _tenant, _template, protocol, admin = _setup(db)
    termine = _elements(db, protocol.id)[1]
    block = _blocks(db, termine.id)[0]

    read = element_routes.patch_protocol_element_block_settings(
        block.public_id,
        ProtocolElementBlockSettingsUpdate(block_title="Offene Punkte", export_visible=False, todo_due_tag_filter="Sitzung"),
        db=db, user=admin,
    )
    assert read.config_customized is True and read.block_title_snapshot == "Offene Punkte"
    db.refresh(block)
    assert block.export_visible_snapshot is False
    assert block.configuration_snapshot_json["todo_due_tag_filter"] == "Sitzung"
    assert block.template_config_snapshot["title_snapshot"] == "Nächste Termine"

    # Nicht erlaubte Einstellung je Typ, ungültiger Filter
    assert _code(lambda: element_routes.patch_protocol_element_block_settings(
        block.public_id, ProtocolElementBlockSettingsUpdate(event_display={"event_show_date": False}), db=db, user=admin,
    )) == "setting_not_allowed"

    reset = element_routes.reset_protocol_element_block_to_template(block.public_id, db=db, user=admin)
    assert reset.config_customized is False
    db.refresh(block)
    assert block.title_snapshot == "Nächste Termine" and block.block_title_snapshot is None
    assert block.export_visible_snapshot is True
    assert "todo_due_tag_filter" not in block.configuration_snapshot_json
    assert _code(lambda: element_routes.reset_protocol_element_block_to_template(block.public_id, db=db, user=admin)) == "not_customized"


def test_event_list_settings_validate_filter(db):
    _tenant, _template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    added = _add(db, begr, admin, "event_list", title="Nächste Termine")
    read = element_routes.patch_protocol_element_block_settings(
        added.id,
        ProtocolElementBlockSettingsUpdate(event_filter={"tags": ["Auftritt"], "range": {"mode": "future"}}, event_display={"event_show_location": False}),
        db=db, user=admin,
    )
    assert read.configuration_snapshot_json["event_filter"]["tags"] == ["Auftritt"]
    assert read.configuration_snapshot_json["event_show_location"] is False
    assert read.config_customized is False  # Block aus dem Protokoll: keine Anpassung einer Vorlage
    assert _code(lambda: element_routes.patch_protocol_element_block_settings(
        added.id, ProtocolElementBlockSettingsUpdate(event_filter={"range": {"mode": "bogus"}}), db=db, user=admin,
    )) == "invalid_setting"


def test_inline_title_marks_template_block_customized(db):
    _tenant, _template, protocol, admin = _setup(db)
    block = _blocks(db, _elements(db, protocol.id)[0].id)[0]
    element_routes.patch_protocol_element_block(block.public_id, ProtocolElementBlockUpdate(block_title_snapshot="Hallo"), db=db, user=admin)
    db.refresh(block)
    assert block.config_customized is True and block.template_config_snapshot["block_title_snapshot"] is None


# ── Abgleich, Abweichungen, Übernahme ───────────────────────────────────────────────────────


def test_sync_keeps_protocol_blocks_and_customized_title(db):
    _tenant, template, protocol, admin = _setup(db)
    begr, termine = _elements(db, protocol.id)
    template_block = _blocks(db, termine.id)[0]
    added = _add(db, begr, admin, "image", title="Fotos")
    element_routes.patch_protocol_element_block_settings(
        template_block.public_id, ProtocolElementBlockSettingsUpdate(block_title="Eigener Titel"), db=db, user=admin,
    )

    ProtocolService().sync_with_template(db, protocol.id)

    assert added.id in {block.public_id for block in _blocks(db, begr.id)}
    synced = next(block for block in _blocks(db, termine.id) if block.id == template_block.id)
    assert synced.block_title_snapshot == "Eigener Titel" and synced.config_customized is True


def test_template_changes_list_and_apply_blocks(db):
    _tenant, template, protocol, admin = _setup(db)
    begr, termine = _elements(db, protocol.id)
    added = _add(db, begr, admin, "todo", title="Pendenzen Website")
    template_block = _blocks(db, termine.id)[0]
    element_routes.patch_protocol_element_block_settings(
        template_block.public_id, ProtocolElementBlockSettingsUpdate(block_title="Offen", export_visible=False), db=db, user=admin,
    )

    changes = protocol_routes.get_protocol_template_changes(protocol.public_id, db=db, user=admin).changes
    by_kind = {change.kind: change for change in changes}
    assert by_kind["block_added"].block_id == added.id and by_kind["block_added"].block_type == "todo"
    assert by_kind["block_config"].changed_fields == ["title", "export_visible"]

    result = protocol_routes.apply_protocol_template_changes(
        protocol.public_id,
        ProtocolTemplateChangesApply(keys=[by_kind["block_added"].key, by_kind["block_config"].key]),
        db=db, user=admin,
    )
    assert result.changes == []
    begr_te = db.scalar(select(TemplateElement).where(TemplateElement.template_id == template.id).order_by(TemplateElement.sort_index))
    definition = db.get(ElementDefinition, begr_te.element_definition_id)
    titles = [block.get("block_title") for block in definition.configuration_json["blocks"]]
    assert "Pendenzen Website" in titles
    linked = db.scalar(select(ProtocolElementBlock).where(ProtocolElementBlock.public_id == added.id))
    assert linked.origin == "template" and linked.configuration_snapshot_json["source_sort_index"] is not None

    # Folgeprotokoll hat den neuen Block und den übernommenen Titel, im PDF aus
    following = make_protocol(db, template.tenant_id, template.id, protocol_number="P-2", protocol_date=date(2026, 11, 1))
    ProtocolService().sync_with_template(db, following.id)
    following_blocks = [block for element in _elements(db, following.id) for block in _blocks(db, element.id)]
    assert any(block.block_title_snapshot == "Pendenzen Website" for block in following_blocks)
    offen = next(block for block in following_blocks if block.block_title_snapshot == "Offen")
    assert offen.export_visible_snapshot is False


def test_added_element_has_untitled_block_and_carries_all_blocks_into_template(db):
    _tenant, template, protocol, admin = _setup(db)
    read = element_routes.create_protocol_element(protocol.public_id, ProtocolElementCreate(title="Kostüme"), db=db, user=admin)
    assert read.blocks[0].title_snapshot == "" and read.blocks[0].origin == "protocol"
    element = db.scalar(select(ProtocolElement).where(ProtocolElement.public_id == read.id))
    _add(db, element, admin, "todo", title="Aufgaben")
    key = next(change.key for change in protocol_routes.get_protocol_template_changes(protocol.public_id, db=db, user=admin).changes if change.kind == "added")
    protocol_routes.apply_protocol_template_changes(protocol.public_id, ProtocolTemplateChangesApply(keys=[key]), db=db, user=admin)
    db.refresh(element)
    definition = db.get(ElementDefinition, db.get(TemplateElement, element.template_element_id).element_definition_id)
    assert [element_type_code(block["element_type_id"]) for block in definition.configuration_json["blocks"]] == ["text", "todo"]
    assert definition.configuration_json["blocks"][0]["title"] == ""


# ── PDF ─────────────────────────────────────────────────────────────────────────────────────


def test_pdf_omits_duplicate_or_switched_off_block_titles(db):
    from app.documents.context import BuildContext
    from app.documents.providers.protocol import element_blocks

    tenant, _template, protocol, admin = _setup(db)
    begr, termine = _elements(db, protocol.id)
    _add(db, begr, admin, "text", title="begrüssung ")  # gleich dem Traktandentitel
    keep = _add(db, begr, admin, "text", title="Eigener Untertitel")
    off = _add(db, termine, admin, "text", title="Ohne Untertitel")
    element_routes.patch_protocol_element_block_settings(off.id, ProtocolElementBlockSettingsUpdate(title_as_subtitle=False), db=db, user=admin)
    for block_id in (keep.id, off.id):
        element_routes.put_protocol_text(block_id, ProtocolTextUpdate(content="Inhalt"), db=db, user=admin)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", protocol=protocol)
    titles = [child.title for element in element_blocks(ctx, protocol) for child in element.children]
    assert "Eigener Untertitel" in titles
    assert not any(title and title.strip().lower() == "begrüssung" for title in titles)
    assert "Ohne Untertitel" not in titles
