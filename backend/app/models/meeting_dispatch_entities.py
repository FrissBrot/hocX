"""Einladung und Protokoll versenden (1.19, Roadmap D3, Migration 2270_meeting_dispatch).

Schreiben nur über ``services/meeting_dispatch_service.py``; versendet wird über die
Benachrichtigungs-Warteschlange (Arten ``event.invitation``/``protocol.sent``, je Versand eine Gruppe).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MeetingDispatch(Base):
    __tablename__ = "meeting_dispatch"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_meeting_dispatch_public_id"),
        UniqueConstraint("tenant_id", "id", name="uq_meeting_dispatch_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "event_id"], ["event.tenant_id", "event.id"], ondelete="CASCADE", name="fk_meeting_dispatch_event"),
        CheckConstraint(
            "(kind = 'invitation' AND event_id IS NOT NULL) OR (kind = 'protocol' AND protocol_id IS NOT NULL)", name="ck_meeting_dispatch_kind",
        ),
        CheckConstraint("char_length(subject) BETWEEN 1 AND 200", name="ck_meeting_dispatch_subject"),
        CheckConstraint("char_length(body) <= 4000", name="ck_meeting_dispatch_body"),
        CheckConstraint("jsonb_typeof(options) = 'object'", name="ck_meeting_dispatch_options"),
        CheckConstraint("recipient_count >= 0", name="ck_meeting_dispatch_count"),
        Index("idx_meeting_dispatch_event", "tenant_id", "event_id", text("created_at DESC")),
        Index("idx_meeting_dispatch_protocol", "tenant_id", "protocol_id", text("created_at DESC")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    event_id: Mapped[int | None] = mapped_column(BigInteger)
    protocol_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    draft: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    recipient_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)


class MeetingDispatchRecipient(Base):
    __tablename__ = "meeting_dispatch_recipient"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "dispatch_id"], ["meeting_dispatch.tenant_id", "meeting_dispatch.id"], ondelete="CASCADE",
            name="fk_meeting_dispatch_recipient_dispatch",
        ),
        UniqueConstraint("dispatch_id", "participant_id", name="uq_meeting_dispatch_recipient"),
        CheckConstraint("status IN ('queued', 'sent', 'failed', 'skipped')", name="ck_meeting_dispatch_recipient_status"),
        CheckConstraint("reason IS NULL OR char_length(reason) <= 40", name="ck_meeting_dispatch_recipient_reason"),
        Index("idx_meeting_dispatch_recipient_notification", "notification_id", postgresql_where=text("notification_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    dispatch_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    participant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"), default="queued")
    reason: Mapped[str | None] = mapped_column(Text)
    notification_id: Mapped[int | None] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
