"""Blöcke im Protokoll-Editor, Teil 2 (hocX 1.16): «Termin verknüpfen», «Liste anzeigen»,
Standard-Person der Pendenzen, Übernahme offener Pendenzen aus Protokoll-Blöcken ins
Folgeprotokoll, Rate-Limit der Einstellungen.

Sicherheitsfokus: ein verknüpfter Termin ist nur einer, den die Person sieht (EventReadScope) und der
höchstens die Stufe des Protokolls hat (K6) - fremd, unbekannt, unsichtbar und zu hoch eingestuft
ergeben dieselbe Antwort. Die Terminfelder schreibt der Editor über PATCH /events (normaler
Schreibweg mit Folgen wie on_event_rescheduled), nie über den Block."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import protocol_elements as element_routes
from app.api.routes import protocols as protocol_routes
from app.api.routes import todos as todo_routes
from app.core.element_types import element_type_code
from app.models import ElementDefinition, Protocol, Template, ProtocolElement, ProtocolElementBlock, ProtocolTodo, TemplateElement
from app.schemas.protocol import (
    EventLinkField,
    ProtocolElementBlockCreate,
    ProtocolElementBlockSettingsUpdate,
    ProtocolElementBlockUpdate,
    ProtocolElementCreate,
    ProtocolTemplateChangesApply,
    ProtocolTodoCreate,
)
from app.services.content_access import CONFIDENTIAL
from app.services.protocol_block_service import block_kind
from app.services.protocol_service import ProtocolService

from tests.factories import (
    make_current_user,
    make_event,
    make_list_definition,
    make_list_entry,
    make_protocol,
    make_participant,
    make_template_participant,
    make_tenant,
)
from tests.test_protocol_editor_blocks import _blocks, _elements, _setup
from app.core.swiss_date import swiss_today


def _status(call) -> int:
    with pytest.raises(HTTPException) as exc_info:
        call()
    return exc_info.value.status_code


def _code(call) -> str:
    with pytest.raises(HTTPException) as exc_info:
        call()
    detail = exc_info.value.detail
    return detail["code"] if isinstance(detail, dict) else str(detail)


def _link(db, element, user, event, **kwargs):
    return element_routes.create_protocol_element_block(
        element.public_id,
        ProtocolElementBlockCreate(element_type="event_link", event_id=event.public_id, **kwargs),
        db=db, user=user,
    )


def _block(db, public_id) -> ProtocolElementBlock:
    return db.scalar(select(ProtocolElementBlock).where(ProtocolElementBlock.public_id == public_id))


# ── Termin verknüpfen ───────────────────────────────────────────────────────────────────────


def test_link_event_creates_form_block_with_fixed_event_and_fields(db):
    tenant, template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    event = make_event(db, tenant.id, title="Auftritt am Frühlingsmarkt", event_date=date(2027, 3, 14))

    read = _link(db, begr, admin, event, event_fields=[EventLinkField(field="event_date"), EventLinkField(field="location", label="Ort")])

    block = _block(db, read.id)
    config = block.configuration_snapshot_json
    assert element_type_code(block.element_type_id) == "form" and block_kind(block) == "event_link"
    assert block.origin == "protocol" and block.title_snapshot == "Auftritt am Frühlingsmarkt"
    assert config["repeat_source_type"] == "event" and config["repeat_source_id"] == event.id
    assert config["event_fields"] == [
        {"field": "event_date", "label": "", "enabled": True}, {"field": "location", "label": "Ort", "enabled": True},
    ]
    # Öffentliche ID für den Editor (blockEventPublicId)
    assert str(read.public_reference_ids["events"][str(event.id)]) == str(event.public_id)

    # Ohne Termin, mit unbekanntem Feld, Termin bei einem anderen Typ: abgelehnt
    assert _code(lambda: element_routes.create_protocol_element_block(
        begr.public_id, ProtocolElementBlockCreate(element_type="event_link"), db=db, user=admin,
    )) == "event_required"
    assert _code(lambda: _link(db, begr, admin, event, event_fields=[EventLinkField(field="tenant_id")])) == "invalid_setting"
    assert _code(lambda: element_routes.create_protocol_element_block(
        begr.public_id, ProtocolElementBlockCreate(element_type="text", event_id=event.public_id), db=db, user=admin,
    )) == "setting_not_allowed"


def test_link_event_respects_tenant_visibility_and_protocol_level(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    foreign = make_event(db, make_tenant(db).id, title="Fremd")
    secret = make_event(db, tenant.id, title="Vertraulich")
    secret.classification = CONFIDENTIAL
    db.flush()
    writer = make_current_user(tenant.id, role="writer")
    cleared = make_current_user(tenant.id, role="admin", max_classification=CONFIDENTIAL)

    # Fremder Termin, unsichtbarer Termin und Termin über der Stufe des Protokolls: gleiche Antwort
    for user, event in ((writer, foreign), (writer, secret), (cleared, secret)):
        assert _code(lambda: _link(db, begr, user, event)) == "event_not_available"
    # Auch der generische Block-PATCH setzt keinen solchen Termin (K6)
    own = _link(db, begr, writer, make_event(db, tenant.id, title="Probe"))
    config = dict(_block(db, own.id).configuration_snapshot_json)
    assert _code(lambda: element_routes.patch_protocol_element_block(
        own.id, ProtocolElementBlockUpdate(configuration_snapshot_json={**config, "repeat_source_id": secret.id}), db=db, user=cleared,
    )) == "invalid_block_config"
    # ... und die Einstellung «Termin wechseln» ebenso
    assert _code(lambda: element_routes.patch_protocol_element_block_settings(
        own.id, ProtocolElementBlockSettingsUpdate(event_id=secret.public_id), db=db, user=cleared,
    )) == "event_not_available"
    # Leser ohne meetings.edit: 403
    reader = make_current_user(tenant.id, permissions=frozenset({"meetings.read"}))
    assert _status(lambda: _link(db, begr, reader, make_event(db, tenant.id))) == 403


def test_linkable_events_lists_only_visible_events_up_to_protocol_level(db):
    tenant, _template, protocol, _admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    upcoming = make_event(db, tenant.id, title="Auftritt", event_date=swiss_today() + timedelta(days=10))
    make_event(db, tenant.id, title="Abgesagt", event_date=swiss_today() + timedelta(days=11), is_cancelled=True)
    secret = make_event(db, tenant.id, title="Geheim", event_date=swiss_today() + timedelta(days=12))
    secret.classification = CONFIDENTIAL
    make_event(db, make_tenant(db).id, title="Fremd", event_date=swiss_today() + timedelta(days=5))
    db.flush()
    cleared = make_current_user(tenant.id, role="admin", max_classification=CONFIDENTIAL)

    titles = [event.title for event in element_routes.list_linkable_events(begr.public_id, search="", db=db, user=cleared)]
    assert "Auftritt" in titles and "Geheim" not in titles and "Fremd" not in titles and "Abgesagt" not in titles
    found = element_routes.list_linkable_events(begr.public_id, search="auftr", db=db, user=cleared)
    assert [event.public_id for event in found] == [upcoming.public_id]
    attacker = make_current_user(make_tenant(db).id, role="admin")
    assert _status(lambda: element_routes.list_linkable_events(begr.public_id, search="", db=db, user=attacker)) == 404


def test_event_link_settings_switch_event_fields_and_editable(db):
    tenant, _template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    first = make_event(db, tenant.id, title="Probe")
    second = make_event(db, tenant.id, title="Konzert")
    read = _link(db, begr, admin, first)

    updated = element_routes.patch_protocol_element_block_settings(
        read.id,
        ProtocolElementBlockSettingsUpdate(
            event_id=second.public_id, editable=False,
            event_fields=[EventLinkField(field="description"), EventLinkField(field="organizer_ids", label="Leitung", enabled=False)],
        ),
        db=db, user=admin,
    )
    block = _block(db, read.id)
    assert block.configuration_snapshot_json["repeat_source_id"] == second.id
    assert block.is_editable_snapshot is False and updated.is_editable_snapshot is False
    assert [field["field"] for field in block.configuration_snapshot_json["event_fields"]] == ["description", "organizer_ids"]
    # Termin-Einstellungen nur am verknüpften Termin
    text = element_routes.create_protocol_element_block(begr.public_id, ProtocolElementBlockCreate(element_type="text"), db=db, user=admin)
    assert _code(lambda: element_routes.patch_protocol_element_block_settings(
        text.id, ProtocolElementBlockSettingsUpdate(editable=False), db=db, user=admin,
    )) == "setting_not_allowed"


def test_event_link_is_deletable_and_never_adopted_into_template(db):
    tenant, _template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    read = _link(db, begr, admin, make_event(db, tenant.id, title="Probe"))
    changes = protocol_routes.get_protocol_template_changes(protocol.public_id, db=db, user=admin).changes
    assert not any(change.block_id == read.id for change in changes)
    element_routes.delete_protocol_element_block(read.id, db=db, user=admin)
    assert _block(db, read.id) is None


def test_pdf_shows_linked_event_fields(db):
    from app.documents.context import BuildContext
    from app.documents.providers.protocol import element_blocks

    tenant, _template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    event = make_event(db, tenant.id, title="Auftritt")
    event.location = "Dorfplatz"
    db.flush()
    _link(db, begr, admin, event, event_fields=[EventLinkField(field="location", label="Standort")])
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", protocol=protocol)
    rendered = repr([child for element in element_blocks(ctx, protocol) for child in element.children])
    assert "Standort" in rendered and "Dorfplatz" in rendered


# ── Liste anzeigen ──────────────────────────────────────────────────────────────────────────


def test_list_block_snapshots_list_and_validates_display(db):
    tenant, template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    helpers = make_list_definition(db, tenant.id, name="Helferliste", first_title="Aufgabe", second_title="Bemerkung")
    make_list_entry(db, helpers.id, first_value={"text": "Aufbau Stand"})
    columns = sorted(helpers.columns, key=lambda column: column.sort_index)

    read = element_routes.create_protocol_element_block(
        begr.public_id, ProtocolElementBlockCreate(element_type="list", list_id=helpers.public_id), db=db, user=admin,
    )
    block = _block(db, read.id)
    assert block_kind(block) == "list" and block.title_snapshot == "Helferliste"
    assert block.configuration_snapshot_json["linked_list_id"] == helpers.id
    assert len(block.configuration_snapshot_json["list_snapshot"]["entries"]) == 1

    element_routes.patch_protocol_element_block_settings(
        read.id,
        ProtocolElementBlockSettingsUpdate(list_display={
            "display": "table", "visible_columns": [columns[0].key, "unbekannt"], "sort_by": columns[0].key,
            "sort_direction": "desc", "highlight_empty": True,
        }),
        db=db, user=admin,
    )
    db.refresh(block)
    config = block.configuration_snapshot_json
    assert config["linked_list_display"] == "table" and config["linked_list_highlight_empty"] is True
    assert config["linked_list_visible_columns"] == [columns[0].key]  # unbekannte Spalte fällt weg
    assert config["linked_list_sort_direction"] == "desc"
    assert _code(lambda: element_routes.patch_protocol_element_block_settings(
        read.id, ProtocolElementBlockSettingsUpdate(list_display={"display": "bogus"}), db=db, user=admin,
    )) == "invalid_setting"
    assert _code(lambda: element_routes.patch_protocol_element_block_settings(
        read.id, ProtocolElementBlockSettingsUpdate(list_display={"bogus": 1}), db=db, user=admin,
    )) == "setting_not_allowed"

    # Liste einer fremden Organisation: wie unbekannt
    foreign = make_list_definition(db, make_tenant(db).id, name="Fremd")
    assert _code(lambda: element_routes.create_protocol_element_block(
        begr.public_id, ProtocolElementBlockCreate(element_type="list", list_id=foreign.public_id), db=db, user=admin,
    )) == "list_not_available"
    assert _code(lambda: element_routes.patch_protocol_element_block_settings(
        read.id, ProtocolElementBlockSettingsUpdate(list_id=foreign.public_id), db=db, user=admin,
    )) == "list_not_available"

    # Beim Abschliessen übernehmbar: Baustein-Block mit Liste, ohne Momentaufnahme
    change = next(change for change in protocol_routes.get_protocol_template_changes(protocol.public_id, db=db, user=admin).changes if change.block_id == read.id)
    protocol_routes.apply_protocol_template_changes(protocol.public_id, ProtocolTemplateChangesApply(keys=[change.key]), db=db, user=admin)
    template_element = db.scalar(select(TemplateElement).where(TemplateElement.template_id == template.id).order_by(TemplateElement.sort_index))
    definition = db.get(ElementDefinition, template_element.element_definition_id)
    adopted = next(entry for entry in definition.configuration_json["blocks"] if entry.get("title") == "Helferliste")
    assert adopted["configuration_json"]["linked_list_id"] == helpers.id
    assert "list_snapshot" not in adopted["configuration_json"]


# ── Pendenzen: Standard-Person, Folgeprotokoll ─────────────────────────────────────────────


def test_todo_default_person_applies_to_new_todos_only_without_assignment(db):
    tenant, template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    lea = make_participant(db, tenant.id, "Lea Huber")
    make_template_participant(db, template.id, lea.id)
    block = element_routes.create_protocol_element_block(begr.public_id, ProtocolElementBlockCreate(element_type="todo"), db=db, user=admin)
    element_routes.patch_protocol_element_block_settings(
        block.id, ProtocolElementBlockSettingsUpdate(todo_default_participant_id=lea.public_id), db=db, user=admin,
    )
    created = todo_routes.create_todo(block.id, ProtocolTodoCreate(task="Website aktualisieren"), db=db, user=admin)
    assert created.assigned_participant_id == lea.public_id

    # Leerer Wert = niemand; fremde Person abgelehnt
    element_routes.patch_protocol_element_block_settings(
        block.id, ProtocolElementBlockSettingsUpdate(todo_default_participant_id=""), db=db, user=admin,
    )
    assert _block(db, block.id).configuration_snapshot_json["todo_default_participant_id"] is None
    stranger = make_participant(db, make_tenant(db).id, "Fremd")
    assert _code(lambda: element_routes.patch_protocol_element_block_settings(
        block.id, ProtocolElementBlockSettingsUpdate(todo_default_participant_id=stranger.public_id), db=db, user=admin,
    )) == "invalid_setting"


def test_open_todos_of_protocol_blocks_carry_over_to_next_protocol(db):
    tenant, template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    in_template_element = element_routes.create_protocol_element_block(
        begr.public_id, ProtocolElementBlockCreate(element_type="todo", title="Pendenzen Website"), db=db, user=admin,
    )
    custom = element_routes.create_protocol_element(protocol.public_id, ProtocolElementCreate(title="Frühlingsmarkt"), db=db, user=admin)
    custom_element = db.scalar(select(ProtocolElement).where(ProtocolElement.public_id == custom.id))
    in_custom_element = element_routes.create_protocol_element_block(
        custom_element.public_id, ProtocolElementBlockCreate(element_type="todo", title="Helfer"), db=db, user=admin,
    )
    open_todo = todo_routes.create_todo(in_template_element.id, ProtocolTodoCreate(task="Termine nachtragen"), db=db, user=admin)
    todo_routes.create_todo(in_template_element.id, ProtocolTodoCreate(task="Erledigt", todo_status_id=3), db=db, user=admin)
    todo_routes.create_todo(in_custom_element.id, ProtocolTodoCreate(task="Kuchen organisieren"), db=db, user=admin)

    # Folgeprotokoll wie aus der Vorlage (zweites create_from_template verträgt die Test-Session nicht)
    following = make_protocol(db, tenant.id, template.id, protocol_number="P-2", protocol_date=date(2026, 11, 1))
    service = ProtocolService()
    service.sync_with_template(db, following.id)
    service._carry_over_protocol_todo_blocks(db, protocol=following, template=db.get(Template, template.id), todo_visible=None)
    following_id = following.id
    elements = _elements(db, following_id)
    titles = [element.section_name_snapshot for element in elements]
    assert "Frühlingsmarkt" in titles
    carried = {
        block.block_title_snapshot: [todo.task for todo in db.scalars(select(ProtocolTodo).where(ProtocolTodo.protocol_element_block_id == block.id))]
        for element in elements for block in _blocks(db, element.id) if block.origin == "protocol" and element_type_code(block.element_type_id) == "todo"
    }
    assert carried == {"Pendenzen Website": ["Termine nachtragen"], "Helfer": ["Kuchen organisieren"]}
    website_block = next(
        block for element in elements for block in _blocks(db, element.id) if block.block_title_snapshot == "Pendenzen Website"
    )
    assert db.get(ProtocolElement, website_block.protocol_element_id).template_element_id == begr.template_element_id
    # Das Original bleibt im Vorgänger
    assert db.get(ProtocolTodo, db.scalar(select(ProtocolTodo.id).where(ProtocolTodo.public_id == open_todo.id))) is not None
    assert db.get(Protocol, following_id).status == "geplant"


# ── Rate-Limit (Low-Fund Teil 1) ────────────────────────────────────────────────────────────


def test_settings_and_reset_are_rate_limited(db, monkeypatch):
    _tenant, _template, protocol, admin = _setup(db)
    block = _blocks(db, _elements(db, protocol.id)[0].id)[0]
    seen: list[str] = []
    monkeypatch.setattr(element_routes, "enforce_rate_limit", lambda key, **kwargs: seen.append(key))
    element_routes.patch_protocol_element_block_settings(block.public_id, ProtocolElementBlockSettingsUpdate(block_title="x"), db=db, user=admin)
    element_routes.reset_protocol_element_block_to_template(block.public_id, db=db, user=admin)
    assert any(key.startswith("protocol-block-settings:") for key in seen)
    assert any(key.startswith("protocol-block-reset:") for key in seen)


def test_long_block_title_neither_saved_nor_blocking_next_protocol(db):
    """Bug-Bounty 1.16: Titel am Ort (generischer Block-PATCH) hatte keine Längengrenze. Ein Pendenzen-
    Block mit Titel über 200 Zeichen und offener Pendenz liess beim nächsten Protokoll der Vorlage
    create_block mit title_too_long scheitern - der Vorgänger ist abgeschlossen, also dauerhaft."""
    tenant, template, protocol, admin = _setup(db)
    begr = _elements(db, protocol.id)[0]
    block = element_routes.create_protocol_element_block(
        begr.public_id, ProtocolElementBlockCreate(element_type="todo", title="Kurz"), db=db, user=admin,
    )
    assert _code(lambda: element_routes.patch_protocol_element_block(
        block.id, ProtocolElementBlockUpdate(block_title_snapshot="x" * 201), db=db, user=admin,
    )) == "title_too_long"
    # Bestand (ältere oder anders gesetzte Titel): die Übernahme kürzt statt abzubrechen
    _block(db, block.id).block_title_snapshot = "y" * 300
    db.flush()
    todo_routes.create_todo(block.id, ProtocolTodoCreate(task="offen"), db=db, user=admin)
    following = make_protocol(db, tenant.id, template.id, protocol_number="P-2", protocol_date=date(2026, 11, 1))
    service = ProtocolService()
    service.sync_with_template(db, following.id)
    service._carry_over_protocol_todo_blocks(db, protocol=following, template=db.get(Template, template.id), todo_visible=None)
    carried = [
        b for element in _elements(db, following.id) for b in _blocks(db, element.id)
        if b.origin == "protocol" and element_type_code(b.element_type_id) == "todo"
    ]
    assert [b.block_title_snapshot for b in carried] == ["y" * 200]
