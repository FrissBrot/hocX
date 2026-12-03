"""Externe Quellen und Zeitmarker (Migration 0300_connections_time_markers, services/connections).

integration_connection: Verbindung eines Vereins zu einem Anbieter (zuerst eCamp3).
integration_source: ein Teil davon (z. B. ein eCamp-Lager).
time_marker: Zeitraum mit Titel (extern, manuell oder per CSV), Wanduhrzeit wie exif_taken_at.
photo_time_marker_link: Foto → Zeitmarker (0355): die kürzesten passenden (parallele Programme: mehrere), auto, oder genau eine feste (manual).
integration_event_link: Termin ↔ Quelle + externe ID (OpenHolidays, Migration 0360_openholidays).
integration_person_link / integration_conflict: Person ↔ hitobito-Person und offene Entscheidungen (0520_hitobito_people).
Alle mit tenant_id + RLS.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, SmallInteger, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

CONNECTION_PROVIDERS = ("ecamp3", "openholidays", "hitobito")
CONNECTION_STATUSES = ("active", "paused", "needs_reauth", "error", "disabled")
# once: Passwort nur für einen Abruf · stored: Passwort verschlüsselt gemerkt · file: nur Datei-Upload
# none: öffentliche API ohne Zugang (OpenHolidays) · token: Service-Token (hitobito, verschlüsselt)
CONNECTION_AUTH_MODES = ("once", "stored", "file", "none", "token")
MARKER_ORIGINS = ("external", "manual", "csv")
MARKER_KINDS = ("period", "day", "activity", "event", "other")
LINK_STATES = ("auto", "confirmed", "rejected")


class IntegrationConnection(Base):
    __tablename__ = "integration_connection"
    __table_args__ = (
        CheckConstraint("provider IN ('ecamp3', 'openholidays', 'hitobito')", name="ck_integration_connection_provider"),
        UniqueConstraint("tenant_id", "id", name="uq_integration_connection_tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'"), default="active")
    auth_mode: Mapped[str] = mapped_column(Text, nullable=False)
    instance_host: Mapped[str] = mapped_column(Text, nullable=False)
    account_label: Mapped[str | None] = mapped_column(Text)
    # Nur verschlüsselt (CONNECTIONS_SECRET_KEY), nie in Antworten, Logs, Audit oder Exporten
    secret_encrypted: Mapped[str | None] = mapped_column(Text)
    session_encrypted: Mapped[str | None] = mapped_column(Text)
    session_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    sync_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("180"), default=180)
    next_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Einstellung je Anbieter (OpenHolidays: Land, Regionen, Arten, Modus); nie Geheimnisse
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class IntegrationSource(Base):
    __tablename__ = "integration_source"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "connection_id"], ["integration_connection.tenant_id", "integration_connection.id"],
            ondelete="CASCADE", name="fk_integration_source_connection",
        ),
        UniqueConstraint("tenant_id", "connection_id", "external_id", name="uq_integration_source_external"),
        UniqueConstraint("tenant_id", "id", name="uq_integration_source_tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    connection_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'markers'"), default="markers")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    marker_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    content_hash: Mapped[str | None] = mapped_column(Text)
    missing_counts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class TimeMarker(Base):
    __tablename__ = "time_marker"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "source_id"], ["integration_source.tenant_id", "integration_source.id"],
            ondelete="CASCADE", name="fk_time_marker_source",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "parent_id"], ["time_marker.tenant_id", "time_marker.id"],
            ondelete="SET NULL (parent_id)", name="fk_time_marker_parent",
        ),
        CheckConstraint("ends_at > starts_at", name="ck_time_marker_range"),
        UniqueConstraint("tenant_id", "id", name="uq_time_marker_tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    external_id: Mapped[str | None] = mapped_column(Text)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'activity'"), default="activity")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    # Wanduhrzeit im UTC-Feld («floating», wie stored_file.exif_taken_at); tz nennt die gemeinte Zone
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    tz: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'Europe/Zurich'"), default="Europe/Zurich")
    all_day: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    content_hash: Mapped[str | None] = mapped_column(Text)
    external_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class PhotoTimeMarkerLink(Base):
    __tablename__ = "photo_time_marker_link"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "marker_id"], ["time_marker.tenant_id", "time_marker.id"],
            ondelete="CASCADE", name="fk_photo_time_marker_link_marker",
        ),
        # Höchstens eine feste Zuordnung je Foto (0355)
        Index("uq_photo_time_marker_link_manual", "tenant_id", "stored_file_id", unique=True, postgresql_where=text("state = 'manual'")),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="CASCADE"), primary_key=True)
    marker_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'auto'"), default="auto")
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class IntegrationEventLink(Base):
    """Termin ↔ Quelle + externe ID (services/connections/holidays/sync.py).

    ``content_hash``: Stand, den der Abgleich zuletzt in den Termin geschrieben hat; weicht der
    Termin ab, wurde er von Hand geändert (``modified_at``) und wird nie mehr überschrieben.
    ``event_id`` NULL: Termin von Hand gelöscht, wird nicht neu angelegt."""

    __tablename__ = "integration_event_link"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "source_id"], ["integration_source.tenant_id", "integration_source.id"],
            ondelete="CASCADE", name="fk_integration_event_link_source",
        ),
        CheckConstraint("ends_on >= starts_on", name="ck_integration_event_link_range"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    external_id: Mapped[str] = mapped_column(Text, primary_key=True)
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missing_runs: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"), default=0)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


SYNC_RUN_TRIGGERS = ("auto", "manual", "setup", "upload")
SYNC_RUN_OUTCOMES = ("ok", "failed")


class IntegrationSyncRun(Base):
    """Verlauf der Abgleiche einer Verbindung (Migration 0425_integration_sync_run).

    Nur Zeitpunkt, Auslöser, Ergebnis, Zähler und kuratierter Fehlercode - keine Zugangsdaten,
    keine URLs, keine Fehlertexte. Je Verbindung höchstens die letzten 50 (services/connections/history.py)."""

    __tablename__ = "integration_sync_run"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "connection_id"], ["integration_connection.tenant_id", "integration_connection.id"],
            ondelete="CASCADE", name="fk_integration_sync_run_connection",
        ),
        CheckConstraint("trigger IN ('auto', 'manual', 'setup', 'upload')", name="ck_integration_sync_run_trigger"),
        CheckConstraint("outcome IN ('ok', 'failed')", name="ck_integration_sync_run_outcome"),
        CheckConstraint("error_code IS NULL OR length(error_code) <= 64", name="ck_integration_sync_run_error_code"),
        Index("idx_integration_sync_run_connection", "connection_id", "finished_at", "id"),
        Index("idx_integration_sync_run_tenant", "tenant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    connection_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[int | None] = mapped_column(Integer)
    created: Mapped[int | None] = mapped_column(Integer)
    updated: Mapped[int | None] = mapped_column(Integer)
    deleted: Mapped[int | None] = mapped_column(Integer)
    unchanged: Mapped[int | None] = mapped_column(Integer)
    kept: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


PERSON_LINK_STATES = ("linked", "ignored", "pending")
PERSON_LINK_METHODS = ("email", "name", "manual", "created")
CONFLICT_KINDS = ("field", "exit", "return", "email_login", "match")


class IntegrationPersonLink(Base):
    """hitobito-Person ↔ hocX-Person je Verbindung (Migration 0520_hitobito_people,
    services/connections/hitobito/people.py).

    ``applied_values``: zuletzt aus hitobito übernommener Wert je Feld (ISO-Text bzw. None).
    ``overrides``: Felder, die dauerhaft bei hocX bleiben. ``roles_json``: gezählte Rollen nur mit
    Gruppe, Typ, Beginn, Ende. ``pending_values``: Name/E-Mail einer noch nicht zugeordneten Person
    (nur Zustand ``pending``). Wird die Person gelöscht, macht ein Trigger daraus ``ignored`` ohne Werte."""

    __tablename__ = "integration_person_link"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "connection_id"], ["integration_connection.tenant_id", "integration_connection.id"],
            ondelete="CASCADE", name="fk_integration_person_link_connection",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "app_user_id"], ["app_user.tenant_id", "app_user.id"],
            ondelete="SET NULL (app_user_id)", name="fk_integration_person_link_user",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "unlinked_user_id"], ["app_user.tenant_id", "app_user.id"],
            ondelete="SET NULL (unlinked_user_id)", name="fk_integration_person_link_unlinked_user",
        ),
        UniqueConstraint("tenant_id", "connection_id", "external_id", name="uq_integration_person_link_external"),
        UniqueConstraint("tenant_id", "connection_id", "app_user_id", name="uq_integration_person_link_user"),
        UniqueConstraint("tenant_id", "id", name="uq_integration_person_link_tenant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    connection_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    app_user_id: Mapped[int | None] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'linked'"), default="linked")
    match_method: Mapped[str | None] = mapped_column(Text)
    applied_values: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    overrides: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    roles_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    # none_as_null: None wird SQL-NULL (CHECK ck_integration_person_link_pending), nicht JSON null
    pending_values: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # «Verknüpfung aufheben» (1.12, Migration 0640): bisheriges Mitglied eines ignorierten Links,
    # für «wieder verknüpfen»; nur im Zustand ``ignored``
    unlinked_user_id: Mapped[int | None] = mapped_column(BigInteger)
    content_hash: Mapped[str | None] = mapped_column(Text)
    missing_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"), default=0)
    last_seen_on: Mapped[date | None] = mapped_column(Date)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class IntegrationConflict(Base):
    """Offene Entscheidung je Link und Feld (Migration 0520): Feldkonflikt (beide Seiten geändert),
    Austritt/Wiedereintritt einer Person mit Login oder Verwaltungsrecht, abweichende Login-E-Mail,
    unsichere Zuordnung einer neuen hitobito-Person (``match`` mit ``candidate_user_id``)."""

    __tablename__ = "integration_conflict"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "connection_id"], ["integration_connection.tenant_id", "integration_connection.id"],
            ondelete="CASCADE", name="fk_integration_conflict_connection",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "link_id"], ["integration_person_link.tenant_id", "integration_person_link.id"],
            ondelete="CASCADE", name="fk_integration_conflict_link",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "candidate_user_id"], ["app_user.tenant_id", "app_user.id"],
            ondelete="SET NULL (candidate_user_id)", name="fk_integration_conflict_candidate",
        ),
        UniqueConstraint("tenant_id", "link_id", "field", name="uq_integration_conflict_field"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    connection_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    link_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    field: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    hocx_value: Mapped[str | None] = mapped_column(Text)
    external_value: Mapped[str | None] = mapped_column(Text)
    candidate_user_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
