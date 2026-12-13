"""Manuell eingegebene Protokollnummer (Nachtlauf 2026-12-13, protokolle/fehlerbehandlung).

Eine schon vergebene Nummer scheiterte erst am UNIQUE-Constraint (IntegrityError): allgemeine
400-Antwort ohne Hinweis und ein Eintrag im Fehlerprotokoll, obwohl nur die Eingabe kollidiert.
Eine überlange Nummer sprengt zudem den Index (btree-Zeilengrenze) und endet gleich."""
from __future__ import annotations

from datetime import date

import secrets

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from tests.factories import make_current_user, make_protocol, make_template, make_tenant


@pytest.fixture()
def ctx(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id, name="Hock")
    user = make_current_user(tenant.id, role="admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2026, 5, 1))
    try:
        yield TestClient(app, raise_server_exceptions=False), template
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def _post(client, template, number):
    return client.post("/api/protocols/from-template", json={
        "template_id": str(template.public_id), "protocol_date": "2026-06-01", "protocol_number": number,
    })


def test_duplicate_number_gets_a_clear_message(ctx):
    client, template = ctx
    response = _post(client, template, "P-1")
    assert response.status_code == 400
    assert "already" in str(response.json()["detail"]).lower(), response.text


def test_overlong_number_is_a_validation_error(ctx):
    client, template = ctx
    assert _post(client, template, secrets.token_hex(3000)).status_code == 422


def test_new_number_still_works(ctx):
    client, template = ctx
    assert _post(client, template, "P-2").status_code == 201
