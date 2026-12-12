"""KI-Assistent A1 (Hilfe, Migration 1110_assistant_a1).

Schreiben nur über ``app/assistant``. ``assistant_question`` enthält nie Inhalte (kein Fragetext,
keine Antwort, keine Suchbegriffe), nur Zahlen, Bereich, Pfad und Ergebnis."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, SmallInteger, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AssistantPlatform(Base):
    """Eine Zeile (Plattformdaten): Verfügbarkeit, Notschalter, Grenzen, Modelltabelle. Standard aus."""

    __tablename__ = "assistant_platform"
    __table_args__ = (
        CheckConstraint("id", name="ck_assistant_platform_single"),
        CheckConstraint("availability IN ('none', 'pilot', 'all')", name="ck_assistant_platform_availability"),
        CheckConstraint("user_per_minute BETWEEN 1 AND 60", name="ck_assistant_platform_user_per_minute"),
        CheckConstraint("max_question_chars BETWEEN 200 AND 4000", name="ck_assistant_platform_max_chars"),
        CheckConstraint("jsonb_typeof(models) = 'object'", name="ck_assistant_platform_models"),
        Index("idx_assistant_platform_updated_by", "updated_by_admin_id"),
    )

    id: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default=text("true"))
    availability: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"), default="none")
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    user_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("6"), default=6)
    max_question_chars: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("2000"), default=2000)
    models: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))


class AssistantTenant(Base):
    """Opt-in der Organisation (Standard aus) und Pilot-Kennzeichen (nur Plattform-Administration)."""

    __tablename__ = "assistant_tenant"
    __table_args__ = (Index("idx_assistant_tenant_updated_by", "updated_by"),)

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    pilot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AssistantQuestion(Base):
    """Eine Frage ohne Inhalt (Zählung, Statistik, Daumen). 90 Tage (Job assistant_cleanup)."""

    __tablename__ = "assistant_question"
    __table_args__ = (
        CheckConstraint("area ~ '^[a-z][a-z_]{0,31}$'", name="ck_assistant_question_area"),
        CheckConstraint(
            "path IN ('rule', 'help', 'navigation', 'access', 'data', 'greeting', 'off_topic', 'unclear')",
            name="ck_assistant_question_path",
        ),
        CheckConstraint(
            "outcome IN ('answered', 'no_source', 'refused', 'greeting', 'data_later', 'error')",
            name="ck_assistant_question_outcome",
        ),
        CheckConstraint("feedback IS NULL OR feedback IN (-1, 1)", name="ck_assistant_question_feedback"),
        CheckConstraint("model IS NULL OR length(model) BETWEEN 1 AND 120", name="ck_assistant_question_model"),
        CheckConstraint("error_code IS NULL OR error_code ~ '^[a-z_]{1,40}$'", name="ck_assistant_question_error"),
        CheckConstraint(
            "tokens_in >= 0 AND tokens_out >= 0 AND credits >= 0 AND duration_ms >= 0", name="ck_assistant_question_counts",
        ),
        Index("idx_assistant_question_tenant_at", "tenant_id", "at"),
        Index("idx_assistant_question_user", "user_id"),
        Index("idx_assistant_question_at", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    area: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'other'"), default="other")
    path: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str | None] = mapped_column(Text)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    credits: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    feedback: Mapped[int | None] = mapped_column(SmallInteger)
    error_code: Mapped[str | None] = mapped_column(Text)
