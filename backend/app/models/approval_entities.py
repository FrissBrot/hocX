"""Anfrage mit Entscheid (1.20 K12 FU2, Migration 3090_approval_request, ``services/approval_service.py``).

``approval_request`` = eine Anfrage je Gegenstand eines Fachmoduls (Art, ID, Fassung, Hash) mit Status und Entscheid;
``approval_request_entry`` = Verlauf (nur anfügen). Übergänge und Vier-Augen erzwingt zusätzlich der Trigger
``hocx_approval_request_guard``. Schreiben nur über ``approval_service``.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

STATUSES = ("open", "approved", "rejected", "changes_requested", "withdrawn")
FINAL_STATUSES = ("approved", "rejected", "withdrawn")


class ApprovalRequest(Base):
    __tablename__ = "approval_request"
    __table_args__ = (UniqueConstraint("tenant_id", "kind", "subject_type", "subject_id", name="uq_approval_request_subject"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    subject_type: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    subject_hash: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    amount_rappen: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"), default="CHF")
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Kopie der anfragenden Person ohne Fremdschlüssel (bleibt nach dem Löschen des Kontos, trägt Vier-Augen)
    requester_user_id: Mapped[int | None] = mapped_column(BigInteger)
    # wer die aktuelle Fassung eingereicht hat (immer die anfragende Person, Trigger)
    submitted_by: Mapped[int | None] = mapped_column(BigInteger)
    # wer zusätzlich nie entscheiden darf: Aussteller eines Auslagen-Links (kennt das Token, FU5 Security-Review Fund 1)
    excluded_decider_id: Mapped[int | None] = mapped_column(BigInteger)
    requester_label: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"), default="open")
    reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminder_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class ApprovalRequestEntry(Base):
    __tablename__ = "approval_request_entry"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    request_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("approval_request.id", ondelete="CASCADE"), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
