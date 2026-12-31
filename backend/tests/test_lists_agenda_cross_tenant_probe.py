"""Regressionstest Mandantentrennung: ein fremder
Mandant ruft jede Listen- und Anliegen-Route mit IDs des Besitzers auf (Pfad und Body). Erwartet:
überall 404/400 wie bei unbekannten IDs, nie ein Treffer, nie eine Änderung beim Besitzer."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.core.tenant_scope import bind_system_scope
from app.api.routes import agenda_items as agenda_route
from app.api.routes import lists as lists_route
from app.schemas.agenda import AgendaItemCreate, AgendaItemPostpone, AgendaItemUpdate, AgendaSchedule, ProtocolAgendaItemCreate
from app.schemas.list_definition import (
    ListColumnCreate,
    ListColumnOrder,
    ListColumnUpdate,
    ListDefinitionUpdate,
    ListEntryCreate,
    ListEntryUpdate,
)
from app.services.agenda_item_service import AgendaItemService, Schedule
from tests.factories import (
    make_current_user,
    make_event,
    make_list_definition,
    make_list_entry,
    make_participant,
    make_protocol,
    make_template,
    make_tenant,
)


def _denied(call):
    with pytest.raises(HTTPException) as caught:
        call()
    assert caught.value.status_code in (400, 404, 422), caught.value.detail


def test_foreign_tenant_cannot_use_owner_list_routes(db):
    owner = make_tenant(db)
    other = make_tenant(db)
    definition = make_list_definition(db, owner.id, extra_columns=[("Person", "participant")])
    entry = make_list_entry(db, definition.id, first_value={"text_value": "geheim"})
    db.commit()
    bind_system_scope(db, "test:setup2")
    definition_pid, entry_pid = definition.public_id, entry.public_id
    foreign = make_current_user(other.id)
    r = lists_route
    cid = "k1"
    calls = {
        "patch": lambda: r.patch_definition(definition_pid, ListDefinitionUpdate(name="x"), db=db, user=foreign),
        "col_create": lambda: r.create_column(definition_pid, ListColumnCreate(title="x"), db=db, user=foreign),
        "col_patch": lambda: r.patch_column(definition_pid, cid, ListColumnUpdate(title="x"), db=db, user=foreign),
        "col_delete": lambda: r.delete_column(definition_pid, cid, db=db, user=foreign),
        "col_order": lambda: r.reorder_columns(definition_pid, ListColumnOrder(column_ids=["k1", "k2"]), db=db, user=foreign),
        "col_usages": lambda: r.get_column_usages(definition_pid, cid, db=db, user=foreign),
        "delete": lambda: r.delete_definition(definition_pid, db=db, user=foreign),
        "entries": lambda: r.list_entries(definition_pid, db=db, user=foreign),
        "entry_create": lambda: r.create_entry(definition_pid, ListEntryCreate(values={"k1": {"text_value": "x"}}), db=db, user=foreign),
        "entry_patch": lambda: r.patch_entry(entry_pid, ListEntryUpdate(values={"k1": {"text_value": "x"}}), db=db, user=foreign),
        "entry_delete": lambda: r.delete_entry(entry_pid, db=db, user=foreign),
        "import_format": lambda: r.get_list_import_format(definition_pid, db=db, user=foreign),
    }
    for name, call in calls.items():
        try:
            call()
        except HTTPException as exc:
            assert exc.status_code in (400, 404, 422), (name, exc.status_code, exc.detail)
        else:
            pytest.fail(f"{name}: fremder Mandant bekam keine Ablehnung")
    bind_system_scope(db, "test:verify")
    db.refresh(entry)
    db.refresh(definition)
    assert entry.values_json["k1"]["text_value"] == "geheim"
    assert definition.name != "x"
    assert r.list_all_entries(db=db, user=foreign) == {}


@pytest.mark.parametrize("key", ["k3", "k4", "k5"])
def test_entry_values_reject_foreign_references(db, key):
    owner = make_tenant(db)
    other = make_tenant(db)
    person = make_participant(db, owner.id, "Fremde Person")
    event = make_event(db, owner.id, "Fremder Termin")
    mine = make_list_definition(db, other.id, extra_columns=[("P", "participant"), ("Ps", "participants"), ("E", "event")])
    db.commit()
    bind_system_scope(db, "test:setup2")
    user = make_current_user(other.id)
    value = {"k3": {"participant_id": str(person.public_id)}, "k4": {"participant_ids": [str(person.public_id)]},
             "k5": {"event_id": str(event.public_id)}}[key]
    with pytest.raises((HTTPException, ValueError)):
        lists_route.create_entry(mine.public_id, ListEntryCreate(values={key: value}), db=db, user=user)


def test_foreign_tenant_cannot_use_owner_agenda_routes(db):
    owner = make_tenant(db)
    other = make_tenant(db)
    template = make_template(db, owner.id)
    mine = make_template(db, other.id)
    protocol = make_protocol(db, owner.id, template.id)
    item = AgendaItemService().create(db, tenant_id=owner.id, template=template, template_element_id=None,
                                      title="geheim", body=None, schedule=Schedule(kind="next_meeting", month=None), created_by=None)
    db.commit()
    bind_system_scope(db, "test:setup2")
    template_pid, mine_pid, item_pid, protocol_pid = template.public_id, mine.public_id, item.public_id, protocol.public_id
    foreign = make_current_user(other.id)
    a = agenda_route
    sched = AgendaSchedule()
    calls = {
        "create_foreign_template": lambda: a.create_agenda_item(AgendaItemCreate(template_id=template_pid, title="x"), db=db, user=foreign),
        "update": lambda: a.update_agenda_item(item_pid, AgendaItemUpdate(title="x"), db=db, user=foreign),
        "update_to_foreign_template": lambda: a.update_agenda_item(item_pid, AgendaItemUpdate(template_id=template_pid), db=db, user=foreign),
        "postpone": lambda: a.postpone_agenda_item(item_pid, AgendaItemPostpone(schedule=sched), db=db, user=foreign),
        "delete": lambda: a.delete_agenda_item(item_pid, db=db, user=foreign),
        "pref": lambda: a.save_agenda_template_preference(a.AgendaTemplatePreference(template_id=template_pid), db=db, user=foreign),
        "protocol_list": lambda: a.list_protocol_agenda_items(protocol_pid, db=db, user=foreign),
        "protocol_create": lambda: a.create_protocol_agenda_item(protocol_pid, ProtocolAgendaItemCreate(title="x"), db=db, user=foreign),
    }
    for name, call in calls.items():
        try:
            call()
        except HTTPException as exc:
            assert exc.status_code in (400, 404, 422), (name, exc.status_code, exc.detail)
        else:
            pytest.fail(f"{name}: fremder Mandant bekam keine Ablehnung")
    assert a.list_agenda_items(db=db, user=foreign) == []
    # eigener Mandant, aber Punkt/Protokoll-Element des Besitzers im Body
    _denied(lambda: a.create_agenda_item(AgendaItemCreate(template_id=mine_pid, template_element_id=item_pid, title="x"), db=db, user=foreign))
