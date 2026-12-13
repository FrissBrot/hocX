"""Ausdrückliches null beim Bearbeiten von Traktandum/Block (Nachtlauf 2026-12-13, protokolle/fehlerbehandlung)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import SystemErrorLog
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
        yield TestClient(app, raise_server_exceptions=False), tenant, element, block
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def _errors(db, tenant_id: int) -> int:
    return len(db.scalars(select(SystemErrorLog.id).where(SystemErrorLog.tenant_id == tenant_id)).all())


@pytest.mark.parametrize("field", [
    "sort_index", "section_name_snapshot", "is_required_snapshot", "is_visible_snapshot", "export_visible_snapshot",
])
def test_element_explicit_null_is_422(db, ctx, field):
    client, tenant, element, _block = ctx
    before = _errors(db, tenant.id)
    response = client.patch(f"/api/protocol-elements/{element.public_id}", json={field: None})
    assert response.status_code == 422, response.text
    assert _errors(db, tenant.id) == before


@pytest.mark.parametrize("field", [
    "sort_index", "is_required_snapshot", "is_visible_snapshot", "export_visible_snapshot", "configuration_snapshot_json",
])
def test_block_explicit_null_is_422(db, ctx, field):
    client, tenant, _element, block = ctx
    before = _errors(db, tenant.id)
    response = client.patch(f"/api/protocol-element-blocks/{block.public_id}", json={field: None})
    assert response.status_code == 422, response.text
    assert _errors(db, tenant.id) == before
