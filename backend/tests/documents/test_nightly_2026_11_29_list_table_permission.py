"""Nachtlauf 2026-11-29 (dokumente/datenschutz): Listen im Document Studio.

Die Listen-API (``/lists``, ``/lists/{id}/entries``) und die Auswahl ``/documents/sources/lists``
verlangen ``meetings.edit``. Der Baustein ``list_table`` prüfte nur «Personendaten»
(``participants.manage`` **oder** ``meetings.edit``): eine Rolle für die Teilnehmerpflege ohne
Protokollführung exportierte so den Inhalt jeder Liste, die eine Vorlage einbindet."""
from __future__ import annotations

import pytest

from app.documents.catalog import BlockSpec
from app.documents.compiler import build_blocks
from app.documents.context import BuildContext, DocumentPermissionError
from tests.factories import make_current_user, make_list_definition, make_list_entry, make_tenant

MEMBER_ADMIN = frozenset({"meetings.read", "participants.read", "participants.contacts", "participants.manage"})


def _blocks(db, tenant, user, definition):
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=user)
    return build_blocks(ctx, [BlockSpec(type="list_table", params={"list_id": str(definition.public_id)}, hide_if_empty=False)])


def test_list_table_requires_the_permission_of_the_lists_api(db):
    tenant = make_tenant(db, "Listenrecht")
    definition = make_list_definition(db, tenant.id, name="Jubilare")
    make_list_entry(db, definition.id, first_value={"text_value": "Vertraulich"}, second_value={"text_value": "1970"})

    with pytest.raises(DocumentPermissionError):
        _blocks(db, tenant, make_current_user(tenant.id, permissions=MEMBER_ADMIN), definition)

    # Gegenprobe: Protokollführung (meetings.edit) exportiert Listen weiterhin
    for user in (make_current_user(tenant.id, role="writer"), make_current_user(tenant.id, permissions=frozenset({"meetings.read", "meetings.edit"}))):
        [block] = _blocks(db, tenant, user, definition)
        assert block.table.row_count() == 1
