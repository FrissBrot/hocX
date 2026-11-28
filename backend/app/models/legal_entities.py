"""Rechtliches: Auftragsbearbeitungsvertrag (Migration 0331_dpa_versions: Versionen der Plattform, Annahmen
je Verein) und Liste der Unterauftragsbearbeiter (Migration 0332_subprocessors, Plattform)."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Identity, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DpaVersion(Base):
    """Version des AVV. Plattformdaten ohne Mandantenbezug; erst mit published_at für Vereine sichtbar,
    danach unveränderlich (Trigger). Schreiben nur über services/dpa_service.py."""

    __tablename__ = "dpa_version"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    version: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    source_ref: Mapped[str | None] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    created_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class TenantDpaAcceptance(Base):
    """Annahme einer AVV-Version durch einen Verein (Nachweis, unveränderlich). Mandantendaten mit RLS."""

    __tablename__ = "tenant_dpa_acceptance"
    __table_args__ = (UniqueConstraint("tenant_id", "dpa_version_id", name="uq_tenant_dpa_acceptance"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    dpa_version_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dpa_version.id", ondelete="RESTRICT"), nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    # Nur die ID des Kontos (kein Name, keine E-Mail); bei Kontolöschung NULL
    accepted_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    accepted_role: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(Text, nullable=False)


class Subprocessor(Base):
    """Unterauftragsbearbeiter (Plattformdaten, öffentlich lesbar, keine Personendaten).
    Schreiben nur über services/subprocessor_service.py."""

    __tablename__ = "subprocessor"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    country: Mapped[str] = mapped_column(Text, nullable=False)
    data_categories: Mapped[str] = mapped_column(Text, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class SubprocessorListState(Base):
    """Eine Zeile: letzte Änderung der Liste (auch nach einer Löschung) und letzte Information der Vereine."""

    __tablename__ = "subprocessor_list_state"

    id: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default=text("true"))
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Letzte ausdrückliche Information der Vereins-Admins («Vereine informieren»)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notified_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
