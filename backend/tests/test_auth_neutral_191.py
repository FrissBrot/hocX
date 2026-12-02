"""Kein Konto-Orakel vor der Anmeldung (1.9.1, fix/sec-1.9.1-auth-neutral).

Ob es zu einer Adresse einen Login gibt, darf ohne Anmeldung weder an der Antwort (Status, Code,
Text) noch an der Arbeit/Laufzeit erkennbar sein. Je Weg: bekannt vs. unbekannt ergibt dasselbe.

- Login (Mandant und Plattform-Admin): unbekannt, falsches Passwort, Login deaktiviert, inaktiv,
  ausgetreten, Konto ohne eigenen Hash → dieselbe 401.
- Zeitverhalten: verify_password macht immer mindestens die PBKDF2-Arbeit des aktuellen Verfahrens
  (Alt-Hashes mit 390 000 Iterationen, unlesbare Hashes).
- Passwort vergessen: immer 202 mit demselben Body.
- Konto-Links (Vorschau/Einlösen): unbekannte und verbrauchte Links gleich.
- Zweiter Faktor/Passkey: nur mit Login-Ticket (nach korrektem Passwort), unbekanntes Ticket gleich.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core import rate_limit
from app.core import security as security_module
from app.core.db import get_db
from app.core.redis_client import get_redis_sync
from app.core.security import DUMMY_PASSWORD_HASH, PASSWORD_ITERATIONS, hash_password, verify_password
from tests.factories import make_app_user, make_tenant

PASSWORD = "correct horse battery staple"


def _flush() -> None:
    client = get_redis_sync()
    for pattern in ("ratelimit:*", "authsec:*", "authblock:*", "mfa:flow:*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    rate_limit.local_window.clear()


@pytest.fixture(autouse=True)
def _clean():
    _flush()
    yield
    _flush()


@pytest.fixture
def client_factory(db):
    from app.main import app

    app.dependency_overrides[get_db] = lambda: db
    counter = iter(range(1, 250))

    def make() -> TestClient:
        # Je Anfrage eine eigene Quelle: Quellgrenzen sollen den Vergleich nicht beeinflussen
        return TestClient(app, base_url="https://hocx.example", raise_server_exceptions=False, client=(f"198.51.100.{next(counter)}", 40000))

    yield make
    app.dependency_overrides.pop(get_db, None)


def _shape(response) -> tuple[int, object, object, object]:
    """Status, Body und die Header, an denen man ein Konto erkennen könnte."""
    return response.status_code, response.json(), response.headers.get("set-cookie"), response.headers.get("retry-after")


# ── Login ────────────────────────────────────────────────────────────────


def _login_cases(db) -> dict[str, tuple[str, str]]:
    from app.services.todo_fine_service import today

    tenant = make_tenant(db)
    known = make_app_user(db, email="neutral-known@example.com", tenant_id=tenant.id, role_code="writer")
    disabled = make_app_user(db, email="neutral-disabled@example.com", tenant_id=tenant.id, role_code="writer")
    disabled.login_enabled = False
    inactive = make_app_user(db, email="neutral-inactive@example.com", tenant_id=tenant.id, role_code="writer")
    inactive.is_active = False
    left = make_app_user(db, email="neutral-left@example.com", tenant_id=tenant.id, role_code="writer")
    left.left_at = today() - timedelta(days=1)
    db.flush()
    return {
        "unknown": (f"unbekannt-{secrets.token_hex(4)}@example.com", PASSWORD),
        "wrong_password": (known.email, "ganz falsches Passwort"),
        "login_disabled_correct_password": (disabled.email, PASSWORD),
        "inactive_correct_password": (inactive.email, PASSWORD),
        "left_correct_password": (left.email, PASSWORD),
    }


def test_login_failures_look_identical_for_known_and_unknown_addresses(db, client_factory):
    shapes = {}
    for name, (email, password) in _login_cases(db).items():
        response = client_factory().post("/api/auth/login", json={"email": email, "password": password})
        shapes[name] = _shape(response)
    expected = shapes.pop("unknown")
    assert expected[0] == 401 and expected[1]["detail"]["code"] == "invalid_credentials"
    for name, shape in shapes.items():
        assert shape == expected, name


def test_login_does_the_same_password_work_for_known_and_unknown_addresses(db, monkeypatch):
    """PBKDF2-Arbeit (Summe der Iterationen) ist für unbekannte Adressen, Alt-Hashes und aktuelle
    Hashes gleich (Zeit-Orakel)."""
    from tests.test_auth_hardening import _login

    tenant = make_tenant(db)
    current = make_app_user(db, email="neutral-work-current@example.com", tenant_id=tenant.id)
    legacy = make_app_user(db, email="neutral-work-legacy@example.com", tenant_id=tenant.id)
    salt = b"0123456789abcdef"
    import base64

    legacy.password_hash = "pbkdf2_sha256$390000${}${}".format(
        base64.b64encode(salt).decode(), base64.b64encode(hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), salt, 390000)).decode()
    )
    db.flush()

    work: list[int] = []
    real = hashlib.pbkdf2_hmac

    def counting(name, password, salt_value, iterations, *args):
        work.append(iterations)
        return real(name, password, salt_value, iterations, *args)

    monkeypatch.setattr(security_module.hashlib, "pbkdf2_hmac", counting)

    totals = {}
    for name, email in (("unknown", "neutral-work-unknown@example.com"), ("current", current.email), ("legacy", legacy.email)):
        work.clear()
        _flush()
        with pytest.raises(HTTPException) as exc:
            _login(db, email, "falsches Passwort")
        assert exc.value.status_code == 401, name
        totals[name] = sum(work)
    assert totals["unknown"] == totals["current"] == totals["legacy"] == PASSWORD_ITERATIONS


def test_verify_password_always_does_at_least_the_current_work(monkeypatch):
    work: list[int] = []
    real = hashlib.pbkdf2_hmac

    def counting(name, password, salt_value, iterations, *args):
        work.append(iterations)
        return real(name, password, salt_value, iterations, *args)

    monkeypatch.setattr(security_module.hashlib, "pbkdf2_hmac", counting)
    import base64

    salt = b"fedcba9876543210"
    legacy = "pbkdf2_sha256$390000${}${}".format(
        base64.b64encode(salt).decode(), base64.b64encode(real("sha256", b"pw", salt, 390000)).decode()
    )
    for stored in (DUMMY_PASSWORD_HASH, legacy, "", "kaputt", "md5$1$x$y", "pbkdf2_sha256$abc$x$y", "pbkdf2_sha256$0$AAAA$AAAA"):
        work.clear()
        verify_password("falsch", stored)
        assert sum(work) >= PASSWORD_ITERATIONS, stored
    work.clear()
    assert verify_password("pw", legacy) is True  # Alt-Hashes funktionieren weiter
    assert sum(work) == PASSWORD_ITERATIONS


def test_dummy_hash_matches_no_published_password():
    assert verify_password("hocx-dummy-password-for-timing-only", DUMMY_PASSWORD_HASH) is False
    assert DUMMY_PASSWORD_HASH.startswith("pbkdf2_sha256$")


def test_account_without_own_hash_never_logs_in_even_if_the_check_passed(db, monkeypatch):
    """Ein Konto mit leerem Hash prüft gegen den Dummy-Hash; auch ein (hypothetischer) Treffer
    darf nie anmelden."""
    from fastapi import HTTPException

    from app.services import auth_service
    from tests.test_auth_hardening import _login

    user = make_app_user(db, email="neutral-empty-hash@example.com", tenant_id=make_tenant(db).id)
    user.password_hash = ""
    db.flush()
    monkeypatch.setattr(auth_service, "verify_password", lambda *_args: True)
    with pytest.raises(HTTPException) as exc:
        _login(db, user.email, "irgendwas")
    assert exc.value.status_code == 401 and exc.value.detail["code"] == "invalid_credentials"


def test_admin_login_failures_look_identical_for_known_and_unknown_addresses(db, client_factory):
    from app.models import PlatformAdmin

    admin = PlatformAdmin(email=f"neutral-admin-{secrets.token_hex(4)}@example.com", password_hash=hash_password(PASSWORD), display_name="Neutral Admin", is_active=True)
    inactive = PlatformAdmin(email=f"neutral-admin-off-{secrets.token_hex(4)}@example.com", password_hash=hash_password(PASSWORD), display_name="Neutral Admin Off", is_active=False)
    db.add_all([admin, inactive])
    db.flush()
    shapes = {}
    for name, (email, password) in {
        "unknown": (f"neutral-admin-none-{secrets.token_hex(4)}@example.com", PASSWORD),
        "wrong_password": (admin.email, "ganz falsch"),
        "inactive_correct_password": (inactive.email, PASSWORD),
    }.items():
        shapes[name] = _shape(client_factory().post("/api/admin/auth/login", json={"email": email, "password": password}))
    expected = shapes.pop("unknown")
    assert expected[0] == 401
    for name, shape in shapes.items():
        assert shape == expected, name


# ── Passwort vergessen ──────────────────────────────────────────────────


def test_password_reset_request_answers_identically(db, client_factory, monkeypatch):
    from app.api.routes import auth as auth_route

    cases = _login_cases(db)
    monkeypatch.setattr(auth_route, "_issue_password_reset", lambda _email: None)
    for sending in (False, True):
        monkeypatch.setattr(auth_route, "_email_sending_enabled", lambda _db, value=sending: value)
        _flush()
        for name, (email, _pw) in cases.items():
            response = client_factory().post("/api/auth/password-reset/request", json={"email": email})
            assert _shape(response) == (202, {"status": "accepted"}, None, None), (sending, name)


# ── Konto-Links ─────────────────────────────────────────────────────────


def test_account_link_preview_and_complete_do_not_distinguish_unknown_and_used_links(db, client_factory):
    from app.notifications import account

    user = make_app_user(db, email="neutral-link@example.com", tenant_id=make_tenant(db).id)
    row = account._issue(db, user, "password_reset", created_by_user_id=None)
    token = secrets.token_urlsafe(32)
    row.token_hash = account.hash_token(token)
    row.expires_at = account._now() + timedelta(minutes=30)
    row.used_at = account._now()
    db.flush()

    for path, body in (
        ("/api/auth/account-link/preview", {}),
        ("/api/auth/account-link/complete", {"password": "Ein sehr langes neues Passwort 42!"}),
    ):
        unknown = _shape(client_factory().post(path, json={"token": secrets.token_urlsafe(32), **body}))
        used = _shape(client_factory().post(path, json={"token": token, **body}))
        assert unknown == used
        assert unknown[1]["detail"]["code"] == "link_invalid"


# ── Zweiter Faktor / Passkey ────────────────────────────────────────────


@pytest.mark.parametrize("path", ["/api/auth/mfa/passkeys/assertion/start", "/api/auth/mfa/totp/setup/start", "/api/auth/mfa/passkeys/setup/start"])
def test_factor_start_needs_a_login_ticket_not_an_address(db, client_factory, path):
    """Passkey-/Faktor-Optionen gibt es nur gegen ein Login-Ticket (nach korrektem Passwort);
    eine Adresse im Body wird nicht ausgewertet - unbekannte Tickets ergeben überall dasselbe."""
    first = _shape(client_factory().post(path, json={"ticket": secrets.token_urlsafe(24)}))
    second = _shape(client_factory().post(path, json={"ticket": secrets.token_urlsafe(24), "email": "neutral-known@example.com"}))
    assert first == second
    assert first[0] in (400, 401)
