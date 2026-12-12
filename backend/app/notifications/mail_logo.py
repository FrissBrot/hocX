"""Vereinslogo im Mailkopf per fester öffentlicher HTTPS-URL (1.15).

Bis 1.14 reiste das Logo als eingebettetes Bild (Content-ID) mit; Gmail zeigte es zusätzlich als
Anhang «noname», und eingebettete Bild-Anhänge verschlechtern die Zustellbarkeit. Seit 1.15 steht
im HTML ``<img src="https://<app>/api/public/mail-logo/<kennung>.png">``, die Initialen bleiben
alt-Text und Rückfall.

Die URL ist für alle Empfänger und alle Mails derselben Organisation gleich (kein Tracking: kein
Empfänger, keine Mail-ID, keine Query-Parameter) und liefert nur das Logo, neu gerendert wie in der
Kundenleiste der Website (``website_customer_logo_service.rendered_logo``: kleines PNG, keine
Fremdinhalte). Die Kennung ist ein HMAC über ``public_id`` und Speicherschlüssel des Logos mit
eigenem Zweck-Label: nicht erratbar, verrät weder IDs noch Pfade, ist nicht mit der Kennung der
Website austauschbar und wechselt mit jedem neuen Logo (Cache-Buster).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import threading
import time
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import Tenant
from app.services import website_customer_logo_service
from app.services.website_customer_logo_service import RenderedLogo

MAIL_LOGO_PATH = "/api/public/mail-logo"
# 16 Byte HMAC, base64url ohne Padding = 22 Zeichen (wie die Website-Kennung)
MAIL_LOGO_KEY_PATTERN = r"^[A-Za-z0-9_-]{22}$"
_KEY_LABEL = b"hocx mail logo v1"


@lru_cache(maxsize=4)
def _secret(auth_secret: str) -> bytes:
    return hmac.new(auth_secret.encode(), _KEY_LABEL, hashlib.sha256).digest()


def _key_for(public_id, profile_image_path: str | None) -> str | None:
    if not profile_image_path:
        return None
    message = f"{public_id}\n{profile_image_path}".encode()
    digest = hmac.new(_secret(settings.auth_secret), message, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def mail_logo_key(tenant: Tenant) -> str | None:
    return _key_for(tenant.public_id, tenant.profile_image_path)


def mail_logo_url(tenant: Tenant, base_url: str | None) -> str | None:
    """Absolute HTTPS-URL des Logos oder None (kein Logo, keine bzw. keine HTTPS-Basis-URL - dann
    zeigt die Mail die Initialen; Mailprogramme laden Bilder über http oft gar nicht)."""
    if not base_url or not base_url.lower().startswith("https://"):
        return None
    key = mail_logo_key(tenant)
    return f"{base_url.rstrip('/')}{MAIL_LOGO_PATH}/{key}.png" if key else None


# Kennung -> Mandanten-ID aller Organisationen mit Logo (pro Prozess). Ein Fehlversuch (geratene
# Kennung) kostet so nur einen Wörterbuch-Zugriff; neu aufgebaut wird höchstens alle
# INDEX_TTL_SECONDS (Security-Review 1.15: kein Abgleich über alle Mandanten je Anfrage). Ein neues
# Logo ist darum spätestens nach dieser Frist abrufbar - bis dahin zeigt die Mail die Initialen.
# Jeder Treffer wird gegen den aktuellen Stand geprüft (Logo geändert/entfernt, gesperrt -> 404).
INDEX_TTL_SECONDS = 60.0
_index: dict[str, int] = {}
_index_built_at: float | None = None
_index_lock = threading.Lock()


def _eligible(tenant: Tenant | None) -> bool:
    # Zur Löschung vorgemerkte Organisationen (0810) sind gesperrt: kein Logo mehr ausliefern
    return tenant is not None and bool(tenant.profile_image_path) and tenant.deletion_due_at is None


def clear_cache() -> None:
    global _index, _index_built_at
    with _index_lock:
        _index, _index_built_at = {}, None


def _tenant_id_for(db: Session, key: str) -> int | None:
    global _index, _index_built_at
    with _index_lock:
        tenant_id = _index.get(key)
        fresh = _index_built_at is not None and time.monotonic() - _index_built_at < INDEX_TTL_SECONDS
        if tenant_id is not None or fresh:
            return tenant_id
        # Systemkontext der Route (public:catalog): nur Kennungen, nichts verlässt den Prozess
        rows = db.execute(
            select(Tenant.id, Tenant.public_id, Tenant.profile_image_path)
            .where(Tenant.profile_image_path.is_not(None), Tenant.deletion_due_at.is_(None))
        ).all()
        _index = {
            key_: tenant_id_
            for tenant_id_, public_id, path in rows
            if (key_ := _key_for(public_id, path)) is not None
        }
        _index_built_at = time.monotonic()
        return _index.get(key)


def find_mail_logo(db: Session, key: str) -> RenderedLogo | None:
    """Logo zur Kennung oder None (unbekannt, Logo geändert/entfernt, Organisation gesperrt,
    unlesbar). Die Route antwortet in allen Fällen gleich mit 404 - kein Orakel."""
    tenant_id = _tenant_id_for(db, key)
    if tenant_id is None:
        return None
    tenant = db.get(Tenant, tenant_id)
    candidate_key = mail_logo_key(tenant) if _eligible(tenant) else None
    if candidate_key is None or not hmac.compare_digest(candidate_key, key):
        return None
    result = website_customer_logo_service.rendered_logo(tenant)
    return result[1] if result is not None else None
