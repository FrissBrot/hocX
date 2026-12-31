"""Regressionstest Mandantentrennung: ein Konto eines fremden Mandanten
ruft jede Protokoll-/Traktanden-/Block-Route mit IDs des Besitzers auf. Erwartet: Status und Meldung
sind dieselben wie bei einer zufälligen, unbekannten ID (kein Treffer, kein Existenz-Orakel)."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import Protocol, ProtocolElement, ProtocolElementBlock, ProtocolText
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    make_current_user,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_protocol_todo,
    make_template,
    make_tenant,
)

TEXT_BODY = {"content": "fremd", "base_version": 1}
ROUTES = [
    ("GET", "/api/protocols/{P}", None),
    ("GET", "/api/protocols/{P}/pdf-coverage", None),
    ("PATCH", "/api/protocols/{P}", {"title": "fremd"}),
    ("POST", "/api/protocols/{P}/revert-status", {}),
    ("POST", "/api/protocols/{P}/sync-template", None),
    ("GET", "/api/protocols/{P}/template-changes", None),
    ("POST", "/api/protocols/{P}/template-changes/apply", {"keys": ["x"]}),
    ("GET", "/api/protocols/{P}/pending-todos", None),
    ("GET", "/api/protocols/{P}/period", None),
    ("GET", "/api/protocols/{P}/cycle-events", None),
    ("POST", "/api/protocols/{P}/quick-todos", {"task": "fremd"}),
    ("GET", "/api/protocols/{P}/deletion-preview", None),
    ("POST", "/api/protocols/{P}/delete", {"delete_file_ids": []}),
    ("DELETE", "/api/protocols/{P}", None),
    ("GET", "/api/protocols/{P}/scroll-position", None),
    ("PUT", "/api/protocols/{P}/scroll-position", {"element_id": "{E}"}),
    ("POST", "/api/protocols/{P}/attendance/{PART}/excuse", {"excused": True}),
    ("GET", "/api/protocols/{P}/elements", None),
    ("GET", "/api/protocols/{P}/block-changes", None),
    ("POST", "/api/protocols/{P}/elements", {"title": "fremd"}),
    ("PUT", "/api/protocols/{P}/element-order", {"element_ids": ["{E}"], "expected_element_ids": ["{E}"]}),
    ("PATCH", "/api/protocol-elements/{E}", {"title": "fremd"}),
    ("POST", "/api/protocol-elements/{E}/blocks", {"element_type": "text"}),
    ("POST", "/api/protocol-elements/{E}/blocks/from-event", {"event_id": "{U}"}),
    ("PUT", "/api/protocol-elements/{E}/block-order", {"block_ids": ["{B}"], "expected_block_ids": ["{B}"]}),
    ("GET", "/api/protocol-elements/{E}/linkable-events", None),
    ("GET", "/api/protocol-elements/{E}/new-event-defaults", None),
    ("PATCH", "/api/protocol-element-blocks/{B}", {"title": "fremd"}),
    ("PATCH", "/api/protocol-element-blocks/{B}/matrix-cells", {"cells": [{"column_id": "a", "row_id": "b", "value": {}}]}),
    ("POST", "/api/protocol-element-blocks/{B}/attendance/{PART}", {"status": "present"}),
    ("POST", "/api/protocol-element-blocks/{B}/list-snapshot/refresh", None),
    ("GET", "/api/protocol-element-blocks/{B}/list-snapshot/preview", None),
    ("POST", "/api/protocol-element-blocks/{B}/list-snapshot/sync", None),
    ("POST", "/api/protocol-element-blocks/{B}/list-snapshot/undo", None),
    ("DELETE", "/api/protocol-element-blocks/{B}", None),
    ("POST", "/api/protocol-element-blocks/{B}/list-snapshot/entries/1/accept-tracked-change", None),
    ("POST", "/api/protocol-element-blocks/{B}/rows/x/accept-tracked-change", None),
    ("POST", "/api/protocol-element-blocks/{B}/text/accept-tracked-changes", None),
    ("PUT", "/api/protocol-element-blocks/{B}/text", TEXT_BODY),
    ("PATCH", "/api/protocol-element-blocks/{B}/settings", {"block_title": "fremd"}),
    ("POST", "/api/protocol-element-blocks/{B}/reset-to-template", None),
    ("GET", "/api/protocols/{P}/agenda-items", None),
    ("GET", "/api/protocols/{P}/classification", None),
    ("PUT", "/api/protocols/{P}/classification", {"classification": 2}),
    ("POST", "/api/protocols/{P}/publication", {}),
    ("DELETE", "/api/protocols/{P}/publication", None),
    ("PUT", "/api/protocols/{P}/reading-circle", {"circle_id": None}),
    ("GET", "/api/protocols/{P}/reading-circle", None),
    ("GET", "/api/protocols/{P}/matrix-circle-bindings", None),
    ("GET", "/api/protocols/{P}/finance-view", None),
    ("GET", "/api/protocols/{P}/pending-fines", None),
    ("GET", "/api/protocols/{P}/fines", None),
    ("GET", "/api/protocols/{P}/attendance-roster", None),
    ("GET", "/api/protocols/{P}/block-images", None),
    ("GET", "/api/protocols/{P}/block-todos", None),
    ("GET", "/api/protocol-element-blocks/{B}/images", None),
    ("GET", "/api/protocol-element-blocks/{B}/todos", None),
    ("GET", "/api/document-studio/protocols/{P}/design", None),
    ("GET", "/api/protocol-todos/{T}/due-events", None),
    ("PATCH", "/api/protocol-todos/{T}", {"task": "fremd"}),
    ("POST", "/api/protocol-todos/{T}/create-submission", {}),
    ("GET", "/api/protocol-todos/{T}/submission", None),
    ("POST", "/api/protocol-todos/{T}/stop-submission", None),
    ("GET", "/api/protocol-todos/{T}/details", None),
    ("PUT", "/api/protocol-todos/{T}/details", {}),
    ("POST", "/api/protocol-todos/{T}/accept-tracked-change", {}),
    ("DELETE", "/api/protocol-todos/{T}", None),
    ("POST", "/api/protocol-todos/{T}/collective", {}),
    ("POST", "/api/protocol-todos/{T}/collective/members", {"participant_ids": ["{PART}"]}),
    ("POST", "/api/protocol-todos/{T}/collective/close", {}),
    ("POST", "/api/protocol-todos/{T}/remind", {}),
    ("PUT", "/api/protocol-todos/{T}/own-due", {"due_date": "2027-01-01"}),
    ("GET", "/api/protocol-todos/{T}/fine", None),
    ("POST", "/api/protocol-todos/{T}/fine/preview", {"fine_mode": "none"}),
    ("PUT", "/api/protocol-todos/{T}/fine", {"fine_mode": "none"}),
]


def _fill(value, ids):
    if isinstance(value, str):
        for key, real in ids.items():
            value = value.replace("{" + key + "}", str(real))
        return value
    if isinstance(value, list):
        return [_fill(item, ids) for item in value]
    if isinstance(value, dict):
        return {key: _fill(item, ids) for key, item in value.items()}
    return value


def _call(client, method, path, body, ids):
    response = client.request(method, _fill(path, ids), json=_fill(body, ids) if body is not None else None)
    try:
        detail = response.json().get("detail") if response.headers.get("content-type", "").startswith("application/json") else None
    except ValueError:
        detail = None
    return response.status_code, detail


@pytest.fixture()
def world(db):
    owner = make_tenant(db, "Besitzer")
    other = make_tenant(db, "Fremd")
    protocol = make_protocol(db, owner.id, make_template(db, owner.id).id, status="geplant")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="text")
    make_protocol_text(db, block.id, "geheimer Inhalt")
    todo = make_protocol_todo(db, block.id, "geheime Pendenz")
    person = make_participant(db, owner.id, "Geheim Person")
    db.commit()
    user = make_current_user(other.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"todo_fines"}))
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app, raise_server_exceptions=False), {
            "P": protocol.public_id, "E": element.public_id, "B": block.public_id, "PART": person.public_id, "T": todo.public_id,
        }, (protocol, element, block, owner)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def test_foreign_tenant_gets_same_answer_as_for_unknown_ids(db, world):
    client, real, (protocol, element, block, _owner) = world
    block_id = block.id
    unknown = {"P": uuid.uuid4(), "E": uuid.uuid4(), "B": uuid.uuid4(), "PART": uuid.uuid4(), "T": uuid.uuid4(), "U": uuid.uuid4()}
    real = {**real, "U": uuid.uuid4()}
    bad = []
    for method, path, body in ROUTES:
        got = _call(client, method, path, body, real)
        alive = db.scalar(select(ProtocolElementBlock.id).where(ProtocolElementBlock.id == block_id)) is not None
        if not alive:
            bad.append((method, path, "BLOCK GELOESCHT", got))
            break
        expected = _call(client, method, path, body, unknown)
        if got != expected or not 400 <= got[0] < 500:
            bad.append((method, path, got, expected))
    assert not bad, bad
    db.expire_all()
    assert db.scalar(select(ProtocolText.content).where(ProtocolText.protocol_element_block_id == block.id)) == "geheimer Inhalt"
    assert db.scalar(select(Protocol.id).where(Protocol.id == protocol.id)) is not None
    assert db.scalar(select(ProtocolElement.id).where(ProtocolElement.id == element.id)) is not None
    assert db.scalar(select(ProtocolElementBlock.id).where(ProtocolElementBlock.id == block.id)) is not None
