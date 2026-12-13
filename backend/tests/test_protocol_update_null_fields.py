"""Ausdrückliches null beim Bearbeiten eines Protokolls (Nachtlauf 2026-12-13, protokolle/fehlerbehandlung).

`ProtocolUpdate` erlaubte `null` für die NOT-NULL-Spalten protocol_date und track_changes_enabled.
Das scheiterte erst am Constraint: 400, aber mit Eintrag im Fehlerprotokoll statt 422."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import SystemErrorLog
from tests.factories import make_current_user, make_protocol, make_template, make_tenant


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


@pytest.mark.parametrize("body", [{"protocol_date": None}, {"track_changes_enabled": None}])
def test_explicit_null_is_a_validation_error_not_a_logged_failure(db, admin_client, body):
    client, tenant = admin_client
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    before = _errors(db, tenant.id)
    response = client.patch(f"/api/protocols/{protocol.public_id}", json=body)
    assert response.status_code == 422, response.text
    assert _errors(db, tenant.id) == before


def test_title_null_and_real_values_still_work(db, admin_client):
    client, tenant = admin_client
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    response = client.patch(f"/api/protocols/{protocol.public_id}", json={"title": None, "track_changes_enabled": False})
    assert response.status_code == 200, response.text
