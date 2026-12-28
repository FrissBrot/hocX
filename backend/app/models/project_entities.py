"""Projekt-Kern (1.19 P1, Migration «project_core»).

``project_type`` (Projektart, je Mandant; fünf mitgelieferte Arten mit ``system_key``) und ``project``
(Nummer lückenlos je Mandant per Trigger ``hocx_project_number``). Verknüpfungen sind **typisiert**:
eine nullbare Spalte ``project_id`` an Termin, Protokoll, Vorlage, Pendenz, Abgabe, Album und Datei
(Ablage), jeweils mit mandantengleichem Fremdschlüssel (Bau-Prüfung Abschnitt 2.2). Schreiben nur über
``services/project_service.py``.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.entities import ClassificationMixin

PROJECT_STATUSES = ("planned", "active", "paused", "closed", "cancelled")
# Laufend (frei untereinander wechselbar) und beendet (nur über Abschliessen/Abbrechen/Wiederöffnen)
OPEN_STATUSES = ("planned", "active", "paused")
ENDED_STATUSES = ("closed", "cancelled")
# Entscheid 5 (22.12.2026): 1.19 nur «nach Aufwand»; eine Pauschale ist eine Position von Hand (P8)
BILLING_MODES = ("none", "effort")
PROJECT_TERMS = ("event", "project", "order", "mandate")
PROJECT_TABS = ("overview", "todos", "events", "protocols", "files", "photos", "submissions", "time", "finances", "history")
# Mitgelieferte Projektarten (Bau-Prüfung 2.1): Name übersetzt die Oberfläche, solange ``name`` leer ist
SYSTEM_TYPES: tuple[tuple[str, str, bool], ...] = (
    ("camp", "event", False),
    ("event", "event", False),
    ("general", "project", False),
    ("customer_order", "order", True),
    ("internal", "project", False),
)


class ProjectType(Base):
    __tablename__ = "project_type"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_project_type_tenant_id"),
        UniqueConstraint("tenant_id", "system_key", name="uq_project_type_system_key"),
        ForeignKeyConstraint(
            ["tenant_id", "default_circle_id"], ["circle.tenant_id", "circle.id"], name="fk_project_type_circle",
        ),
        CheckConstraint("term IN ('event', 'project', 'order', 'mandate')", name="ck_project_type_term"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    system_key: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    term: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'project'"), default="project")
    tabs: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=lambda: list(PROJECT_TABS))
    time_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    project_required_for_time: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    default_circle_id: Mapped[int | None] = mapped_column(BigInteger)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class Project(Base, ClassificationMixin):
    __tablename__ = "project"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_project_tenant_id"),
        UniqueConstraint("tenant_id", "number", name="uq_project_number"),
        ForeignKeyConstraint(["tenant_id", "project_type_id"], ["project_type.tenant_id", "project_type.id"], name="fk_project_type"),
        ForeignKeyConstraint(["tenant_id", "partner_id"], ["business_partner.tenant_id", "business_partner.id"], name="fk_project_partner"),
        ForeignKeyConstraint(["tenant_id", "leader_user_id"], ["app_user.tenant_id", "app_user.id"], name="fk_project_leader"),
        ForeignKeyConstraint(["tenant_id", "deputy_user_id"], ["app_user.tenant_id", "app_user.id"], name="fk_project_deputy"),
        ForeignKeyConstraint(["tenant_id", "circle_id"], ["circle.tenant_id", "circle.id"], name="fk_project_circle"),
        Index("idx_project_tenant_status", "tenant_id", "status", "number"),
        CheckConstraint("status IN ('planned', 'active', 'paused', 'closed', 'cancelled')", name="ck_project_status"),
        CheckConstraint("billing_mode IN ('none', 'effort')", name="ck_project_billing_mode"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Vom Trigger hocx_project_number vergeben, wenn leer (fortlaufend je Mandant)
    number: Mapped[int] = mapped_column(Integer, nullable=False, server_default=FetchedValue())
    title: Mapped[str] = mapped_column(Text, nullable=False)
    project_type_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'planned'"), default="planned")
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    leader_user_id: Mapped[int | None] = mapped_column(BigInteger)
    deputy_user_id: Mapped[int | None] = mapped_column(BigInteger)
    partner_id: Mapped[int | None] = mapped_column(BigInteger)
    location: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    circle_id: Mapped[int | None] = mapped_column(BigInteger)
    billing_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"), default="none")
    # Einfache Zielwerte (kein Finanzbuchen; das Ist kommt mit P3/P6)
    budget_minutes: Mapped[int | None] = mapped_column(Integer)
    budget_rappen: Mapped[int | None] = mapped_column(BigInteger)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    closed_reason: Mapped[str | None] = mapped_column(Text)
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reopened_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    reopened_reason: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class ProjectNote(Base):
    """Notiz der Projektakte (1.19, Migration 2440, Brief 66 «Verlauf»): Text, Verfasser, Zeitpunkt. Sicht wie das
    Projekt; nicht für den Assistenten (freier Text wie Kundennotizen, Bau-Prüfung 2.6)."""

    __tablename__ = "project_note"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["project.tenant_id", "project.id"], name="fk_project_note_project",
                             ondelete="CASCADE"),
        ForeignKeyConstraint(["tenant_id", "author_user_id"], ["app_user.tenant_id", "app_user.id"], name="fk_project_note_author"),
        CheckConstraint("char_length(body) BETWEEN 1 AND 4000", name="ck_project_note_body"),
        Index("idx_project_note_project", "project_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author_user_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
