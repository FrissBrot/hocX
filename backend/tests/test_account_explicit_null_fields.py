"""Ausdrückliches null für Pflichtspalten eines Kontos (Bug-Bounty 2026-12-02,
mitglieder-rollen/fehlerbehandlung).

PATCH /users/me mit {"preferred_language": null} sowie PATCH /users/{id} bzw.
PATCH /participants/{id} mit {"preferred_language": null} oder {"login_enabled": null} schrieben
NULL in eine NOT-NULL-Spalte: IntegrityError, Antwort 400 «... could not be updated» und ein
Eintrag in system_error_log, als wäre es ein unerwarteter Serverfehler. Die Schemas behandeln
None bei diesen Feldern als «nicht angegeben» (wie notify_without_login) - so wirkt es jetzt auch."""
from __future__ import annotations

import secrets

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from tests.factories import make_app_user, make_current_user, make_participant, make_tenant


@pytest.fixture()
def club(db):
    tenant = make_tenant(db)
    admin = make_app_user(db, f"{secrets.token_hex(6)}@example.com", tenant_id=tenant.id, role_code="admin")
    member = make_app_user(db, f"{secrets.token_hex(6)}@example.com", tenant_id=tenant.id, role_code="reader")
    member.preferred_language = "fr"
    admin.preferred_language = "it"
    person = make_participant(db, tenant_id=tenant.id)
    db.flush()
    actor = make_current_user(tenant.id, role="admin", user_id=admin.id)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    try:
        yield TestClient(app, raise_server_exceptions=False), member, person
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def test_own_profile_language_null_keeps_the_language(club):
    client, _, _ = club
    response = client.patch("/api/users/me", json={"preferred_language": None})
    assert response.status_code == 200, response.text
    assert response.json()["preferred_language"] == "it"


@pytest.mark.parametrize("field", ["preferred_language", "login_enabled", "external_identity_json"])
def test_account_update_with_null_keeps_the_value(club, field):
    client, member, _ = club
    response = client.patch(f"/api/users/{member.public_id}", json={field: None, "first_name": "Neu"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["first_name"] == "Neu"
    assert body["preferred_language"] == "fr"
    assert body["login_enabled"] is True
    assert body["external_identity_json"] == {}


def test_person_update_with_login_null_keeps_the_person_without_login(club):
    client, _, person = club
    response = client.patch(f"/api/participants/{person.public_id}", json={"login_enabled": None, "first_name": "Neu"})
    assert response.status_code == 200, response.text
    assert response.json()["login_enabled"] is False
    assert response.json()["first_name"] == "Neu"
