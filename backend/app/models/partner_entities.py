"""Geschäftspartner (1.19 GP1, Migration 1960).

Ein Objekt mit Rollen (Entscheid F2, 20.12.): ``business_partner`` ist mandantenweit (nicht je Buch) und
trägt über ``business_partner_role`` die Rollen Debitor, Kreditor, Kunde und Lieferant. Ein
Mitglieds-Partner (``member_user_id``) hat keine eigenen Namen/Adressen - sie kommen aus ``app_user`` und
``person_contact`` (ein Adressstamm). Schreiben nur über ``services/business_partner_service.py``.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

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
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

PARTNER_KINDS = ("person", "organization")
PARTNER_ROLES = ("debtor", "creditor", "customer", "supplier")
# Rollen, mit denen ein Partner eine IBAN tragen darf (zurückgestellter Trigger in 1960)
IBAN_ROLES = ("creditor", "supplier")
PARTNER_SOURCES = ("manual", "hitobito", "invoice_history")
PARTNER_LANGUAGES = ("de", "fr", "it", "en")
# Personendaten eines Partners: leer bei Mitglieds-Partnern und nach dem Anonymisieren
OWN_FIELDS = ("name", "first_name", "last_name", "address_extra", "street", "building_number", "postal_code",
              "town", "country", "email", "language")
ADDRESS_FIELDS = ("address_extra", "street", "building_number", "postal_code", "town", "country")


class BusinessPartner(Base):
    __tablename__ = "business_partner"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_business_partner_tenant_id"),
        UniqueConstraint("tenant_id", "number", name="uq_business_partner_number"),
        ForeignKeyConstraint(
            ["tenant_id", "member_user_id"], ["app_user.tenant_id", "app_user.id"],
            name="fk_business_partner_member", ondelete="CASCADE",
        ),
        Index("idx_business_partner_tenant", "tenant_id", "status", "number"),
        CheckConstraint("kind IN ('person', 'organization')", name="ck_business_partner_kind"),
        CheckConstraint("status IN ('active', 'archived')", name="ck_business_partner_status"),
        CheckConstraint("source IN ('manual', 'hitobito', 'invoice_history')", name="ck_business_partner_source"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Vom Trigger hocx_business_partner_number vergeben, wenn leer (fortlaufend je Mandant)
    number: Mapped[int] = mapped_column(Integer, nullable=False, server_default=FetchedValue())
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    member_user_id: Mapped[int | None] = mapped_column(BigInteger)
    name: Mapped[str | None] = mapped_column(Text)
    first_name: Mapped[str | None] = mapped_column(Text)
    last_name: Mapped[str | None] = mapped_column(Text)
    address_extra: Mapped[str | None] = mapped_column(Text)
    street: Mapped[str | None] = mapped_column(Text)
    building_number: Mapped[str | None] = mapped_column(Text)
    postal_code: Mapped[str | None] = mapped_column(Text)
    town: Mapped[str | None] = mapped_column(Text)
    country: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(Text)
    iban: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'manual'"), default="manual")
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'"), default="active")
    # 1.19 M-a (2300): Mahnsperre für alle Rechnungen dieses Partners (Grund Pflicht, bis und mit Datum oder unbefristet)
    reminder_block_reason: Mapped[str | None] = mapped_column(Text)
    reminder_block_until: Mapped[date | None] = mapped_column(Date)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    anonymized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class BusinessPartnerRole(Base):
    __tablename__ = "business_partner_role"
    __table_args__ = (
        PrimaryKeyConstraint("partner_id", "role", name="pk_business_partner_role"),
        ForeignKeyConstraint(
            ["tenant_id", "partner_id"], ["business_partner.tenant_id", "business_partner.id"],
            name="fk_business_partner_role_partner", ondelete="CASCADE",
        ),
        CheckConstraint("role IN ('debtor', 'creditor', 'customer', 'supplier')", name="ck_business_partner_role"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    partner_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class BusinessPartnerExternalLink(Base):
    """Verknüpfung zu einer externen Quelle (hitobito-Person/-Haushalt, GP5)."""

    __tablename__ = "business_partner_external_link"
    __table_args__ = (
        UniqueConstraint("tenant_id", "connection_id", "external_kind", "external_id", name="uq_business_partner_external_link"),
        ForeignKeyConstraint(
            ["tenant_id", "partner_id"], ["business_partner.tenant_id", "business_partner.id"],
            name="fk_business_partner_external_link_partner", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "connection_id"], ["integration_connection.tenant_id", "integration_connection.id"],
            name="fk_business_partner_external_link_connection", ondelete="CASCADE",
        ),
        CheckConstraint("external_kind IN ('person', 'household')", name="ck_business_partner_external_link_kind"),
        CheckConstraint("state IN ('linked', 'missing', 'ignored')", name="ck_business_partner_external_link_state"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    partner_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    connection_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    external_kind: Mapped[str] = mapped_column(Text, nullable=False)
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    last_seen_on: Mapped[date | None] = mapped_column(Date)
    applied_values: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'linked'"), default="linked")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


PAYER_LINK_STATUSES = ("suggested", "confirmed", "rejected", "ended")
PAYER_LINK_SOURCES = ("manual", "hitobito")


class PartnerPayerLink(Base):
    """Zahler-Zuordnung (1.19 GP4, Migration 2020): ``partner_id`` zahlt für das Mitglied
    ``member_user_id`` (z. B. Eltern für ihr Kind). Höchstens ein bestätigter Link je Mitglied; kein Link =
    Selbstzahler. Übergänge und Bestätigungsregel prüft der Trigger ``hocx_partner_payer_link_guard``.
    Schreiben nur über ``services/partner_payer_service.py``."""

    __tablename__ = "partner_payer_link"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "member_user_id"], ["app_user.tenant_id", "app_user.id"],
            name="fk_partner_payer_link_member", ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "partner_id"], ["business_partner.tenant_id", "business_partner.id"],
            name="fk_partner_payer_link_partner", ondelete="CASCADE",
        ),
        Index("uq_partner_payer_link_confirmed", "tenant_id", "member_user_id", unique=True,
              postgresql_where=text("status = 'confirmed'")),
        Index("uq_partner_payer_link_open", "tenant_id", "member_user_id", "partner_id", unique=True,
              postgresql_where=text("status IN ('suggested', 'confirmed')")),
        Index("idx_partner_payer_link_member", "tenant_id", "member_user_id"),
        Index("idx_partner_payer_link_partner", "tenant_id", "partner_id"),
        CheckConstraint("status IN ('suggested', 'confirmed', 'rejected', 'ended')", name="ck_partner_payer_link_status"),
        CheckConstraint("source IN ('manual', 'hitobito')", name="ck_partner_payer_link_source"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    member_user_id: Mapped[int | None] = mapped_column(BigInteger)
    partner_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'suggested'"), default="suggested")
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'manual'"), default="manual")
    valid_from: Mapped[date] = mapped_column(Date, nullable=False, server_default=text("(now() AT TIME ZONE 'Europe/Zurich')::date"))
    valid_to: Mapped[date | None] = mapped_column(Date)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))



class PartnerContact(Base):
    """Ansprechperson eines Geschäftspartners (1.19 P5, Migration 2480): Dritte ohne Konto."""

    __tablename__ = "partner_contact"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "partner_id"], ["business_partner.tenant_id", "business_partner.id"],
                             name="fk_partner_contact_partner", ondelete="CASCADE"),
        Index("idx_partner_contact_partner", "tenant_id", "partner_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    partner_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    first_name: Mapped[str | None] = mapped_column(Text)
    last_name: Mapped[str | None] = mapped_column(Text)
    function: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    note: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    anonymized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class PartnerNote(Base):
    """Verlauf der Kundenakte (1.19 P5, Migration 2480). Geht nie an Assistent/Connector."""

    __tablename__ = "partner_note"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "partner_id"], ["business_partner.tenant_id", "business_partner.id"],
                             name="fk_partner_note_partner", ondelete="CASCADE"),
        Index("idx_partner_note_partner", "tenant_id", "partner_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    partner_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class PartnerSuggestionDismissal(Base):
    """«Nicht mehr vorschlagen» der Übernahme aus Rechnungen (E6 b): nur Hash von Name + PLZ."""

    __tablename__ = "partner_suggestion_dismissal"
    __table_args__ = (PrimaryKeyConstraint("tenant_id", "key_hash", name="pk_partner_suggestion_dismissal"),)

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    key_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
