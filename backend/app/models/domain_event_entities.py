"""Ereignis-Outbox (1.20 K12 FU1, Migration 3000_domain_event_outbox, ``app/events``).

``domain_event`` = ein Ereignis über eine Fachänderung, geschrieben in derselben Transaktion wie die Änderung
(``events.emit``), unveränderlich. ``domain_event_delivery`` = je Ereignis und registriertem Empfänger eine Zeile
mit Status, Versuchen und Lease; verarbeitet nur der Loop ``domain_event_dispatch`` (``events/dispatch.py``).
Beide mit ``tenant_id`` und RLS ``tenant_isolation``.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

DELIVERY_STATUSES = ("pending", "done", "failed")


class DomainEvent(Base):
    __tablename__ = "domain_event"
    __table_args__ = (
        Index("idx_domain_event_tenant", "tenant_id", "occurred_at"),
        Index("idx_domain_event_resource", "tenant_id", "resource_type", "resource_id"),
        Index("idx_domain_event_occurred", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    event_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    resource_type: Mapped[str] = mapped_column(Text, nullable=False)
    resource_id: Mapped[str] = mapped_column(Text, nullable=False)
    resource_revision: Mapped[int | None] = mapped_column(Integer)
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    correlation_id: Mapped[str | None] = mapped_column(Text)
    causation_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)


class DomainEventDelivery(Base):
    __tablename__ = "domain_event_delivery"
    __table_args__ = (
        UniqueConstraint("event_id", "consumer", name="uq_domain_event_delivery"),
        CheckConstraint("status IN ('pending', 'done', 'failed')", name="ck_domain_event_delivery_status"),
        Index("idx_domain_event_delivery_due", "next_attempt_at", postgresql_where=text("status = 'pending'")),
        Index("idx_domain_event_delivery_tenant", "tenant_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("domain_event.id", ondelete="CASCADE"), nullable=False)
    consumer: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
