"""Verrechnung (1.19 P8, Migration «2360_project_billing»).

``project_charge``: Position von Hand am Projekt (Material, Spesen, Pauschale). ``billing_item``: eine Zeile je
verrechneter Leistung (Zeiteintrag oder Position) mit eingefrorener Menge und Satz; je Quelle höchstens eine aktive
Zeile (Teil-Unique). Schreiben nur über ``services/project_billing_service.py``; Guards und zurückgestellte
Invarianten (HX006/HX016) sichern es zusätzlich in der Datenbank. Rechenregeln: ``services/project_billing_math.py``.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, ForeignKeyConstraint, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

CHARGE_KINDS = ("material", "expense", "flat")
CHARGE_UNITS = ("piece", "meter", "kilometer", "hour", "day", "flat")
BILLING_SOURCES = ("time", "charge")


class ProjectCharge(Base):
    __tablename__ = "project_charge"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_project_charge_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["project.tenant_id", "project.id"], name="fk_project_charge_project"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    charge_date: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    quantity_hundredths: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unit: Mapped[str] = mapped_column(Text, nullable=False)
    unit_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    vat_code: Mapped[str | None] = mapped_column(Text)
    billable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    # Gesetzt genau, solange eine aktive Verrechnung besteht (Invariante HX016)
    billed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class BillingItem(Base):
    __tablename__ = "billing_item"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["project.tenant_id", "project.id"], name="fk_billing_item_project"),
        ForeignKeyConstraint(["tenant_id", "time_entry_id"], ["time_entry.tenant_id", "time_entry.id"], name="fk_billing_item_time_entry"),
        ForeignKeyConstraint(["tenant_id", "charge_id"], ["project_charge.tenant_id", "project_charge.id"], name="fk_billing_item_charge"),
        ForeignKeyConstraint(["tenant_id", "activity_type_id"], ["activity_type.tenant_id", "activity_type.id"],
                             name="fk_billing_item_activity"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # NULL erst, wenn die Aufbewahrung die (ausgestellte) Rechnung löscht - die Leistung bleibt verrechnet
    invoice_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice.id", ondelete="SET NULL"))
    project_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_key: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    time_entry_id: Mapped[int | None] = mapped_column(BigInteger)
    charge_id: Mapped[int | None] = mapped_column(BigInteger)
    activity_type_id: Mapped[int | None] = mapped_column(BigInteger)
    minutes: Mapped[int | None] = mapped_column(Integer)
    quantity_hundredths: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unit_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
