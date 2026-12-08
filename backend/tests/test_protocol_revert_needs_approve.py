"""Zurückstufen eines abgeschlossenen Protokolls hebt die Freigabe auf.

Abschliessen = freigeben braucht meetings.approve (Plan «Berechtigungen», Phase 3). Ein Konto mit
nur meetings.edit (Vorlage «Aktuar»: Sitzungen bearbeiten ohne Freigeben, Vier-Augen mit dem
Präsidenten) darf die Freigabe deshalb auch nicht wieder aufheben - sonst könnte es ein
freigegebenes Protokoll zurückstufen, den Inhalt ändern und es vor Lesern ohne Entwurfsrecht
verbergen. Rückstufen zwischen den Vorstufen (vorbereitet/durchgeführt) bleibt meetings.edit.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import protocols as protocol_routes
from app.schemas.protocol import ProtocolRevertRequest, ProtocolUpdate
from tests.factories import make_current_user, make_protocol, make_template, make_tenant


def _editor_without_approve(tenant_id: int):
    user = make_current_user(tenant_id, role="writer")
    return make_current_user(tenant_id, permissions=user.permissions - {"meetings.approve"})


def test_revert_of_closed_protocol_requires_approve(db):
    tenant = make_tenant(db, "Rückstufen Freigabe")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")

    with pytest.raises(HTTPException) as denied:
        protocol_routes.revert_protocol_status(protocol.public_id, db=db, user=_editor_without_approve(tenant.id))
    assert denied.value.status_code == 403
    db.refresh(protocol)
    assert protocol.status == "abgeschlossen"

    # 1.13: meetings.approve allein genügt nicht mehr - dazu «Abgeschlossene Daten ändern»
    approver = make_current_user(tenant.id, role="writer")
    with pytest.raises(HTTPException) as without_history:
        protocol_routes.revert_protocol_status(protocol.public_id, ProtocolRevertRequest(reason="Korrektur"), db=db, user=approver)
    assert without_history.value.status_code == 403

    admin = make_current_user(tenant.id, role="admin")
    with pytest.raises(HTTPException) as without_reason:
        protocol_routes.revert_protocol_status(protocol.public_id, ProtocolRevertRequest(reason=" "), db=db, user=admin)
    assert without_reason.value.status_code == 422
    with pytest.raises(HTTPException) as no_body:
        protocol_routes.revert_protocol_status(protocol.public_id, None, db=db, user=admin)
    assert no_body.value.status_code == 422

    reverted = protocol_routes.revert_protocol_status(protocol.public_id, ProtocolRevertRequest(reason="Korrektur Beschluss"), db=db, user=admin)
    assert reverted.status == "durchgeführt"


def test_patch_status_back_from_closed_requires_approve(db):
    """PATCH erlaubt einen Schritt rückwärts - derselbe Weg wie revert-status, dieselbe Prüfung."""
    tenant = make_tenant(db, "Rückstufen per PATCH")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")

    with pytest.raises(HTTPException) as denied:
        protocol_routes.patch_protocol(
            protocol.public_id, ProtocolUpdate(status="durchgeführt"), db=db, user=_editor_without_approve(tenant.id)
        )
    assert denied.value.status_code == 403
    db.refresh(protocol)
    assert protocol.status == "abgeschlossen"


def test_revert_of_open_stages_keeps_working_with_edit_only(db):
    tenant = make_tenant(db, "Rückstufen Vorstufe")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")

    reverted = protocol_routes.revert_protocol_status(protocol.public_id, db=db, user=_editor_without_approve(tenant.id))
    assert reverted.status == "vorbereitet"
