"""Faktor-Bestätigung im Vorgang (1.13, Bedrohungsmodell TM-02) und Sperrfrist nach Reset (TM-03).

Über HTTP (echtes Redis, echte Step-up-Prüfung): eine frische Sitzung allein genügt nicht; die
Bestätigung gilt nur für genau diese Anfrage (Methode, Pfad, Body), nur einmal, nur für dieses
Konto und diese Sitzung. Nach «Passwort vergessen» ohne Faktor sind sensible Aktionen gesperrt.
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.routes import auth, users
from app.auth_security import action_confirm, sessions
from app.core import rate_limit
from app.core.db import get_db
from app.core.redis_client import get_redis_sync
from app.core.security import build_current_user, get_current_user
from app.core.totp import current_totp_code
from app.models import AccountToken, AppUser, UserMfaFactor
from app.notifications import account
from tests.factories import make_app_user, make_mfa_enrolled_user, make_tenant

PASSWORD = "correct horse battery staple"


@pytest.fixture(autouse=True)
def _clean():
    client = get_redis_sync()
    for pattern in ("ratelimit:*", "authsec:*", "action-confirm:*", "mfa:flow:*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    rate_limit.local_window.clear()
    yield


def _actor(db, user: AppUser):
    record = sessions.create(db, user_id=user.id, tenant_id=user.tenant_id, mfa=True, amr=["pwd", "totp"])
    db.flush()
    current = build_current_user(db, user, mfa_verified=True)
    current.session_id = record.id
    current.auth_time = record.auth_time  # frisch angemeldet: das Zeitfenster allein ist erfüllt
    return current


def _client(db, actor) -> TestClient:
    app = FastAPI()
    app.include_router(auth.router, prefix="/api/auth")
    app.include_router(users.router, prefix="/api/users")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    return TestClient(app)


def _confirm(client, *, method: str, path: str, body: bytes, code: str) -> str:
    response = client.post("/api/auth/step-up", json={
        "method": "totp", "code": code,
        "binding": {"method": method, "path": path, "body_sha256": hashlib.sha256(body).hexdigest()},
    }, headers={"origin": "http://localhost"})
    assert response.status_code == 200, response.text
    token = response.json()["confirmation"]
    assert token
    return token


def _reset_counter(db, user_id: int) -> None:
    for factor in db.scalars(select(UserMfaFactor).where(UserMfaFactor.user_id == user_id, UserMfaFactor.factor_type == "totp")):
        factor.totp_last_counter = 0
    db.flush()


def test_fresh_session_alone_does_not_add_a_factor(db):
    user, secret = make_mfa_enrolled_user(db, email="ac-fresh@example.com", role_code="writer")
    client = _client(db, _actor(db, user))
    response = client.post("/api/users/me/mfa/totp/start")
    assert response.status_code == 403 and response.json()["detail"]["code"] == "action_confirmation_required"
    assert response.json()["detail"]["action"] == "mfa.enroll"
    token = _confirm(client, method="POST", path="/api/users/me/mfa/totp/start", body=b"", code=current_totp_code(secret))
    ok = client.post("/api/users/me/mfa/totp/start", headers={"x-hocx-confirm": token})
    assert ok.status_code == 200 and ok.json()["flow_token"]
    # Einmalig: dieselbe Bestätigung gilt kein zweites Mal
    again = client.post("/api/users/me/mfa/totp/start", headers={"x-hocx-confirm": token})
    assert again.status_code == 403 and again.json()["detail"]["reason"] == "invalid"


def test_confirmation_is_bound_to_path_and_body(db):
    user, secret = make_mfa_enrolled_user(db, email="ac-bound@example.com", role_code="writer")
    actor = _actor(db, user)
    client = _client(db, actor)
    body = json.dumps({"email": "neu@example.com"}).encode()
    token = _confirm(client, method="POST", path="/api/users/me/email-change", body=body, code=current_totp_code(secret))
    # Andere Adresse mit derselben Bestätigung: abgelehnt (und verbraucht)
    other = json.dumps({"email": "angreifer@example.net"}).encode()
    from app.services.notification_settings_service import NotificationSettingsService  # noqa: F401
    response = client.post("/api/users/me/email-change", content=other, headers={"content-type": "application/json", "x-hocx-confirm": token})
    assert response.status_code in (403, 409)
    if response.status_code == 403:
        assert response.json()["detail"]["code"] == "action_confirmation_required"
    # Bestätigung für «Faktor hinzufügen» gilt nicht für «Faktor entfernen»
    _reset_counter(db, user.id)
    token = _confirm(client, method="POST", path="/api/users/me/mfa/totp/start", body=b"", code=current_totp_code(secret))
    factor = db.scalar(select(UserMfaFactor).where(UserMfaFactor.user_id == user.id))
    removed = client.delete(f"/api/users/me/mfa/factors/{factor.public_id}", headers={"x-hocx-confirm": token})
    assert removed.status_code == 403 and removed.json()["detail"]["code"] == "action_confirmation_required"
    assert db.get(UserMfaFactor, factor.id) is not None


def test_confirmation_of_another_account_or_session_is_rejected(db):
    tenant = make_tenant(db, "Fremde Bestätigung")
    victim, _ = make_mfa_enrolled_user(db, email="ac-victim@example.com", tenant_id=tenant.id, role_code="writer")
    other, other_secret = make_mfa_enrolled_user(db, email="ac-other@example.com", tenant_id=tenant.id, role_code="writer")
    other_client = _client(db, _actor(db, other))
    token = _confirm(other_client, method="POST", path="/api/users/me/mfa/totp/start", body=b"", code=current_totp_code(other_secret))
    victim_client = _client(db, _actor(db, victim))
    response = victim_client.post("/api/users/me/mfa/totp/start", headers={"x-hocx-confirm": token})
    assert response.status_code == 403 and response.json()["detail"]["reason"] == "invalid"
    # Gleiche Person, andere Sitzung (z. B. gestohlenes Token in fremder Sitzung)
    _reset_counter(db, other.id)
    token = _confirm(other_client, method="POST", path="/api/users/me/mfa/totp/start", body=b"", code=current_totp_code(other_secret))
    second = _client(db, _actor(db, other))
    response = second.post("/api/users/me/mfa/totp/start", headers={"x-hocx-confirm": token})
    assert response.status_code == 403


def test_forged_or_oversized_header_is_rejected(db):
    user, _ = make_mfa_enrolled_user(db, email="ac-forged@example.com", role_code="writer")
    client = _client(db, _actor(db, user))
    for header in ("x" * 40, "y" * 500):
        response = client.post("/api/users/me/mfa/totp/start", headers={"x-hocx-confirm": header})
        assert response.status_code == 403


def test_binding_must_target_the_api(db):
    user, secret = make_mfa_enrolled_user(db, email="ac-binding@example.com", role_code="writer")
    client = _client(db, _actor(db, user))
    response = client.post("/api/auth/step-up", json={
        "method": "totp", "code": current_totp_code(secret),
        "binding": {"method": "GET", "path": "/elsewhere", "body_sha256": "0" * 64},
    })
    assert response.status_code == 422


def test_password_change_without_factor_needs_no_extra_confirmation(db):
    tenant = make_tenant(db, "Passwort ohne Faktor")
    user = make_app_user(db, "ac-nofactor@example.com", password=PASSWORD, tenant_id=tenant.id, role_code="reader")
    actor = _actor(db, user)
    response = _client(db, actor).post("/api/users/me/password", json={"current_password": PASSWORD, "new_password": "Kx7#qLm2!vRt9wZp"})
    assert response.status_code == 200, response.text


def test_password_change_with_factor_needs_confirmation(db):
    user, _ = make_mfa_enrolled_user(db, email="ac-pw-factor@example.com", role_code="writer")
    response = _client(db, _actor(db, user)).post("/api/users/me/password", json={"current_password": PASSWORD, "new_password": "Kx7#qLm2!vRt9wZp"})
    assert response.status_code == 403 and response.json()["detail"]["code"] == "action_confirmation_required"


# ── Sperrfrist nach «Passwort vergessen» ohne zweiten Faktor ─────────────


def _reset_password(db, user: AppUser) -> None:
    account.request_password_reset(db, user.email)
    row = db.scalar(select(AccountToken).where(AccountToken.user_id == user.id, AccountToken.purpose == "password_reset"))
    token = "reset-" + str(row.id) + "-x" * 10
    row.token_hash, row.sent_at, row.expires_at = account.hash_token(token), datetime.now(UTC), datetime.now(UTC) + timedelta(minutes=60)
    db.flush()
    account.complete_for_user(db, token, "Kx7#qLm2!vRt9wZp-neu")


def test_reset_without_factor_locks_sensitive_actions(db):
    tenant = make_tenant(db, "Reset Sperre")
    user = make_app_user(db, "ac-reset@example.com", password=PASSWORD, tenant_id=tenant.id, role_code="admin")
    _reset_password(db, user)
    db.refresh(user)
    assert user.sensitive_locked_until is not None and user.sensitive_locked_until > datetime.now(UTC) + timedelta(hours=40)
    actor = build_current_user(db, user)
    actor.auth_time = datetime.now(UTC)
    # Adresse ändern (Bestätigungsweg) und Rechte ändern (Step-up-Aktion): gesperrt
    with pytest.raises(HTTPException) as exc:
        action_confirm.ActionConfirmation("user.email_change", "egal", "x").require(actor)
    assert exc.value.detail["code"] == "reset_cooldown"
    from app.auth_security.step_up import ADMIN, require_recent_auth

    with pytest.raises(HTTPException) as exc:
        require_recent_auth(actor, kind=ADMIN, action="user.roles")
    assert exc.value.detail["code"] == "reset_cooldown"
    # Passwort ändern bleibt möglich
    require_recent_auth(actor, kind=ADMIN, action="password.change")
    # Zeitreise: Frist vorbei
    actor.sensitive_locked_until = datetime.now(UTC) - timedelta(minutes=1)
    require_recent_auth(actor, kind=ADMIN, action="user.roles")


def test_reset_with_factor_sets_no_lock(db):
    user, _ = make_mfa_enrolled_user(db, email="ac-reset-factor@example.com", role_code="writer")
    _reset_password(db, user)
    db.refresh(user)
    assert user.sensitive_locked_until is None


def test_session_shows_the_lock(db):
    from fastapi import Response

    from app.services.auth_service import AuthService

    tenant = make_tenant(db, "Reset Hinweis")
    user = make_app_user(db, "ac-reset-hint@example.com", password=PASSWORD, tenant_id=tenant.id, role_code="reader")
    user.sensitive_locked_until = datetime.now(UTC) + timedelta(hours=10)
    db.flush()
    assert AuthService().session(build_current_user(db, user), Response()).sensitive_locked_until is not None
    user.sensitive_locked_until = datetime.now(UTC) - timedelta(hours=1)
    db.flush()
    assert AuthService().session(build_current_user(db, user), Response()).sensitive_locked_until is None


def test_own_login_email_only_via_profile_not_via_admin_paths(db):
    """Umgehungsversuch: gestohlene Admin-Sitzung ändert die eigene Login-Adresse über /users bzw.
    /participants (nur Step-up-Fenster) statt über das Profil (Bestätigung im Vorgang)."""
    from app.api.routes import participants as participants_route
    from app.schemas.participant import ParticipantUpdate
    from app.schemas.user import UserUpdate
    from app.services.user_service import UserService

    tenant = make_tenant(db, "Eigene Adresse")
    admin = make_app_user(db, "ac-own-admin@example.com", password=PASSWORD, tenant_id=tenant.id, role_code="admin")
    actor = build_current_user(db, admin, mfa_verified=True)
    actor.auth_time = datetime.now(UTC)
    with pytest.raises(HTTPException) as exc:
        UserService().update_user(db, admin.id, UserUpdate(email="angreifer@example.net"), actor)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "own_login_email_via_profile"
    with pytest.raises(HTTPException) as exc:
        participants_route.patch_participant(admin.public_id, ParticipantUpdate(email="angreifer@example.net"), db=db, user=actor)
    assert exc.value.detail["code"] == "own_login_email_via_profile"
    db.expire_all()
    assert db.get(AppUser, admin.id).email == "ac-own-admin@example.com"
    assert account.pending_email_changes(db, [admin.id]) == {}
    # Fremdes Konto bleibt über die Verwaltung änderbar (Bestätigung per Link, Haltefrist)
    member = make_app_user(db, "ac-own-member@example.com", tenant_id=tenant.id, role_code="reader")
    UserService().update_user(db, member.id, UserUpdate(email="member-neu@example.com"), actor)


def test_confirmation_of_an_account_in_another_tenant_is_rejected(db):
    """Fremd-Mandant: Bestätigung eines Kontos aus Mandant A gilt nicht für ein Konto aus Mandant B."""
    a = make_tenant(db, "Mandant A")
    b = make_tenant(db, "Mandant B")
    user_a, secret_a = make_mfa_enrolled_user(db, email="ac-tenant-a@example.com", tenant_id=a.id, role_code="writer")
    user_b, _ = make_mfa_enrolled_user(db, email="ac-tenant-b@example.com", tenant_id=b.id, role_code="writer")
    token = _confirm(_client(db, _actor(db, user_a)), method="POST", path="/api/users/me/mfa/totp/start", body=b"", code=current_totp_code(secret_a))
    response = _client(db, _actor(db, user_b)).post("/api/users/me/mfa/totp/start", headers={"x-hocx-confirm": token})
    assert response.status_code == 403


# ── Login-Adresse eines fremden Kontos durch die Verwaltung (1.13, vertraulicher Fund) ─────────


def _admin_client(db, email: str, tenant):
    from app.api.routes import participants as participants_route

    admin, secret = make_mfa_enrolled_user(db, email=email, tenant_id=tenant.id, role_code="admin")
    actor = _actor(db, admin)
    app = FastAPI()
    app.include_router(auth.router, prefix="/api/auth")
    app.include_router(users.router, prefix="/api/users")
    app.include_router(participants_route.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    return TestClient(app), admin, secret


def test_foreign_login_email_change_needs_confirmation_on_every_path(db):
    """Gestohlene Admin-Sitzung (frisch angemeldet) biegt die Login-Adresse eines anderen Kontos um
    (danach «Passwort vergessen» an die neue Adresse): über /users, /participants und die
    hitobito-Übernahme nur mit Bestätigung genau dieser Anfrage."""
    tenant = make_tenant(db, "Fremde Adresse")
    client, admin, secret = _admin_client(db, "ac-foreign-admin@example.com", tenant)
    member = make_app_user(db, "ac-foreign-member@example.com", tenant_id=tenant.id, role_code="reader")
    headers = {"content-type": "application/json"}
    for path in (f"/api/users/{member.public_id}", f"/api/participants/{member.public_id}"):
        body = json.dumps({"email": "angreifer@example.net"}).encode()
        response = client.patch(path, content=body, headers=headers)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["detail"]["code"] == "action_confirmation_required"
        assert response.json()["detail"]["action"] == "user.email_change"
        db.expire_all()
        assert db.get(AppUser, member.id).email == "ac-foreign-member@example.com"
        assert account.pending_email_changes(db, [member.id]) == {}
        # Bestätigung für eine andere Adresse gilt nicht
        _reset_counter(db, admin.id)
        token = _confirm(client, method="PATCH", path=path, body=json.dumps({"email": "andere@example.org"}).encode(), code=current_totp_code(secret))
        rejected = client.patch(path, content=body, headers={**headers, "x-hocx-confirm": token})
        assert rejected.status_code == 403 and rejected.json()["detail"]["reason"] == "invalid"
    # Gebunden an genau diese Anfrage: erlaubt
    _reset_counter(db, admin.id)
    path = f"/api/users/{member.public_id}"
    body = json.dumps({"email": "member-neu@example.org"}).encode()
    token = _confirm(client, method="PATCH", path=path, body=body, code=current_totp_code(secret))
    ok = client.patch(path, content=body, headers={**headers, "x-hocx-confirm": token})
    assert ok.status_code == 200, ok.text
    # Andere Felder ohne Adressänderung brauchen keine Bestätigung
    unchanged = client.patch(f"/api/participants/{member.public_id}", content=json.dumps({"first_name": "Mia"}).encode(), headers=headers)
    assert unchanged.status_code == 200, unchanged.text
    # Person ohne Login: Kontaktadresse ohne Bestätigung
    contact = make_app_user(db, "ac-foreign-contact@example.com", tenant_id=tenant.id, role_code="reader")
    contact.login_enabled = False
    db.flush()
    plain = client.patch(f"/api/participants/{contact.public_id}", content=json.dumps({"email": "kontakt-neu@example.org"}).encode(), headers=headers)
    assert plain.status_code == 200, plain.text


def test_foreign_login_email_hitobito_accept_needs_confirmation(db):
    tenant = make_tenant(db, "Fremde Adresse hitobito")
    client, _admin, _secret = _admin_client(db, "ac-hito-admin@example.com", tenant)
    member = make_app_user(db, "ac-hito-member@example.com", tenant_id=tenant.id, role_code="reader")
    response = client.post(f"/api/participants/{member.public_id}/hitobito-email/accept")
    assert response.status_code == 403 and response.json()["detail"]["code"] == "action_confirmation_required"


def test_foreign_tenant_account_gives_404_not_a_confirmation_prompt(db):
    """Fremd-Mandant: kein Orakel über die Bestätigung - erst die Mandantenprüfung (404)."""
    tenant = make_tenant(db, "Eigener Mandant Adresse")
    other = make_tenant(db, "Fremder Mandant Adresse")
    client, _admin, _secret = _admin_client(db, "ac-tenant-admin@example.com", tenant)
    foreign = make_app_user(db, "ac-tenant-foreign@example.com", tenant_id=other.id, role_code="reader")
    body = json.dumps({"email": "angreifer@example.net"}).encode()
    for path in (f"/api/users/{foreign.public_id}", f"/api/participants/{foreign.public_id}"):
        response = client.patch(path, content=body, headers={"content-type": "application/json"})
        assert response.status_code == 404, (path, response.text)
    assert client.post(f"/api/participants/{foreign.public_id}/hitobito-email/accept").status_code == 404
    db.expire_all()
    assert db.get(AppUser, foreign.id).email == "ac-tenant-foreign@example.com"
