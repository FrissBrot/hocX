"""Nacht 2026-12-27 (mitglieder-rollen/rechte): Schreiben ist strenger als Lesen.

GET /templates/{id}/participants verlangt ensure_can_read_template; ein eingeschränkter Leser
(ohne meetings.read_drafts, nur zugewiesene Vorlagen) sieht eine fremde Vorlage nicht (404).
Die Schreibwege PUT /templates/{id}/participants und PUT /participants/{id}/templates prüften das
nicht: dieselbe Person konnte die Besetzung einer nicht lesbaren Vorlage lesen (Antwort) und ändern.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import participants as participants_route
from app.schemas.participant import ParticipantTemplateAssignmentUpdate, TemplateParticipantAssignmentUpdate
from app.services.participant_service import ParticipantService
from tests.factories import make_app_user, make_current_user, make_participant, make_template, make_tenant

participant_service = ParticipantService()

PERMS = frozenset({"meetings.read", "participants.manage"})


def _setup(db):
    tenant = make_tenant(db)
    visible = make_template(db, tenant.id, name="Sichtbar")
    hidden = make_template(db, tenant.id, name="Nicht lesbar")
    actor = make_app_user(db, email="verwalter@example.com", tenant_id=tenant.id, role_code="reader")
    db.flush()
    participant_service.replace_templates_for_participant(db, actor.id, [visible.id])
    other = make_participant(db, tenant.id, display_name="Andere Person")
    participant_service.replace_templates_for_participant(db, other.id, [visible.id, hidden.id])
    cu = make_current_user(tenant.id, role="custom", user_id=actor.id, permissions=PERMS)
    # Kontrolle: Lesen ist für diese Person gesperrt (sonst beweist der Test nichts)
    with pytest.raises(HTTPException) as read_exc:
        participants_route.list_template_participants(hidden.public_id, db=db, user=cu)
    assert read_exc.value.status_code == 404
    return tenant, visible, hidden, other, cu


def test_template_participants_put_rejects_unreadable_template(db):
    tenant, visible, hidden, other, cu = _setup(db)
    payload = TemplateParticipantAssignmentUpdate(participant_ids=[])
    with pytest.raises(HTTPException) as exc:
        participants_route.replace_template_participants(hidden.public_id, payload, db=db, user=cu)
    assert exc.value.status_code == 404


def test_participant_templates_put_cannot_remove_unreadable_template(db):
    tenant, visible, hidden, other, cu = _setup(db)
    payload = ParticipantTemplateAssignmentUpdate(template_ids=[visible.public_id])  # entfernt «hidden»
    with pytest.raises(HTTPException) as exc:
        participants_route.replace_participant_templates(other.public_id, payload, db=db, user=cu)
    assert exc.value.status_code == 404


def test_participant_templates_put_cannot_add_unreadable_template(db):
    tenant, visible, hidden, other, cu = _setup(db)
    third = make_participant(db, tenant.id, display_name="Dritte Person")
    payload = ParticipantTemplateAssignmentUpdate(template_ids=[hidden.public_id])
    with pytest.raises(HTTPException) as exc:
        participants_route.replace_participant_templates(third.public_id, payload, db=db, user=cu)
    assert exc.value.status_code == 404


def test_participant_templates_put_readable_change_still_works(db):
    tenant, visible, hidden, other, cu = _setup(db)
    third = make_participant(db, tenant.id, display_name="Dritte Person")
    payload = ParticipantTemplateAssignmentUpdate(template_ids=[visible.public_id])
    result = participants_route.replace_participant_templates(third.public_id, payload, db=db, user=cu)
    assert {t.id for t in result} == {visible.id}
