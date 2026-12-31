"""Verwendungsnachweise von Listen (Löschsperre 409 «list_in_use», Spalten-Verwendung) nennen
Titel/Nummer/Link eines Protokolls nur, wenn die Person das Protokoll auch lesen darf
(Klassifizierung K3; Lesekreis und Entwurfsregel gelten wie in der Protokollliste: wer Entwürfe sieht,
liest auch Protokolle ausserhalb des Kreises)."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import lists as lists_route
from tests.factories import (
    list_column_key,
    make_current_user,
    make_list_definition,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)


def _linked_protocol(db, tenant, definition, *, number: str, title: str):
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number=number)
    protocol.title = title
    element = make_protocol_element(db, protocol.id)
    make_protocol_element_block(
        db, element.id,
        configuration_snapshot_json={"linked_list_id": definition.id, "group_by": list_column_key(definition, 0)},
    )
    db.flush()
    return protocol


def _usage_names(db, tenant, definition, user) -> list[str]:
    with pytest.raises(HTTPException) as exc:
        lists_route.delete_definition(definition.public_id, db=db, user=user)
    assert exc.value.status_code == 409
    return [usage["name"] for usage in exc.value.detail["usages"]]


def test_delete_block_names_only_readable_protocols(db):
    tenant = make_tenant(db, "Liste Verwendung K3")
    definition = make_list_definition(db, tenant.id, name="Ämtli")
    open_protocol = _linked_protocol(db, tenant, definition, number="P-1", title="Gewöhnliche Sitzung")
    secret = _linked_protocol(db, tenant, definition, number="P-2", title="Personalfall Streng Geheim")
    secret.classification = 2
    db.flush()

    writer = make_current_user(tenant.id, role="writer")  # Höchststufe «intern»
    names = _usage_names(db, tenant, definition, writer)
    assert "Gewöhnliche Sitzung" in names
    assert "Personalfall Streng Geheim" not in names
    assert open_protocol.title in names


def test_column_usages_hide_unreadable_protocols(db):
    tenant = make_tenant(db, "Liste Spaltenverwendung K3")
    definition = make_list_definition(db, tenant.id, name="Ämtli")
    key = list_column_key(definition, 0)
    template = make_template(db, tenant.id)
    visible = make_protocol(db, tenant.id, template.id, protocol_number="P-4")
    visible.title = "Offene Sitzung"
    secret = make_protocol(db, tenant.id, template.id, protocol_number="P-5")
    secret.title = "Personalfall Streng Geheim"
    secret.classification = 2
    for protocol in (visible, secret):
        element = make_protocol_element(db, protocol.id)
        make_protocol_element_block(db, element.id, configuration_snapshot_json={"group_by": key})
    db.flush()

    writer = make_current_user(tenant.id, role="writer")
    usages = lists_route.get_column_usages(definition.public_id, key, db=db, user=writer)
    labels = [usage.label for usage in usages if usage.kind == "protocol"]
    assert "Offene Sitzung" in labels
    assert "Personalfall Streng Geheim" not in labels


def test_delete_stays_blocked_when_only_unreadable_protocols_use_the_list(db):
    tenant = make_tenant(db, "Liste Verwendung K3 verborgen")
    definition = make_list_definition(db, tenant.id, name="Ämtli")
    secret = _linked_protocol(db, tenant, definition, number="P-3", title="Personalfall Streng Geheim")
    secret.classification = 2
    db.flush()

    writer = make_current_user(tenant.id, role="writer")
    assert _usage_names(db, tenant, definition, writer) == []
