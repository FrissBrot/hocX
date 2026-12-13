"""Live-Updates aus REST-Routen (Listen-Refresh/Sync/Undo, Anwesenheit): gleiche Form wie die
REST-Antwort - öffentliche Block-/Nutzer-ID, übersetzte Konfiguration, config_version."""

import json

from app.api.routes import protocol_elements
from tests.factories import make_current_user, make_participant, make_protocol, make_protocol_element, make_protocol_element_block, make_template, make_tenant


class _FakeRedis:
    """Seit Collaboration 1.7 verteilt collab_events.publish (Revision, Absender-Verbindung) über
    get_redis_sync - vorher rief die Route publish_best_effort direkt auf."""

    def __init__(self) -> None:
        self.published: list[tuple[str, dict]] = []

    def publish(self, channel: str, message: str) -> int:
        self.published.append((channel, json.loads(message)))
        return 1

    def get(self, key):
        return None


def test_attendance_broadcast_uses_public_ids_and_config_version(db, monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr("app.core.redis_client.get_redis_sync", lambda: fake)
    monkeypatch.setattr(protocol_elements, "_ensure_block_not_locked_by_other", lambda *args: None)
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="geplant")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="attendance")
    participant = make_participant(db, tenant.id, "Anna")
    user = make_current_user(tenant.id)

    from app.schemas.protocol import AttendanceStatusUpdate

    read = protocol_elements.set_block_attendance_status(
        block.public_id, participant.public_id, AttendanceStatusUpdate(status="present"), db=db, user=user
    )
    from app.services.collaboration_service import protocol_channel

    channel, message = fake.published[-1]
    assert channel == protocol_channel(protocol.id)
    assert message["type"] == "field_update"
    assert message["field_key"] == f"block-{block.public_id}"
    # Mit der Revision des Commits, damit offene Editoren Lücken erkennen (Collaboration 1.7)
    assert message["revision"] >= 1
    assert message["user_id"] == str(user.user_public_id)
    assert message["patch"]["config_version"] == read.config_version
    entries = message["patch"]["configuration_snapshot_json"]["attendance_entries"]
    assert entries[0]["participant_id"] == str(participant.public_id)  # keine interne ID


def test_block_title_patch_broadcasts_new_title(db, monkeypatch):
    """1.16 Titel am Ort ändern: der neue Blocktitel geht mit dem field_update an offene Editoren
    und gilt nur in diesem Protokoll (Momentaufnahme)."""
    fake = _FakeRedis()
    monkeypatch.setattr("app.core.redis_client.get_redis_sync", lambda: fake)
    monkeypatch.setattr(protocol_elements, "_ensure_block_not_locked_by_other", lambda *args: None)
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="geplant")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="text")
    user = make_current_user(tenant.id)

    from app.schemas.protocol import ProtocolElementBlockUpdate

    read = protocol_elements.patch_protocol_element_block(
        block.public_id, ProtocolElementBlockUpdate(block_title_snapshot="Lokal neu"), db=db, user=user
    )
    assert read.block_title_snapshot == "Lokal neu"
    _channel, message = fake.published[-1]
    assert message["field_key"] == f"block-{block.public_id}"
    assert message["patch"]["block_title_snapshot"] == "Lokal neu"


def test_block_title_patch_rejected_on_finalized_protocol(db, monkeypatch):
    """Abgeschlossene Protokolle: kein Umbenennen (409 wie alle Blockänderungen), nichts verteilt."""
    import pytest
    from fastapi import HTTPException

    from app.schemas.protocol import ProtocolElementBlockUpdate

    fake = _FakeRedis()
    monkeypatch.setattr("app.core.redis_client.get_redis_sync", lambda: fake)
    monkeypatch.setattr(protocol_elements, "_ensure_block_not_locked_by_other", lambda *args: None)
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="text")
    user = make_current_user(tenant.id)

    with pytest.raises(HTTPException) as exc:
        protocol_elements.patch_protocol_element_block(
            block.public_id, ProtocolElementBlockUpdate(block_title_snapshot="Neu"), db=db, user=user
        )
    assert exc.value.status_code == 409
    assert fake.published == []
