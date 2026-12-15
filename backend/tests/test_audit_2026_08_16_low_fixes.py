"""Regression tests for NIEDRIG findings from the 2026-08-16 audit."""
import uuid

import pytest
from fastapi import HTTPException

from tests.factories import make_current_user, make_participant, make_protocol, make_tenant, make_template


# --- S11: scroll-position endpoints now tenant-scoped -------------------------------------


def test_get_element_position_rejects_foreign_tenant_protocol(db):
    from app.api.routes import protocols as protocols_route

    tenant_a = make_tenant(db, "Tenant A (S11)")
    tenant_b = make_tenant(db, "Tenant B (S11)")
    template_b = make_template(db, tenant_b.id)
    protocol_b = make_protocol(db, tenant_b.id, template_b.id)
    user_a = make_current_user(tenant_a.id, role="writer")

    with pytest.raises(HTTPException) as exc_info:
        protocols_route.get_element_position(protocol_b.public_id, db=db, user=user_a)
    assert exc_info.value.status_code == 404


def test_save_element_position_rejects_foreign_tenant_protocol(db):
    from app.api.routes import protocols as protocols_route

    tenant_a = make_tenant(db, "Tenant A (S11b)")
    tenant_b = make_tenant(db, "Tenant B (S11b)")
    template_b = make_template(db, tenant_b.id)
    protocol_b = make_protocol(db, tenant_b.id, template_b.id)
    user_a = make_current_user(tenant_a.id, role="writer")

    with pytest.raises(HTTPException) as exc_info:
        protocols_route.save_element_position(
            protocol_b.public_id, protocols_route.ElementPositionPayload(element_id=uuid.uuid4()), db=db, user=user_a
        )
    assert exc_info.value.status_code == 404


# --- D7: participant_service is now tenant-scoped directly --------------------------------


def test_get_participant_returns_none_for_foreign_tenant(db):
    from app.services.participant_service import ParticipantService

    tenant_a = make_tenant(db, "Tenant A (D7)")
    tenant_b = make_tenant(db, "Tenant B (D7)")
    participant_b = make_participant(db, tenant_b.id, "Foreign Participant")

    service = ParticipantService()
    assert service.get_participant(db, participant_b.id, tenant_id=tenant_a.id) is None
    assert service.get_participant(db, participant_b.id, tenant_id=tenant_b.id) is not None


def test_delete_participant_returns_false_for_foreign_tenant(db):
    from app.services.participant_service import ParticipantService

    tenant_a = make_tenant(db, "Tenant A (D7b)")
    tenant_b = make_tenant(db, "Tenant B (D7b)")
    participant_b = make_participant(db, tenant_b.id, "Foreign Participant (D7b)")

    service = ParticipantService()
    assert service.delete_participant(db, participant_b.id, tenant_id=tenant_a.id) is False



