"""Protokoll-Block «Personen anzeigen» (hocX 1.17, P4; services/people_block_service.py).

- Formular-Block (kein eigener Elementtyp) mit Momentaufnahme v2: Name immer, Übername, Profil-Listen,
  Kontaktspalten; Darstellung Tabelle/Gruppen/Namensliste; Stichtag = Sitzungsdatum aus dem Journal.
- Kontaktspalten nur mit «Kontaktdaten ansehen» und zweitem Faktor; ohne Recht bleiben vorhandene Werte
  unverändert, sonst «Spalte ausgeblendet». Kein Umweg über das freie Konfigurations-JSON oder Vorlagen.
- Kontaktdaten machen das Protokoll beim Abschluss «vertraulich», ohne Ausnahme der Organisation/Vorlage.
- Kreise nur mit Kreis-Recht; fremde Listen/Kreise wie unbekannte.
- Connector/Assistent: nur die Namensliste.
"""
from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import protocol_elements as element_routes
from app.core.element_types import element_type_code
from app.core.permissions import P
from app.documents.context import BuildContext
from app.documents.model import ListTableBlock, RichTextBlock
from app.documents.providers.protocol import _people_block
from app.models import Circle, CircleMember, ListAssignment, PersonContact, ProtocolElementBlock, Tenant
from app.schemas.protocol import ProtocolElementBlockCreate, ProtocolElementBlockSettingsUpdate, ProtocolElementBlockUpdate
from app.services import content_access, list_profile_service, people_block_service, protocol_classification
from app.services.protocol_block_service import block_kind
from app.services.protocol_element_service import ProtocolElementService
from tests.factories import make_app_user, make_current_user, make_list_definition, make_list_entry, make_tenant
from tests.test_protocol_editor_blocks import _elements, _setup

EDIT = frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT, P.PARTICIPANTS_READ})
CONTACTS = EDIT | {P.PARTICIPANTS_CONTACT_DETAILS}


def _user(tenant_id, permissions, *, mfa=True):
    return dataclasses.replace(
        make_current_user(tenant_id, permissions=frozenset(permissions), max_classification=2), mfa_verified=mfa, auth_time=datetime.now(UTC),
    )


def _code(call) -> tuple[int, str]:
    with pytest.raises(HTTPException) as exc_info:
        call()
    detail = exc_info.value.detail
    return exc_info.value.status_code, (detail.get("code") if isinstance(detail, dict) else str(detail))


def _block(db, public_id) -> ProtocolElementBlock:
    return db.scalar(select(ProtocolElementBlock).where(ProtocolElementBlock.public_id == public_id))


def _names(snapshot) -> list[str]:
    return [entry["values"].get("name", {}).get("text_value", "") for entry in snapshot["entries"]]


def _value(snapshot, name, key):
    entry = next(entry for entry in snapshot["entries"] if entry["values"].get("name", {}).get("text_value") == name)
    return entry["values"].get(key, {})


@pytest.fixture
def org(db):
    tenant, template, protocol, _admin = _setup(db)
    # Sitzung am 01.10.2026
    anna = make_app_user(db, "anna-p4@example.com", tenant_id=tenant.id, first_name="Anna", last_name="Muster")
    ben = make_app_user(db, "ben-p4@example.com", tenant_id=tenant.id, first_name="Ben", last_name="Keller")
    anna.nickname = "Flamme"
    db.add(PersonContact(tenant_id=tenant.id, user_id=anna.id, phone_mobile="+41791234567", street="Hauptstrasse 1", zip="3000",
                         town="Bern", country="CH", birthdate=date(1990, 5, 4)))
    functions = list_profile_service.ensure_function_list(db, tenant.id)
    kassier = make_list_entry(db, functions.id, 10, values={})
    revision = make_list_entry(db, functions.id, 20, values={})
    # Journal direkt: Anna Kassier seit unbekannt, Ben Revision erst ab 01.11.2026 (nach der Sitzung)
    db.add_all([
        ListAssignment(tenant_id=tenant.id, list_definition_id=functions.id, list_entry_id=kassier.id, column_key="k", user_id=anna.id,
                       valid_from=None, label_text="Kassier"),
        ListAssignment(tenant_id=tenant.id, list_definition_id=functions.id, list_entry_id=revision.id, column_key="k", user_id=ben.id,
                       valid_from=date(2026, 11, 1), label_text="Revision"),
    ])
    other = make_tenant(db, "Fremde P4-Organisation")
    foreign_list = make_list_definition(db, other.id, "Fremde Liste")
    foreign_list.show_in_profile = True
    foreign_circle = Circle(tenant_id=other.id, name="Fremder Kreis")
    db.add(foreign_circle)
    db.flush()
    element = _elements(db, protocol.id)[0]
    return SimpleNamespace(
        tenant=tenant, template=template, protocol=protocol, element=element, anna=anna, ben=ben, functions=functions,
        kassier=kassier, revision=revision, foreign_list=foreign_list, foreign_circle=foreign_circle,
        editor=_user(tenant.id, EDIT), admin=_user(tenant.id, CONTACTS), admin_no_mfa=_user(tenant.id, CONTACTS, mfa=False),
    )


def _create(db, org, user, people=None):
    read = element_routes.create_protocol_element_block(
        org.element.public_id, ProtocolElementBlockCreate(element_type="people", people=people), db=db, user=user,
    )
    return _block(db, read.id)


def _settings(db, org, block, user, **people):
    return element_routes.patch_protocol_element_block_settings(
        block.public_id, ProtocolElementBlockSettingsUpdate(people=people), db=db, user=user,
    )


def test_people_block_is_form_block_with_members_snapshot(db, org):
    block = _create(db, org, org.editor)
    assert element_type_code(block.element_type_id) == "form" and block_kind(block) == "people"
    snapshot = block.configuration_snapshot_json["list_snapshot"]
    assert snapshot["snapshot_version"] == 2 and snapshot["label_column_id"] == "name"
    names = _names(snapshot)
    assert names.index("Ben Keller") < names.index("Anna Muster")
    assert [column["id"] for column in snapshot["columns"]] == ["name"]


def test_profile_column_uses_journal_on_meeting_date(db, org):
    block = _create(db, org, org.editor, {"columns": ["nickname", f"list:{org.functions.public_id}"], "sort": "first_name"})
    snapshot = block.configuration_snapshot_json["list_snapshot"]
    assert _value(snapshot, "Anna Muster", f"list:{org.functions.public_id}") == {"text_value": "Kassier"}
    # Ben ist erst nach dem Sitzungsdatum Revisor
    assert _value(snapshot, "Ben Keller", f"list:{org.functions.public_id}") == {}
    assert _value(snapshot, "Anna Muster", "nickname") == {"text_value": "Flamme"}
    assert _names(snapshot)[:2] == ["Anna Muster", "Ben Keller"]


def test_contact_columns_need_right_and_mfa(db, org):
    assert _code(lambda: _create(db, org, org.editor, {"columns": ["phone"]})) == (403, "contact_details_required")
    assert _code(lambda: _create(db, org, org.admin_no_mfa, {"columns": ["address"]})) == (403, "contact_details_required")
    block = _create(db, org, org.admin, {"columns": ["address", "phone", "birthdate"]})
    snapshot = block.configuration_snapshot_json["list_snapshot"]
    assert _value(snapshot, "Anna Muster", "phone") == {"text_value": "+41 79 123 45 67"}
    assert _value(snapshot, "Anna Muster", "address") == {"text_value": "Hauptstrasse 1, 3000 Bern"}
    assert _value(snapshot, "Anna Muster", "birthdate") == {"date_value": "1990-05-04"}


def test_refresh_without_right_keeps_contact_values(db, org):
    block = _create(db, org, org.admin, {"columns": ["phone"]})
    db.commit()
    element_routes.refresh_block_list_snapshot(block.public_id, db=db, user=org.editor)
    db.refresh(block)
    snapshot = block.configuration_snapshot_json["list_snapshot"]
    assert _value(snapshot, "Anna Muster", "phone") == {"text_value": "+41 79 123 45 67"}
    assert snapshot["previous"] is not None and snapshot["people_meta"]["hidden_columns"] == []


def test_free_config_patch_cannot_add_contact_columns_or_values(db, org):
    block = _create(db, org, org.editor)
    db.commit()
    config = dict(block.configuration_snapshot_json)
    forged = {**config, "people_columns": ["address"], "list_snapshot": {"entries": [{"values": {"address": {"text_value": "x"}}}]}}
    ProtocolElementService().update_protocol_element_block(db, block.id, ProtocolElementBlockUpdate(configuration_snapshot_json=forged))
    db.refresh(block)
    assert block.configuration_snapshot_json["people_columns"] == [] and block.configuration_snapshot_json["list_snapshot"] == config["list_snapshot"]
    # Ein anderer Block wird über das JSON nicht zum Personen-Block
    other = _block(db, element_routes.create_protocol_element_block(
        org.element.public_id, ProtocolElementBlockCreate(element_type="image"), db=db, user=org.editor).id)
    ProtocolElementService().update_protocol_element_block(
        db, other.id, ProtocolElementBlockUpdate(configuration_snapshot_json={"people_block": True, "people_columns": ["phone"]}))
    db.refresh(other)
    assert "people_block" not in other.configuration_snapshot_json and block_kind(other) == "image"


def test_contacts_make_protocol_confidential_at_close_without_exception(db, org):
    tenant = db.get(Tenant, org.tenant.id)
    tenant.classification_sensitive_internal_allowed = True
    org.template.sensitive_content_internal = True
    _create(db, org, org.admin, {"columns": ["birthdate"]})
    info = protocol_classification.info(db, org.admin, org.protocol)
    assert "person_contacts" in info.reasons and info.projected_minimum == content_access.CONFIDENTIAL
    protocol_classification.apply_at_close(db, org.protocol)
    assert org.protocol.classification_min == content_access.CONFIDENTIAL
    assert protocol_classification.deviations(db, org.tenant.id) == []


def test_names_and_lists_do_not_raise_level(db, org):
    _create(db, org, org.editor, {"columns": ["nickname", f"list:{org.functions.public_id}"]})
    assert people_block_service.contact_level(db, org.protocol.id) == content_access.PUBLIC


def test_groups_and_vacant_entries(db, org):
    # Kassier und Revision bestehen; Revision ist am Sitzungsdatum unbesetzt (Ben erst ab November)
    block = _create(db, org, org.editor, {"display": "names", "group_list_id": str(org.functions.public_id), "show_vacant": True})
    snapshot = block.configuration_snapshot_json["list_snapshot"]
    assert snapshot["people_meta"]["group_column"] == "group"
    groups = {(entry["values"]["group"].get("text_value", ""), entry["values"]["name"].get("text_value", "")) for entry in snapshot["entries"]}
    assert ("Kassier", "Anna Muster") in groups and ("", "Ben Keller") in groups


def test_source_profile_list_and_foreign_refs(db, org):
    block = _create(db, org, org.editor, {"source": "profile_list", "list_id": str(org.functions.public_id)})
    assert _names(block.configuration_snapshot_json["list_snapshot"]) == ["Anna Muster"]
    assert _code(lambda: _settings(db, org, block, org.editor, list_id=str(org.foreign_list.public_id))) == (404, "list_not_found")
    assert _code(lambda: _settings(db, org, block, org.editor, source="circle", circle_id=str(org.foreign_circle.public_id)))[0] == 403
    manager = _user(org.tenant.id, EDIT | {P.READING_CIRCLES_MANAGE})
    assert _code(lambda: _settings(db, org, block, manager, source="circle", circle_id=str(org.foreign_circle.public_id))) == (404, "circle_not_found")


def test_circle_source_with_circle_right(db, org):
    circle = Circle(tenant_id=org.tenant.id, name="Vorstand")
    db.add(circle)
    db.flush()
    db.add(CircleMember(tenant_id=org.tenant.id, circle_id=circle.id, kind="user", user_id=org.ben.id))
    db.flush()
    manager = _user(org.tenant.id, EDIT | {P.READING_CIRCLES_MANAGE})
    block = _create(db, org, manager, {"source": "circle", "circle_id": str(circle.public_id)})
    assert _names(block.configuration_snapshot_json["list_snapshot"]) == ["Ben Keller"]
    # Aktualisieren ohne Kreis-Recht lässt den Stand stehen
    before = block.configuration_snapshot_json["list_snapshot"]
    assert people_block_service.refresh_block(db, block, org.protocol, actor=org.editor, keep_undo=True) is False
    assert block.configuration_snapshot_json["list_snapshot"] == before


def test_freeze_keeps_contacts_and_drops_undo(db, org):
    block = _create(db, org, org.admin, {"columns": ["phone"]})
    people_block_service.refresh_block(db, block, org.protocol, actor=org.admin, keep_undo=True)
    people_block_service.freeze_for_protocol(db, org.protocol)
    snapshot = block.configuration_snapshot_json["list_snapshot"]
    assert snapshot.get("previous") is None
    assert _value(snapshot, "Anna Muster", "phone") == {"text_value": "+41 79 123 45 67"}


def test_new_protocol_without_right_hides_contact_columns(db, org):
    config = {**people_block_service.default_config(), "people_columns": ["phone"]}
    snapshot = people_block_service.compute_snapshot(db, org.protocol, config, actor=org.editor, previous=None)
    assert snapshot["people_meta"]["hidden_columns"] == ["phone"]
    assert all("phone" not in entry["values"] for entry in snapshot["entries"])
    assert people_block_service.compute_snapshot(db, org.protocol, config, actor=None)["people_meta"]["hidden_columns"] == ["phone"]


def test_connector_view_is_names_only(db, org):
    block = _create(db, org, org.admin, {"columns": ["nickname", "phone", f"list:{org.functions.public_id}"], "display": "groups",
                                        "group_list_id": str(org.functions.public_id)})
    config = block.configuration_snapshot_json
    ctx = BuildContext(db=db, tenant_id=org.tenant.id, language="de", people_names_only=True)
    rendered = _people_block(ctx, config, {"title": "Personen", "level": 2})
    assert isinstance(rendered, ListTableBlock)
    assert [column.key for column in rendered.table.columns] == ["name"]
    texts = [cell.v for group in rendered.table.groups for row in group.rows for cell in row.cells]
    assert "Anna Muster" in texts and not any("+41" in text or "Flamme" in text or "Kassier" in text for text in texts)
    full = _people_block(BuildContext(db=db, tenant_id=org.tenant.id, language="de"), {**config, "people_display": "names"}, {"title": "P", "level": 2})
    assert isinstance(full, RichTextBlock)


def test_options_hide_circles_without_right(db, org):
    options = element_routes.get_people_block_options(db=db, user=org.editor)
    assert options["circles"] == [] and options["can_contact_details"] is False
    assert any(item["id"] == str(org.functions.public_id) for item in options["lists"])
    assert all(item["id"] != str(org.foreign_list.public_id) for item in options["lists"])


def test_protocol_from_template_computes_with_creator_rights(db, org):
    from app.models import Protocol
    from app.schemas.protocol import ProtocolCreateFromTemplate
    from app.services.protocol_service import ProtocolService
    from tests.factories import make_element_definition, make_template_element
    from tests.test_protocol_editor_blocks import _definition_block

    block = _definition_block(db, "Vorstand", "form")
    block["configuration_json"] = {**people_block_service.default_config(), "block_kind": "form", "rows": [],
                                   "people_columns": ["phone", f"list:{org.functions.public_id}"]}
    definition = make_element_definition(db, org.tenant.id, "Personen", blocks=[block])
    make_template_element(db, org.template.id, definition.id, sort_index=90, section_name="Personen")
    db.flush()

    def create(number, actor):
        protocol_id = ProtocolService().create_from_template(
            db, ProtocolCreateFromTemplate(template_id=org.template.public_id, protocol_number=number, protocol_date=date(2026, 10, 1)),
            tenant_id=org.tenant.id, created_by=None, actor=actor,
        )
        blocks = [b for element in _elements(db, protocol_id) for b in db.scalars(
            select(ProtocolElementBlock).where(ProtocolElementBlock.protocol_element_id == element.id)) if block_kind(b) == "people"]
        assert len(blocks) == 1 and db.get(Protocol, protocol_id) is not None
        return blocks[0].configuration_snapshot_json["list_snapshot"]

    hidden = create("P-90", org.editor)
    assert hidden["people_meta"]["hidden_columns"] == ["phone"]
    assert _value(hidden, "Anna Muster", f"list:{org.functions.public_id}") == {"text_value": "Kassier"}
    full = create("P-91", org.admin)
    assert _value(full, "Anna Muster", "phone") == {"text_value": "+41 79 123 45 67"}


def test_template_save_checks_people_settings(db, org):
    from app.api.routes import templates as template_routes
    from app.schemas.template import ElementDefinitionCreate
    from tests.test_protocol_editor_blocks import _definition_block

    block = _definition_block(db, "Personen", "form")
    block["configuration_json"] = {**people_block_service.default_config(), "block_kind": "form", "rows": [], "people_columns": ["address"]}
    payload = ElementDefinitionCreate(title="Personen", blocks=[block])
    editor = _user(org.tenant.id, EDIT | {P.TEMPLATES_EDIT})
    assert _code(lambda: template_routes.create_element_definition(payload, db=db, user=editor)) == (403, "contact_details_required")
    block["configuration_json"] = {**block["configuration_json"], "people_columns": [], "people_source": "circle",
                                   "people_circle_id": str(org.foreign_circle.public_id)}
    assert _code(lambda: template_routes.create_element_definition(ElementDefinitionCreate(title="P", blocks=[block]), db=db, user=editor))[0] == 403


def test_close_without_person_never_widens(db, org):
    circle = Circle(tenant_id=org.tenant.id, name="Leitung")
    db.add(circle)
    db.flush()
    db.add(CircleMember(tenant_id=org.tenant.id, circle_id=circle.id, kind="user", user_id=org.ben.id))
    manager = _user(org.tenant.id, EDIT | {P.READING_CIRCLES_MANAGE})
    block = _create(db, org, manager, {"source": "circle", "circle_id": str(circle.public_id)})
    db.add(CircleMember(tenant_id=org.tenant.id, circle_id=circle.id, kind="user", user_id=org.anna.id))
    db.flush()
    people_block_service.freeze_for_protocol(db, org.protocol)
    assert _names(block.configuration_snapshot_json["list_snapshot"]) == ["Ben Keller"]


def test_template_sync_drops_snapshot_when_block_kind_changes():
    from app.services.protocol_service import _sync_merge_block_config

    old = {"people_block": True, "rows": [], "list_snapshot": {"entries": [{"values": {"phone": {"text_value": "+41"}}}]}}
    merged = _sync_merge_block_config(old, {"rows": []}, "form")
    assert "list_snapshot" not in merged
    assert "list_snapshot" in _sync_merge_block_config(old, {"people_block": True, "rows": []}, "form")
