"""Security-Audit 2026-11-28, M5/F-03: eigener Datenschlüssel, Rotation, kein stiller Klartext-Rückfall,
Kamera-Kürzel und Admin-Sitzungen getrennt rotierbar."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import subprocess

import pytest
from cryptography.fernet import Fernet

from app.core import admin_security, secret_crypto
from app.core.config import settings
from app.core.data_keys import (
    legacy_camera_serial_key,
    legacy_data_encryption_key,
    valid_camera_serial_key,
    valid_data_encryption_key,
)
from app.services import camera_serial


def _key() -> str:
    return Fernet.generate_key().decode()


@pytest.fixture
def keys(monkeypatch):
    current = _key()
    monkeypatch.setattr(settings, "data_encryption_key", current)
    monkeypatch.setattr(settings, "data_encryption_key_previous", "")
    return current


def test_roundtrip_with_data_key(keys):
    token = secret_crypto.encrypt_secret("geheim")
    assert token != "geheim" and secret_crypto.looks_encrypted(token)
    assert Fernet(keys).decrypt(token.encode()) == b"geheim"
    assert secret_crypto.decrypt_secret(token) == "geheim"


def test_admin_secret_rotation_keeps_data_readable(keys, monkeypatch):
    """Der Kern von F-03: ein neues ADMIN_AUTH_SECRET lässt gespeicherte Werte lesbar."""
    token = secret_crypto.encrypt_secret("smtp-passwort")
    monkeypatch.setattr(settings, "admin_auth_secret", secrets.token_hex(32))
    assert secret_crypto.decrypt_secret(token) == "smtp-passwort"


def test_wrong_key_raises_instead_of_returning_ciphertext(keys, monkeypatch):
    token = secret_crypto.encrypt_secret("totp")
    monkeypatch.setattr(settings, "data_encryption_key", _key())
    with pytest.raises(secret_crypto.SecretDecryptionError):
        secret_crypto.decrypt_secret(token)
    assert not issubclass(secret_crypto.SecretDecryptionError, ValueError)  # wird protokolliert


def test_plaintext_and_empty_values_pass_through(keys):
    assert secret_crypto.decrypt_secret("") == ""
    assert secret_crypto.decrypt_secret("alter-klartext") == "alter-klartext"
    assert secret_crypto.encrypt_secret("") == ""


def test_missing_key_fails_loudly(monkeypatch):
    monkeypatch.setattr(settings, "data_encryption_key", "")
    monkeypatch.setattr(settings, "data_encryption_key_previous", "")
    with pytest.raises(secret_crypto.SecretDecryptionError):
        secret_crypto.encrypt_secret("x")


def test_rotation_reads_old_and_new_and_rekeys(keys, monkeypatch):
    old_token = secret_crypto.encrypt_secret("feed-token")
    new_key = _key()
    monkeypatch.setattr(settings, "data_encryption_key", new_key)
    monkeypatch.setattr(settings, "data_encryption_key_previous", keys)
    assert secret_crypto.decrypt_secret(old_token) == "feed-token"
    assert secret_crypto.needs_rekey(old_token)
    rekeyed = secret_crypto.rekey_secret(old_token)
    assert not secret_crypto.needs_rekey(rekeyed)
    assert Fernet(new_key).decrypt(rekeyed.encode()) == b"feed-token"
    # neue Werte nur mit dem neuen Schlüssel
    assert Fernet(new_key).decrypt(secret_crypto.encrypt_secret("neu").encode()) == b"neu"
    monkeypatch.setattr(settings, "data_encryption_key_previous", "")
    assert secret_crypto.decrypt_secret(rekeyed) == "feed-token"
    with pytest.raises(secret_crypto.SecretDecryptionError):
        secret_crypto.decrypt_secret(old_token)


def test_legacy_key_matches_the_formula_up_to_1_9_0():
    """Bis 1.9.0: base64url(sha256(ADMIN_AUTH_SECRET)) - Werte von damals bleiben lesbar."""
    admin = secrets.token_hex(32)
    old = Fernet(base64.urlsafe_b64encode(hashlib.sha256(admin.encode()).digest())).encrypt(b"x").decode()
    assert Fernet(legacy_data_encryption_key(admin)).decrypt(old.encode()) == b"x"
    assert valid_data_encryption_key(legacy_data_encryption_key(admin))
    assert not valid_data_encryption_key("x" * 44) and not valid_data_encryption_key("")


def test_legacy_keys_match_openssl_derivation_in_env_migrate():
    """scripts/lib/env_migrate.sh rechnet dieselben Werte mit openssl (falls im Image vorhanden)."""
    admin = secrets.token_hex(32)
    try:
        data = subprocess.run(
            ["sh", "-c", 'printf %s "$A" | openssl dgst -sha256 -binary | openssl base64 -A | tr "+/" "-_"'],
            env={"A": admin, "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True,
        ).stdout
        camera = subprocess.run(
            ["sh", "-c", 'printf %s "$A" | openssl dgst -sha256 -mac HMAC -macopt key:hocx-camera-serial-v1 -r | cut -d" " -f1'],
            env={"A": admin, "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        pytest.skip("openssl nicht verfügbar")
    assert data == legacy_data_encryption_key(admin)
    assert camera == legacy_camera_serial_key(admin)


def test_camera_keys_unchanged_by_the_separate_key(monkeypatch):
    """Mit CAMERA_SERIAL_KEY = abgeleiteter PRK ergeben sich dieselben Kürzel wie bis 1.9.0."""
    admin = secrets.token_hex(32)
    prk = legacy_camera_serial_key(admin)
    assert valid_camera_serial_key(prk)
    monkeypatch.setattr(settings, "camera_serial_key", prk)
    old_key = camera_serial._hkdf(admin.encode(), b"tenant:7")
    expected = hmac.new(old_key, "canon\x1feos r6\x1fABC123".encode(), hashlib.sha256).hexdigest()[:16]
    assert camera_serial.serial_key(7, "Canon", "EOS R6", "abc123") == expected
    monkeypatch.setattr(settings, "admin_auth_secret", secrets.token_hex(32))  # Rotation ändert nichts
    assert camera_serial.serial_key(7, "Canon", "EOS R6", "abc123") == expected
    monkeypatch.setattr(settings, "camera_serial_key", "")
    assert camera_serial.serial_key(7, "Canon", "EOS R6", "abc123") is None


def test_admin_session_rotation_accepts_previous_secret(monkeypatch):
    old, new = secrets.token_hex(32), secrets.token_hex(32)
    monkeypatch.setattr(settings, "admin_auth_secret", old)
    monkeypatch.setattr(settings, "admin_auth_secret_previous", "")
    token = admin_security.create_admin_session_token(42)
    monkeypatch.setattr(settings, "admin_auth_secret", new)
    assert admin_security.parse_admin_session_token(token) is None
    monkeypatch.setattr(settings, "admin_auth_secret_previous", old)
    # ausgestellt nach dem Start dieses Prozesses: mit dem alten Wert nicht (geprägt nach der Rotation)
    monkeypatch.setattr(admin_security, "_PROCESS_STARTED_AT", 0)
    assert admin_security.parse_admin_session_token(token) is None
    monkeypatch.setattr(admin_security, "_PROCESS_STARTED_AT", 2**40)
    assert admin_security.parse_admin_session_token(token)["admin_id"] == 42
    fresh = admin_security.create_admin_session_token(43)
    monkeypatch.setattr(settings, "admin_auth_secret_previous", "")
    assert admin_security.parse_admin_session_token(fresh)["admin_id"] == 43  # neue mit dem neuen Wert
    payload, _ = token.split(".", 1)
    forged_sig = base64.urlsafe_b64encode(hmac.new(b"x" * 32, base64.urlsafe_b64decode(payload), hashlib.sha256).digest()).decode()
    assert admin_security.parse_admin_session_token(f"{payload}.{forged_sig}") is None
    assert json.loads(base64.urlsafe_b64decode(payload))["admin_id"] == 42


def _sign(secret: str, claims: dict) -> str:
    payload = json.dumps(claims, separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload).decode() + "." + base64.urlsafe_b64encode(signature).decode()


def test_admin_session_lifetime_is_bounded(monkeypatch):
    """Security-Review 1.9.1: auch ein korrekt signiertes Token gilt nie länger als ADMIN_SESSION_TTL_HOURS."""
    import time

    secret = secrets.token_hex(32)
    monkeypatch.setattr(settings, "admin_auth_secret", secret)
    now = int(time.time())
    ttl = settings.admin_session_ttl_hours * 3600
    assert admin_security.parse_admin_session_token(_sign(secret, {"admin_id": 1, "iat": now, "exp": now + ttl}))
    assert admin_security.parse_admin_session_token(_sign(secret, {"admin_id": 1, "iat": now, "exp": now + ttl * 30})) is None
    assert admin_security.parse_admin_session_token(_sign(secret, {"admin_id": 1, "iat": "x", "exp": now + 60})) is None
