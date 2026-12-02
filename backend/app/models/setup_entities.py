"""Einrichtungs-Assistent (hocX 1.11, Migration 0510): von Hand gesetzte Schrittstatus und der
persönliche Stand je Konto. Abgeleitete Status (Daten vorhanden) stehen nie hier, sondern werden
bei jedem Lesen aus den Fachtabellen berechnet (services/setup/derive.py)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SetupStepState(Base):
    """Status eines Schritts, den jemand von Hand gesetzt hat. ``user_id`` NULL = Vereinsschritt.
    Keine Zeile = offen (oder aus den Daten erledigt)."""

    __tablename__ = "setup_step_state"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    step_key: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    choice: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    set_by_user_id: Mapped[int | None] = mapped_column(BigInteger)
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class SetupPerson(Base):
    """Persönlicher Stand der Einrichtung je Konto (Willkommen, Karte, Erinnerungen)."""

    __tablename__ = "setup_person"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    welcome_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    wizard_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    card_hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    card_hide_reminder_shown_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminder_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    desktop_link_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
