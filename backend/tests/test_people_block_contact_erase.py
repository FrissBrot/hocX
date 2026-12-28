"""Löschbegehren und Austritt (person_contact_service) müssen auch die Kontaktwerte in den
Momentaufnahmen der Personen-Blöcke offener Protokolle entfernen (Datenschutz)."""
from __future__ import annotations

from datetime import UTC, datetime

from app.services import person_contact_service as contacts
from tests.test_people_block import CONTACTS, _block, _create, _user, _value, org  # noqa: F401


def _phone(db, block, name="Anna Muster"):
    db.refresh(block)
    snapshot = block.configuration_snapshot_json["list_snapshot"]
    blobs = [snapshot, snapshot.get("previous") or {}]
    return [_value(s, name, "phone") for s in blobs if s.get("entries")]


def test_erase_field_clears_draft_protocol_snapshot(db, org):  # noqa: F811
    block = _create(db, org, org.admin, {"columns": ["phone"]})
    assert _phone(db, block)[0] == {"text_value": "+41 79 123 45 67"}
    contacts.erase_field(db, tenant_id=org.tenant.id, user_id=org.anna.id, field="phone_mobile", actor=_user(org.tenant.id, CONTACTS))
    assert all(not value for value in _phone(db, block))


def test_contact_exit_clears_draft_protocol_snapshot(db, org):  # noqa: F811
    block = _create(db, org, org.admin, {"columns": ["phone", "address", "birthdate"]})
    contacts.apply_contact_exit(db, tenant_id=org.tenant.id, user_id=org.anna.id)
    db.commit()
    db.refresh(block)
    snapshot = block.configuration_snapshot_json["list_snapshot"]
    for key in ("phone", "address", "birthdate"):
        assert not _value(snapshot, "Anna Muster", key)
