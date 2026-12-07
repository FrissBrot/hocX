"""sort_index von Listeneinträgen ohne Obergrenze (Bug-Bounty 2026-12-07, listen/fehlerbehandlung).

POST /lists/{id}/entries bzw. PATCH /list-entries/{id} mit sort_index >= 2**31 reichten den Wert an
die INTEGER-Spalte weiter: DataError -> 400 «Eintrag konnte nicht erstellt werden» plus Eintrag im
Fehlerprotokoll (Bedienfehler wie ein Serverfehler). Jetzt 422 aus der Schema-Validierung."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import lists as lists_routes
from app.core.db import get_db
from app.core.security import get_current_user
from tests.factories import make_current_user, make_list_definition, make_list_entry, make_tenant


def _client(db, actor) -> TestClient:
    app = FastAPI()
    app.include_router(lists_routes.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    return TestClient(app, raise_server_exceptions=False)


def test_create_entry_with_huge_sort_index_is_a_validation_error(db):
    tenant = make_tenant(db)
    definition = make_list_definition(db, tenant.id)
    client = _client(db, make_current_user(tenant.id, role="writer"))

    response = client.post(f"/api/lists/{definition.public_id}/entries", json={"sort_index": 2**31, "values": {}})

    assert response.status_code == 422


def test_patch_entry_with_huge_sort_index_is_a_validation_error(db):
    tenant = make_tenant(db)
    definition = make_list_definition(db, tenant.id)
    entry = make_list_entry(db, definition.id, first_value={"text_value": "A"})
    client = _client(db, make_current_user(tenant.id, role="writer"))

    response = client.patch(f"/api/list-entries/{entry.public_id}", json={"sort_index": -(2**31) - 1})

    assert response.status_code == 422


def test_sort_index_at_the_bound_still_works(db):
    tenant = make_tenant(db)
    definition = make_list_definition(db, tenant.id)
    client = _client(db, make_current_user(tenant.id, role="writer"))

    response = client.post(f"/api/lists/{definition.public_id}/entries", json={"sort_index": 2**31 - 1, "values": {}})

    assert response.status_code == 201
