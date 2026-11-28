"""Server verteilt bestätigte Änderungen (Collaboration 1.7, Option B).

Vorher schickte der Client nach dem Speichern selbst ein ``field_update``: kam es nicht an (Sperre
schon frei, WS getrennt), sahen die anderen den Stand nie (Rest von F-01); Listen kamen aus dem
lokalen Zustand des Absenders und verdeckten fremde Neueinträge (F-08); Pendenzen, Anliegen und
Titel überschrieben sich still (Last-Write-Wins). Hier: Route -> Commit -> Ereignis mit Revision.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fastapi import HTTPException

from app.api.routes import agenda_items as agenda_routes
from app.api.routes import events as event_routes
from app.api.routes import protocol_elements as element_routes
from app.api.routes import protocols as protocol_routes
from app.api.routes import todos as todo_routes
from app.schemas.agenda import ProtocolAgendaItemCreate, AgendaItemUpdate
from app.schemas.event import EventUpdate
from app.schemas.protocol import ProtocolElementUpdate, ProtocolTextUpdate, ProtocolTodoCreate, ProtocolTodoUpdate, ProtocolUpdate
from app.services.collaboration_service import protocol_channel
from tests.factories import (
    make_app_user,
    make_current_user,
    make_event,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)


class _FakeRedis:
    def __init__(self) -> None:
        self.published: list[tuple[str, dict]] = []

    def publish(self, channel: str, message: str) -> int:
        self.published.append((channel, json.loads(message)))
        return 1

    # Sperrprüfung der REST-Routen (conflicting_lock_holder_sync): keine Sperren
    def get(self, key):
        return None

    def smembers(self, key):
        return set()


@pytest.fixture
def published(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr("app.core.redis_client.get_redis_sync", lambda: fake)
    monkeypatch.setattr("app.api.routes.protocol_elements.get_redis_sync", lambda: fake)
    return fake.published


def _setup(db, *, block_type: str = "text"):
    tenant = make_tenant(db)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code=block_type)
    users = []
    for name in ("anna", "beat"):
        account = make_app_user(db, email=f"{name}-{tenant.id}@collab.test", first_name=name.title(), tenant_id=tenant.id, role_code="writer")
        current = make_current_user(tenant.id, role="writer", user_id=account.id)
        users.append(replace(current, user_public_id=account.public_id, display_name=account.display_name))
    return tenant, protocol, element, block, users


def _events(published, protocol_id: int, type_: str | None = None) -> list[dict]:
    return [message for channel, message in published if channel == protocol_channel(protocol_id) and (type_ is None or message["type"] == type_)]


def test_text_save_is_broadcast_by_the_server_with_revision(db, published):
    _, protocol, _, block, (anna, _) = _setup(db)
    element_routes.put_protocol_text(block.public_id, ProtocolTextUpdate(content="Schlusssatz", expected_content=""), db=db, user=anna)
    [event] = _events(published, protocol.id, "field_update")
    assert event["field_key"] == f"block-{block.public_id}"
    assert event["patch"]["text_content"] == "Schlusssatz"
    assert event["revision"] == 1
    assert event["user_id"] == str(anna.user_public_id)

    # Gleicher Inhalt nochmals (Outbox): keine neue Revision, kein Ereignis
    element_routes.put_protocol_text(block.public_id, ProtocolTextUpdate(content="Schlusssatz", expected_content="Schlusssatz"), db=db, user=anna)
    assert len(_events(published, protocol.id, "field_update")) == 1


def test_todo_lists_come_from_the_database_not_the_sender(db, published):
    """F-08: legen zwei Personen gleichzeitig an, sieht jede danach beide Pendenzen."""
    _, protocol, _, block, (anna, beat) = _setup(db, block_type="todo")
    todo_routes.create_todo(block.public_id, ProtocolTodoCreate(task="von Anna"), db=db, user=anna)
    todo_routes.create_todo(block.public_id, ProtocolTodoCreate(task="von Beat"), db=db, user=beat)
    events = _events(published, protocol.id, "field_update")
    assert [event["field_key"] for event in events] == [f"block-{block.public_id}-todos"] * 2
    assert sorted(todo["task"] for todo in events[-1]["patch"]) == ["von Anna", "von Beat"]
    assert [event["revision"] for event in events] == [1, 2]


def test_todo_patch_merges_different_fields_and_rejects_same_field(db, published):
    _, protocol, _, block, (anna, beat) = _setup(db, block_type="todo")
    created = todo_routes.create_todo(block.public_id, ProtocolTodoCreate(task="Grill"), db=db, user=anna)
    base = created.model_dump(mode="json")

    # Anna ändert den Text, Beat (vom selben Ausgangsstand) das Datum: beides bleibt
    todo_routes.patch_todo(created.id, ProtocolTodoUpdate(task="Grill holen", expected={"task": base["task"]}), db=db, user=anna)
    merged = todo_routes.patch_todo(
        created.id, ProtocolTodoUpdate(due_date="2026-12-01", expected={"due_date": base["due_date"]}), db=db, user=beat
    )
    assert merged.task == "Grill holen" and str(merged.due_date) == "2026-12-01"

    # Beat ändert den Text vom alten Stand aus: Konflikt statt still überschreiben
    with pytest.raises(HTTPException) as exc_info:
        todo_routes.patch_todo(created.id, ProtocolTodoUpdate(task="Kohle", expected={"task": base["task"]}), db=db, user=beat)
    assert exc_info.value.status_code == 409
    detail = exc_info.value.detail
    assert detail["code"] == "version_conflict" and detail["fields"] == ["task"]
    assert detail["current"]["task"] == "Grill holen"
    assert detail["changed_by"] == "Beat User"  # letzte Änderung im Block (Datum) war von Beat

    # Ohne expected (ältere Clients): wie bisher
    legacy = todo_routes.patch_todo(created.id, ProtocolTodoUpdate(task="Kohle"), db=db, user=beat)
    assert legacy.task == "Kohle"


def test_agenda_item_title_conflict(db, published):
    _, protocol, _, _, (anna, beat) = _setup(db)
    item = agenda_routes.create_protocol_agenda_item(protocol.public_id, ProtocolAgendaItemCreate(title="Budget"), db=db, user=anna)
    agenda_routes.update_agenda_item(item.id, AgendaItemUpdate(title="Budget 2027", expected={"title": "Budget"}), db=db, user=anna)
    with pytest.raises(HTTPException) as exc_info:
        agenda_routes.update_agenda_item(item.id, AgendaItemUpdate(title="Finanzen", expected={"title": "Budget"}), db=db, user=beat)
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["current"]["title"] == "Budget 2027"
    hints = [event for event in _events(published, protocol.id, "field_update") if event["field_key"] == "agenda-items"]
    assert hints and all(event["patch"] is None and "revision" in event for event in hints)


def test_status_and_session_notes_are_server_broadcast(db, published):
    _, protocol, _, _, (anna, _) = _setup(db)
    protocol_routes.patch_protocol(protocol.public_id, ProtocolUpdate(session_notes="Notiz", expected_session_notes=""), db=db, user=anna)
    protocol_routes.patch_protocol(protocol.public_id, ProtocolUpdate(status="vorbereitet"), db=db, user=anna)
    [notes] = _events(published, protocol.id, "notes_changed")
    assert notes["session_notes"] == "Notiz"
    [status] = _events(published, protocol.id, "status_changed")
    assert status["status"] == "vorbereitet" and status["revision"] == notes["revision"] + 1


def test_events_only_go_to_the_own_protocol_channel(db, published):
    _, protocol_a, _, block_a, (anna, _) = _setup(db)
    _, protocol_b, _, _, _ = _setup(db)
    element_routes.put_protocol_text(block_a.public_id, ProtocolTextUpdate(content="a"), db=db, user=anna)
    assert _events(published, protocol_b.id) == []
    assert {channel for channel, _ in published} == {protocol_channel(protocol_a.id)}


def test_protocol_read_carries_the_revision(db, published):
    _, protocol, _, block, (anna, _) = _setup(db)
    assert protocol_routes.get_protocol(protocol.public_id, db=db, user=anna).revision == 0
    element_routes.put_protocol_text(block.public_id, ProtocolTextUpdate(content="x"), db=db, user=anna)
    assert protocol_routes.get_protocol(protocol.public_id, db=db, user=anna).revision == 1


def test_element_title_conflict_and_display_title_counts_as_unchanged(db, published):
    _, protocol, element, _, (anna, beat) = _setup(db)
    base = element.section_name_snapshot
    element_routes.patch_protocol_element(
        element.public_id, ProtocolElementUpdate(section_name_snapshot="Kasse", expected={"section_name_snapshot": base}), db=db, user=anna
    )
    # Beat benennt vom alten Titel aus um: Konflikt mit dem Stand von Anna
    with pytest.raises(HTTPException) as exc_info:
        element_routes.patch_protocol_element(
            element.public_id, ProtocolElementUpdate(section_name_snapshot="Finanzen", expected={"section_name_snapshot": base}), db=db, user=beat
        )
    assert exc_info.value.status_code == 409
    detail = exc_info.value.detail
    assert detail["code"] == "version_conflict" and detail["fields"] == ["section_name_snapshot"]
    assert detail["current"] == {"section_name_snapshot": "Kasse"}
    assert detail["changed_by"] == "Anna User"
    # «Meine übernehmen»: auf dem Serverstand aufbauend geht es durch
    renamed = element_routes.patch_protocol_element(
        element.public_id, ProtocolElementUpdate(section_name_snapshot="Finanzen", expected={"section_name_snapshot": "Kasse"}), db=db, user=beat
    )
    assert renamed.section_name_snapshot == "Finanzen"
    # Ohne expected (ältere Clients): wie bisher
    legacy = element_routes.patch_protocol_element(element.public_id, ProtocolElementUpdate(section_name_snapshot="Varia"), db=db, user=anna)
    assert legacy.section_name_snapshot == "Varia"


def test_event_patch_merges_different_fields_and_rejects_same_field(db, published):
    tenant, _, _, _, (anna, beat) = _setup(db)
    event = make_event(db, tenant.id, title="Chlausabend")
    event_routes.patch_event(event.public_id, EventUpdate(title="Chlaushock", expected={"title": "Chlausabend"}), db=db, user=anna)
    # Anderes Feld vom selben Ausgangsstand: wird zusammengeführt
    merged = event_routes.patch_event(event.public_id, EventUpdate(location="Waldhütte", expected={"location": None}), db=db, user=beat)
    assert merged.title == "Chlaushock" and merged.location == "Waldhütte"
    with pytest.raises(HTTPException) as exc_info:
        event_routes.patch_event(event.public_id, EventUpdate(title="Samichlaus", expected={"title": "Chlausabend"}), db=db, user=beat)
    assert exc_info.value.status_code == 409
    detail = exc_info.value.detail
    assert detail["code"] == "version_conflict" and detail["fields"] == ["title"]
    assert detail["current"]["title"] == "Chlaushock"
    # Schon derselbe Wert: kein Konflikt; ohne expected wie bisher
    event_routes.patch_event(event.public_id, EventUpdate(title="Chlaushock", expected={"title": "Chlausabend"}), db=db, user=beat)
    legacy = event_routes.patch_event(event.public_id, EventUpdate(title="Samichlaus"), db=db, user=beat)
    assert legacy.title == "Samichlaus"
