"""Listenname mit extremer Länge (Nachtlauf 2026-12-30, listen-anliegen-statistik/eingaben).

Auf (tenant_id, name) liegt ein Unique-Index; ein sehr langer, nicht komprimierbarer Name
sprengt dessen Zeilengrösse (PostgreSQL: «index row size exceeds maximum») und endete als
500 samt Fehlerprotokoll statt als Eingabefehler (422)."""
from __future__ import annotations

import secrets

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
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


def _long_name() -> str:
    return secrets.token_hex(3000)  # 6000 Zeichen, nicht komprimierbar


def test_create_with_very_long_name_is_a_validation_error(db, admin_client):
    client, _tenant = admin_client
    response = client.post("/api/lists", json={"name": _long_name()})
    assert response.status_code == 422, response.text[:300]


def test_rename_to_very_long_name_is_a_validation_error(db, admin_client):
    client, tenant = admin_client
    definition = make_list_definition(db, tenant.id)
    response = client.patch(f"/api/lists/{definition.public_id}", json={"name": _long_name()})
    assert response.status_code == 422, response.text[:300]
