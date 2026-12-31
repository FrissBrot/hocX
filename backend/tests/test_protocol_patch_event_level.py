"""Protokoll ändern: Termine werden nur innerhalb der eigenen Stufe verknüpft (wie beim Anlegen aus der
Vorlage, K6/K7)."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException

from app.api.routes import protocols
from app.schemas.protocol import ProtocolUpdate
from app.services import content_access
from tests.factories import make_current_user, make_event, make_protocol, make_template, make_tenant


def test_patch_cannot_link_event_above_own_level(db):
    tenant = make_tenant(db, "Termin Stufe")
    hidden = make_event(db, tenant.id, "Vertraulicher Termin", date(2026, 12, 1))
    hidden.classification = content_access.CONFIDENTIAL
    db.flush()
    template = make_template(db, tenant.id, "Sitzung")
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="E-1", protocol_date=date(2026, 12, 1))
    db.commit()
    writer = make_current_user(tenant.id, "writer")  # Rolle bis «intern»
    with pytest.raises(HTTPException) as exc_info:
        protocols.patch_protocol(protocol.public_id, ProtocolUpdate(event_id=hidden.public_id), db=db, user=writer)
    assert exc_info.value.status_code in (400, 404)
