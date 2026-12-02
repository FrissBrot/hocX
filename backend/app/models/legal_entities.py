"""Rechtliches: Auftragsbearbeitungsvertrag (Migration 0331_dpa_versions: Versionen der Plattform, Annahmen
je Verein) und Liste der Unterauftragsbearbeiter (Migration 0332_subprocessors, Plattform)."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Identity, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID as PG_UUID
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
    # «Was ist neu?» (Migration 0432): kurze Änderungsübersicht, Teil des veröffentlichten Stands
    change_summary: Mapped[str | None] = mapped_column(Text)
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


class SubprocessorNoticeRecord(Base):
    """Eine Mitteilung des Betreibers an die Vereine zur Liste der Unterauftragsbearbeiter
    (Migration 0545): Momentaufnahme der Liste beim Versand und Änderungen seit der vorherigen
    Mitteilung. Plattformdaten ohne Mandantenbezug; nur services/subprocessor_service.py schreibt."""

    __tablename__ = "subprocessor_notice"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    sent_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    effective_date: Mapped[date | None] = mapped_column(Date)
    message: Mapped[str | None] = mapped_column(Text)
    # snapshot | timestamps | initial (siehe Migration 0545)
    basis: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    changes: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))


class LegalNoticeAck(Base):
    """Kenntnisnahme einer Mitteilung des Betreibers durch ein Konto (Migration 0430): das einmalige
    Popup zur geänderten Liste der Unterauftragsbearbeiter erscheint danach nicht mehr."""

    __tablename__ = "legal_notice_ack"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", "kind", "notice_ref", name="uq_legal_notice_ack"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    # ID der notification-Zeile (ohne Fremdschlüssel: Benachrichtigungen werden nach 90 Tagen gelöscht)
    notice_ref: Mapped[int] = mapped_column(BigInteger, nullable=False)
    acknowledged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class PrivacyBreach(Base):
    """Eintrag im Verzeichnis der Datenschutzverletzungen (Migration 0431). Plattformdaten ohne
    Personendaten der Betroffenen; Schreiben nur über services/privacy_breach_service.py."""

    __tablename__ = "privacy_breach"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    reference: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'suspected'"))
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occurred_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    occurred_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detection_source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'other'"))
    detection_note: Mapped[str | None] = mapped_column(Text)
    nature: Mapped[str | None] = mapped_column(Text)
    breach_types: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    operator_role: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'processor'"))
    data_categories: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    sensitive_data: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'unknown'"))
    persons_estimate: Mapped[int | None] = mapped_column(Integer)
    records_estimate: Mapped[int | None] = mapped_column(Integer)
    cause: Mapped[str | None] = mapped_column(Text)
    risk_level: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'unknown'"))
    risk_assessment: Mapped[str | None] = mapped_column(Text)
    immediate_measures: Mapped[str | None] = mapped_column(Text)
    preventive_measures: Mapped[str | None] = mapped_column(Text)
    authority_status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"))
    authority_name: Mapped[str | None] = mapped_column(Text)
    authority_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    authority_note: Mapped[str | None] = mapped_column(Text)
    subjects_status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"))
    subjects_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    subjects_note: Mapped[str | None] = mapped_column(Text)
    evidence_ref: Mapped[str | None] = mapped_column(Text)
    responsible: Mapped[str | None] = mapped_column(Text)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class PrivacyBreachTenant(Base):
    """Betroffener Verein eines Eintrags. tenant_id fällt mit dem Verein weg, der Name bleibt."""

    __tablename__ = "privacy_breach_tenant"
    __table_args__ = (UniqueConstraint("breach_id", "tenant_id", name="uq_privacy_breach_tenant"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    breach_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("privacy_breach.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="SET NULL"))
    tenant_name: Mapped[str] = mapped_column(Text, nullable=False)
    persons_estimate: Mapped[int | None] = mapped_column(Integer)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notified_recipients: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
