"""Plattform-Admin-Katalog: ungültige Eingaben (unbekannter Feature-Code, Code im Pfad) müssen als 4xx
abgewiesen werden, nicht als 500 mit Fehlerprotokoll bzw. als Katalogeintrag mit unbrauchbarem Code."""
from __future__ import annotations

import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import admin as admin_routes
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.db import get_db
from app.models import PlatformAdmin


def _client(db) -> TestClient:
    admin = PlatformAdmin(email=f"plan-{uuid.uuid4().hex[:6]}@example.com", password_hash="x", display_name="Owner", role="owner")
    db.add(admin)
    db.flush()
    actor = CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name="Owner", role="owner")
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    return TestClient(app, raise_server_exceptions=False)


def test_plan_mit_unbekanntem_feature_code_ist_422_oder_409(db):
    client = _client(db)
    code = f"p_{uuid.uuid4().hex[:6]}"
    response = client.put(f"/api/admin/plans/{code}", json={"name": "P", "feature_codes": ["gibt_es_nicht"]})
    assert response.status_code in (409, 422), response.text


def test_plan_code_im_pfad_muss_dem_code_muster_entsprechen(db):
    client = _client(db)
    response = client.put("/api/admin/plans/Ung%C3%BCltig%20Code", json={"name": "P"})
    assert response.status_code in (404, 409, 422), response.text
