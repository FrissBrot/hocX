"""Ausdrückliches null beim Bearbeiten einer Liste (Nachtlauf 2026-12-10, listen-anliegen-statistik/fehlerbehandlung).

`ListDefinitionUpdate` erlaubte `null` für die NOT-NULL-Spalten name, is_active und
is_group_source. Das scheiterte erst am Constraint: 400, aber mit Eintrag im Fehlerprotokoll
(IntegrityError als Ursache) statt als Eingabefehler (422)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import SystemErrorLog
from tests.factories import make_current_user, make_list_definition, make_tenant


@pytest.fixture()
def admin_client(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app, raise_server_exceptions=False), tenant
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def _errors(db, tenant_id: int) -> int:
    return len(db.scalars(select(SystemErrorLog.id).where(SystemErrorLog.tenant_id == tenant_id)).all())


@pytest.mark.parametrize("body", [{"name": None}, {"is_active": None}, {"is_group_source": None}])
def test_explicit_null_is_a_validation_error_not_a_logged_failure(db, admin_client, body):
    client, tenant = admin_client
    definition = make_list_definition(db, tenant.id)
    before = _errors(db, tenant.id)
    response = client.patch(f"/api/lists/{definition.public_id}", json=body)
    assert response.status_code == 422, response.text
    assert _errors(db, tenant.id) == before


def test_fields_left_out_and_real_values_still_work(db, admin_client):
    client, tenant = admin_client
    definition = make_list_definition(db, tenant.id)
    response = client.patch(f"/api/lists/{definition.public_id}", json={"name": "Neu", "is_active": False})
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Neu"
    assert response.json()["is_active"] is False
    assert client.patch(f"/api/lists/{definition.public_id}", json={"description": None}).status_code == 200
