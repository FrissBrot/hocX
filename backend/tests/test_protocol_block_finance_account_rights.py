"""Finanzkonto eines Protokoll-Finanzblocks per PATCH ändern braucht finances.read.

Abgeschlossene Protokolle zeigen ihre Finanzblöcke allen Lesern (Nutzerentscheid 1.12.2,
``get_protocol_finance_view``, Dokument). Wer nur Sitzungen bearbeiten darf, aber keine Finanzen
lesen, darf darum kein anderes Konto in einen Block eintragen (die Kontoliste selbst bleibt ihm
verschlossen; die ID erfährt er z. B. aus dem Bussentarif).
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import protocol_elements as element_routes
from app.core.permissions import P
from app.schemas.protocol import ProtocolElementBlockUpdate
from tests.factories import (
    make_current_user,
    make_finance_account,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)

WRITER_NO_FINANCE = frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT})


@pytest.fixture
def org(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    element = make_protocol_element(db, protocol.id)
    shown = make_finance_account(db, tenant.id, name="Lagerkasse")
    secret = make_finance_account(db, tenant.id, name="Geheimkonto")
    block = make_protocol_element_block(db, element.id, {"finance_account_id": shown.id}, element_type_code="finance_transactions")
    return {"tenant": tenant, "block": block, "shown": shown, "secret": secret}


def _patch(db, org, user, account):
    config = {"finance_account_id": str(account.public_id)}
    return element_routes.patch_protocol_element_block(
        org["block"].public_id, ProtocolElementBlockUpdate(configuration_snapshot_json=config), db=db, user=user,
    )


def test_editor_without_finance_read_cannot_point_block_to_other_account(db, org):
    editor = make_current_user(org["tenant"].id, permissions=WRITER_NO_FINANCE)
    with pytest.raises(HTTPException) as exc:
        _patch(db, org, editor, org["secret"])
    assert exc.value.status_code == 403
    db.refresh(org["block"])
    assert org["block"].configuration_snapshot_json["finance_account_id"] == org["shown"].id


def test_editor_without_finance_read_may_resend_unchanged_account(db, org):
    editor = make_current_user(org["tenant"].id, permissions=WRITER_NO_FINANCE)
    read = _patch(db, org, editor, org["shown"])
    assert read.configuration_snapshot_json["finance_account_id"] == str(org["shown"].public_id)


def test_editor_with_finance_read_may_change_account(db, org):
    editor = make_current_user(org["tenant"].id, permissions=WRITER_NO_FINANCE | {P.FINANCES_READ})
    read = _patch(db, org, editor, org["secret"])
    assert read.configuration_snapshot_json["finance_account_id"] == str(org["secret"].public_id)
