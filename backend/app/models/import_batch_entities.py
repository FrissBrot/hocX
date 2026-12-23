"""Import-Stapel (1.19 I1, Migration 2090_event_import_batch).

Ein Eintrag je Importvorgang (heute nur Termine): wer, wann, Herkunft, Anzahl - nie Inhalte. Termine
tragen ``event.import_batch_id``. «Rückgängig» (30 Tage) und Auflistung: ``services/event_import_batch_service.py``.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

IMPORT_BATCH_SOURCES = ("file", "text", "assistant", "image")


class ImportBatch(Base):
    __tablename__ = "import_batch"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_import_batch_tenant_id"),
        CheckConstraint("target IN ('event')", name="ck_import_batch_target"),
        CheckConstraint("source IN ('file', 'text', 'assistant', 'image')", name="ck_import_batch_source"),
        CheckConstraint("created_count >= 0 AND skipped_count >= 0", name="ck_import_batch_counts"),
        Index("idx_import_batch_tenant_created", "tenant_id", text("created_at DESC")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    target: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'event'"), default="event")
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'file'"), default="file")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    undone_count: Mapped[int | None] = mapped_column(Integer)
    kept_count: Mapped[int | None] = mapped_column(Integer)
