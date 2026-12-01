"""Schlüssel für gespeicherte Geheimnisse und Kamera-Kürzel (Security-Audit 2026-11-28, M5/F-03).

Bis 1.9.0 hingen beide an ``ADMIN_AUTH_SECRET``, das auch die Admin-Sitzungen signiert: job-worker und
backup-worker brauchten deshalb den Admin-Signaturschlüssel, und eine Rotation hätte TOTP-Faktoren,
SMTP-Passwort, Feeds und Exporte still unbrauchbar gemacht. Seit 1.9.1 gibt es eigene Werte:

- ``DATA_ENCRYPTION_KEY`` (+ ``_PREVIOUS``): Fernet-Schlüssel für ``secret_crypto``.
- ``CAMERA_SERIAL_KEY``: Pseudozufallsschlüssel (HKDF-PRK) der Kamera-Kürzel (``camera_serial``).

Beim Update schreibt ``scripts/lib/env_migrate.sh`` genau die bisher abgeleiteten Werte in die
``.env`` (gleiche Formel wie hier, mit ``openssl``): gespeicherte Werte bleiben ohne Umschlüsselung
lesbar, auch für ein Zurückgehen auf 1.9.0, und Kürzel ändern sich nicht. Aus den Werten lässt sich
``ADMIN_AUTH_SECRET`` nicht zurückrechnen (SHA-256 bzw. HMAC); danach sind beide unabhängig rotierbar.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re

# Salt der Kamera-Kürzel (HKDF-Extract, RFC 5869) - unverändert seit 1.6, sonst ändern sich die Kürzel
CAMERA_SERIAL_SALT = b"hocx-camera-serial-v1"
_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")


def legacy_data_encryption_key(admin_auth_secret: str) -> str:
    """Fernet-Schlüssel, den secret_crypto bis 1.9.0 aus ADMIN_AUTH_SECRET abgeleitet hat."""
    return base64.urlsafe_b64encode(hashlib.sha256(admin_auth_secret.encode()).digest()).decode()


def legacy_camera_serial_key(admin_auth_secret: str) -> str:
    """HKDF-Extract (PRK) über ADMIN_AUTH_SECRET wie camera_serial bis 1.9.0, als Hex."""
    return hmac.new(CAMERA_SERIAL_SALT, admin_auth_secret.encode("utf-8"), hashlib.sha256).hexdigest()


def valid_data_encryption_key(value: str) -> bool:
    try:
        return len(base64.urlsafe_b64decode(value.encode("ascii"))) == 32 and len(value) == 44
    except (binascii.Error, ValueError, UnicodeEncodeError):
        return False


def valid_camera_serial_key(value: str) -> bool:
    return bool(_HEX64.match(value))
