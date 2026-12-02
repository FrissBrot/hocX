"""Claude-Zugriff (MCP-Connector, nur lesend, Migration 0338_claude_access).

Schreiben nur über ``app/claude_access`` (Dienste und Policy); Tokens nur als SHA-256-Hash.
Plan: audit-reports/plans/2026-11-28-claude-zugriff-mcp-plan.md, Abschnitt 3."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ClaudeAccessPlatform(Base):
    """Globaler Notschalter (eine Zeile, Plattformdaten). Standard aus."""

    __tablename__ = "claude_access_platform"
    __table_args__ = (CheckConstraint("id", name="ck_claude_access_platform_single"),)

    id: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default=text("true"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))


class ClaudeAccessTenant(Base):
    """Freigabe und Obergrenze eines Vereins. Fehlt die Zeile, gilt alles als aus."""

    __tablename__ = "claude_access_tenant"
    __table_args__ = (
        CheckConstraint("user_mode IN ('only_listed', 'all_allowed')", name="ck_claude_access_tenant_user_mode"),
        CheckConstraint("max_expiry_days BETWEEN 1 AND 365", name="ck_claude_access_tenant_expiry"),
        Index("idx_claude_access_tenant_updated_by", "updated_by"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    area_protocols: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    area_photos: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    area_files: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    area_submissions: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    area_todos: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    area_events: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    allow_photo_originals: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    user_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'only_listed'"), default="only_listed")
    max_expiry_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("365"), default=365)
    force_name_masking: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ClaudeAccessUser(Base):
    """Freischaltung (``allowed``) bzw. Sperre (``blocked``) einer Person. Keine Zeile = Standard."""

    __tablename__ = "claude_access_user"
    __table_args__ = (
        CheckConstraint("state IN ('allowed', 'blocked')", name="ck_claude_access_user_state"),
        Index("idx_claude_access_user_tenant", "tenant_id"),
        Index("idx_claude_access_user_set_by", "set_by"),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    set_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ClaudeConnection(Base):
    __tablename__ = "claude_connection"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'active', 'revoked', 'expired')", name="ck_claude_connection_status"),
        CheckConstraint("length(btrim(name)) BETWEEN 1 AND 80", name="ck_claude_connection_name"),
        CheckConstraint("jsonb_typeof(config) = 'object'", name="ck_claude_connection_config"),
        CheckConstraint(
            "revoke_reason IS NULL OR revoke_reason IN ('user', 'admin', 'client', 'reuse_detected', 'restore')",
            name="ck_claude_connection_revoke_reason",
        ),
        Index("idx_claude_connection_tenant", "tenant_id", "status"),
        Index("idx_claude_connection_user", "user_id", "status"),
        Index("idx_claude_connection_revoked_by", "revoked_by"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # Bis wann die Verbindung in Claude verbunden werden kann (30 min nach dem Vorbereiten)
    pending_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # CIMD-URL des Clients und ihr Host (Anzeige), Resource-URL zum Zeitpunkt der Zustimmung
    client_id: Mapped[str | None] = mapped_column(Text)
    client_host: Mapped[str | None] = mapped_column(Text)
    resource: Mapped[str | None] = mapped_column(Text)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    revoke_reason: Mapped[str | None] = mapped_column(Text)
    # Ende (Widerruf/Ablauf): Grundlage der Aufbewahrung (90 Tage, Job claude_access_cleanup)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ClaudeConnectionToken(Base):
    """Zugriffs- und Refresh-Token einer Verbindung - nur der SHA-256-Hash."""

    __tablename__ = "claude_connection_token"
    __table_args__ = (
        CheckConstraint("kind IN ('access', 'refresh')", name="ck_claude_connection_token_kind"),
        CheckConstraint("length(token_hash) = 64", name="ck_claude_connection_token_hash"),
        Index("idx_claude_connection_token_connection", "connection_id"),
        Index("idx_claude_connection_token_tenant", "tenant_id"),
        Index("idx_claude_connection_token_expires", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    connection_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("claude_connection.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    family_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ClaudeOriginalLink(Base):
    """Download-Link für ein Original (1.11, Migration 0555): kurzlebig, einmalig, an Verbindung
    und Foto gebunden. Nur der SHA-256-Hash des Tokens wird gespeichert.

    Zustand: offen (``used_at`` und ``expired_at`` leer), eingelöst (``used_at``) oder verfallen
    (``expired_at``: abgelaufen ohne Einlösung, Tageslimit zurückgebucht, protokolliert)."""

    __tablename__ = "claude_original_link"
    __table_args__ = (
        CheckConstraint("length(token_hash) = 64", name="ck_claude_original_link_hash"),
        CheckConstraint("used_at IS NULL OR expired_at IS NULL", name="ck_claude_original_link_state"),
        Index("idx_claude_original_link_connection", "connection_id"),
        Index("idx_claude_original_link_tenant", "tenant_id"),
        Index("idx_claude_original_link_file", "stored_file_id"),
        Index("idx_claude_original_link_expires", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    connection_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("claude_connection.id", ondelete="CASCADE"), nullable=False)
    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClaudeAccessLog(Base):
    """Zugriffsprotokoll: keine Inhalte, keine Suchbegriffe, keine IP."""

    __tablename__ = "claude_access_log"
    __table_args__ = (
        CheckConstraint("outcome IN ('ok', 'denied', 'limited', 'error', 'expired')", name="ck_claude_access_log_outcome"),
        CheckConstraint("cardinality(object_ids) <= 50", name="ck_claude_access_log_object_ids"),
        CheckConstraint("length(tool) BETWEEN 1 AND 64", name="ck_claude_access_log_tool"),
        Index("idx_claude_access_log_tenant_at", "tenant_id", "at"),
        Index("idx_claude_access_log_user", "user_id"),
        Index("idx_claude_access_log_at", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    connection_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("claude_connection.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    tool: Mapped[str] = mapped_column(Text, nullable=False)
    area: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    deny_reason: Mapped[str | None] = mapped_column(Text)
    object_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    object_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)), nullable=False, server_default=text("'{}'"), default=list)
    bytes_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
