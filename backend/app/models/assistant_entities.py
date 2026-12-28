"""KI-Assistent A1 (Hilfe, Migration 1170_assistant_a1).

Schreiben nur über ``app/assistant``. ``assistant_question`` enthält nie Inhalte (kein Fragetext,
keine Antwort, keine Suchbegriffe), nur Zahlen, Bereich, Pfad und Ergebnis."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, SmallInteger, Text,
    UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AssistantPlatform(Base):
    """Eine Zeile (Plattformdaten): Verfügbarkeit, Notschalter, Grenzen, Modelltabelle. Standard aus."""

    __tablename__ = "assistant_platform"
    __table_args__ = (
        CheckConstraint("id", name="ck_assistant_platform_single"),
        CheckConstraint("availability IN ('none', 'pilot', 'all')", name="ck_assistant_platform_availability"),
        CheckConstraint("user_per_minute BETWEEN 1 AND 60", name="ck_assistant_platform_user_per_minute"),
        CheckConstraint("max_question_chars BETWEEN 200 AND 4000", name="ck_assistant_platform_max_chars"),
        CheckConstraint("jsonb_typeof(models) = 'object'", name="ck_assistant_platform_models"),
        CheckConstraint("data_availability IN ('none', 'pilot', 'all')", name="ck_assistant_platform_data_availability"),
        CheckConstraint("provider_confirmed_ref IS NULL OR length(provider_confirmed_ref) BETWEEN 1 AND 200",
                        name="ck_assistant_platform_provider_ref"),
        CheckConstraint("data_availability = 'none' OR (provider_confirmed_on IS NOT NULL AND provider_confirmed_ref IS NOT NULL)",
                        name="ck_assistant_platform_data_confirmed"),
        CheckConstraint("history_max_days IN (0, 7, 30)", name="ck_assistant_platform_history_max_days"),
        CheckConstraint("import_ai_availability IN ('none', 'pilot', 'all')", name="ck_assistant_platform_import_ai_availability"),
        CheckConstraint("import_ai_availability = 'none' OR (provider_confirmed_on IS NOT NULL AND provider_confirmed_ref IS NOT NULL)",
                        name="ck_assistant_platform_import_ai_confirmed"),
        Index("idx_assistant_platform_updated_by", "updated_by_admin_id"),
    )

    id: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default=text("true"))
    availability: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"), default="none")
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    user_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("6"), default=6)
    max_question_chars: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("2000"), default=2000)
    models: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    # B1 (1600): Monatsbudget in Franken Einkauf (NULL = keines), Tageslimit je Person für Hilfe-Fragen
    # bei leerem Kontingent, Grund des Notschalters und Monat einer Budget-Pause
    monthly_budget_chf: Mapped[int | None] = mapped_column(Integer)
    help_per_day: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("20"), default=20)
    paused_reason: Mapped[str | None] = mapped_column(Text)
    paused_month: Mapped[date | None] = mapped_column(Date)
    # A2 (1620): Datenfragen (zweite Verfügbarkeit, Standard niemand) - nur mit schriftlicher
    # Bestätigung des Anbieters (Datum, Referenz) von «niemand» wegstellbar (CHECK)
    data_availability: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"), default="none")
    provider_confirmed_on: Mapped[date | None] = mapped_column(Date)
    provider_confirmed_ref: Mapped[str | None] = mapped_column(Text)
    # Verlauf (1630): Obergrenze der Plattform (0 / 7 / 30 Tage) - Organisationen wählen kürzer, nie länger
    history_max_days: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("30"), default=30)
    # 1.19 I5: KI-Deutung von Importdateien (none/pilot/all, Standard niemand, nur mit Bestätigung des Anbieters)
    import_ai_availability: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"), default="none")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))


class AssistantTenant(Base):
    """Opt-in der Organisation (Standard aus) und Pilot-Kennzeichen (nur Plattform-Administration)."""

    __tablename__ = "assistant_tenant"
    __table_args__ = (
        Index("idx_assistant_tenant_updated_by", "updated_by"),
        CheckConstraint("data_areas <@ ARRAY['protocols', 'todos', 'events', 'files']::text[]", name="ck_assistant_tenant_data_areas"),
        CheckConstraint("NOT data_confidential OR data_enabled", name="ck_assistant_tenant_data_confidential"),
        # Finanzzahlen (1.18) sind vertrauliche Inhalte: nur zusammen mit «vertraulich» (und damit Daten)
        CheckConstraint("NOT data_finance OR data_confidential", name="ck_assistant_tenant_data_finance"),
        CheckConstraint("history_days IN (0, 7, 30)", name="ck_assistant_tenant_history_days"),
        CheckConstraint("NOT import_ai_enabled OR import_enabled", name="ck_assistant_tenant_import_ai"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    pilot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Kostendeckel je Organisation (1605, nur Plattform-Konsole; Wächter-Trigger wie beim Pilot):
    # override = true -> cost_cap_rp gilt (NULL = kein Deckel), sonst der Standard des Abos
    cost_cap_override: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    cost_cap_rp: Mapped[int | None] = mapped_column(Integer)
    # A2 (1620): zweites Opt-in «Fragen zu euren Daten», Bereiche, vertraulich mit Bestätigung je Frage
    data_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    data_areas: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("ARRAY['protocols', 'todos', 'events', 'files']::text[]"),
        default=lambda: ["protocols", "todos", "events", "files"],
    )
    data_confidential: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Finanzzahlen (1.18): Org-Schalter für Fragen zu Finanzzahlen (nur Summen und Anzahlen). Teil von
    # Schritt 3 «vertraulich»; das eigentliche Datenwerkzeug kommt separat (Paket KI-Finanzzahlen).
    data_finance: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Importe über den Assistenten (1.19 I4, Migration 2110): Datei/Text → lokaler Vorschlag, Standard aus
    import_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # 1.19 I5: «Bei Bedarf mit KI deuten» (Standard aus, nur zusammen mit import_enabled)
    import_ai_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Verlauf (1630): 0 = kein Verlauf (Standard), 7 oder 30 Tage; wirksam höchstens die Obergrenze der Plattform
    history_days: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"), default=0)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AssistantHelpDay(Base):
    """Hilfe-Fragen ohne Abbuchung je Person und Tag (1605): atomarer Zähler für das Tageslimit.
    Job ``assistant_credits`` löscht Zeilen nach zwei Tagen."""

    __tablename__ = "assistant_help_day"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE"),
        CheckConstraint("count >= 0", name="ck_assistant_help_day_count"),
        Index("idx_assistant_help_day_day", "day"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)


class AssistantQuestion(Base):
    """Eine Frage ohne Inhalt (Zählung, Statistik, Daumen). 90 Tage (Job assistant_cleanup)."""

    __tablename__ = "assistant_question"
    __table_args__ = (
        CheckConstraint("area ~ '^[a-z][a-z_]{0,31}$'", name="ck_assistant_question_area"),
        CheckConstraint(
            "path IN ('rule', 'help', 'navigation', 'access', 'data', 'greeting', 'off_topic', 'unclear', 'import')",
            name="ck_assistant_question_path",
        ),
        CheckConstraint(
            "outcome IN ('answered', 'no_source', 'refused', 'greeting', 'data_later', 'error', 'data_off', 'data_unfinished', "
            "'cancelled', 'clarify')",
            name="ck_assistant_question_outcome",
        ),
        CheckConstraint("feedback IS NULL OR feedback IN (-1, 1)", name="ck_assistant_question_feedback"),
        CheckConstraint("model IS NULL OR length(model) BETWEEN 1 AND 120", name="ck_assistant_question_model"),
        CheckConstraint("error_code IS NULL OR error_code ~ '^[a-z_]{1,40}$'", name="ck_assistant_question_error"),
        CheckConstraint(
            "tokens_in >= 0 AND tokens_out >= 0 AND credits >= 0 AND duration_ms >= 0", name="ck_assistant_question_counts",
        ),
        CheckConstraint("stage IS NULL OR stage IN ('S', 'M', 'L', 'I')", name="ck_assistant_question_stage"),
        CheckConstraint("tool_calls BETWEEN 0 AND 100", name="ck_assistant_question_tool_calls"),
        CheckConstraint("placeholders IS NULL OR jsonb_typeof(placeholders) = 'object'", name="ck_assistant_question_placeholders"),
        CheckConstraint("topic IS NULL OR topic ~ '^[a-z][a-z_]{0,31}$'", name="ck_assistant_question_topic"),
        Index("idx_assistant_question_tenant_at", "tenant_id", "at"),
        Index("idx_assistant_question_user", "user_id"),
        Index("idx_assistant_question_at", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    area: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'other'"), default="other")
    path: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str | None] = mapped_column(Text)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    credits: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    feedback: Mapped[int | None] = mapped_column(SmallInteger)
    # 1.19 (QW6): fester Grund-Code zu Daumen runter (``service.FEEDBACK_REASONS``), nie Freitext
    feedback_reason: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    # A2 (1620): Stufe, Werkzeugaufrufe, vertraulich bestätigt, gesendete Platzhalter je Typ (nur Zahlen)
    stage: Mapped[str | None] = mapped_column(Text)
    tool_calls: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"), default=0)
    confidential: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    placeholders: Mapped[dict[str, int] | None] = mapped_column(JSONB(none_as_null=True))
    # 1.20 (Q4, Entscheid A11 b): fester Themen-Code je Frage (Gruppe der Einordnung bzw. Pfad), nie Text der Frage
    topic: Mapped[str | None] = mapped_column(Text)


class AssistantUsageMonth(Base):
    """Monatskonto einer Organisation (B1, Migration 1600). Bleibt bestehen (Rechnungsbeleg ohne
    Personenbezug). ``booked``/``reserved`` in Tarif-Einheiten («Fragen»), ``measured`` = gemessene
    Credits aus Tokens × Gewicht (alle Stufen, nur Plattform), ``cost_uchf`` = Einkauf in
    Mikrofranken. Schreiben nur über ``app/assistant/credits.py``."""

    __tablename__ = "assistant_usage_month"

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    month: Mapped[date] = mapped_column(Date, primary_key=True)
    booked: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    reserved: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    measured: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    cost_uchf: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    questions_help: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    questions_data: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    questions_deep: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    questions_free: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    tokens_in: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    tokens_out: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    # Snapshot des in diesem Monat geltenden Kontingents (Abo + gebuchte Pakete, «Fragen»), 1840.
    # NULL = Monat vor Einführung (18.12.): die Anzeige «Letzte Monate» fällt dann auf das aktuelle
    # Kontingent zurück. Ab jetzt schreibt credits.record_usage bei jeder gezählten Frage den Wert.
    quota: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AssistantCreditHold(Base):
    """Reservierung einer Frage (B1): ``reserved`` -> ``settled`` (abgebucht) oder ``released``.
    Übergänge nur aus ``reserved`` - eine Wiederholung bucht nie doppelt."""

    __tablename__ = "assistant_credit_hold"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "month"], ["assistant_usage_month.tenant_id", "assistant_usage_month.month"],
                             ondelete="CASCADE"),
        CheckConstraint("stage IN ('S', 'M', 'L')", name="ck_assistant_credit_hold_stage"),
        CheckConstraint("amount > 0", name="ck_assistant_credit_hold_amount"),
        CheckConstraint("state IN ('reserved', 'settled', 'released')", name="ck_assistant_credit_hold_state"),
        CheckConstraint("(state = 'reserved') = (closed_at IS NULL)", name="ck_assistant_credit_hold_closed"),
        Index("idx_assistant_credit_hold_tenant_month", "tenant_id", "month"),
        Index("idx_assistant_credit_hold_open", "created_at", postgresql_where=text("state = 'reserved'")),
        Index("idx_assistant_credit_hold_closed", "closed_at", postgresql_where=text("state <> 'reserved'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    month: Mapped[date] = mapped_column(Date, nullable=False)
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'reserved'"), default="reserved")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AssistantPlatformMonth(Base):
    """Einkauf aller Organisationen je Monat (Plattformdaten, ohne Mandant) für das Monatsbudget."""

    __tablename__ = "assistant_platform_month"

    month: Mapped[date] = mapped_column(Date, primary_key=True)
    cost_uchf: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    budget_paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AssistantCreditPackage(Base):
    """Paket «Fragen je Monat» (B2, Migration 1640), Plattform-Katalog wie ``storage_package``."""

    __tablename__ = "assistant_credit_package"
    __table_args__ = (
        CheckConstraint("code ~ '^[a-z0-9][a-z0-9_-]{0,39}$'", name="ck_assistant_credit_package_code"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="ck_assistant_credit_package_name"),
        CheckConstraint("credits BETWEEN 1 AND 1000000", name="ck_assistant_credit_package_credits"),
        CheckConstraint(
            "(price_monthly_rp IS NULL OR price_monthly_rp BETWEEN 0 AND 100000000) "
            "AND (price_yearly_rp IS NULL OR price_yearly_rp BETWEEN 0 AND 1000000000)",
            name="ck_assistant_credit_package_prices",
        ),
    )

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    price_monthly_rp: Mapped[int | None] = mapped_column(Integer)
    price_yearly_rp: Mapped[int | None] = mapped_column(Integer)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    is_bookable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)


class TenantAssistantCreditPackage(Base):
    """Zuweisung eines Assistent-Pakets an eine Organisation (B2). Nur Plattform-Admin; geht in
    ``credits.quota`` ein (Abo + Summe Paket × Menge)."""

    __tablename__ = "tenant_assistant_credit_package"
    __table_args__ = (
        CheckConstraint("quantity BETWEEN 1 AND 1000", name="ck_tenant_assistant_credit_package_quantity"),
        Index("idx_tenant_assistant_credit_package_tenant", "tenant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    package_code: Mapped[str] = mapped_column(Text, ForeignKey("assistant_credit_package.code", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    added_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))


class AssistantCheck(Base):
    """Täglicher Abgleich mit dem Anbieter (B2): ``consumptions`` (Token-Summe) und ``models``
    (Preis, Beta, Verschwinden). Plattformdaten, nur Zahlen und Modellnamen der Konfiguration."""

    __tablename__ = "assistant_check"
    __table_args__ = (
        CheckConstraint("kind IN ('consumptions', 'models')", name="ck_assistant_check_kind"),
        CheckConstraint("status IN ('ok', 'attention', 'not_configured', 'error', 'format_unknown')", name="ck_assistant_check_status"),
        CheckConstraint("jsonb_typeof(findings) = 'array'", name="ck_assistant_check_findings"),
        CheckConstraint("jsonb_typeof(numbers) = 'object'", name="ck_assistant_check_numbers"),
    )

    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'not_configured'"), default="not_configured")
    findings: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    numbers: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    attention: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))


class AssistantConversation(Base):
    """Verlauf (1630): eine Unterhaltung einer Person. Nur die Person selbst liest sie
    (``app/assistant/history.py`` filtert jede Abfrage auf Mandant UND Person; RLS je Mandant).
    Gelöscht nach Ablauf der Frist der Organisation (Job ``assistant_cleanup``) oder mit der Person."""

    __tablename__ = "assistant_conversation"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_assistant_conversation_public_id"),
        UniqueConstraint("id", "tenant_id", "user_id", name="uq_assistant_conversation_owner"),
        ForeignKeyConstraint(["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE",
                             name="fk_assistant_conversation_user"),
        Index("idx_assistant_conversation_owner", "tenant_id", "user_id", text("last_at DESC")),
        Index("idx_assistant_conversation_last_at", "last_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class AssistantMessage(Base):
    """Verlauf (1630): Frage und Antwort als gezeigter Stand (Text mit wieder eingesetzten Klarwerten,
    Quellen-Chips, Zahlen-Karte), dazu die ausgelieferten Objekte (Bereich, Kennung) und Werkzeugnamen
    für die erneute Prüfung beim Öffnen. Nie: rohe Werkzeugergebnisse, pseudonymisierte Fassungen,
    Suchbegriffe, Bestätigung «vertraulich»."""

    __tablename__ = "assistant_message"
    __table_args__ = (
        ForeignKeyConstraint(["conversation_id", "tenant_id", "user_id"],
                             ["assistant_conversation.id", "assistant_conversation.tenant_id", "assistant_conversation.user_id"],
                             ondelete="CASCADE", name="fk_assistant_message_conversation"),
        ForeignKeyConstraint(["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE",
                             name="fk_assistant_message_user"),
        CheckConstraint("kind ~ '^[a-z_]{1,32}$'", name="ck_assistant_message_kind"),
        CheckConstraint("length(question) BETWEEN 1 AND 4000", name="ck_assistant_message_question"),
        CheckConstraint("jsonb_typeof(answer) = 'object'", name="ck_assistant_message_answer"),
        CheckConstraint("jsonb_typeof(objects) = 'array' AND jsonb_array_length(objects) <= 500", name="ck_assistant_message_objects"),
        CheckConstraint("cardinality(tools) <= 50", name="ck_assistant_message_tools"),
        Index("idx_assistant_message_conversation", "conversation_id", "at"),
        Index("idx_assistant_message_owner", "tenant_id", "user_id"),
        Index("idx_assistant_message_at", "at"),
        Index("idx_assistant_message_question", "question_id", postgresql_where=text("question_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    confidential: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    objects: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    tools: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"), default=list)
    question_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("assistant_question.id", ondelete="SET NULL"))
