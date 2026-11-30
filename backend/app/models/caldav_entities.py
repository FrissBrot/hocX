"""Termine und Pendenzen in Kalender-Apps (CalDAV, Migrationen 0350_calendar_tags_caldav, 0475_caldav_events).

Eine Verbindung je Gerät: Sammlungen «Termine» und/oder «Pendenzen», eigener Benutzername, eigenes App-Passwort (nur als
SHA-256-Hash). Geschrieben nur über ``app/services/caldav``."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CalDavConnection(Base):
    __tablename__ = "caldav_connection"
    __table_args__ = (
        CheckConstraint("length(btrim(name)) BETWEEN 1 AND 80", name="ck_caldav_connection_name"),
        CheckConstraint("length(btrim(list_name)) BETWEEN 1 AND 120", name="ck_caldav_connection_list_name"),
        CheckConstraint("todo_scope IN ('mine', 'all')", name="ck_caldav_connection_todo_scope"),
        CheckConstraint("include_events OR include_todos", name="ck_caldav_connection_collections"),
        CheckConstraint("event_list_name IS NULL OR length(btrim(event_list_name)) BETWEEN 1 AND 120", name="ck_caldav_connection_event_list_name"),
        CheckConstraint("jsonb_typeof(event_filter_tags) = 'array' AND jsonb_array_length(event_filter_tags) <= 20", name="ck_caldav_connection_event_filter_tags"),
        Index("idx_caldav_connection_tenant", "tenant_id"),
        Index("idx_caldav_connection_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    # Gerätename («iPhone von Anna») und Name der Liste in der Erinnerungen-App
    name: Mapped[str] = mapped_column(Text, nullable=False)
    list_name: Mapped[str] = mapped_column(Text, nullable=False)
    # Zufälliger Anmeldename (kein Personenbezug), eindeutig über alle Mandanten
    username: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    secret_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    # Gegen app_user.session_revoke_at geprüft (wie calendar_feed.token_created_at)
    secret_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    todo_scope: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'mine'"), default="mine")
    filter_tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    # Abhaken in der App -> in hocX erledigt. Standard aus (Entscheid User).
    allow_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Letzter Stand für sync-collection (RFC 6578): {"token": str, "members": {uid: etag}}
    sync_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # 1.10 (Migration 0475): Sammlung «Termine» (VEVENT, nur lesend) neben «Pendenzen».
    # Mindestens eine von beiden; Bestandsgeräte: nur Pendenzen.
    include_events: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    include_todos: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    event_list_name: Mapped[str | None] = mapped_column(Text)
    event_filter_tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    include_holidays: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    event_sync_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    last_accessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Grobe Client-Familie für «Verbindung erkannt» (apple/davx5/thunderbird/other), kein User-Agent
    last_client: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class CalDavProfileTicket(Base):
    """Einmaliger Download des Apple-Konfigurationsprofils (10 min). Das Passwort liegt nur bis
    zum Abruf verschlüsselt hier; der Abruf löscht die Zeile."""

    __tablename__ = "caldav_profile_ticket"
    __table_args__ = (
        Index("idx_caldav_profile_ticket_connection", "connection_id"),
        Index("idx_caldav_profile_ticket_tenant", "tenant_id"),
        Index("idx_caldav_profile_ticket_expires", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    connection_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("caldav_connection.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
