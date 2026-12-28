"""Zeiterfassung (1.19 P6, Migration «2010_time_tracking»).

Tätigkeiten mit Grundsatz (``activity_type``), Satz-Historie/Übersteuerung (``activity_rate``), Zeiteinträge
(``time_entry`` mit Rohminuten, gerundeten Minuten + Einheit und Satz als Snapshot), Monatssperre
(``time_period_lock``) und die Rundungseinheit je Mandant (``time_settings``). Schreiben nur über
``services/time_service.py``; der Guard ``hocx_time_entry_guard`` sichert Freigabe, Verrechnung und Sperre
zusätzlich in der Datenbank. Rechenregeln: ``services/time_math.py``.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    SmallInteger,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

TIME_STATUSES = ("draft", "submitted", "approved", "rejected", "billed")
# Änderbar durch die Person (bzw. wer für sie erfasst): Entwurf und Zurückgewiesen
EDITABLE_STATUSES = ("draft", "rejected")


class TimeSettings(Base):
    __tablename__ = "time_settings"

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    rounding_unit: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("15"), default=15)
    # «Text ist Pflicht» (Migration 2440, Brief 76 «Erfassung»): durchgesetzt in time_service
    text_required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Erinnerung Montag 07:00 für die Vorwoche (Job time_week_reminders, Entscheid E9 vom 28.12.2026)
    week_reminder: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class ActivityType(Base):
    __tablename__ = "activity_type"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_activity_type_tenant_id"),
        # Ertragskonto je Tätigkeit (Migration 2450): mandantenscharf, ON DELETE SET NULL nur der Konto-Spalte
        ForeignKeyConstraint(["tenant_id", "income_account_id"], ["ledger_account.tenant_id", "ledger_account.id"],
                             name="fk_activity_type_income_account"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    billable_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    # Grundsatz in Rappen je Stunde (gilt, solange keine Satz-Zeile greift)
    rate_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    # Ertragskonto der Rechnungszeilen dieser Tätigkeit (NULL = Konto der Verrechnung, Migration 2450)
    income_account_id: Mapped[int | None] = mapped_column(BigInteger)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class ActivityRate(Base):
    __tablename__ = "activity_rate"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "activity_type_id"], ["activity_type.tenant_id", "activity_type.id"],
                             name="fk_activity_rate_activity", ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["project.tenant_id", "project.id"], name="fk_activity_rate_project",
                             ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "partner_id"], ["business_partner.tenant_id", "business_partner.id"],
                             name="fk_activity_rate_partner", ondelete="CASCADE"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    activity_type_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Ohne Bezug = neuer Grundsatz ab valid_from; sonst Übersteuerung je Projekt ODER Partner
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    partner_id: Mapped[int | None] = mapped_column(BigInteger)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    rate_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class TimeEntry(Base):
    __tablename__ = "time_entry"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_time_entry_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "person_user_id"], ["app_user.tenant_id", "app_user.id"], name="fk_time_entry_person"),
        ForeignKeyConstraint(["tenant_id", "entered_by"], ["app_user.tenant_id", "app_user.id"], name="fk_time_entry_entered_by"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["project.tenant_id", "project.id"], name="fk_time_entry_project"),
        ForeignKeyConstraint(["tenant_id", "activity_type_id"], ["activity_type.tenant_id", "activity_type.id"],
                             name="fk_time_entry_activity"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    person_user_id: Mapped[int | None] = mapped_column(BigInteger)
    # Namens-Snapshot: bleibt, wenn die Person gelöscht wird (Stundennachweis, Aufbewahrung)
    person_name: Mapped[str] = mapped_column(Text, nullable=False)
    entered_by: Mapped[int | None] = mapped_column(BigInteger)
    project_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    activity_type_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[time | None] = mapped_column(Time)
    end_time: Mapped[time | None] = mapped_column(Time)
    break_minutes: Mapped[int | None] = mapped_column(Integer)
    minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rounding_unit: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rounded_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    billable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    rate_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"), default="draft")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    reject_reason: Mapped[str | None] = mapped_column(Text)
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    corrected_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    correction_reason: Mapped[str | None] = mapped_column(Text)
    # Verrechnet (P8): gesetzt genau im Status billed
    billed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class TimePeriodLock(Base):
    __tablename__ = "time_period_lock"
    __table_args__ = (UniqueConstraint("tenant_id", "month", name="uq_time_period_lock"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    month: Mapped[date] = mapped_column(Date, nullable=False)
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    locked_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
