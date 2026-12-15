"""Originaldatei per Download-Link (hocX 1.11, Werkzeug ``photo_get_original_file``).

Claude bekommt Bilder, die es *ansieht*, nur bis ca. 5 MB/8000 px (``photo_get_original`` verkleinert
deshalb). Für Layout und Druck braucht es die Datei unverändert: das Werkzeug gibt statt Bilddaten
einen Link zurück, den Claude (bzw. seine Code-Umgebung) ohne Anmeldung per GET lädt.

Link
- Token ``hcxd_`` + 32 Zufallsbytes (``secrets.token_urlsafe(32)``), gespeichert nur als SHA-256-Hash
  (``claude_original_link``), nie in Logs (uvicorn ohne Access-Log, Traefik ohne Access-Log).
- 10 Minuten gültig, einmalig, an Verbindung und Foto gebunden. Beim Abruf gelten dieselben Prüfungen
  wie bei jedem Werkzeugaufruf (``policy.resolve_connection``: Verbindung aktiv, Konto, Sperren,
  Bereich, Originale-Schalter von Verein und Verbindung, Foto weiterhin freigegeben/Default-Deny,
  Virenscan). Jede Ablehnung ist dieselbe 404 (kein Orakel).
- Das Token steht notgedrungen im Pfad (SECURITY-RULES 3.2: ein Fragment käme nie beim Server an,
  Claude kann keinen Header setzen). Ausgleich: kurzlebig, einmalig, Referrer-Policy no-referrer,
  kein Caching, Rate-Limit je Quelladresse.

Tageslimit: die Ausgabe des Links zählt als Original (und Bild). Läuft ein Link ungenutzt ab, wird
er als «verfallen» protokolliert und das Limit zurückgebucht (beim nächsten Werkzeugaufruf der
Verbindung und stündlich im Aufräumjob).

Inhalt: Pixel unverändert, nichts neu kodiert. Standort, Seriennummer, Kamera und Besitzer werden
wie bei allen Originalen entfernt (Entscheid 9), aber verlustfrei auf Blockebene und gestreamt
(``services/photo_metadata_stream``). Nur JPEG, PNG und WebP; andere Formate (HEIC aus der
Abgabebox, TIFF …) lassen sich nicht verlustfrei bereinigen und werden abgelehnt.
"""
from __future__ import annotations

import logging
import re
import secrets
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.claude_access import access_log, policy
from app.claude_access.policy import NotFound, Principal, ToolDenied
from app.claude_access.tokens import hash_token
from app.core.config import settings
from app.models import ClaudeAccessLog, ClaudeConnection, ClaudeOriginalLink, StoredFile
from app.services.photo_metadata_privacy import MetadataPolicy
from app.services.photo_metadata_stream import STREAMABLE_MIME_TYPES, iter_sanitized

_logger = logging.getLogger("hocx.claude_access")

LINK_PREFIX = "hcxd_"
LINK_MINUTES = 10
LINK_PATH = "/download/"
_TOKEN_PATTERN = re.compile(r"^hcxd_[A-Za-z0-9_-]{43}$")
# Werkzeugnamen im Zugriffsprotokoll (Übersetzungen claudeAccess.log.tools.*)
TOOL_DOWNLOAD = "photo_original_download"
TOOL_EXPIRED = "photo_original_link"
# Entscheid 9: ohne Standort, Seriennummer, Kamera und Besitzer; Aufnahmedatum bleibt
POLICY = MetadataPolicy(location=False, capture_date=True, camera=False)
# Gleichzeitige Downloads je Prozess (Speicher und Verbindungen zum Objektspeicher schonen)
_DOWNLOAD_SLOTS = threading.BoundedSemaphore(4)


def max_bytes() -> int:
    return max(1, settings.claude_original_file_max_mb) * 1024 * 1024


def check_file(stored_file: StoredFile) -> None:
    """Format und Grösse vor dem Ausstellen (und erneut beim Abruf)."""
    if (stored_file.mime_type or "") not in STREAMABLE_MIME_TYPES:
        raise ToolDenied(
            "original_format_unsupported",
            "Für dieses Bildformat gibt es keine unveränderte Originaldatei (nur JPEG, PNG, WebP). Bitte photo_get_original verwenden.",
        )
    if stored_file.file_size_bytes is not None and stored_file.file_size_bytes > max_bytes():
        raise ToolDenied("file_too_large", "Diese Datei ist grösser als die erlaubte Grenze für Originaldateien.")


@dataclass(frozen=True)
class IssuedLink:
    url: str
    expires_at: datetime


def issue(db: Session, principal: Principal, stored_file: StoredFile, *, now: datetime | None = None) -> IssuedLink:
    """Neuer Link (in der Transaktion des Werkzeugaufrufs; das Zugriffsprotokoll committet)."""
    if not isinstance(principal, policy.ConnectionPrincipal):
        # Download-Links hängen an einer Claude-Verbindung; andere Kanäle haben keine Originale
        raise ToolDenied("originals_not_allowed")
    now = now or datetime.now(UTC)
    token = LINK_PREFIX + secrets.token_urlsafe(32)
    expires_at = min(now + timedelta(minutes=LINK_MINUTES), principal.connection.expires_at)
    db.add(ClaudeOriginalLink(tenant_id=principal.tenant_id, connection_id=principal.connection.id, stored_file_id=stored_file.id,
                              token_hash=hash_token(token), expires_at=expires_at))
    db.flush()
    return IssuedLink(url=f"{settings.claude_connector_base_url}{LINK_PATH}{token}", expires_at=expires_at)


def expire_due_for(db: Session, principal) -> int:
    """``expire_due`` für die Verbindung eines Werkzeugaufrufs (nur Kanal connector)."""
    if not isinstance(principal, policy.ConnectionPrincipal):
        raise ToolDenied("originals_not_allowed")
    return expire_due(db, connection_id=principal.connection.id)


def expire_due(db: Session, *, connection_id: int | None = None, now: datetime | None = None) -> int:
    """Abgelaufene, nicht eingelöste Links verfallen lassen: Zustand setzen, protokollieren
    (Ergebnis ``expired``), committen, dann das Tageslimit zurückbuchen. Atomar je Link (UPDATE mit
    Zustandsbedingung): ein gleichzeitiger Abruf oder zweiter Aufräumlauf bucht nie doppelt."""
    from app.claude_access import limits
    from app.core.rate_limit import LimiterUnavailable

    now = now or datetime.now(UTC)
    statement = (
        select(ClaudeOriginalLink.id, ClaudeOriginalLink.connection_id, ClaudeOriginalLink.tenant_id, ClaudeOriginalLink.created_at,
               ClaudeConnection.user_id, StoredFile.public_id)
        .join(ClaudeConnection, ClaudeConnection.id == ClaudeOriginalLink.connection_id)
        .join(StoredFile, StoredFile.id == ClaudeOriginalLink.stored_file_id)
        .where(ClaudeOriginalLink.used_at.is_(None), ClaudeOriginalLink.expired_at.is_(None), ClaudeOriginalLink.expires_at <= now)
        .order_by(ClaudeOriginalLink.id)
        .limit(1000)
    )
    if connection_id is not None:
        statement = statement.where(ClaudeOriginalLink.connection_id == connection_id)
    candidates = {row.id: row for row in db.execute(statement)}
    if not candidates:
        return 0
    expired_ids = set(db.scalars(
        update(ClaudeOriginalLink)
        .where(ClaudeOriginalLink.id.in_(candidates), ClaudeOriginalLink.used_at.is_(None), ClaudeOriginalLink.expired_at.is_(None))
        .values(expired_at=now)
        .returning(ClaudeOriginalLink.id)
    ))
    for link_id in expired_ids:
        row = candidates[link_id]
        db.add(ClaudeAccessLog(tenant_id=row.tenant_id, connection_id=row.connection_id, user_id=row.user_id, tool=TOOL_EXPIRED,
                               area="photos", outcome="expired", object_count=1, object_ids=[row.public_id]))
    db.commit()
    for link_id in expired_ids:
        row = candidates[link_id]
        try:
            limits.refund(row.connection_id, at=row.created_at.timestamp(), images=1, originals=1)
        except LimiterUnavailable:
            # Redis weg: die Rückbuchung fällt aus (die Person verliert höchstens ein Original des Tages)
            _logger.warning("claude-connector: Rückbuchung eines verfallenen Links nicht möglich (Redis)")
    return len(expired_ids)


def purge_old(db: Session, *, now: datetime) -> int:
    """Eingelöste und verfallene Links nach einem Tag löschen (Aufräumjob, committet)."""
    from sqlalchemy import delete

    result = db.execute(delete(ClaudeOriginalLink).where(
        ClaudeOriginalLink.expires_at < now - timedelta(days=1),
        (ClaudeOriginalLink.used_at.is_not(None)) | (ClaudeOriginalLink.expired_at.is_not(None)),
    ))
    db.commit()
    return int(result.rowcount or 0)


# ── Abruf ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Download:
    link_id: int
    connection_id: int
    photo_id: uuid.UUID
    namespace: str
    key: str
    mime: str
    filename: str
    size: int | None


def valid_token_format(token: str) -> bool:
    return bool(_TOKEN_PATTERN.match(token or ""))


def _deny(db: Session, connection: ClaudeConnection, reason: str, photo_id: uuid.UUID | None, started: float) -> None:
    access_log.record(db, connection=connection, tool=TOOL_DOWNLOAD, area="photos", outcome="denied", deny_reason=reason,
                      object_ids=[photo_id] if photo_id else None, duration_ms=int((time.monotonic() - started) * 1000))


def check(db: Session, token: str, *, now: datetime | None = None) -> Download | None:
    """Prüft einen vorgelegten Link vollständig (ohne ihn einzulösen). ``None`` für jeden Grund -
    der Aufrufer antwortet immer gleich (404). Ablehnungen eines bekannten Links stehen im
    Zugriffsprotokoll der Verbindung."""
    from app.claude_access import policy
    from app.claude_access.sources import photos as photo_source
    from app.services.stored_file_location import namespace_for_stored_file

    started = time.monotonic()
    now = now or datetime.now(UTC)
    if not valid_token_format(token):
        return None
    link = db.scalar(select(ClaudeOriginalLink).where(ClaudeOriginalLink.token_hash == hash_token(token)))
    if link is None:
        return None
    connection = db.get(ClaudeConnection, link.connection_id)
    stored_file = db.get(StoredFile, link.stored_file_id)
    if connection is None or stored_file is None or stored_file.tenant_id != link.tenant_id or connection.tenant_id != link.tenant_id:
        return None
    photo_id = stored_file.public_id
    if link.used_at is not None or link.expired_at is not None or link.expires_at <= now:
        _deny(db, connection, "link_used" if link.used_at is not None else "link_expired", photo_id, started)
        return None
    principal = policy.resolve_connection(db, link.connection_id, now=now)
    if principal is None:
        _deny(db, connection, "unauthenticated", photo_id, started)
        return None
    reason = principal.blocked_reason or principal.area_denial("photos")
    if reason is None and not principal.originals_allowed:
        reason = "originals_not_allowed"
    if reason is None:
        try:
            current = photo_source.get_photo(db, principal, photo_id)
            if current.id != link.stored_file_id:
                raise NotFound()
            check_file(current)
        except ToolDenied as exc:
            reason = exc.reason
    if reason is not None:
        _deny(db, principal.connection, reason, photo_id, started)
        return None
    download = Download(link_id=link.id, connection_id=link.connection_id, photo_id=photo_id,
                        namespace=namespace_for_stored_file(db, stored_file), key=stored_file.storage_path,
                        mime=stored_file.mime_type or "application/octet-stream", filename=stored_file.original_name or "foto",
                        size=stored_file.file_size_bytes)
    db.commit()
    return download


def consume(db: Session, download: Download, *, now: datetime | None = None) -> bool:
    """Löst den Link atomar ein und protokolliert den Download (committet). False = schon
    eingelöst/verfallen (gleichzeitiger Abruf)."""
    now = now or datetime.now(UTC)
    result = db.execute(
        update(ClaudeOriginalLink)
        .where(ClaudeOriginalLink.id == download.link_id, ClaudeOriginalLink.used_at.is_(None), ClaudeOriginalLink.expired_at.is_(None),
               ClaudeOriginalLink.expires_at > now)
        .values(used_at=now)
    )
    if not result.rowcount:
        return False
    connection = db.get(ClaudeConnection, download.connection_id)
    access_log.record(db, connection=connection, tool=TOOL_DOWNLOAD, area="photos", outcome="ok", object_ids=[download.photo_id],
                      object_count=1, bytes_out=download.size or 0)
    return True


def _limited(chunks: Iterator[bytes], limit: int) -> Iterator[bytes]:
    total = 0
    for chunk in chunks:
        total += len(chunk)
        if total > limit:
            raise ValueError("Originaldatei grösser als erlaubt")
        yield chunk


def open_stream(download: Download) -> Iterator[bytes]:
    """Bereinigter Strom der Originaldatei (Objektspeicher → Metadaten-Filter). Fehler beim
    Öffnen (fehlt im Speicher, defekt) kommen beim ersten ``next``."""
    from app.core.storage import get_object_store

    store = get_object_store()
    limit = max_bytes()
    return iter_sanitized(lambda: _limited(store.iter_bytes(download.namespace, download.key), limit), download.mime, POLICY)


def acquire_slot() -> bool:
    return _DOWNLOAD_SLOTS.acquire(blocking=False)


def release_slot() -> None:
    _DOWNLOAD_SLOTS.release()
