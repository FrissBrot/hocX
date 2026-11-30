"""Kurzlebiger Download-Handle für das Apple-Konfigurationsprofil (Hotfix 1.9.1).

Warum: Safari auf iPhone/iPad (vor allem die Safari-Ansicht nach dem Kamera-Scan) lädt eine
Datei aus einer POST-Antwort mit ``Content-Disposition: attachment`` per erneutem GET auf dieselbe
URL nach - die POST-Route antwortete darauf mit 405 ``{"detail":"Method Not Allowed"}``. Deshalb
löst der POST nur noch das Einmal-Ticket ein, legt das fertige Profil hier ab und leitet per 303 auf
eine GET-URL um (Post/Redirect/Get), die das Profil wenige Male innerhalb kurzer Zeit ausliefert.

Sicherheit (SECURITY-RULES 3.2, Geheimnis in URL): die Download-ID ist nicht das Ticket, sondern ein
separates, zufälliges Handle (256 Bit), das erst nach dem Einlösen entsteht, nur ``TTL_SECONDS``
lebt und höchstens ``MAX_FETCHES``-mal abrufbar ist. Es steht nie in einer Seite, einem QR-Code oder
im Verlauf (die 303-Antwort wird sofort verfolgt, ein Download ersetzt die Seite nicht). Uvicorn läuft
mit ``--no-access-log``, Traefik ohne Access-Log (Betriebsvoraussetzung wie bei den Kalender-Abo-
und Freigabe-Links: wer es aktiviert, verwirft ``RequestPath`` oder filtert ``/api/public/``), und
``error_log.redact_path`` ersetzt die ID im Fehlerprotokoll. Redis hält nur den Fernet-verschlüsselten Inhalt (das Profil enthält das
Gerätepasswort) unter dem SHA-256 der ID, nie den Klartext oder die ID selbst."""
from __future__ import annotations

import base64
import binascii
import hashlib
import secrets

from cryptography.fernet import InvalidToken

from app.core.redis_client import get_redis_sync
from app.core.secret_crypto import _fernet, encrypt_secret

TTL_SECONDS = 120
# iOS fragt eine Datei manchmal doppelt an (Vorschau + Installation); mehr braucht es nicht
MAX_FETCHES = 3
ID_MAX_LEN = 128
_KEY_PREFIX = "caldav-profile-dl:"

# Atomar: Inhalt lesen, Abrufe zählen, nach dem letzten erlaubten Abruf löschen
_FETCH_LUA = """
local v = redis.call('HGET', KEYS[1], 'p')
if not v then return false end
local n = redis.call('HINCRBY', KEYS[1], 'n', 1)
if n >= tonumber(ARGV[1]) then redis.call('DEL', KEYS[1]) end
if n > tonumber(ARGV[1]) then return false end
return v
"""


def _key(download_id: str) -> str:
    return _KEY_PREFIX + hashlib.sha256(download_id.encode()).hexdigest()


def store(data: bytes) -> str:
    """Legt das Profil verschlüsselt ab und gibt die Download-ID zurück. Wirft bei Redis-Fehlern."""
    download_id = secrets.token_urlsafe(32)
    sealed = encrypt_secret(base64.b64encode(data).decode("ascii"))
    client = get_redis_sync()
    pipe = client.pipeline(transaction=True)
    pipe.hset(_key(download_id), mapping={"p": sealed, "n": 0})
    pipe.expire(_key(download_id), TTL_SECONDS)
    pipe.execute()
    return download_id


def fetch(download_id: str) -> bytes | None:
    """Profil zur ID oder None (unbekannt, abgelaufen, zu oft abgerufen - kein Unterschied)."""
    if not download_id or len(download_id) > ID_MAX_LEN:
        return None
    sealed = get_redis_sync().eval(_FETCH_LUA, 1, _key(download_id), MAX_FETCHES)
    if not sealed:
        return None
    # Streng entschlüsseln (decrypt_secret fiele still auf die Eingabe zurück, z. B. nach einem
    # Schlüsselwechsel innerhalb der TTL): lieber «abgelaufen» als eine kaputte Datei
    try:
        return base64.b64decode(_fernet().decrypt(sealed.encode()), validate=True)
    except (InvalidToken, binascii.Error, ValueError):
        return None
