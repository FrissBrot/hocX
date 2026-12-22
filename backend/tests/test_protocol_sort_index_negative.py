"""Negativer sort_index bei Traktandum/Block (Nachtlauf 2026-12-21, protokolle/eingaben).

Die Spalten haben einen CHECK (sort_index >= 0); ein negativer Wert scheiterte erst in der
Datenbank und ergab ein generisches 400 statt einer Validierungsantwort (422)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from tests.factories import (
    make_current_user, make_protocol, make_protocol_element, make_protocol_element_block, make_template, make_tenant,
)


@pytest.fixture()
def ctx(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, {"fields": []})
    try:
        yield TestClient(app, raise_server_exceptions=False), element, block
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("value", [-1, -(2**31)])
def test_negative_element_sort_index_is_422(ctx, value):
    client, element, _block = ctx
    assert client.patch(f"/api/protocol-elements/{element.public_id}", json={"sort_index": value}).status_code == 422


@pytest.mark.parametrize("value", [-1, -(2**31)])
def test_negative_block_sort_index_is_422(ctx, value):
    client, _element, block = ctx
    assert client.patch(f"/api/protocol-element-blocks/{block.public_id}", json={"sort_index": value}).status_code == 422


def test_zero_sort_index_still_accepted(ctx):
    client, element, block = ctx
    assert client.patch(f"/api/protocol-elements/{element.public_id}", json={"sort_index": 0}).status_code == 200
    assert client.patch(f"/api/protocol-element-blocks/{block.public_id}", json={"sort_index": 0}).status_code == 200
