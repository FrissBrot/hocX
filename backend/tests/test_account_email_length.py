"""Längengrenze der E-Mail-Adresse von Personen und Konten (Bug-Bounty 2026-12-02,
mitglieder-rollen/fehlerbehandlung).

Die Adresse hatte in den Schreib-Schemas keine Obergrenze. `app_user.email` ist indexiert
(idx_app_user_email, B-Tree): ein Wert ab rund 2700 Bytes sprengt die Zeilengrösse des Index.
Folge: 400 «... could not be created/updated» samt Eintrag im Fehlerprotokoll, im CSV-Import ein
Fehlerprotokoll-Eintrag je Zeile - obwohl nur die Eingabe ungültig war. Jetzt gilt überall die
Grenze der Anmeldung (320 Zeichen, RFC 5321) und die Antwort ist 422 bzw. eine Fehlerzeile."""
from __future__ import annotations

import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import SystemErrorLog
from app.schemas.admin import AdminUserCreate
from app.services.participant_service import ParticipantService
from pydantic import ValidationError
from tests.factories import make_app_user, make_current_user, make_participant, make_tenant

# Nicht komprimierbar (zufällig), damit der Index-Eintrag wirklich zu gross wird
TOO_LONG = secrets.token_urlsafe(9000) + "@example.com"
# Längste zustellbare Adresse (RFC 5321, 254 Zeichen): eine neue Adresse wird seit 1.15 auch im Format
# geprüft (F-292, notifications.account.is_single_address); EMAIL_MAX_LENGTH bleibt die Obergrenze des Schemas
LONGEST = "a" * (254 - len("@example.com")) + "@example.com"


@pytest.fixture()
def club(db):
    tenant = make_tenant(db)
    admin = make_app_user(db, f"{secrets.token_hex(6)}@example.com", tenant_id=tenant.id, role_code="admin")
    member = make_app_user(db, f"{secrets.token_hex(6)}@example.com", tenant_id=tenant.id, role_code="reader")
    person = make_participant(db, tenant_id=tenant.id)
    actor = make_current_user(tenant.id, role="admin", user_id=admin.id)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    try:
        yield TestClient(app, raise_server_exceptions=False), tenant, member, person
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def test_person_create_with_oversized_email_is_422(club):
    client, _, _, _ = club
    response = client.post("/api/participants", json={"display_name": "Max Muster", "email": TOO_LONG})
    assert response.status_code == 422, response.text[:200]


def test_person_update_with_oversized_email_is_422(club):
    client, _, _, person = club
    response = client.patch(f"/api/participants/{person.public_id}", json={"email": TOO_LONG})
    assert response.status_code == 422, response.text[:200]


def test_account_create_with_oversized_email_is_422(club):
    client, _, _, _ = club
    response = client.post("/api/users", json={"display_name": "Max Muster", "email": TOO_LONG})
    assert response.status_code == 422, response.text[:200]


def test_account_update_with_oversized_email_is_422(club):
    client, _, member, _ = club
    response = client.patch(f"/api/users/{member.public_id}", json={"email": TOO_LONG})
    assert response.status_code == 422, response.text[:200]


def test_platform_admin_create_rejects_oversized_email():
    with pytest.raises(ValidationError):
        AdminUserCreate(display_name="Max Muster", email=TOO_LONG, tenant_id="01a23512-0c5f-7917-afef-343e954d453d")


def test_longest_allowed_email_is_still_saved(club):
    client, _, _, person = club
    response = client.patch(f"/api/participants/{person.public_id}", json={"email": LONGEST})
    assert response.status_code == 200, response.text[:200]
    assert response.json()["email"] == LONGEST


def test_csv_row_with_oversized_email_is_an_error_row_not_a_system_error(db):
    tenant = make_tenant(db)
    csv_text = f"Vorname;Nachname;E-Mail\nAnna;Muster;{TOO_LONG}\nBea;Beispiel;bea@example.com\n"

    result = ParticipantService().import_csv(db, csv_text, tenant_id=tenant.id)

    assert [p.display_name for p in result.imported] == ["Bea Beispiel"]
    assert result.errors == ["2"]
    assert db.scalar(select(func.count()).select_from(SystemErrorLog).where(SystemErrorLog.tenant_id == tenant.id)) == 0
