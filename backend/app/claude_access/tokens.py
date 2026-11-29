"""Tokens des Claude-Zugriffs: Zufallswerte, gespeichert nur als SHA-256-Hash (Plan 2.2/8).

- Zugriffs-Token: 30 Minuten, an Verbindung und Resource gebunden (über die Verbindung).
- Refresh-Token: rotiert bei jeder Nutzung (OAuth 2.1 für öffentliche Clients); läuft mit der
  Verbindung ab. Wird ein bereits benutztes Refresh-Token erneut vorgelegt, gilt es als gestohlen:
  die ganze Verbindung wird widerrufen (``RefreshReuse``).
- Kein Klartext, keine verschlüsselte Kopie, nie in Logs oder URLs.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.claude_access.constants import ACCESS_TOKEN_MINUTES
from app.models import ClaudeConnection, ClaudeConnectionToken

ACCESS_PREFIX = "hcxa_"
REFRESH_PREFIX = "hcxr_"
# Obergrenze der Länge eines vorgelegten Tokens (vor dem Hashen, gegen übergrosse Header)
MAX_TOKEN_LENGTH = 128


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _new(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    expires_in: int


def issue(db: Session, connection: ClaudeConnection, *, family_id: uuid.UUID | None = None, now: datetime | None = None) -> IssuedTokens:
    """Neues Paar für ``connection`` (in der Transaktion des Aufrufers)."""
    now = now or datetime.now(UTC)
    family_id = family_id or uuid.uuid4()
    access, refresh = _new(ACCESS_PREFIX), _new(REFRESH_PREFIX)
    access_expires = min(now + timedelta(minutes=ACCESS_TOKEN_MINUTES), connection.expires_at)
    db.add_all([
        ClaudeConnectionToken(connection_id=connection.id, tenant_id=connection.tenant_id, kind="access",
                              token_hash=hash_token(access), family_id=family_id, expires_at=access_expires),
        ClaudeConnectionToken(connection_id=connection.id, tenant_id=connection.tenant_id, kind="refresh",
                              token_hash=hash_token(refresh), family_id=family_id, expires_at=connection.expires_at),
    ])
    db.flush()
    return IssuedTokens(access_token=access, refresh_token=refresh, expires_in=max(1, int((access_expires - now).total_seconds())))


def find(db: Session, token: str | None, kind: str) -> ClaudeConnectionToken | None:
    """Token-Zeile zum vorgelegten Wert (nur Präfix und Länge geprüft, sonst gleich behandelt)."""
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return None
    prefix = ACCESS_PREFIX if kind == "access" else REFRESH_PREFIX
    if not token.startswith(prefix):
        return None
    return db.scalar(select(ClaudeConnectionToken).where(ClaudeConnectionToken.token_hash == hash_token(token), ClaudeConnectionToken.kind == kind))


class RefreshReuse(Exception):
    """Ein bereits benutztes Refresh-Token wurde erneut vorgelegt."""

    def __init__(self, connection_id: int) -> None:
        super().__init__("refresh token reuse")
        self.connection_id = connection_id


def consume_refresh(db: Session, row: ClaudeConnectionToken, *, now: datetime | None = None) -> bool:
    """Markiert das Refresh-Token als benutzt - atomar, damit zwei gleichzeitige Refreshes mit
    demselben Token nicht beide gelingen. False = schon benutzt (Wiederverwendung)."""
    now = now or datetime.now(UTC)
    result = db.execute(
        update(ClaudeConnectionToken)
        .where(ClaudeConnectionToken.id == row.id, ClaudeConnectionToken.used_at.is_(None))
        .values(used_at=now)
    )
    return bool(result.rowcount)


def rotate(db: Session, connection: ClaudeConnection, row: ClaudeConnectionToken, *, now: datetime | None = None) -> IssuedTokens:
    """Refresh: altes Paar der Familie ungültig, neues Paar derselben Familie. Die benutzte
    Refresh-Zeile bleibt (mit used_at) stehen, damit eine Wiederverwendung erkannt wird."""
    now = now or datetime.now(UTC)
    if not consume_refresh(db, row, now=now):
        raise RefreshReuse(connection.id)
    db.execute(delete(ClaudeConnectionToken).where(
        ClaudeConnectionToken.connection_id == connection.id, ClaudeConnectionToken.family_id == row.family_id,
        ClaudeConnectionToken.kind == "access",
    ))
    return issue(db, connection, family_id=row.family_id, now=now)


def revoke_all(db: Session, connection_id: int) -> int:
    result = db.execute(delete(ClaudeConnectionToken).where(ClaudeConnectionToken.connection_id == connection_id))
    return int(result.rowcount or 0)
