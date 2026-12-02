"""Einladung an eine ungültige Adresse (Bug-Bounty 2026-12-02, mitglieder-rollen/fehlerbehandlung).

Die E-Mail einer Person ohne Login ist ein Freitextfeld. `POST /participants/{id}/invite` nahm
auch «max@» oder zwei Adressen in einem Feld an (201, «Eingeladen»); der Versand scheiterte erst
im Hintergrund (email_transport: genau ein Empfänger) mit Einträgen im Fehlerprotokoll. Die
Einladung blieb ohne Versand- und Ablaufdatum offen und belegte einen Platz im Benutzerlimit.
Bestätigungslink und Adressänderung prüfen die Adresse seit 1.10 schon beim Anlegen."""
from __future__ import annotations

import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api.routes import participants as participant_routes
from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import AccountToken
from app.notifications import email_transport
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import make_app_user, make_current_user, make_participant, make_tenant

INVALID = ["max@", "max.example.com", "max@example.com, moritz@example.com", "Max <max@example.com>"]


@pytest.fixture
def club(db, monkeypatch):
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.email_link_base_url = "https://app.example.com"
    email_transport.override_transport(lambda config, email: None)
    monkeypatch.setattr(participant_routes, "enforce_rate_limit", lambda *args, **kwargs: None)
    tenant = make_tenant(db, "Verein Einladung")
    admin = make_app_user(db, f"{secrets.token_hex(6)}@example.com", tenant_id=tenant.id, role_code="admin")
    actor = make_current_user(tenant.id, role="admin", user_id=admin.id)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    try:
        yield TestClient(app, raise_server_exceptions=False), tenant
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)
        email_transport.override_transport(None)


def _person(db, tenant, email: str):
    person = make_participant(db, tenant_id=tenant.id)
    person.email = email
    db.flush()
    return person


def _open_invites(db, person) -> int:
    return db.scalar(select(func.count()).select_from(AccountToken).where(AccountToken.user_id == person.id, AccountToken.purpose == "invite"))


@pytest.mark.parametrize("email", INVALID)
def test_invite_to_invalid_address_is_rejected(club, db, email):
    client, tenant = club
    person = _person(db, tenant, email)

    response = client.post(f"/api/participants/{person.public_id}/invite")

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "email_invalid"
    assert _open_invites(db, person) == 0


def test_bulk_invite_skips_invalid_address_with_its_own_reason(club, db, monkeypatch):
    client, tenant = club
    # Die Testsitzung rollt bei db.rollback() alles zurück (auch Committetes); in Produktion bleibt
    # Committetes stehen. Die Mehrfachaktion rollt nach einer übersprungenen Person zurück.
    monkeypatch.setattr(db, "rollback", lambda: None)
    broken = _person(db, tenant, "max@example.com, moritz@example.com")
    fine = _person(db, tenant, f"{secrets.token_hex(6)}@example.com")

    response = client.post("/api/participants/bulk-invite", json={"participant_ids": [str(broken.public_id), str(fine.public_id)]})

    assert response.status_code == 200, response.text
    assert response.json() == {"done": [str(fine.public_id)], "skipped": [{"participant_id": str(broken.public_id), "reason": "invalid_email"}]}
    assert _open_invites(db, broken) == 0


def test_invite_to_valid_address_still_works(club, db):
    client, tenant = club
    person = _person(db, tenant, f" {secrets.token_hex(6)}@Example.com ")

    response = client.post(f"/api/participants/{person.public_id}/invite")

    assert response.status_code == 201, response.text
    assert _open_invites(db, person) == 1
