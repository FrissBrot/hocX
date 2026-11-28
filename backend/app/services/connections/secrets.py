"""Verschlüsselung gespeicherter Zugänge der externen Quellen (SECURITY-RULES §5.2).

Eigener Schlüssel ``CONNECTIONS_SECRET_KEY`` (nicht CLOUD_IMPORT_TOKEN_KEY: Verbindungen leben
dauerhaft und gehören dem Verein, eigene Rotation). MultiFernet: verschlüsselt wird immer mit dem
aktuellen Schlüssel, entschlüsselt auch mit ``CONNECTIONS_SECRET_KEY_PREVIOUS``. Rotation: neuen
Schlüssel setzen, alten als _PREVIOUS; der Job ``connection_sync`` verschlüsselt jeden Zugang beim
nächsten Lauf neu (``reencrypt_pending``), danach _PREVIOUS leeren (RUNBOOK «Externe Quellen»).

Gespeichert wird ein JSON-Objekt; die Werte (Passwort, Cookies) verlassen diese Schicht nur in
die Anbieter-Adapter, nie in Logs, Fehlertexte, Audit oder API-Antworten.
"""

from __future__ import annotations

import base64
import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings


class SecretKeyMissing(RuntimeError):
    """CONNECTIONS_SECRET_KEY fehlt - «Passwort in hocX merken» ist abgeschaltet."""


class SecretDecryptError(RuntimeError):
    """Mit keinem bekannten Schlüssel lesbar (Schlüssel verloren): neu anmelden."""


def _derive(secret: str) -> Fernet:
    # Ableitung mit eigenem Kontext: derselbe Wert taugt nie als Schlüssel einer anderen Funktion
    digest = hashlib.sha256(b"hocx-connections-secret-v1:" + secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def is_configured() -> bool:
    return bool(settings.connections_secret_key)


def _multi() -> MultiFernet:
    if not settings.connections_secret_key:
        raise SecretKeyMissing("CONNECTIONS_SECRET_KEY fehlt")
    keys = [_derive(settings.connections_secret_key)]
    if settings.connections_secret_key_previous:
        keys.append(_derive(settings.connections_secret_key_previous))
    return MultiFernet(keys)


def encrypt(data: dict[str, str] | None) -> str | None:
    if not data:
        return None
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return _multi().encrypt(payload).decode("ascii")


def decrypt(value: str | None) -> dict[str, str] | None:
    if not value:
        return None
    try:
        data = json.loads(_multi().decrypt(value.encode("ascii")).decode("ascii"))
    except (InvalidToken, ValueError) as exc:
        # Bewusst ohne Wert in der Meldung
        raise SecretDecryptError("Zugang nicht entschlüsselbar") from exc
    if not isinstance(data, dict):
        raise SecretDecryptError("Zugang nicht entschlüsselbar")
    return {str(key): str(item) for key, item in data.items()}


def needs_rotation(value: str | None) -> bool:
    """True, wenn der Wert nur mit dem vorherigen Schlüssel lesbar ist."""
    if not value or not settings.connections_secret_key_previous or not settings.connections_secret_key:
        return False
    try:
        _derive(settings.connections_secret_key).decrypt(value.encode("ascii"))
        return False
    except InvalidToken:
        return True


def rotate(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _multi().rotate(value.encode("ascii")).decode("ascii")
    except (InvalidToken, ValueError) as exc:
        raise SecretDecryptError("Zugang nicht entschlüsselbar") from exc
