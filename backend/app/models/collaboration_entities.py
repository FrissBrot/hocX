"""Live-Abgleich der Protokolle (Collaboration 1.7, Migrationen 0283/0284).

protocol_revision: Zähler je Protokoll, +1 je bestätigter Änderung (services/collab_events.py und
zurückgestellte Trigger). protocol_change_log: wer hat wann welchen Block geändert (ohne Inhalte),
Aufbewahrung 365 Tage. Beide mit tenant_id + RLS.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Text, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator, String

from app.db.base import Base


class _Xid8(TypeDecorator):
    """xid8 (Transaktions-ID der letzten Erhöhung); nur von SQL geschrieben."""

    impl = String
    cache_ok = True


class ProtocolRevision(Base):
    __tablename__ = "protocol_revision"

    protocol_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    last_xact: Mapped[str | None] = mapped_column(_Xid8)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ProtocolChangeLog(Base):
    __tablename__ = "protocol_change_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    protocol_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    protocol_element_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol_element.id", ondelete="SET NULL"))
    protocol_element_block_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol_element_block.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ProtocolWriter(Base):
    """Wer ein Protokoll angelegt oder inhaltlich geändert hat (Entscheid E2, Migration 1060): Grundlage
    des Vier-Augen-Prinzips. Geschrieben von collab_events (im Commit der Änderung) und beim Anlegen."""

    __tablename__ = "protocol_writer"

    protocol_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    first_written_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
