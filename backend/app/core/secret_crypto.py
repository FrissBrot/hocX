"""Symmetrische Verschlüsselung kleiner Geheimnisse in der Datenbank (TOTP-Geheimnisse, SMTP-Passwort,
ntfy-/Status-Token, Kalender-Feed-Token, Export-Passwörter, CalDAV-Profil-Tickets).

Schlüssel ist seit 1.9.1 ``DATA_ENCRYPTION_KEY`` (Security-Audit 2026-11-28, M5/F-03), nicht mehr
``ADMIN_AUTH_SECRET``: Worker, die Werte entschlüsseln müssen (job-worker, backup-worker), bekommen
so nicht den Signaturschlüssel der Admin-Sitzungen, und beide lassen sich unabhängig rotieren
(``app/core/data_keys.py``). Rotation: neuer Wert in ``DATA_ENCRYPTION_KEY``, bisheriger in
``DATA_ENCRYPTION_KEY_PREVIOUS``; gelesen wird mit beiden (MultiFernet), geschrieben mit dem neuen,
``python -m app.secret_rotation_cli rekey-data`` schlüsselt den Bestand um (RUNBOOK «Secrets rotieren»).

Kein stiller Rückfall mehr: ein Fernet-Token, das keiner der Schlüssel öffnet, wirft
``SecretDecryptionError`` (bis 1.9.0 kam der Chiffretext zurück und wurde z. B. als SMTP-Passwort
benutzt). Werte, die gar kein Fernet-Token sind (Klartext aus der Zeit vor der Verschlüsselung),
kommen weiterhin unverändert zurück.
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings

# Fernet-Token beginnen mit Version 0x80 und Zeitstempel: Base64 «gAAAAA…»
_FERNET_PREFIX = "gAAAAA"


class SecretDecryptionError(RuntimeError):
    """Gespeichertes Geheimnis passt zu keinem Schlüssel (DATA_ENCRYPTION_KEY[_PREVIOUS] falsch?).

    Bewusst kein ValueError: der gilt als kuratierter Eingabefehler und wird nicht protokolliert."""


def _keys() -> list[Fernet]:
    values = [settings.data_encryption_key.strip(), settings.data_encryption_key_previous.strip()]
    keys = [Fernet(value) for value in values if value]
    if not keys:
        raise SecretDecryptionError(
            "DATA_ENCRYPTION_KEY is not available in this process (secret_crypto); run scripts/deploy.sh"
        )
    return keys


def _multi() -> MultiFernet:
    return MultiFernet(_keys())


def looks_encrypted(value: str | None) -> bool:
    return bool(value) and value.startswith(_FERNET_PREFIX)


def encrypt_secret(plain: str) -> str:
    if not plain:
        return plain
    return _multi().encrypt(plain.encode()).decode()


def decrypt_secret(value: str) -> str:
    """Entschlüsselt einen Wert aus encrypt_secret (aktueller oder bisheriger Schlüssel). Klartext ohne
    Fernet-Form kommt unverändert zurück; ein Token mit falschem Schlüssel wirft SecretDecryptionError."""
    if not value:
        return value
    if not looks_encrypted(value):
        return value
    try:
        return _multi().decrypt(value.encode()).decode()
    except (InvalidToken, ValueError) as exc:
        raise SecretDecryptionError(
            "stored secret cannot be decrypted with DATA_ENCRYPTION_KEY/DATA_ENCRYPTION_KEY_PREVIOUS"
        ) from exc


def needs_rekey(value: str | None) -> bool:
    """True, wenn der Wert verschlüsselt ist, aber nicht mit dem aktuellen Schlüssel."""
    if not looks_encrypted(value):
        return False
    try:
        _keys()[0].decrypt(value.encode())
    except (InvalidToken, ValueError):
        return True
    return False


def rekey_secret(value: str) -> str:
    """Schlüsselt einen Wert auf DATA_ENCRYPTION_KEY um (wirft SecretDecryptionError, wenn kein
    Schlüssel passt). Der Zeitstempel im Token wird dabei beibehalten (MultiFernet.rotate)."""
    try:
        return _multi().rotate(value.encode()).decode()
    except (InvalidToken, ValueError) as exc:
        raise SecretDecryptionError(
            "stored secret cannot be decrypted with DATA_ENCRYPTION_KEY/DATA_ENCRYPTION_KEY_PREVIOUS"
        ) from exc
