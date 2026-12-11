"""Kuratierte Eingabefehler des UserService in den Konto-Routen (Bug-Bounty 2026-12-02,
mitglieder-rollen/fehlerbehandlung).

`UserService` meldet erwartete Eingabefehler als ValueError (ungültige Login-Adresse beim
Bestätigungslink seit 1.10, Austritt vor Eintritt). PATCH /users und PATCH /participants fangen
ihn und antworten mit 400; POST /users und PATCH /admin/users fingen nur SQLAlchemyError: der
ValueError lief als 500 «Internal Server Error» samt Eintrag im Fehlerprotokoll durch."""
from __future__ import annotations

import secrets
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.routes import admin as admin_routes
from app.api.routes import users as user_routes
from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import AppUser
from app.notifications import email_transport
from app.schemas.admin import AdminUserUpdate
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import make_app_user, make_current_user, make_tenant

PASSWORD = f"Kiesel-Tanne-Wolke-{secrets.randbelow(90) + 10}"


@pytest.fixture
def club(db, monkeypatch):
    """Verein mit eingerichtetem Mailversand: ein neuer Login wird erst per Link aktiv (1.10)."""
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.email_link_base_url = "https://app.example.com"
    email_transport.override_transport(lambda config, email: None)
    monkeypatch.setattr(user_routes, "enforce_rate_limit", lambda *args, **kwargs: None)
    tenant = make_tenant(db, "Verein Kontofehler")
    admin = make_app_user(db, f"{secrets.token_hex(6)}@example.com", tenant_id=tenant.id, role_code="admin")
    actor = make_current_user(tenant.id, role="admin", user_id=admin.id)
    actor.current_tenant_public_id = tenant.public_id
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    try:
        yield TestClient(app, raise_server_exceptions=False), tenant
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)
        email_transport.override_transport(None)


@pytest.mark.parametrize("email", ["max@", "max.example.com", "max@example.com, moritz@example.com"])
def test_create_login_with_invalid_address_is_400_not_500(club, db, email):
    client, tenant = club
    response = client.post(
        "/api/users",
        json={"display_name": "Max Muster", "email": email, "password": PASSWORD, "login_enabled": True},
    )
    assert response.status_code == 400, response.text
    # F-291: mit Code (security.apiErrors.email_invalid), sonst stand der deutsche Satz in en/fr/it roh da
    assert response.json()["detail"]["code"] == "email_invalid"
    # Kein halb angelegtes Konto
    db.rollback()
    assert db.scalar(select(AppUser.id).where(AppUser.tenant_id == tenant.id, AppUser.display_name == "Max Muster")) is None


def test_create_login_with_valid_address_still_works(club):
    client, _ = club
    response = client.post(
        "/api/users",
        json={"display_name": "Max Muster", "email": f"{secrets.token_hex(6)}@example.com", "password": PASSWORD, "login_enabled": True},
    )
    assert response.status_code == 201, response.text
    # Login wird erst mit dem Link an die Adresse aktiv
    assert response.json()["login_enabled"] is False


def test_platform_admin_update_with_exit_before_entry_is_400_not_500(db):
    user = make_app_user(db, f"{secrets.token_hex(6)}@example.com")
    user.joined_at = date(2024, 5, 1)
    db.flush()
    with pytest.raises(HTTPException) as excinfo:
        admin_routes.update_user(
            user.public_id, AdminUserUpdate(left_at=date(2023, 1, 1)), db=db,
            current_admin=SimpleNamespace(email="platform-admin@example.com"),
        )
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail["code"] == "left_before_joined"


def test_account_errors_carry_a_code(club, db):
    """F-291/F-293: kuratierte Konto-Fehler mit stabilem Code; Passwort ohne Login 422 (Entscheid E10),
    role_ids und system_role zugleich 422 statt still role_ids."""
    client, tenant = club
    no_login = client.post("/api/users", json={"display_name": "Ohne Login", "email": f"{secrets.token_hex(6)}@example.com", "password": PASSWORD})
    assert no_login.status_code == 422, no_login.text
    assert no_login.json()["detail"]["code"] == "password_without_login"
    both = client.post("/api/users", json={"display_name": "Beides", "system_role": "reader", "role_ids": []})
    assert both.status_code == 422, both.text
    assert both.json()["detail"]["code"] == "roles_ambiguous"
    created = client.post("/api/users", json={"display_name": "Person ohne Login"})
    assert created.status_code == 201, created.text
    person_id = created.json()["id"]
    password_only = client.patch(f"/api/users/{person_id}", json={"password": PASSWORD})
    assert password_only.status_code == 422, password_only.text
    assert password_only.json()["detail"]["code"] == "password_without_login"
    exit_before_entry = client.patch(f"/api/users/{person_id}", json={"joined_at": "2024-05-01", "left_at": "2023-01-01"})
    assert exit_before_entry.status_code in (400, 422), exit_before_entry.text
    no_email = client.patch(f"/api/users/{person_id}", json={"login_enabled": True, "password": PASSWORD})
    assert no_email.status_code == 400, no_email.text
    assert no_email.json()["detail"]["code"] == "login_email_required"
