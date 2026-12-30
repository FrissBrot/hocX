from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Computed,
    Date,
    DateTime,
    FetchedValue,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, ExcludeConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class UpdatedAtMixin:
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class ClassificationMixin:
    """Klassifizierung je Objekt (hocX 1.15, K1, Migration 1020): ``classification`` = gewählte
    Stufe (Standard 1 intern), ``classification_min`` = automatisch aus dem Inhalt (Standard 0).
    Wirksam ist das Maximum beider (``app.services.content_access.effective_level``). Stufen:
    0 öffentlich, 1 intern, 2 vertraulich; 3 streng vertraulich gibt es nur im Vault (CHECK <= 2 in
    der Migration). Python-Defaults gesetzt, damit INSERTs die Werte mitsenden (Rollen mit
    Spaltenrechten lesen sie nicht per RETURNING zurück)."""

    classification: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"), default=1)
    classification_min: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"), default=0)


class PublicationMixin:
    """Veröffentlichen (hocX 1.16, K9, Migration 1250): ``published_at``/``published_by`` sind der
    bewusste Schritt «veröffentlichen» und die Schnittstelle für ein späteres hocX CMS (Kanal
    ``public``: wirksame Stufe 0 UND veröffentlicht, ``content_access.Clearance``). Nur über
    ``services/publication.py`` setzen. Der Trigger ``hocx_publication_guard`` leert beide Spalten,
    sobald die wirksame Stufe über «öffentlich» liegt (Hochstufen zieht immer zurück)."""

    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class Tenant(Base, TimestampMixin):
    __tablename__ = "tenant"
    __table_args__ = (
        # Erinnerungen an Sitzungen (1.19 D2, Migration 2250): 1 bis 3 Zeitpunkte
        CheckConstraint(
            "jsonb_typeof(event_reminder_config) = 'object' AND jsonb_typeof(event_reminder_config -> 'days') = 'array' "
            "AND jsonb_array_length(event_reminder_config -> 'days') BETWEEN 1 AND 3",
            name="ck_tenant_event_reminder_config",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    profile_image_path: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    tag_config_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    # Alias/Ausblenden der Spezialfelder der Termine (Migration 0165, schemas/event_field_config.py)
    event_field_config_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    # NULL = kein Limit. Immer Plan + Zusatzpakete (AdminTenantService.
    # recompute_effective_storage_quota), seit 0136 ohne manuellen Override.
    storage_quota_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # Preismodell (0085_plan_pricing): plan_code ist der aktuelle Vertrag, tenant_feature bleibt
    # aber die alleinige Quelle der Wahrheit fuers Enforcement - ein Plan-Wechsel im Adminportal
    # traegt seine plan_feature-Zeilen nur als Baseline in tenant_feature ein, entfernt aber keine
    # einzeln zugebuchten Zusatzmodule. NULL = kein Plan zugewiesen (sollte nach dem Backfill
    # praktisch nie vorkommen, siehe Migration).
    plan_code: Mapped[str | None] = mapped_column(Text, ForeignKey("plan.code", ondelete="SET NULL"))
    billing_cycle: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'monthly'"))
    # Ueberschreibt plan.included_user_limit, wenn gesetzt (analog zu storage_quota_bytes als
    # Override-Mechanismus). NULL = das Limit des Plans gilt.
    user_limit_override: Mapped[int | None] = mapped_column(Integer)
    # Abo-Konditionen aus dem Adminportal (0089_plan_catalog_details): Rabatt in Prozent auf Plan
    # + Zusatzmodule und eine nur intern sichtbare Notiz (z.B. "Vereinsrabatt bis 2027").
    # Vier Nachkommastellen (0161), damit ein über den Preis gesetzter Rabatt rappengenau aufgeht.
    discount_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4), nullable=False, server_default=text("0"))
    billing_note: Mapped[str | None] = mapped_column(Text)
    # Auf der oeffentlichen Website unter "Im Einsatz bei" gelistet (0104_tenant_show_on_website).
    show_on_website: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    # Standardsprache erzeugter Dokumente (Dokument-Engine), pro Export überschreibbar.
    # NULL = Standardsprache aus i18n/locales.json.
    document_language: Mapped[str | None] = mapped_column(Text)
    # Öffentliche Prüfseite (Abgabebox /verify): Name und Logo zeigen, auf neuere Versionen
    # hinweisen. Die Freigabelogik selbst steckt in der View document_verification_public.
    verify_show_identity: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    verify_show_newer_version: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"), default=True)
    # Bussen und Anwesenheit je Person in der Statistik für alle Mitglieder sichtbar (0138). Standard
    # aus: Leser sehen dort nur ihre eigene Zeile, wie in der Bussenliste (Datenschutz-Audit PRIV-001).
    statistics_per_person_public: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Anwesenheit pro Termin (1.16, Q6, Migration 1200): Eingeladene sehen Zu-/Absagen der anderen
    # (nie den Grund). Aus: nur Leitung/Protokollführung sieht die Liste.
    attendance_list_visible_to_invited: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"), default=True)
    # Erinnerungen an Sitzungen/Termine (1.19 D2, Migration 2250): {"enabled": bool, "days": [1..3 Zahlen]},
    # nach dem Update aus (R7), Vorgabe «2 Tage vorher» (R5); notifications/event_reminders.py
    event_reminder_config: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("""'{"enabled": false, "days": [2]}'::jsonb"""), default=lambda: {"enabled": False, "days": [2]},
    )
    # Eine Währung für alle Konten und Bussen des Vereins (Migration 0180, routes/finance_settings.py)
    finance_currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"), default="CHF")
    # MFA-Pflicht für alle Logins der Organisation (Migration 0188, durchgesetzt in
    # app/core/security.py::get_optional_current_user und mfa_service.user_requires_mfa)
    require_mfa: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Passkey-Pflicht für alle Logins (Migration 0800, app/core/passkey_policy.py): Anmeldung und
    # Bestätigung nur mit Passkey
    require_passkey: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Vier-Augen-Prinzip (Migration 0191): Verfasser schliesst eigenes Protokoll nicht selbst ab
    four_eyes_protocols: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Bussen-System der Organisation an/aus (1.15, Migration 1040; Einstellungen › Finanzen).
    # Zentral ausgewertet in app/core/fines_switch.py; aus = Feature fines/todo_fines wirken nicht.
    fines_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Klassifizierung (1.15, Migration 1020): Protokolle mit Bussen, Personal- oder Gesundheitsdaten
    # werden automatisch «vertraulich». Ist dieser Schalter an, darf eine Sitzungsvorlage erlauben,
    # dass ihre Protokolle trotzdem «intern» bleiben (template.sensitive_content_internal). Streng
    # vertrauliche Inhalte bleiben immer streng vertraulich (content_access.content_minimum).
    classification_sensitive_internal_allowed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("FALSE"), default=False,
    )
    # Identität der Organisation durch einen Plattform-Admin bestätigt (Abzeichen auf der
    # Prüfseite). Eine Namensänderung hebt die Bestätigung auf (revoked_*).
    identity_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    identity_verified_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    identity_verification_note: Mapped[str | None] = mapped_column(Text)
    identity_verification_revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    identity_verification_revoked_reason: Mapped[str | None] = mapped_column(Text)
    # hocX Nonprofit (0720): Zulassung durch einen Plattform-Admin (nonprofit_service). Buchbar sind
    # Nonprofit-Pläne nur mit Zulassung UND gültiger Verifizierung (identity_verified_at).
    nonprofit_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    nonprofit_approved_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    nonprofit_revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    nonprofit_revoked_note: Mapped[str | None] = mapped_column(Text)
    # 0721: 'admin' (Entzug von Hand) | 'verification_revoked' (mit der Verifizierung entzogen)
    nonprofit_revoked_reason: Mapped[str | None] = mapped_column(Text)
    # 0721: Zulassung läuft nach 24 Monaten ab (Genehmigung bzw. letzte Bestätigung); ein Ablauf
    # sperrt nichts, er wird den Plattform-Ownern gemeldet (nonprofit_lifecycle_service).
    nonprofit_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    nonprofit_reconfirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    nonprofit_reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    nonprofit_expiry_reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0721: nach Entzug und Ende der bezahlten Periode Features des Nonprofit-Plans «nur lesen»
    nonprofit_lapsed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Cashflow im Adminportal (0127_cashflow): ab diesem Datum entstehen Forderungen je
    # Abrechnungsperiode (NULL = Erstellungsdatum). billing_charged_until ist der Cursor der
    # Forderungserzeugung - bis hierhin sind alle Perioden abgerechnet (siehe cashflow_service).
    billing_start_date: Mapped[date | None] = mapped_column(Date)
    # Vertragsende für das Offboarding (0146, Check tenant_offboarding in system_health_service)
    contract_ends_on: Mapped[date | None] = mapped_column(Date)
    # Datenschutzhinweise des Vereins für die Abgabebox (0147, abgabebox_privacy_notice())
    privacy_notice_url: Mapped[str | None] = mapped_column(Text)
    billing_charged_until: Mapped[date | None] = mapped_column(Date)
    # Videos (0337): Abspielkopie und Hover-Vorschau anlegen. Aus = nur das Original (HEVC dann nicht
    # in jedem Browser abspielbar); die bereinigte Fassung ohne Telemetrie bleibt (Cache, Datenschutz).
    video_playback_copies: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"), default=True)
    # Pendenzen in Kalender-Apps (CalDAV, 0350): «Abhaken aus Kalender-Apps erlauben». Aus = jede
    # Verbindung nur lesend, unabhängig von ihrer eigenen Einstellung (services/caldav).
    caldav_write_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"), default=True)
    # Sprache der Organisation (Einrichtung 1.11, Migration 0505, services/tenant_locale.py):
    # Rückfall für Mails an Personen, die hocX noch nie geöffnet haben, Standardsprache neuer
    # Personen und Rückfall für document_language. NULL = Standard aus i18n/locales.json.
    # Der Kanton der Organisation (region_code) ist seit 1.12 entfernt (Migration 0620).
    default_language: Mapped[str | None] = mapped_column(Text)
    # Einrichtungs-Assistent (Migration 0510, services/setup): wizard | card | off. Spaltenstandard
    # card (Bestand, Kopien, Testdaten); nur AdminTenantService.create_tenant legt wizard an.
    setup_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'card'"), default="card")
    setup_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    # Zur Löschung vorgemerkt (Migration 0810, services/tenant_deletion_service.py): solange
    # deletion_due_at gesetzt ist, ist die Organisation gesperrt; danach löscht der Job endgültig.
    deletion_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deletion_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deletion_requested_by_admin_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL", name="fk_tenant_deletion_requested_by_admin"),
    )


class TenantDomain(Base, TimestampMixin):
    __tablename__ = "tenant_domain"
    __table_args__ = (
        # Je Zweck höchstens eine aktive und eine ausstehende Domain (Migration 0179): eine neue
        # Domain ersetzt die laufende erst, wenn sie verifiziert ist.
        Index("uq_tenant_domain_purpose_active", "tenant_id", "purpose", unique=True, postgresql_where=text("status = 'active'")),
        Index("uq_tenant_domain_purpose_pending", "tenant_id", "purpose", unique=True, postgresql_where=text("status = 'pending'")),
        # Eindeutig nur unter aktiven Domains (Migration 0129, Security-Audit SEC-004): eine
        # unbestätigte (pending) Domain darf die Domain für andere Mandanten nicht blockieren.
        Index("uq_tenant_domain_active_domain", "domain", unique=True, postgresql_where=text("status = 'active'")),
        CheckConstraint("purpose IN ('app', 'abgabebox', 'verify')", name="ck_tenant_domain_purpose"),
        CheckConstraint("status IN ('pending', 'active')", name="ck_tenant_domain_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str] = mapped_column(Text, nullable=False)
    verification_token: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_healthy: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Prüf-Job (0443): Ablauf des ausgelieferten Zertifikats (TLS-Handshake, nie acme.json) und
    # Ergebnis der letzten Prüfung (erwartete/gefundene IPs, Fehlercode) für den Admin-Drawer.
    cert_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class Feature(Base):
    """Katalog buchbarer Mandanten-Features (Feature-Gating), orthogonal zu Rollen: eine Rolle
    steuert, was ein Nutzer innerhalb seines Mandanten darf, `tenant_feature` steuert, ob ein
    Feature für den Mandanten überhaupt gebucht ist. Seed-Zeilen kommen aus der zugehörigen
    Migration, nicht aus baseline_lookup_data.sql (dieser Katalog existiert erst seit der
    Feature-Gating-Einführung, nach dem 0001-Baseline-Squash)."""

    __tablename__ = "feature"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # Rappen, nicht Franken (Rundungsfehler) - NULL, wenn das Feature nie einzeln zugebucht
    # werden kann, sondern nur gebuendelt ueber einen Plan verfuegbar ist.
    standalone_price_monthly_rp: Mapped[int | None] = mapped_column(Integer)


class Plan(Base):
    """Preiskatalog-Eintrag. Ein Plan bundlet Features (plan_feature) und Limits; die Zuweisung
    an einen Mandanten (Tenant.plan_code) traegt beim Wechsel nur eine Baseline in
    tenant_feature ein - siehe Kommentar an Tenant.plan_code."""

    __tablename__ = "plan"
    # Höchstens ein Plan «empfohlen» (Migration 1050). DEFERRABLE: upsert_plan und der Katalog-Import
    # hängen die Markierung innerhalb einer Transaktion um (SET CONSTRAINTS ... DEFERRED).
    __table_args__ = (
        ExcludeConstraint(
            ("is_featured", "="), name="ex_plan_single_featured", using="btree", where=text("is_featured"),
            deferrable=True, initially="IMMEDIATE",
        ),
    )

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    price_monthly_rp: Mapped[int | None] = mapped_column(Integer)
    price_yearly_rp: Mapped[int | None] = mapped_column(Integer)
    # NULL = kein Limit (z.B. der 'legacy'-Plan fuer Bestandsmandanten oder ein Premium-Tarif).
    included_user_limit: Mapped[int | None] = mapped_column(Integer)
    included_storage_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # KI-Assistent B1 (1600): Gratis-Kontingent je Monat in «Fragen» (Tarif-Einheiten); NULL = keines
    included_assistant_credits: Mapped[int | None] = mapped_column(Integer)
    # Kostendeckel des KI-Assistenten je Monat in Rappen Einkauf (1605); NULL = kein Deckel
    assistant_cost_cap_rp: Mapped[int | None] = mapped_column(Integer)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    description: Mapped[str | None] = mapped_column(Text)
    # False = erscheint nicht bei "Neuer Mandant", kann aber einzelnen Mandanten zugewiesen
    # werden (z.B. 'legacy' fuer Bestandsmandanten).
    is_bookable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    # Auf der oeffentlichen Website als "Beliebteste Wahl" hervorgehoben (0103_plan_is_featured).
    # Hoechstens ein Plan - upsert_plan setzt beim Markieren alle anderen zurueck (DB: ex_plan_single_featured).
    is_featured: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    # Priorität bei Überlast (0151_overload_priority): 0 niedrig, 1 normal, 2 hoch. Wird es knapp,
    # sehen neue Nutzer von Mandanten mit niedriger Priorität zuerst die Überlast-Seite
    # (app/core/db_admission.py).
    load_priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"), default=1)
    # hocX Nonprofit (0720): nur für zugelassene und verifizierte Organisationen buchbar
    # (services/nonprofit_service.py). Unabhängig von is_bookable (Website, «Neuer Mandant»).
    nonprofit_only: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)


class PlanFeature(Base):
    __tablename__ = "plan_feature"

    plan_code: Mapped[str] = mapped_column(Text, ForeignKey("plan.code", ondelete="CASCADE"), primary_key=True)
    feature_code: Mapped[str] = mapped_column(Text, ForeignKey("feature.code", ondelete="CASCADE"), primary_key=True)


class TenantFeature(Base, TimestampMixin):
    __tablename__ = "tenant_feature"
    __table_args__ = (
        UniqueConstraint("tenant_id", "feature_code", name="uq_tenant_feature_tenant_code"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    feature_code: Mapped[str] = mapped_column(Text, ForeignKey("feature.code", ondelete="CASCADE"), nullable=False)
    enabled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    enabled_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    # 'full' = gebucht, 'read_only' = nach Downgrade nur lesend (0158_feature_entitlements)
    access: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'full'"), default="full")
    # 'plan' = folgt dem Plan des Mandanten, 'addon' = einzeln gebucht/Bestandsschutz
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'addon'"), default="addon")


class StoragePackage(Base):
    """Zusatzpaket-Katalogeintrag (0087_storage_packages), analog zu Plan: ein fester Preis fuer
    ein festes Bytes-Kontingent, das ein Mandant zusaetzlich zum Plan zubuchen kann."""

    __tablename__ = "storage_package"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    price_monthly_rp: Mapped[int | None] = mapped_column(Integer)
    price_yearly_rp: Mapped[int | None] = mapped_column(Integer)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # False = kann keinem Mandanten mehr neu zugebucht werden, bestehende Zuweisungen bleiben
    # (0106_storage_package_is_bookable, gesetzt u.a. vom Katalog-Import im Überschreiben-Modus).
    is_bookable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))


class TenantStoragePackage(Base):
    """Zuweisung eines Zusatzpakets an einen Mandanten inkl. Menge - geht in
    AdminTenantService.recompute_effective_storage_quota() ein, das Tenant.storage_quota_bytes
    neu berechnet (Plan-Kontingent + Summe dieser Zeilen)."""

    __tablename__ = "tenant_storage_package"
    __table_args__ = (
        UniqueConstraint("tenant_id", "package_code", name="uq_tenant_storage_package_tenant_code"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    package_code: Mapped[str] = mapped_column(Text, ForeignKey("storage_package.code", ondelete="CASCADE"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    added_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))


class PackageRequest(Base):
    """Anfrage einer Organisation nach einem Zusatzpaket (1.17 B2, Migration 1640): Art ``assistant``
    oder ``storage``, Paket (Code + Name zum Zeitpunkt der Anfrage), Menge, wer und wann, Status
    ``open``/``booked``/``rejected``/``withdrawn``. Höchstens eine offene Anfrage je Art. Gebucht wird
    nur vom Plattform-Admin (``services/package_request_service.py``); kein Freitext."""

    __tablename__ = "package_request"
    __table_args__ = (
        CheckConstraint("kind IN ('assistant', 'storage')", name="ck_package_request_kind"),
        CheckConstraint("char_length(package_code) BETWEEN 1 AND 80", name="ck_package_request_code"),
        CheckConstraint("char_length(package_name) BETWEEN 1 AND 200", name="ck_package_request_name"),
        CheckConstraint("quantity BETWEEN 1 AND 20", name="ck_package_request_quantity"),
        CheckConstraint("status IN ('open', 'booked', 'rejected', 'withdrawn')", name="ck_package_request_status"),
        CheckConstraint("(status = 'open') = (decided_at IS NULL)", name="ck_package_request_decided"),
        Index("uq_package_request_open", "tenant_id", "kind", unique=True, postgresql_where=text("status = 'open'")),
        Index("idx_package_request_tenant", "tenant_id", text("requested_at DESC")),
        Index("idx_package_request_open", "requested_at", postgresql_where=text("status = 'open'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    package_code: Mapped[str] = mapped_column(Text, nullable=False)
    package_name: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"), default="open")
    requested_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))


class Permission(Base):
    """Systemdefinierte Permission-Keys (Quelle: permissions/catalog.json, Migration 0156_rbac).
    Nur für die referenzielle Integrität von tenant_role_permission; Bezeichnungen sind i18n-Keys."""

    __tablename__ = "permission"

    key: Mapped[str] = mapped_column(Text, primary_key=True)


class TenantRole(Base, TimestampMixin, UpdatedAtMixin):
    """Rolle eines Mandanten. system_key markiert die fünf Standardrollen (admin, president, writer,
    kassier, reader); deren name bleibt NULL, solange der Mandant sie nicht umbenennt - die Oberfläche
    übersetzt sie dann. Die Standardrolle admin hat keine tenant_role_permission-Zeilen und bekommt
    beim Laden immer alle Permissions (core/permissions.py)."""

    __tablename__ = "tenant_role"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_tenant_role_tenant_id"),
        CheckConstraint("system_key IN ('admin', 'president', 'writer', 'kassier', 'reader')", name="ck_tenant_role_system_key"),
        CheckConstraint("max_classification BETWEEN 0 AND 2", name="ck_tenant_role_max_classification"),
        Index("uq_tenant_role_system_key", "tenant_id", "system_key", unique=True, postgresql_where=text("system_key IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    # MFA für alle Konten mit dieser Rolle (Migration 0192)
    require_mfa: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Passkey-Pflicht für alle Konten mit dieser Rolle (Migration 0800)
    require_passkey: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    system_key: Mapped[str | None] = mapped_column(Text)
    # Höchste Klassifizierungsstufe, die Konten mit dieser Rolle sehen dürfen (1.15, Migration 1020):
    # 0 öffentlich, 1 intern (Standard), 2 vertraulich. Ab 2 verlangt die Rolle MFA
    # (core/mfa_policy.py); wirksam ist das Maximum der Rollen eines Kontos (core/security.py).
    max_classification: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"), default=1)


class TenantRolePermission(Base):
    __tablename__ = "tenant_role_permission"

    role_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant_role.id", ondelete="CASCADE"), primary_key=True)
    permission_key: Mapped[str] = mapped_column(Text, ForeignKey("permission.key", ondelete="CASCADE"), primary_key=True)
    # Reichweite (Migration 0195): NULL = alle, 'assigned' = nur zugewiesene Objekte. Nur für Rechte
    # mit "scopes" im Katalog; gesetzt ausschliesslich über services/role_service.py.
    scope: Mapped[str | None] = mapped_column(Text)


class UserRole(Base):
    """Konto -> Rolle (mehrere je Konto). Die zusammengesetzten Fremdschlüssel über tenant_id
    verhindern in der Datenbank, dass ein Konto eine Rolle eines anderen Mandanten bekommt."""

    __tablename__ = "user_role"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE", name="fk_user_role_user"),
        ForeignKeyConstraint(["tenant_id", "role_id"], ["tenant_role.tenant_id", "tenant_role.id"], ondelete="RESTRICT", name="fk_user_role_role"),
        Index("idx_user_role_role", "role_id"),
        Index("idx_user_role_tenant", "tenant_id"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    role_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    # Befristete Zuweisung (1.18, Paket 7, Migration 1930): optionales Ablaufdatum. NULL = unbefristet
    # (Standard). Nach Ablauf gibt die Zuweisung serverseitig keinen Zugriff mehr - gefiltert zentral in
    # core/security.py::_load_role_rows (einziges Berechtigungstor je Anfrage). Nur für benutzerdefinierte
    # Rollen (system_key IS NULL) setzbar, erzwungen durch ck_user_role_expiry_non_system (Trigger +
    # CHECK über role_system_key); die fünf Systemrollen bleiben unbefristet (keine Admin-Aussperrung).
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Gespiegelter system_key der Rolle (Trigger user_role_system_key); nur für den CHECK, nie im Code lesen.
    role_system_key: Mapped[str | None] = mapped_column(Text)


class Circle(Base, TimestampMixin, UpdatedAtMixin):
    """Kreis (1.15, K2, Migration 1070): benannte Gruppe aus Rollen und Personen eines Mandanten.
    Neutral benannt - Lesen (Lesekreis eines Protokolls) ist die erste Verwendung, die Anwesenheit je
    Termin nutzt denselben Kreis später als Einladungskreis. Archivierte Kreise wirken weiter, sind
    aber nicht mehr wählbar; ein verwendeter Kreis lässt sich nicht löschen."""

    __tablename__ = "circle"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_circle_tenant_id"),
        CheckConstraint("char_length(btrim(name)) BETWEEN 1 AND 120", name="ck_circle_name"),
        CheckConstraint("description IS NULL OR char_length(description) <= 1000", name="ck_circle_description"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class CircleMember(Base):
    """Mitglied eines Kreises: genau ein Ziel je Art (``kind`` role|user, erweiterbar). Die
    zusammengesetzten Fremdschlüssel über tenant_id verhindern Mitglieder und Kreise aus einem
    fremden Mandanten."""

    __tablename__ = "circle_member"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "circle_id"], ["circle.tenant_id", "circle.id"], ondelete="CASCADE", name="fk_circle_member_circle"),
        ForeignKeyConstraint(["tenant_id", "role_id"], ["tenant_role.tenant_id", "tenant_role.id"], ondelete="CASCADE", name="fk_circle_member_role"),
        ForeignKeyConstraint(["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE", name="fk_circle_member_user"),
        CheckConstraint(
            "(kind = 'role' AND role_id IS NOT NULL AND user_id IS NULL) OR (kind = 'user' AND user_id IS NOT NULL AND role_id IS NULL)",
            name="ck_circle_member_kind",
        ),
        Index("idx_circle_member_tenant", "tenant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    circle_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    role_id: Mapped[int | None] = mapped_column(BigInteger)
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class Participant(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "app_user"
    __table_args__ = (
        Index("uq_app_user_login_email", "email", unique=True, postgresql_where=text("login_enabled")),
        CheckConstraint("NOT login_enabled OR (email IS NOT NULL AND email <> '' AND password_hash IS NOT NULL)", name="ck_app_user_login_credentials"),
        CheckConstraint(
            "preferred_mfa_factor_type IN ('totp', 'webauthn')",
            name="ck_app_user_preferred_mfa_factor_type",
        ),
        CheckConstraint("nickname IS NULL OR char_length(nickname) BETWEEN 1 AND 60", name="ck_app_user_nickname"),
        UniqueConstraint("tenant_id", "id", name="uq_app_user_tenant_id"),
        Index("idx_app_user_email", "email"),
        # Mitglieder-Import (1.20 I8, Migration 3000): mandantengleich, beim Löschen des Stapels NULL
        ForeignKeyConstraint(["tenant_id", "import_batch_id"], ["import_batch.tenant_id", "import_batch.id"], name="fk_app_user_import_batch"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    # A user belongs to exactly one tenant; roles come from user_role (several per account, see
    # TenantRole). Deleting the tenant deletes its users (every other FK into app_user is CASCADE
    # or SET NULL, so this never blocks).
    # Erste Anmeldung (Migration 0192): ohne gilt das Konto als neu - MFA beim ersten Login
    first_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Frist, bis zu der ein bestehendes Konto MFA einrichten muss (3 Tage, Migration 0192)
    mfa_grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Faktor durch Admin zurückgesetzt (Migration 0680): bis ein Faktor eingerichtet ist, gibt es
    # keine neue 3-Tage-Frist - auch nicht, wenn die Pflicht zwischendurch entfiel.
    mfa_reset_pending_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Übergangsfrist Passkey-Pflicht (Migration 0800, wie mfa_grace_until)
    passkey_grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Nach «Passwort vergessen» ohne zweiten Faktor: sensible Aktionen bis dann gesperrt (0801)
    sensitive_locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Rücksetzung durch den hocX-Support mit Wartefrist (1090, services/passkey_reset_service.py)
    mfa_support_reset_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mfa_support_reset_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    mfa_support_reset_reason: Mapped[str | None] = mapped_column(Text)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    first_name: Mapped[str | None] = mapped_column(Text)
    last_name: Mapped[str | None] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, Computed("display_name", persisted=True))
    # Übername (1.17, Migration 1500): für alle Mitglieder sichtbar, steht beim Namen; Verlauf in
    # person_contact_change. Nur über services/person_contact_service.py ändern.
    nickname: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    password_hash: Mapped[str | None] = mapped_column(Text)
    login_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    joined_at: Mapped[date | None] = mapped_column(Date)
    left_at: Mapped[date | None] = mapped_column(Date)
    preferred_language: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'de'"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    session_revoke_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    preferred_mfa_factor_type: Mapped[str | None] = mapped_column(Text)
    external_identity_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    # Bussentarif der Person für Pendenzen-Bussen (Migration 0169); NULL = Standardtarif.
    fine_tariff_group_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("fine_tariff_group.id", ondelete="SET NULL"))
    # Personen ohne Login bekommen E-Mails nur, wenn ein Admin das einschaltet (Migration 0170).
    notify_without_login: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Über einen Mitglieder-Import angelegt (1.20 I8): Stapel für «Rückgängig» (30 Tage)
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger)
    # Leak-Prüfung beim Login (Migration 0219, app/auth_security/breach.py): nur Zeitpunkte, nie
    # Hash/SHA-1/Präfix. password_breached_at gesetzt = Login nur mit zweitem Faktor/E-Mail-Code.
    password_breached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_breach_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    breach_check_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def has_left(self) -> bool:
        """Ausgetreten: das Austrittsdatum liegt vor heute (Schweizer Zeit; am Austrittstag selbst ist
        die Person noch Mitglied, wie in den Anwesenheitslisten). Ein ausgetretenes Konto kann sich
        nie anmelden und bekommt keine Mails, unabhängig von login_enabled/is_active - wird das
        Austrittsdatum entfernt oder verschoben, gilt der Login ohne weiteres Zutun wieder."""
        if self.left_at is None:
            return False
        from app.services.todo_fine_service import today

        return self.left_at < today()


# Authentifizierung und Teilnahme verwenden denselben Datensatz.
AppUser = Participant


class UserMfaFactor(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "user_mfa_factor"
    __table_args__ = (
        Index("idx_user_mfa_factor_user", "user_id", "factor_type"),
        # Platform-admin MFA factors (audit finding, 2026-08-27 - platform admins, the
        # highest-privilege tier, had no MFA option at all): this table is reused rather than
        # adding a parallel one, since the TOTP-storage shape (secret_encrypted,
        # totp_last_counter, label, ...) is identical regardless of which principal owns the
        # factor. user_id is now nullable and platform_admin_id was added alongside it; the
        # check constraint enforces exactly one owner per row.
        Index("idx_user_mfa_factor_platform_admin", "platform_admin_id", "factor_type"),
        UniqueConstraint("webauthn_credential_id", name="uq_user_mfa_factor_webauthn_credential_id"),
        UniqueConstraint("veto_token_hash", name="uq_user_mfa_factor_veto_hash"),
        CheckConstraint("factor_type IN ('totp', 'webauthn')", name="ck_user_mfa_factor_type"),
        # Plattform-Admins nur mit Passkey (0205_admin_passkey_only)
        CheckConstraint("platform_admin_id IS NULL OR factor_type = 'webauthn'", name="ck_user_mfa_factor_admin_passkey"),
        CheckConstraint(
            "(user_id IS NOT NULL AND platform_admin_id IS NULL) OR "
            "(user_id IS NULL AND platform_admin_id IS NOT NULL)",
            name="ck_user_mfa_factor_single_owner",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"))
    platform_admin_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("platform_admin.id", ondelete="CASCADE")
    )
    factor_type: Mapped[str] = mapped_column(Text, nullable=False)
    # Eigener Name; ohne Namen NULL - die Oberfläche zeigt den übersetzten Typ (0290)
    label: Mapped[str | None] = mapped_column(Text)
    secret_encrypted: Mapped[str | None] = mapped_column(Text)
    totp_last_counter: Mapped[int | None] = mapped_column(BigInteger)
    webauthn_credential_id: Mapped[str | None] = mapped_column(Text)
    webauthn_public_key_pem: Mapped[str | None] = mapped_column(Text)
    webauthn_sign_count: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    webauthn_aaguid: Mapped[str | None] = mapped_column(Text)
    webauthn_rp_id: Mapped[str | None] = mapped_column(Text)
    webauthn_transports_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Backup-Flags (1080, B-04): BE = synchronisierbar (fest je Schlüssel), BS = gerade synchronisiert;
    # NULL = unbekannt (Faktor von vor 1.15, die nächste Anmeldung füllt sie)
    webauthn_backup_eligible: Mapped[bool | None] = mapped_column(Boolean)
    webauthn_backup_state: Mapped[bool | None] = mapped_column(Boolean)
    # Gesperrt, weil der Zähler zurücklief (0205 Plattform-Admins, ab 1.15 auch Organisationskonten;
    # admin_mfa_service/mfa_service, Systemcheck admin_passkeys)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0802 (1.13, TM-14): «Das war ich nicht» im Hinweis «Neuer Faktor» (nur Hash) und 24 h Abkühlung
    # für einen Faktor aus neuer Sitzung/unbekanntem Gerät eines Kontos, das schon einen Faktor hatte
    veto_token_hash: Mapped[str | None] = mapped_column(Text)
    veto_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlatformAdmin(Base, TimestampMixin, UpdatedAtMixin):
    """Betreiber-Account fürs zentrale Admin-Panel. Komplett getrennt vom Kunden-`AppUser`-System."""

    __tablename__ = "platform_admin"
    __table_args__ = (
        UniqueConstraint("email", name="uq_platform_admin_email"),
        # nur bekannte Rollenwerte (Baseline-Schema; Test test_platform_admin_rb0_hardening)
        CheckConstraint("role IN ('owner', 'support')", name="ck_platform_admin_role"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    # Nur auf Zugriff geladen (deferred): hocx_app darf die Spalte nicht lesen (Migration 3080, A-10) -
    # Jobs laden Admin-Konten (Alarm-Empfänger) so ohne Hash; Anmeldung und Passwort laufen im Admin-Pool.
    password_hash: Mapped[str] = mapped_column(Text, nullable=False, deferred=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    session_revoke_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 'owner' = full read/write access, 'support' = read-only across the whole admin panel
    # (no create/update/delete on tenants, users, admins, domains, ...).
    role: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'owner'"))
    # Leak-Prüfung beim Login (Migration 0219, app/auth_security/breach.py): nur Zeitpunkte, nie
    # Hash/SHA-1/Präfix. password_breached_at gesetzt = Login nur mit zweitem Faktor/E-Mail-Code.
    password_breached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_breach_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    breach_check_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Frist für die Ersteinrichtung des Passkeys im Login (Migration 0390, Audit B-02): NULL = ab
    # created_at + ADMIN_PASSKEY_SETUP_HOURS. Neu gesetzt von admin_cli reset-passkeys/allow-passkey-setup.
    passkey_setup_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlatformAdminRoleAssignment(Base):
    """Rolle eines Plattform-Admins (1.20, RBAC Phase 1, Migration 3060). Rollen sind fest im Code
    (core/platform_admin_catalog.py::ROLES); ``scope`` ist in 1.20 immer «all» (Entscheid R2, später
    Zuweisung einzelner Organisationen). Schreiben nur über core/platform_authz.py::set_admin_role."""

    __tablename__ = "platform_admin_role_assignment"
    __table_args__ = (
        UniqueConstraint("platform_admin_id", "role_code", "scope", name="uq_platform_admin_role_assignment"),
        CheckConstraint(
            "role_code IN ('owner', 'technical', 'customer_support', 'billing', 'readonly')", name="ck_platform_admin_role_code"
        ),
        CheckConstraint("scope = 'all'", name="ck_platform_admin_role_scope"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    platform_admin_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="CASCADE"), nullable=False)
    role_code: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'all'"))
    granted_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class PlatformAdminApproval(Base):
    """Vier-Augen-Antrag (1.20, RBAC Phase 1 Paket RB3, Migration 3070). Gebunden an genau eine Anfrage
    (``binding``); freigeben darf nur ein anderer Owner oder der Betreiber per ``admin_cli approve``.
    Schreiben nur über services/admin_approval_service.py."""

    __tablename__ = "platform_admin_approval"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    group_code: Mapped[str] = mapped_column(Text, nullable=False)
    route_key: Mapped[str] = mapped_column(Text, nullable=False)
    binding: Mapped[str] = mapped_column(Text, nullable=False)
    requested_by_admin_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="CASCADE"), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    decided_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    decided_via: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))


class GroupEntity(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "group_entity"
    __table_args__ = (Index("idx_group_entity_tenant_active", "tenant_id", "is_active"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)


class Leader(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "leader"
    __table_args__ = (Index("idx_leader_tenant_active", "tenant_id", "is_active"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_until: Mapped[date | None] = mapped_column(Date)


class EventCategory(Base):
    __tablename__ = "event_category"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)


class Event(Base, TimestampMixin, UpdatedAtMixin, ClassificationMixin, PublicationMixin):
    __tablename__ = "event"
    __table_args__ = (
        Index("idx_event_tenant_date", "tenant_id", "event_date"),
        Index("idx_event_tenant_category", "tenant_id", "event_category_id"),
        Index("idx_event_category_id", "event_category_id"),
        Index("idx_event_group_id", "group_id"),
        UniqueConstraint("tenant_id", "id", name="uq_event_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "invitation_circle_id"], ["circle.tenant_id", "circle.id"], name="fk_event_invitation_circle"),
        # Import-Stapel (1.19 I1, Migration 2090): mandantengleich, beim Löschen des Stapels NULL
        ForeignKeyConstraint(["tenant_id", "import_batch_id"], ["import_batch.tenant_id", "import_batch.id"], name="fk_event_import_batch"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    # Versionsprüfung beim gleichzeitigen Bearbeiten der Rollen (Entscheid E12, Migration 1050)
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    event_end_date: Mapped[date | None] = mapped_column(Date)
    # Optionale Uhrzeit (z. B. Beginn der nächsten Sitzung), NULL = ganztägig
    start_time: Mapped[time | None] = mapped_column(Time)
    end_time: Mapped[time | None] = mapped_column(Time)
    event_category_id: Mapped[int] = mapped_column(SmallInteger, ForeignKey("event_category.id", ondelete="RESTRICT"), nullable=False)
    tag: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    participant_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    is_cancelled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    is_session_marker: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    group_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("group_entity.id", ondelete="SET NULL"))
    organizer_ids: Mapped[list[int] | None] = mapped_column(JSONB)
    leadership_ids: Mapped[list[int] | None] = mapped_column(JSONB)
    participant_ids: Mapped[list[int] | None] = mapped_column(JSONB)
    spezial1_ids: Mapped[list[int] | None] = mapped_column(JSONB)
    spezial2_ids: Mapped[list[int] | None] = mapped_column(JSONB)
    spezial3_ids: Mapped[list[int] | None] = mapped_column(JSONB)
    location: Mapped[str | None] = mapped_column(Text)
    spezial_text1: Mapped[str | None] = mapped_column(Text)
    spezial_text2: Mapped[str | None] = mapped_column(Text)
    spezial_text3: Mapped[str | None] = mapped_column(Text)
    # Frei benennbare Uhrzeiten (Alias wie die übrigen Spezialfelder) und das Programm (Markdown)
    spezial_time1: Mapped[time | None] = mapped_column(Time)
    spezial_time2: Mapped[time | None] = mapped_column(Time)
    # Frei benennbare Zahlen (Migration 0650), z. B. «Anzahl Kinder» aus einem hitobito-Lager
    spezial_count1: Mapped[int | None] = mapped_column(Integer)
    spezial_count2: Mapped[int | None] = mapped_column(Integer)
    spezial_count3: Mapped[int | None] = mapped_column(Integer)
    program: Mapped[str | None] = mapped_column(Text)
    # Anwesenheit pro Termin (1.16, Migration 1200, services/event_attendance_service.py):
    # Schalter «Anwesenheit erfassen», Einladungskreis (NULL = Vorgabe von Vorlage bzw. Tag),
    # Abmeldefrist (Stunden vor Beginn, NULL = Vorgabe, 0 = bis Beginn), «Anwesenheit abgeschlossen».
    attendance_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    invitation_circle_id: Mapped[int | None] = mapped_column(BigInteger)
    rsvp_deadline_hours: Mapped[int | None] = mapped_column(Integer)
    # Anmeldeschluss (1.18, Entscheid 17.12., Migration 1760): optionaler fester Zeitpunkt (NULL =
    # kein Schluss, Standard). Nach Ablauf sperrt der Server An-/Abmelden für normale Eingeladene
    # (set_my_rsvp); die Leitung trägt weiter nach. Anders als rsvp_deadline_hours (Abmeldefrist, nur
    # «verspätet abgemeldet») schliesst der Anmeldeschluss die Rückmeldung.
    rsvp_deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Sichtbarkeit der An-/Abmeldeliste pro Termin (1.18): NULL = Vorgabe der Organisation
    # (tenant.attendance_list_visible_to_invited, «wie bisher»), True/False überschreibt sie. Server
    # erzwingt es in routes/event_attendance._read (list_visible_effective).
    attendance_list_visible: Mapped[bool | None] = mapped_column(Boolean)
    # «Für diesen Termin keine Erinnerung» (1.19 D2, Migration 2250)
    reminders_off: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # An-/Abmelden per Link (1.19 D1, Migration 2240, services/event_rsvp_link_service.py): Schalter je
    # Termin, Standard an (R1); vertrauliche Termine erzwingt der Dienst aus.
    rsvp_link_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    attendance_closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attendance_closed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Herkunft (1.17, Migration 1410): Protokoll, in dem der Termin über «Termin verknüpfen › Neuen
    # Termin erstellen» entstand. Nach aussen nur als has_origin_protocol; Titel und Link gibt
    # GET /events/{id}/origin nur Personen, die das Protokoll lesen dürfen.
    origin_protocol_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="SET NULL"))
    cycle_assignments: Mapped[list[EventCycle]] = relationship(
        "EventCycle",
        primaryjoin="Event.id == EventCycle.event_id",
        foreign_keys="EventCycle.event_id",
        lazy="selectin",
        cascade="all, delete-orphan",
    )

    @property
    def has_origin_protocol(self) -> bool:
        return self.origin_protocol_id is not None

    @property
    def integration_source(self) -> dict | None:
        """Herkunft aus einer externen Quelle (OpenHolidays) für EventRead, siehe services/event_sources.py."""
        from app.services import event_sources

        return event_sources.for_event(self)
    # Projekt (1.19 P1, Migration 2000_project_core): typisierte Verknüpfung, mandantengleicher FK, ON DELETE SET NULL
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    # Import-Stapel (1.19 I1, Migration 2090): aus welchem Import der Termin stammt (Rückgängig 30 Tage)
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger)


class EventAttendance(Base):
    """Eine Zeile je Person und Termin (1.16, Migration 1200): Rückmeldung der Person (offen/
    zugesagt/abgemeldet) und festgestellte Anwesenheit getrennt. ``participant_id`` wird beim Löschen
    der Person NULL, der Namens-Schnappschuss bleibt. Logik: services/event_attendance_service.py."""

    __tablename__ = "event_attendance"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_event_attendance_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "event_id"], ["event.tenant_id", "event.id"], ondelete="CASCADE", name="fk_event_attendance_event"),
        ForeignKeyConstraint(["tenant_id", "participant_id"], ["app_user.tenant_id", "app_user.id"], name="fk_event_attendance_participant"),
        CheckConstraint("expected IN ('expected', 'optional', 'guest')", name="ck_event_attendance_expected"),
        CheckConstraint("rsvp IS NULL OR rsvp IN ('accepted', 'declined')", name="ck_event_attendance_rsvp"),
        CheckConstraint("rsvp_channel IS NULL OR rsvp_channel IN ('app', 'link', 'leitung')", name="ck_event_attendance_channel"),
        CheckConstraint("status IS NULL OR status IN ('present', 'late', 'excused', 'absent')", name="ck_event_attendance_status"),
        CheckConstraint("char_length(participant_name_snapshot) <= 300", name="ck_event_attendance_name"),
        Index("uq_event_attendance_person", "event_id", "participant_id", unique=True, postgresql_where=text("participant_id IS NOT NULL")),
        Index("idx_event_attendance_tenant", "tenant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    participant_id: Mapped[int | None] = mapped_column(BigInteger)
    participant_name_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    expected: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'expected'"), default="expected")
    rsvp: Mapped[str | None] = mapped_column(Text)
    rsvp_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rsvp_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    rsvp_channel: Mapped[str | None] = mapped_column(Text)
    rsvp_late: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    status: Mapped[str | None] = mapped_column(Text)
    status_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    no_longer_invited: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class EventRsvpToken(Base):
    """Persönlicher Link einer eingeladenen Person auf einen Termin (1.19 D1, Migration 2240,
    services/event_rsvp_link_service.py). Nur der SHA-256-Hash wird gespeichert; der Klartext steht nur
    in der Mail (``/termin#token=…``)."""

    __tablename__ = "event_rsvp_token"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_event_rsvp_token_hash"),
        ForeignKeyConstraint(["tenant_id", "event_id"], ["event.tenant_id", "event.id"], ondelete="CASCADE", name="fk_event_rsvp_token_event"),
        ForeignKeyConstraint(["tenant_id", "participant_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE", name="fk_event_rsvp_token_participant"),
        CheckConstraint("char_length(token_hash) = 64", name="ck_event_rsvp_token_hash"),
        Index("idx_event_rsvp_token_tenant", "tenant_id"),
        Index("idx_event_rsvp_token_event", "event_id", "participant_id"),
        Index("idx_event_rsvp_token_participant", "tenant_id", "participant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    participant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EventAttendanceReason(Base):
    """Abmeldegrund (1.16, Q7): eigene, strenger geschützte Tabelle - kein Recht für Connector,
    Abgabebox oder Foto-Dienst, nie in Protokoll, PDF, Statistik, Kalender oder Mails. Die Notiz wird
    nach ``note_delete_after`` automatisch gelöscht (Job attendance_reason_purge)."""

    __tablename__ = "event_attendance_reason"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "attendance_id"], ["event_attendance.tenant_id", "event_attendance.id"], ondelete="CASCADE",
            name="fk_event_attendance_reason_attendance",
        ),
        CheckConstraint("category IN ('none', 'work', 'holiday', 'health', 'other')", name="ck_event_attendance_reason_category"),
        CheckConstraint("note IS NULL OR char_length(note) <= 500", name="ck_event_attendance_reason_note"),
        Index("idx_event_attendance_reason_tenant", "tenant_id"),
    )

    attendance_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"), default="none")
    note: Mapped[str | None] = mapped_column(Text)
    note_delete_after: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class PersonContact(Base):
    """Kontaktdaten einer Person (1.17, Migration 1500): 1:1 zu app_user, fällt mit der Person
    (CASCADE). Sichtbar nur mit participants.contact_details (MFA) bzw. für die Person selbst; kein
    Recht für Connector, Abgabebox oder Foto-Dienst. Schreiben nur über
    services/person_contact_service.py (Verlauf und Audit)."""

    __tablename__ = "person_contact"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE", name="fk_person_contact_user"),
        CheckConstraint("birthdate IS NULL OR birthdate >= DATE '1900-01-01'", name="ck_person_contact_birthdate"),
        CheckConstraint("phone_mobile IS NULL OR phone_mobile ~ '^\\+[1-9][0-9]{6,14}$'", name="ck_person_contact_phone_mobile"),
        CheckConstraint("phone_other IS NULL OR phone_other ~ '^\\+[1-9][0-9]{6,14}$'", name="ck_person_contact_phone_other"),
        CheckConstraint("country IS NULL OR country ~ '^[A-Z]{2}$'", name="ck_person_contact_country"),
        Index("idx_person_contact_tenant", "tenant_id"),
        Index("idx_person_contact_updated_by", "updated_by", postgresql_where=text("updated_by IS NOT NULL")),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    birthdate: Mapped[date | None] = mapped_column(Date)
    phone_mobile: Mapped[str | None] = mapped_column(Text)
    phone_other: Mapped[str | None] = mapped_column(Text)
    address_extra: Mapped[str | None] = mapped_column(Text)
    street: Mapped[str | None] = mapped_column(Text)
    zip: Mapped[str | None] = mapped_column(Text)
    town: Mapped[str | None] = mapped_column(Text)
    country: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class PersonContactChange(Base):
    """Verlauf der Kontaktdaten mit alten Werten (1.17, Migration 1500). Aufbewahrung je Organisation
    (tenant_retention_policy.contact_history_months, ab Werk unbegrenzt; Job contact_history_purge)."""

    __tablename__ = "person_contact_change"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE", name="fk_person_contact_change_user",
        ),
        CheckConstraint(
            "field IN ('nickname', 'birthdate', 'phone_mobile', 'phone_other', 'address_extra', 'street', 'zip', 'town', 'country')",
            name="ck_person_contact_change_field",
        ),
        CheckConstraint("source IN ('self', 'manual', 'import', 'hitobito', 'retention')", name="ck_person_contact_change_source"),
        Index("idx_person_contact_change_user", "tenant_id", "user_id", "changed_at"),
        Index("idx_person_contact_change_age", "tenant_id", "changed_at"),
        Index("idx_person_contact_change_actor", "actor_id", postgresql_where=text("actor_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    field: Mapped[str] = mapped_column(Text, nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(Text, nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class CycleConfig(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "cycle_config"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    reset_month: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("12"))
    reset_day: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("31"))
    name_pattern: Mapped[str | None] = mapped_column(Text)
    # Hauptzyklus des Mandanten (Migration 0511, höchstens einer je Mandant per Teilindex)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class TableSnapshot(Base, TimestampMixin):
    """One row per (tenant, cycle_config, cycle_year, table_name): a frozen JSONB copy
    of that table's rows (scoped to the tenant) as of the cycle boundary. Only ever
    created by the daily cycle_snapshot_loop (see TableSnapshotService.create_snapshot)
    - there is no manual/on-demand trigger, this is a historical-record feature, not a
    backup tool. See app/services/table_snapshot_config.py for which tables are covered.
    snapshot_json rows keep their original internal id/FK values verbatim (no
    remapping), so a future feature can reference a specific historical row by
    (table_name, cycle_config_id, cycle_year, row id) without any schema change here."""

    __tablename__ = "table_snapshot"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "cycle_config_id", "cycle_year", "table_name",
            name="uq_table_snapshot_tenant_cycle_table",
        ),
        Index("idx_table_snapshot_tenant_cycle", "tenant_id", "cycle_config_id", "cycle_year"),
        Index("idx_table_snapshot_json_gin", "snapshot_json", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    cycle_config_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cycle_config.id", ondelete="CASCADE"), nullable=False)
    cycle_year: Mapped[int] = mapped_column(Integer, nullable=False)
    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_json: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # Set the first time a guarded historical-edit write lands on this snapshot (see
    # table_snapshots API routes) - the UI uses this to permanently flag "diese
    # historische Ansicht wurde nachträglich bearbeitet" even after the fact.
    is_edited: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class EventCycle(Base):
    __tablename__ = "event_cycle"
    __table_args__ = (
        PrimaryKeyConstraint("event_id", "cycle_config_id", "cycle_year", name="pk_event_cycle"),
        Index("idx_event_cycle_event", "event_id"),
        Index("idx_event_cycle_config_year", "cycle_config_id", "cycle_year"),
    )

    event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="CASCADE"), nullable=False)
    cycle_config_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cycle_config.id", ondelete="CASCADE"), nullable=False)
    cycle_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)


class ListDefinition(Base, TimestampMixin, UpdatedAtMixin, ClassificationMixin):
    """Liste. Klassifizierung (1.18, P5, Migration 1540): nur «intern» (1) und «vertraulich» (2),
    Regeln in ``services/list_classification.py``."""

    __tablename__ = "list_definition"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_list_definition_tenant_name"),
        UniqueConstraint("tenant_id", "id", name="uq_list_definition_tenant_id"),
        Index("idx_list_definition_tenant_active", "tenant_id", "is_active"),
        Index("uq_list_definition_system_key", "tenant_id", "system_key", unique=True, postgresql_where=text("system_key IS NOT NULL")),
        CheckConstraint("profile_label IS NULL OR char_length(profile_label) BETWEEN 1 AND 60", name="ck_list_definition_profile_label"),
        CheckConstraint("system_key IS NULL OR system_key IN ('function')", name="ck_list_definition_system_key"),
        CheckConstraint("system_key IS NULL OR (show_in_profile AND is_active)", name="ck_list_definition_system_profile"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # Spalten stehen in list_column (Migration 0186). Die alten festen Spaltenfelder der Tabelle
    # werden nicht mehr gemappt und nicht mehr geschrieben; nur der Downgrade baut sie wieder auf.
    # Rollen statt Heuristik: welche Spalte einen Eintrag benennt (Abgabe-Label, Matrix-Titel,
    # Gruppenname) und welche die verantwortlichen Personen enthält.
    label_column_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("list_column.id", ondelete="SET NULL", use_alter=True, name="list_definition_label_column_id_fkey")
    )
    responsible_column_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("list_column.id", ondelete="SET NULL", use_alter=True, name="list_definition_responsible_column_id_fkey")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    # Einträge dieser Liste gelten in der Statistik als Gruppen (Termin-Tags), Migration 0176.
    is_group_source: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    # Bumped on any entry create/update/delete, or any column change (anlegen, umbenennen,
    # Typ, Reihenfolge, löschen) - lets protocol blocks that snapshot this list's data cheaply
    # detect "has anything relevant changed".
    content_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # Profil aus Listen (1.17, P3, Migration 1520): Liste erscheint im Profil der zugewiesenen Personen
    # (ab Werk aus), Bezeichnung dort, zählende Personenspalten und Rolle «gültig seit» als Spalten-Keys
    # ({"person_columns": [...], "since_column": "..."}; nur über services/list_profile_service.py lesen).
    # system_key 'function' = Funktions-Liste (eindeutig je Mandant, immer im Profil und aktiv).
    show_in_profile: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    profile_label: Mapped[str | None] = mapped_column(Text)
    profile_config: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    system_key: Mapped[str | None] = mapped_column(Text)

    columns: Mapped[list["ListColumn"]] = relationship(
        "ListColumn",
        primaryjoin="ListDefinition.id == ListColumn.list_definition_id",
        order_by="(ListColumn.sort_index, ListColumn.id)",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="selectin",
    )


class ListColumn(Base, TimestampMixin, UpdatedAtMixin):
    """Eine Spalte einer Liste (Migration 0186). ``key`` ist der Spalten-Key in
    ``list_entry.values_json`` und in Konfigurationen - ein undurchsichtiger Bezeichner, aus dem
    kein Code Position oder Bedeutung ableitet, eindeutig je Liste (Klonen/Import kopieren ihn
    unverändert). ``legacy_key`` nur für den v1-Adapter."""

    __tablename__ = "list_column"
    __table_args__ = (
        CheckConstraint(
            "value_type IN ('text', 'participant', 'participants', 'event', 'number', 'date', 'choice', 'boolean')",
            name="ck_list_column_value_type",
        ),
        CheckConstraint("jsonb_typeof(config_json) = 'object' AND pg_column_size(config_json) < 16384", name="ck_list_column_config_json"),
        CheckConstraint("legacy_key IN ('column_one', 'column_two')", name="ck_list_column_legacy_key"),  # nosemgrep: no-legacy-list-columns -- Wertebereich der Altspalte, nur für den v1-Adapter
        UniqueConstraint("list_definition_id", "key", name="uq_list_column_key"),
        Index("idx_list_column_definition_sort", "list_definition_id", "sort_index"),
        Index("uq_list_column_legacy_key", "list_definition_id", "legacy_key", unique=True, postgresql_where=text("legacy_key IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    list_definition_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("list_definition.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(Text, nullable=False, default=lambda: str(uuid.uuid4()), server_default=text("(uuidv7())::text"))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    value_type: Mapped[str] = mapped_column(Text, nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    legacy_key: Mapped[str | None] = mapped_column(Text)
    # Einstellungen des Feldtyps (Nachkommastellen, Einheit, Optionen) und Pflicht (Migration 1400);
    # Form und Prüfung nur über services/field_values
    config_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))


class ListEntry(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "list_entry"
    __table_args__ = (
        Index("idx_list_entry_definition_sort", "list_definition_id", "sort_index"),
        CheckConstraint("source IS NULL OR source IN ('hitobito')", name="ck_list_entry_source"),
        # P6 (1.18): je Verbindung und Rollentyp genau ein Eintrag je Liste (Rollen → Funktion).
        Index("uq_list_entry_source_key", "list_definition_id", "source_key", unique=True,
              postgresql_where=text("source_key IS NOT NULL")),
        # Import-Stapel (1.20, Migration 3020): nur ein Stapel derselben Liste
        ForeignKeyConstraint(["import_batch_id", "list_definition_id"], ["import_batch.id", "import_batch.list_definition_id"],
                             name="fk_list_entry_import_batch"),
        Index("idx_list_entry_import_batch", "import_batch_id", postgresql_where=text("import_batch_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    list_definition_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("list_definition.id", ondelete="CASCADE"), nullable=False
    )
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # {"<list_column.public_id>": {"text_value"|"participant_id"|"participant_ids"|"event_id": ...}}
    # mit internen IDs; leere Werte fehlen als Schlüssel.
    values_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict
    )
    # P6 (1.18): Herkunft des Eintrags. NULL = in hocX gepflegt; 'hitobito' = aus einer Verbindung
    # (Rollen → Funktion) übernommen und darum in hocX gesperrt (entry_is_managed, 409 hitobito_managed).
    source: Mapped[str | None] = mapped_column(Text)
    # Stabiler Schlüssel der Quelle, z. B. "<connection_id>:<role_type>" (eindeutig je Liste).
    source_key: Mapped[str | None] = mapped_column(Text)
    # Import-Stapel (1.20, T6): «Rückgängig» löscht angelegte, seither unveränderte Einträge des Stapels
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger)


class ListAssignment(Base):
    """Zuweisungs-Journal (1.17, P3, Migration 1520): wer von wann bis wann einem Eintrag einer
    Profil-Liste zugewiesen war. Abgeleitet aus den Listeneinträgen (services/list_profile_service.py),
    nie von Hand bearbeitet. ``valid_from`` leer = «seit unbekannt», ``valid_to`` leer = läuft.
    ``label_text``/``column_title``: Bezeichnung des Eintrags und Spaltentitel beim letzten Abgleich,
    damit gelöschte Einträge lesbar bleiben (``list_entry_id`` dann NULL)."""

    __tablename__ = "list_assignment"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "list_definition_id"], ["list_definition.tenant_id", "list_definition.id"],
                             ondelete="CASCADE", name="fk_list_assignment_list"),
        ForeignKeyConstraint(["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE", name="fk_list_assignment_user"),
        CheckConstraint("valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from", name="ck_list_assignment_period"),
        CheckConstraint("origin IN ('sync', 'manual')", name="ck_list_assignment_origin"),
        CheckConstraint("char_length(coalesce(note, '')) <= 200", name="ck_list_assignment_note"),
        Index("idx_list_assignment_user", "tenant_id", "user_id"),
        Index("idx_list_assignment_list", "tenant_id", "list_definition_id"),
        Index("idx_list_assignment_running", "list_definition_id", postgresql_where=text("valid_to IS NULL")),
        Index("uq_list_assignment_running", "list_entry_id", "column_key", "user_id", unique=True,
              postgresql_where=text("valid_to IS NULL AND list_entry_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    list_definition_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    list_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("list_entry.id", ondelete="SET NULL"))
    column_key: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    label_text: Mapped[str | None] = mapped_column(Text)
    column_title: Mapped[str | None] = mapped_column(Text)
    # P10 (1810): von Hand pflegbarer Verlauf. ``manual``-Zeilen rührt der Nachtlauf nie an.
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'sync'"), default="sync")
    # Korrigierter Beginn einer laufenden ``sync``-Zeile; Vorrang in «Seit», wenn gefüllt.
    manual_valid_from: Mapped[date | None] = mapped_column(Date)
    edited_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL", name="fk_list_assignment_edited_by"))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class DocumentAsset(Base, TimestampMixin):
    """Hochgeladene Datei des Document Studio: Bild (Logo, Briefkopf, Hintergrund, Wasserzeichen,
    Grafik) oder Schrift. Kein Code. Brand-Profile und Vorlagen referenzieren Assets über ihre
    ``public_id``; aufgelöst wird immer mandantengebunden."""

    __tablename__ = "document_asset"
    __table_args__ = (
        CheckConstraint("kind IN ('image', 'font')", name="ck_document_asset_kind"),
        CheckConstraint(
            "category IN ('logo', 'letterhead', 'background', 'watermark', 'graphic', 'image', 'font')",
            name="ck_document_asset_category",
        ),
        Index("idx_document_asset_tenant", "tenant_id", "kind"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'image'"), default="image")
    name: Mapped[str] = mapped_column(Text, nullable=False)
    original_name: Mapped[str | None] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(Text)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str | None] = mapped_column(Text)
    width_px: Mapped[int | None] = mapped_column(Integer)
    height_px: Mapped[int | None] = mapped_column(Integer)
    # Familienname aus der Schriftdatei (nur kind='font')
    font_family: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Eigene Schriften: Lizenz beim Hochladen bestätigt (Migration 0850)
    license_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    license_confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL", name="fk_document_asset_license_confirmed_by"))
    # Spiegel des Organisationslogos in der Bibliothek (Migration 1030, documents/tenant_logo.py):
    # Pfad des Profilbilds, aus dem die Datei zuletzt übernommen wurde; höchstens einer je Mandant
    tenant_logo_source: Mapped[str | None] = mapped_column(Text)


class TenantOrganizationDetails(Base):
    """Stammdaten der Organisation für Dokumente (Fusszeile) und später die QR-Rechnung (Migration
    1030): Adresse in Teilen, Kontakt, Bank/IBAN, UID/Handelsregister, freier Text. Eine Zeile je
    Mandant; fehlt sie, sind alle Angaben leer. Prüfung der Formate in
    services/organization_details_service.py. Bank/IBAN sind intern: Ausgabe nur in der Fusszeile
    von Dokumenten, nicht über den Claude-Connector."""

    __tablename__ = "tenant_organization_details"

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    street: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    house_number: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    # Adresszusatz (c/o, Postfach) bzw. nicht zerlegbare Adresse aus dem Bestand
    address_extra: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    postal_code: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    city: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    country: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CH'"), default="CH")
    phone: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    email: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    website: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    bank_name: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    iban: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    uid: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    footer_note: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class DocumentBrand(Base, TimestampMixin, UpdatedAtMixin):
    """Brand-Profil (Corporate Design) eines Mandanten. Der Inhalt steht in unveränderlichen
    Revisionen (document_brand_revision); ``current_revision`` ist die gültige. ``lock_version``
    erkennt parallele Bearbeitung (optimistische Sperre)."""

    __tablename__ = "document_brand"
    __table_args__ = (
        CheckConstraint("current_revision >= 1", name="ck_document_brand_revision_positive"),
        Index("idx_document_brand_tenant", "tenant_id"),
        Index("uq_document_brand_default", "tenant_id", unique=True, postgresql_where=text("is_default")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    # Standardprofil ohne eigenen Namen: zeigt den aktuellen Organisationsnamen (0841,
    # brand_service.display_name); eine manuelle Umbenennung setzt es zurück
    name_follows_tenant: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    current_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class DocumentBrandRevision(Base):
    """Unveränderlicher Stand eines Brand-Profils (app.documents.brand.BrandTokens). Jede
    gespeicherte Änderung erzeugt eine neue Revision; Exporte halten die verwendete fest."""

    __tablename__ = "document_brand_revision"
    __table_args__ = (UniqueConstraint("brand_id", "revision", name="uq_document_brand_revision"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    brand_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("document_brand.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    tokens_hash: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class DocumentTemplate(Base, TimestampMixin, UpdatedAtMixin):
    """Dokumentvorlage des Document Studio. ``tenant_id`` NULL = Systemvorlage von hocX
    (``system_key``, nie direkt überschreibbar). ``origin``: system / tenant (eigene Vorlage) /
    copy (angepasste Kopie einer Systemvorlage, ``source_template_id``). Der Inhalt steht in
    Revisionen; ``published_revision_id`` ist die für Exporte gültige."""

    __tablename__ = "document_template"
    __table_args__ = (
        CheckConstraint("origin IN ('system', 'tenant', 'copy')", name="ck_document_template_origin"),
        CheckConstraint("status IN ('active', 'archived')", name="ck_document_template_status"),
        CheckConstraint("(tenant_id IS NULL) = (origin = 'system')", name="ck_document_template_system_tenant"),
        Index("idx_document_template_tenant", "tenant_id", "document_type"),
        Index("uq_document_template_system_key", "system_key", unique=True, postgresql_where=text("system_key IS NOT NULL")),
        Index("uq_document_template_platform_default", "document_type", unique=True, postgresql_where=text("tenant_id IS NULL AND is_platform_default")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"))
    system_key: Mapped[str | None] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'tenant'"), default="tenant")
    source_template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_template.id", ondelete="SET NULL"))
    source_revision_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_template_revision.id", ondelete="SET NULL", use_alter=True))
    # Übernommenes Katalog-Design (app.documents.examples), z. B. «alpin»
    catalog_key: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    document_type: Mapped[str] = mapped_column(Text, nullable=False)
    variant: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'general'"), default="general")
    # Brand-Profil der Vorlage; NULL = Standard-Brand des exportierenden Mandanten
    brand_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_brand.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'"), default="active")
    published_revision_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_template_revision.id", ondelete="SET NULL", use_alter=True))
    # Plattform-Standard je Dokumenttyp (nur Systemvorlagen)
    is_platform_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class DocumentTemplateRevision(Base):
    """Revision einer Dokumentvorlage. ``draft`` (höchstens eine je Vorlage, per Autosave
    bearbeitbar, ``lock_version`` gegen parallele Änderungen), ``published`` (gültig für
    Exporte) und ``superseded`` (frühere Veröffentlichung). Veröffentlichte und abgelöste
    Revisionen sind unveränderlich (DB-Trigger ``trg_document_template_revision_immutable``).
    ``content_json`` folgt app.documents.layout.TemplateContent."""

    __tablename__ = "document_template_revision"
    __table_args__ = (
        UniqueConstraint("template_id", "revision_no", name="uq_document_template_revision_no"),
        CheckConstraint("status IN ('draft', 'published', 'superseded')", name="ck_document_template_revision_status"),
        CheckConstraint("brand_mode IN ('follow', 'pinned')", name="ck_document_template_revision_brand_mode"),
        Index("uq_document_template_revision_draft", "template_id", unique=True, postgresql_where=text("status = 'draft'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    template_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("document_template.id", ondelete="CASCADE"), nullable=False)
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"), default="draft")
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    # follow = aktuelle Revision des Brand-Profils, pinned = beim Veröffentlichen festgehaltene
    brand_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'follow'"), default="follow")
    brand_revision_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_brand_revision.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # 1.16 (T2): Entwurf, den mehr als eine Person geändert hat. Bleibt gesetzt, auch wenn die anlegende
    # Person wieder zuletzt speichert; sonst würden fremde Änderungen als «eigene» mitveröffentlicht.
    shared_draft: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)


class DocumentComponent(Base, TimestampMixin, UpdatedAtMixin):
    """Wiederverwendbare Komponente eines Mandanten (ein Layoutknoten mit Kindern, z. B. ein
    eigener Briefkopf). Vorlagen verweisen über ``component_ref`` darauf."""

    __tablename__ = "document_component"
    __table_args__ = (Index("idx_document_component_tenant", "tenant_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'general'"), default="general")
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    node_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class DocumentTemplateAssignment(Base):
    """Standardvorlage je Dokumenttyp eines Mandanten, optional nur für eine Protokollvorlage
    (``protocol_template_id``). Priorität beim Export: explizit gewählt > Zuweisung der
    Protokollvorlage > Mandanten-Standard > Plattform-Standard (siehe template_service)."""

    __tablename__ = "document_template_assignment"
    __table_args__ = (
        CheckConstraint(
            "document_template_id IS NOT NULL OR brand_id IS NOT NULL", name="ck_document_template_assignment_target"
        ),
        Index(
            "uq_document_template_assignment_tenant",
            "tenant_id",
            "document_type",
            unique=True,
            postgresql_where=text("protocol_template_id IS NULL"),
        ),
        Index(
            "uq_document_template_assignment_protocol_template",
            "tenant_id",
            "document_type",
            "protocol_template_id",
            unique=True,
            postgresql_where=text("protocol_template_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    document_type: Mapped[str] = mapped_column(Text, nullable=False)
    protocol_template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("template.id", ondelete="CASCADE"))
    # Vorlage und/oder Brand-Profil (z. B. eigenes Logo für eine Untergruppe); NULL = nächste Stufe
    document_template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_template.id", ondelete="CASCADE"))
    brand_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_brand.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class DocumentExport(Base, TimestampMixin, ClassificationMixin):
    """Ein Datensatz pro erzeugtem PDF. ``public_id`` ist die Dokument-ID im PDF (Fusszeile,
    XMP). Hält fest, womit das PDF entstand: Inhalts-Hash (fachlicher Inhalt), Design-Hash
    (Vorlagenrevision, Brand-Revision, Assets), Vorlagen- und Brand-Revision und Sprache."""

    __tablename__ = "document_export"
    __table_args__ = (
        Index("idx_document_export_protocol", "protocol_id", "created_at"),
        Index("idx_document_export_tenant", "tenant_id", "created_at"),
        Index("idx_document_export_stored_file", "stored_file_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    protocol_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"))
    document_type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    version_label: Mapped[str | None] = mapped_column(Text)
    version_major: Mapped[int | None] = mapped_column(Integer)
    version_minor: Mapped[int | None] = mapped_column(Integer)
    content_hash: Mapped[str | None] = mapped_column(Text)
    design_hash: Mapped[str | None] = mapped_column(Text)
    template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_template.id", ondelete="SET NULL"))
    template_revision_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_template_revision.id", ondelete="SET NULL"))
    brand_revision_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("document_brand_revision.id", ondelete="SET NULL"))
    options_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    language: Mapped[str | None] = mapped_column(Text)
    stored_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="SET NULL"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))



class DocumentRegistry(Base):
    """Register aller ausgelieferten PDFs: SHA-256 der exakt ausgelieferten Bytes. Dauerhaft -
    der Retention-Job löscht nur Dateien, nie Einträge; nur das Löschen des Mandanten entfernt
    sie. public_id = Dokument-ID im PDF (= document_export.public_id). Öffentlich geprüft wird
    ausschliesslich über die Funktion verify_document (Migration 0117)."""

    __tablename__ = "document_registry"
    __table_args__ = (
        UniqueConstraint("sha256", name="uq_document_registry_sha256"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_document_registry_sha256"),
        Index("idx_document_registry_tenant", "tenant_id", "created_at"),
        Index("idx_document_registry_source_version", "tenant_id", "source_public_id", "version_major", "version_minor"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    document_type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    status_code: Mapped[str | None] = mapped_column(Text)
    version_major: Mapped[int | None] = mapped_column(Integer)
    version_minor: Mapped[int | None] = mapped_column(Integer)
    version_label: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str | None] = mapped_column(Text)
    # Design-Hash (Vorlage, Brand, Assets) - nur informativ, geprüft wird über sha256
    design_hash: Mapped[str | None] = mapped_column(Text)
    # public_id des Protokolls, bewusst ohne FK (überlebt Löschen und Mandanten-Umzug)
    source_public_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # TYPST-007: aus einem Archiv importiert, ohne dass dessen PDF diesen Hash belegt hätte
    # (Migration 0119_registry_import_unverified); die Prüfseite kennzeichnet solche Einträge.
    import_unverified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # STUDIO-007: Titel beim Export abweichend vom Protokoll gesetzt (Migration 0120)
    title_overridden: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Je Seite ein gesalzener Fingerabdruck des Texts (documents/page_fingerprints.py, Prüfseite)
    page_fingerprints: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    # Klassifizierung beim Erzeugen (Migration 1240, K8): ab «vertraulich» zeigt die Prüfseite nur
    # «echt», ohne Titel, Status, Version und Datum; die View nimmt zusätzlich die aktuelle Stufe
    # von Export und Protokoll (Maximum)
    classification: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"), default=1)


class IdentityVerificationRequest(Base):
    """Antrag eines Mandanten-Admins auf Bestätigung der Organisation durch hocX. Ein
    Plattform-Admin bestätigt (setzt tenant.identity_verified_*) oder lehnt mit Begründung ab.
    Höchstens ein offener Antrag je Mandant; der Verlauf bleibt erhalten."""

    __tablename__ = "identity_verification_request"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'withdrawn')", name="ck_identity_verification_request_status"),
        Index("uq_identity_verification_request_pending", "tenant_id", unique=True, postgresql_where=text("status = 'pending'")),
        Index("idx_identity_verification_request_tenant", "tenant_id", "requested_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    tenant_name: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    decided_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)


class NonprofitConfirmation(Base):
    """Bestätigung der Nonprofit-Angaben durch einen Mandanten-Admin (0721, alle 2 Jahre). Verlängert
    die Zulassung sofort; der Plattform-Admin nimmt sie im Adminportal zur Kenntnis."""

    __tablename__ = "nonprofit_confirmation"
    __table_args__ = (
        CheckConstraint(
            "legal_form IN ('association', 'foundation', 'cooperative', 'group', 'other')", name="ck_nonprofit_confirmation_legal_form"
        ),
        Index("idx_nonprofit_confirmation_tenant", "tenant_id", "confirmed_at"),
        Index("idx_nonprofit_confirmation_open", "confirmed_at", postgresql_where=text("acknowledged_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    tenant_name: Mapped[str] = mapped_column(Text, nullable=False)
    legal_form: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    contribution: Mapped[str] = mapped_column(Text, nullable=False)
    areas: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"), default=list)
    website_url: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[str | None] = mapped_column(Text)
    contact_name: Mapped[str] = mapped_column(Text, nullable=False)
    contact_role: Mapped[str] = mapped_column(Text, nullable=False)
    # Angaben gegenüber dem letzten Stand (Antrag bzw. vorherige Bestätigung) geändert
    changed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    previous_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0722: nach Ablauf bestätigt - Antrag auf Verlängerung, der Plattform-Admin entscheidet
    renewal_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))


class NonprofitApplication(Base):
    """Antrag eines Mandanten-Admins auf hocX Nonprofit (0720). Ein Plattform-Admin genehmigt
    (setzt tenant.nonprofit_approved_* und verifiziert die Organisation im selben Schritt) oder
    lehnt mit Begründung ab. Höchstens ein offener Antrag je Mandant; der Verlauf bleibt."""

    __tablename__ = "nonprofit_application"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'withdrawn')", name="ck_nonprofit_application_status"),
        CheckConstraint(
            "legal_form IN ('association', 'foundation', 'cooperative', 'group', 'other')", name="ck_nonprofit_application_legal_form"
        ),
        CheckConstraint("confirms_no_profit AND confirms_volunteer_led", name="ck_nonprofit_application_confirmed"),
        Index("uq_nonprofit_application_pending", "tenant_id", unique=True, postgresql_where=text("status = 'pending'")),
        Index("idx_nonprofit_application_tenant", "tenant_id", "requested_at"),
        Index("idx_nonprofit_application_status", "status", "requested_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    tenant_name: Mapped[str] = mapped_column(Text, nullable=False)
    legal_form: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    contribution: Mapped[str] = mapped_column(Text, nullable=False)
    areas: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"), default=list)
    website_url: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[str | None] = mapped_column(Text)
    contact_name: Mapped[str] = mapped_column(Text, nullable=False)
    contact_role: Mapped[str] = mapped_column(Text, nullable=False)
    confirms_no_profit: Mapped[bool] = mapped_column(Boolean, nullable=False)
    confirms_volunteer_led: Mapped[bool] = mapped_column(Boolean, nullable=False)
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    decided_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)


class NonprofitDraft(Base):
    """Entwurf des Nonprofit-Antrags (0930): höchstens einer je Mandant, sichtbar für alle Administratoren
    der Organisation (nicht für das Adminportal). Dieselben Felder wie der Antrag, ohne Pflichtprüfung;
    die beiden Bestätigungen werden nicht gespeichert."""

    __tablename__ = "nonprofit_draft"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False, unique=True)
    legal_form: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    purpose: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    contribution: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    areas: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"), default=list)
    website_url: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    evidence: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    contact_name: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    contact_role: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class ElementType(Base):
    __tablename__ = "element_type"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)


class RenderType(Base):
    __tablename__ = "render_type"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)


class Template(Base, TimestampMixin, UpdatedAtMixin, ClassificationMixin):
    __tablename__ = "template"
    __table_args__ = (
        CheckConstraint("version >= 1", name="ck_template_version_positive"),
        CheckConstraint("status IN ('active', 'archived')", name="ck_template_status"),
        Index("idx_template_tenant", "tenant_id"),
        Index("idx_template_status", "status"),
        Index("idx_template_created_by", "created_by"),
        Index("idx_template_cycle_config", "cycle_config_id"),
        CheckConstraint("fine_amount_late >= 0 AND fine_amount_absent >= 0", name="ck_template_fine_amounts"),
        Index("idx_template_fine_account", "fine_account_id", postgresql_where=text("fine_account_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    next_event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    last_event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    todo_due_event_tag: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    protocol_number_pattern: Mapped[str | None] = mapped_column(Text)
    title_pattern: Mapped[str | None] = mapped_column(Text)
    auto_create_next_protocol: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    cycle_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cycle_config.id", ondelete="SET NULL"))
    cycle_config: Mapped[CycleConfig | None] = relationship("CycleConfig", foreign_keys="Template.cycle_config_id", lazy="selectin")
    # Klassifizierung (1.15, Migration 1020): Protokolle dieser Vorlage dürfen trotz Bussen,
    # Personal- oder Gesundheitsdaten «intern» bleiben. Wirkt nur, solange die Organisation das
    # erlaubt (tenant.classification_sensitive_internal_allowed); content_access.content_minimum.
    sensitive_content_internal: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Standard-Lesekreis neuer Protokolle dieser Vorlage (1.15, K2, Migration 1070; Fremdschlüssel
    # über (tenant_id, default_reading_circle_id) auf circle). Ein neues Protokoll übernimmt ihn per
    # Trigger trg_protocol_default_reading_circle.
    default_reading_circle_id: Mapped[int | None] = mapped_column(BigInteger)
    # Anwesenheit pro Termin (1.16, Migration 1200): Vorgaben für Termine der Protokolle dieser
    # Vorlage - «Anwesenheit erfassen» (zusätzlich zum Anwesenheitsblock), Einladungskreis
    # (Fremdschlüssel über tenant_id auf circle) und Abmeldefrist in Stunden vor Beginn.
    attendance_enabled_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    default_invitation_circle_id: Mapped[int | None] = mapped_column(BigInteger)
    rsvp_deadline_hours: Mapped[int | None] = mapped_column(Integer)
    # Eigene Erinnerungszeitpunkte der Vorlage (1.19, Migration 2370): {"days": [...], "audience": ...|null};
    # NULL = Vorgabe der Organisation (notifications/event_reminders.py)
    reminder_config: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Eigener Bussentarif der Vorlage (0137, FAR-002). False = Mandantentarif (FineTariff) gilt;
    # gelesen in fine_tariff_service.tariff_block_values, live für alle Protokolle der Vorlage.
    fine_tariff_override: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    fine_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="SET NULL"))
    fine_amount_late: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False, server_default=text("0"))
    fine_amount_absent: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False, server_default=text("0"))
    # Projekt (1.19 P1, Migration 2000_project_core): typisierte Verknüpfung, mandantengleicher FK, ON DELETE SET NULL
    project_id: Mapped[int | None] = mapped_column(BigInteger)


class TemplateParticipant(Base, TimestampMixin):
    __tablename__ = "template_participant"
    __table_args__ = (
        PrimaryKeyConstraint("template_id", "participant_id", name="pk_template_participant"),
        Index("idx_template_participant_template", "template_id"),
        Index("idx_template_participant_participant", "participant_id"),
    )

    template_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("template.id", ondelete="CASCADE"), nullable=False)
    participant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    exclude_from_attendance: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))


class UserTemplateAccess(Base, TimestampMixin):
    __tablename__ = "user_template_access"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "template_id", name="pk_user_template_access"),
        Index("idx_user_template_access_tenant_user", "tenant_id", "user_id"),
        Index("idx_user_template_access_template", "template_id"),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    template_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("template.id", ondelete="CASCADE"), nullable=False)


class UserProtocolAccess(Base, TimestampMixin):
    __tablename__ = "user_protocol_access"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "protocol_id", name="pk_user_protocol_access"),
        Index("idx_user_protocol_access_tenant_user", "tenant_id", "user_id"),
        Index("idx_user_protocol_access_protocol", "protocol_id"),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    protocol_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"), nullable=False)


class ElementDefinition(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "element_definition"
    __table_args__ = (
        Index("idx_element_definition_tenant", "tenant_id"),
        Index("idx_element_definition_type", "element_type_id"),
        Index("idx_element_definition_render_type", "render_type_id"),
        Index("idx_element_definition_configuration_gin", "configuration_json", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    element_type_id: Mapped[int] = mapped_column(SmallInteger, ForeignKey("element_type.id", ondelete="RESTRICT"), nullable=False)
    render_type_id: Mapped[int] = mapped_column(SmallInteger, ForeignKey("render_type.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    display_title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    is_editable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    allows_multiple_values: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    export_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    configuration_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    # Wiederverwendbarer «eigener Baustein» (Bibliothek) oder Einzelstück einer Vorlage (0155)
    is_library: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"), default=True)


class TemplateElement(Base, TimestampMixin):
    __tablename__ = "template_element"
    __table_args__ = (
        UniqueConstraint("template_id", "sort_index", name="uq_template_element_template_sort"),
        Index("idx_template_element_template_sort", "template_id", "sort_index"),
        Index("idx_template_element_configuration_gin", "configuration_json", postgresql_using="gin"),
        Index("idx_template_element_element_definition", "element_definition_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    template_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("template.id", ondelete="CASCADE"), nullable=False)
    element_definition_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("element_definition.id", ondelete="RESTRICT"), nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_name: Mapped[str] = mapped_column(Text, nullable=False)
    section_order: Mapped[int | None] = mapped_column(Integer)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    is_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    export_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    configuration_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)


class TemplateElementBlock(Base, TimestampMixin):
    __tablename__ = "template_element_block"
    __table_args__ = (
        UniqueConstraint("template_element_id", "sort_index", name="uq_template_element_block_sort"),
        Index("idx_template_element_block_sort", "template_element_id", "sort_index"),
        Index("idx_template_element_block_configuration_gin", "configuration_override_json", postgresql_using="gin"),
        Index("idx_template_element_block_element_definition", "element_definition_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    template_element_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("template_element.id", ondelete="CASCADE"), nullable=False)
    element_definition_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("element_definition.id", ondelete="RESTRICT"), nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False)
    render_order: Mapped[int | None] = mapped_column(Integer)
    block_title: Mapped[str | None] = mapped_column(Text)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    is_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    export_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    configuration_override_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)


Index("idx_template_element_block_render", TemplateElementBlock.template_element_id, text("COALESCE(render_order, sort_index)"))


class Protocol(Base, TimestampMixin, UpdatedAtMixin, ClassificationMixin, PublicationMixin):
    __tablename__ = "protocol"
    __table_args__ = (
        UniqueConstraint("tenant_id", "protocol_number", name="uq_protocol_tenant_number"),
        CheckConstraint("status IN ('geplant', 'vorbereitet', 'durchgeführt', 'abgeschlossen')", name="ck_protocol_status"),
        Index("idx_protocol_tenant_date", "tenant_id", "protocol_date"),
        Index("idx_protocol_template", "template_id"),
        Index("idx_protocol_event", "event_id"),
        Index("uq_protocol_event_template", "event_id", "template_id", unique=True),
        ForeignKeyConstraint(["tenant_id", "event_id"], ["event.tenant_id", "event.id"], name="fk_protocol_event"),
        Index("idx_protocol_status", "status"),
        Index("idx_protocol_created_by", "created_by"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    template_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("template.id", ondelete="RESTRICT"), nullable=False)
    template_version: Mapped[int] = mapped_column(Integer, nullable=False)
    protocol_number: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    protocol_date: Mapped[date] = mapped_column(Date, nullable=False)
    # Pflicht seit 1.16 (Q4, Migration 1200): Fremdschlüssel über (tenant_id, event_id), höchstens ein
    # Protokoll je Vorlage und Termin. Ohne Angabe legt trg_protocol_ensure_event einen Termin an.
    event_id: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=FetchedValue())
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'geplant'"))
    version_major: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    version_minor: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    version_final_minor: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    session_notes: Mapped[str | None] = mapped_column(Text)
    track_changes_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Stand aller Todos beim Abschliessen (siehe ProtocolTodoService.build_protocol_snapshot);
    # NULL solange nicht abgeschlossen bzw. nach dem Zurücksetzen.
    todos_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Reihenfolge der Traktanden im Protokoll geändert (0270): Vorlagen-Abgleich behält sie
    agenda_order_customized: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Lesekreis (1.15, K2, Migration 1070): NULL = bisherige Leseregel; gesetzt = für Leser ohne
    # «Entwürfe ansehen» allein massgebend, nur abgeschlossene Protokolle
    # (services/protocol_read_scope.py). Fremdschlüssel über (tenant_id, reading_circle_id).
    reading_circle_id: Mapped[int | None] = mapped_column(BigInteger)
    # Klassifizierung (1.15, K3, Migration 1100): Stufe, die der Inhalt verlangt (ohne Ausnahme der
    # Organisation/Vorlage), festgehalten beim Abschluss; classification_auto = Mindeststufe aus dem
    # Inhalt beim Abschluss anwenden (Bestand false). services/protocol_classification.py.
    classification_content: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"), default=0)
    classification_auto: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"), default=True)
    # Projekt (1.19 P1, Migration 2000_project_core): typisierte Verknüpfung, mandantengleicher FK, ON DELETE SET NULL
    project_id: Mapped[int | None] = mapped_column(BigInteger)


class ProtocolElement(Base, TimestampMixin):
    __tablename__ = "protocol_element"
    __table_args__ = (
        UniqueConstraint("protocol_id", "sort_index", name="uq_protocol_element_protocol_sort"),
        Index("idx_protocol_element_template_element", "template_element_id"),
        CheckConstraint("origin IN ('template', 'protocol', 'session', 'import')", name="ck_protocol_element_origin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    protocol_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"), nullable=False)
    template_element_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("template_element.id", ondelete="SET NULL"))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_name_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    section_order_snapshot: Mapped[int | None] = mapped_column(Integer)
    is_required_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    is_visible_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    export_visible_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    element_title_snapshot: Mapped[str | None] = mapped_column(Text)
    responsible_assignments_snapshot: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    responsible_name_display_mode: Mapped[str | None] = mapped_column(Text)
    # Herkunft (0270): template | protocol (im Editor hinzugefügt) | session (Sitzungsnotizen) | import
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'template'"), default="template")
    # Titel laut Vorlage, sobald im Protokoll umbenannt (NULL = nicht umbenannt); der Abgleich behält den eigenen Titel
    template_title_snapshot: Mapped[str | None] = mapped_column(Text)
    # Sichtbarkeit im Protokoll geändert; der Vorlagen-Abgleich übernimmt dann nicht die der Vorlage
    visibility_customized: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)


class ProtocolElementBlock(Base, TimestampMixin):
    __tablename__ = "protocol_element_block"
    __table_args__ = (
        UniqueConstraint("protocol_element_id", "sort_index", name="uq_protocol_element_block_sort"),
        Index("idx_protocol_element_block_type", "element_type_id"),
        Index("idx_protocol_element_block_element_definition", "element_definition_id"),
        Index("idx_protocol_element_block_render_type", "render_type_id"),
        Index("idx_protocol_element_block_template_element_block", "template_element_block_id"),
        CheckConstraint("origin IN ('template', 'protocol')", name="ck_protocol_element_block_origin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    protocol_element_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol_element.id", ondelete="CASCADE"), nullable=False)
    template_element_block_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("template_element_block.id", ondelete="SET NULL"))
    element_definition_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("element_definition.id", ondelete="SET NULL"))
    element_type_id: Mapped[int] = mapped_column(SmallInteger, ForeignKey("element_type.id", ondelete="RESTRICT"), nullable=False)
    render_type_id: Mapped[int] = mapped_column(SmallInteger, ForeignKey("render_type.id", ondelete="RESTRICT"), nullable=False)
    title_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    display_title_snapshot: Mapped[str | None] = mapped_column(Text)
    description_snapshot: Mapped[str | None] = mapped_column(Text)
    block_title_snapshot: Mapped[str | None] = mapped_column(Text)
    is_editable_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False)
    allows_multiple_values_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False)
    render_order: Mapped[int | None] = mapped_column(Integer)
    is_required_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    is_visible_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    export_visible_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    configuration_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    # Zählt jede Änderung von configuration_snapshot_json (Trigger, Migration 0149) - optimistische
    # Sperre des Konfigurations-PATCH. FetchedValue: nach jedem UPDATE neu laden.
    config_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), server_onupdate=FetchedValue())
    # Herkunft (1320): template (aus der Vorlage) | protocol (im Editor angelegt, löschbar, der Abgleich behält ihn)
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'template'"), default="template")
    # Vorlagen-Block in diesem Protokoll angepasst (Titel, im PDF, Einstellungen): der Abgleich überschreibt ihn nicht
    config_customized: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Stand der Vorlage beim ersten Anpassen: {"block_title", "export_visible", "config"} für «zurücksetzen»
    template_config_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


Index("idx_protocol_element_block_render", ProtocolElementBlock.protocol_element_id, text("COALESCE(render_order, sort_index)"))


class StoredFile(Base, TimestampMixin, ClassificationMixin, PublicationMixin):
    __tablename__ = "stored_file"
    __table_args__ = (
        Index("idx_stored_file_tenant_checksum", "tenant_id", "checksum_sha256"),
        Index("idx_stored_file_tenant_source_checksum", "tenant_id", "source_checksum_sha256"),
        Index("idx_stored_file_tenant", "tenant_id"),
        Index("idx_stored_file_tags_gin", "tags", postgresql_using="gin"),
        Index("idx_stored_file_created_by", "created_by"),
        Index(
            "idx_stored_file_scan_status_pending",
            "scan_status",
            postgresql_where=text("scan_status <> 'clean'"),
        ),
        Index("idx_stored_file_tenant_gps", "tenant_id", postgresql_where=text("gps_latitude IS NOT NULL")),
        Index("idx_stored_file_trash", "tenant_id", "deleted_at", postgresql_where=text("deleted_at IS NOT NULL")),
        Index(
            "idx_stored_file_metadata_backfill",
            "id",
            postgresql_where=text("metadata_scanned_at IS NULL AND mime_type LIKE 'image/%'"),
        ),
        CheckConstraint("(gps_latitude IS NULL) = (gps_longitude IS NULL)", name="ck_stored_file_gps_pair"),
        CheckConstraint(
            "gps_latitude IS NULL OR (gps_latitude BETWEEN -90 AND 90 AND gps_longitude BETWEEN -180 AND 180)",
            name="ck_stored_file_gps_range",
        ),
        CheckConstraint(
            "gps_direction_deg IS NULL OR (gps_direction_deg >= 0 AND gps_direction_deg < 360)",
            name="ck_stored_file_gps_direction",
        ),
        CheckConstraint(
            "(exif_taken_source IS NULL OR exif_taken_source IN ('server', 'client', 'backfill'))"
            " AND (gps_source IS NULL OR gps_source IN ('server', 'client', 'backfill'))",
            name="ck_stored_file_metadata_source",
        ),
        CheckConstraint(
            "capture_corrected_at IS NOT NULL OR capture_corrected_has_time = false",
            name="ck_stored_file_capture_corrected_time",
        ),
        CheckConstraint(
            "capture_file_state IS NULL OR capture_file_state IN ('pending', 'written', 'unsupported', 'failed')",
            name="ck_stored_file_capture_file_state",
        ),
        Index("idx_stored_file_capture_file_pending", "id", postgresql_where=text("capture_file_state = 'pending'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Kontext (Migration 0189, Plan «Berechtigungen» Phase 2): protokoll | abgabe | album | ablage,
    # gesetzt von der Datenbank (hocx_file_context, Trigger auf den Verknüpfungen). Primärer
    # Kontext = Herkunft; der Zugriff prüft jeden verknüpften Kontext (access_service).
    context_type: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ablage'"))
    context_id: Mapped[int | None] = mapped_column(BigInteger)
    original_name: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(Text)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    checksum_sha256: Mapped[str | None] = mapped_column(Text)
    source_checksum_sha256: Mapped[str | None] = mapped_column(Text)
    perceptual_hash: Mapped[str | None] = mapped_column(Text)
    # Laplacian-variance sharpness and clipped-histogram exposure estimates (see
    # photo_quality.py) - relative ranking signals for the photo-culling "beste Bilder
    # vorschlagen" feature, not an absolute/universal quality bar. None for non-image
    # files and images PIL couldn't decode.
    sharpness_score: Mapped[float | None] = mapped_column(Float)
    exposure_score: Mapped[float | None] = mapped_column(Float)
    # Set by FileService.backfill_missing_quality_scores once it has attempted this file,
    # regardless of whether that attempt could actually produce scores - a file missing
    # from disk (or PIL-undecodable) otherwise left both scores NULL forever, so the same
    # row kept matching that method's "still missing a score" query on every tick,
    # indefinitely (audit fix, 2026-09-17). Same pattern as face_analyzed_at below.
    quality_analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Phase 3 (photo_analysis_job/photo-analysis-worker) - sharpness/exposure of the best
    # detected face region, not the whole image. None if no face was detected, the file
    # isn't an image, or it hasn't been analyzed yet.
    face_quality_score: Mapped[float | None] = mapped_column(Float)
    # Set by the worker once it has processed the file, regardless of whether a face was
    # found - face_quality_score alone can't express "analyzed, no face" vs. "not analyzed
    # yet" since both leave that column NULL.
    face_analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    thumbnail_path: Mapped[str | None] = mapped_column(Text)
    # Original pixel dimensions, captured alongside thumbnail generation (see
    # _generate_thumbnail_bytes/ensure_thumbnail in file_service.py) so the Fotos gallery's
    # masonry grid can reserve each tile's correct aspect-ratio box before the image itself
    # has loaded, instead of the layout jumping as each thumbnail comes in. None for
    # non-images, files PIL couldn't decode, and files uploaded before this column existed
    # whose thumbnail was never regenerated since.
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    # EXIF DateTimeOriginal/DigitizedDateTime (see file_service._extract_image_metadata),
    # persisted at ingest time so it can drive the Fotos gallery's sort/grouping and its
    # auto-link-to-Termin matching (see photo_event_link_service.py) without re-reading
    # every file from disk on each request. None for non-images, images PIL couldn't
    # decode, images without EXIF, and files uploaded before this column existed.
    exif_taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Konvention (seit 0083): exif_taken_at haelt die lokale Uhrzeit der Kamera, gespeichert
    # als waere sie UTC ("floating"), damit cast(... AS date) immer den Kalendertag des
    # Fotografen liefert. Ein vorhandener EXIF-Offset (OffsetTimeOriginal) steht separat hier.
    exif_taken_offset: Mapped[str | None] = mapped_column(Text)
    # "server" (Analyse beim Upload), "client" (vom Browser geliefert, nur fuer konvertierte
    # Bilder ohne serverseitig pruefbares Original) oder "backfill" - siehe image_metadata_service.
    exif_taken_source: Mapped[str | None] = mapped_column(Text)
    # Vom Benutzer geschaetztes Aufnahmedatum - bewusst reines Kalenderdatum ohne Uhrzeit oder
    # Zeitzone, getrennt von exif_taken_at (echt) und created_at (Upload). Prioritaet siehe
    # capture_date.py: exif_taken_at > estimated_taken_on > created_at.
    estimated_taken_on: Mapped[date | None] = mapped_column(Date)
    estimated_taken_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estimated_taken_set_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Vom Benutzer korrigiertes Aufnahmedatum (Migration 0200) - Vorrang vor EXIF und Schaetzung,
    # das EXIF-Datum oben bleibt unveraendert gespeichert ("urspruenglich"). Gleiche Konvention
    # wie exif_taken_at (lokale Zeit als waere sie UTC); ohne Uhrzeit technisch 12:00 und
    # capture_corrected_has_time False. Prioritaet siehe capture_date.py.
    capture_corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    capture_corrected_has_time: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false"), default=False
    )
    capture_corrected_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    capture_corrected_set_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Korrektur auch in der Datei (Migration 0203, services/capture_date_file_sync.py): Rueckweg zu
    # den urspruenglichen Datumsfeldern der Datei (nur beim ersten Schreiben gesetzt, nach dem
    # Wiederherstellen NULL) und Stand des Abgleichs (pending/written/unsupported/failed, NULL =
    # nichts zu tun). Gesetztes capture_exif_original heisst: die Datumsfelder der Datei stammen von
    # hocX und gelten nie als EXIF-Original. Die Anzeige liest nie capture_file_state.
    capture_exif_original: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    capture_file_state: Mapped[str | None] = mapped_column(Text)
    # Weiches Anzeigedatum (1.19 B++, Migration 2350, services/submission_display_date_service.py):
    # Termin-Datum einer Abgabe, gesetzt automatisch für Abgabe-Bilder, deren eigenes Datum ausserhalb
    # des Termins liegt. Reines Kalenderdatum, Vorrang nach capture_corrected_at und vor EXIF
    # (capture_date.py). Ändert die Bilddatei nie; Rückgängig setzt es wieder auf NULL.
    display_date: Mapped[date | None] = mapped_column(Date)
    # GPS (WGS84, Sued/West negativ) fuer eine spaetere Kartenansicht. Als Wert nur ueber
    # berechtigte, mandantengebundene Endpunkte lesbar (/metadata). Exportierte Dateikopien
    # (Download, auch fuer Partner-Mandanten geteilter Alben, und oeffentliche Freigaben, die
    # den Standort teilen) koennen nur in der DB vorhandenes GPS enthalten, siehe
    # image_export_service und UPLOAD_DUPLICATES.md §10/§11.
    gps_latitude: Mapped[float | None] = mapped_column(Float)
    gps_longitude: Mapped[float | None] = mapped_column(Float)
    gps_altitude_m: Mapped[float | None] = mapped_column(Float)
    gps_direction_deg: Mapped[float | None] = mapped_column(Float)
    gps_accuracy_m: Mapped[float | None] = mapped_column(Float)
    gps_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    gps_source: Mapped[str | None] = mapped_column(Text)
    camera_make: Mapped[str | None] = mapped_column(Text)
    camera_model: Mapped[str | None] = mapped_column(Text)
    orientation: Mapped[int | None] = mapped_column(SmallInteger)
    # Letzte serverseitige Metadatenanalyse (Upload oder Backfill) und ihr Ergebnis
    # ("ok", "no_metadata", "unreadable", "missing_file", "source_unavailable") - NULL heisst
    # "noch nie analysiert", der Backfill setzt genau dort an.
    metadata_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_scan_status: Mapped[str | None] = mapped_column(Text)
    scan_status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'clean'"))
    # User-assigned tags for the "Dateien" overview page's filter/editor - separate from the
    # auto-derived "origin tag" (which protocol/submission this file came from,
    # see StoredFileRepository.list_tenant_files), which is computed on read rather than
    # stored here so it always reflects the current protocol number / assignment title.
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    # Keywords (Migration 0217): kurze Suchbegriffe, nur für die Suche (photo_search_doc), nirgends
    # prominent angezeigt. Normalisiert über file_keywords.normalize_keywords.
    keywords: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"), default=list)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Papierkorb (Migration 0199): gesetzt = gelöscht, aber noch nicht endgültig entfernt. Solche
    # Zeilen blendet app/core/trash_scope.py aus jeder ORM-Abfrage aus; endgültig löscht erst
    # file_trash_service (von Hand oder nach TRASH_RETENTION).
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Herkunftsvorgang im Upload-Verlauf (Migration 0250, User-Entscheid E-3). FK (tenant_id,
    # upload_job_id) -> upload_job, ON DELETE SET NULL nur für diese Spalte.
    upload_job_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    # Kürzel der Kamera-Seriennummer (0250, E-13): HMAC je Mandant, nie Klartext - nur für die
    # Kameragruppen im Upload-Verlauf (services/camera_serial.py), nie in API-Antworten.
    camera_serial_key: Mapped[str | None] = mapped_column(Text)
    # Projekt (1.19 P1, Migration 2000_project_core): typisierte Verknüpfung, mandantengleicher FK, ON DELETE SET NULL
    project_id: Mapped[int | None] = mapped_column(BigInteger)


class ProtocolText(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "protocol_text"
    __table_args__ = (Index("idx_protocol_text_protocol_element_block", "protocol_element_block_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    protocol_element_block_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol_element_block.id", ondelete="CASCADE"), nullable=False, unique=True)
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    tracked_baseline_content: Mapped[str | None] = mapped_column(Text)
    tracked_dirty: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)


class ProtocolSearchDoc(Base):
    """Suchindex der Protokolltexte (1.17, Paket W, Migration 1610): eine Zeile je exportsichtbarem
    Textbaustein mit Fundstelle. Nur lesen - geschrieben wird ausschliesslich von den Triggern
    (``hocx_protocol_search_refresh``). Leseregeln (Status, Lesekreis, Stufe) gelten über den Join
    aufs Protokoll, nicht im Index (``claude_access/sources/protocol_search.py``)."""

    __tablename__ = "protocol_search_doc"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    protocol_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"), nullable=False)
    protocol_element_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol_element.id", ondelete="CASCADE"), nullable=False)
    protocol_element_block_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("protocol_element_block.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    element_sort: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    block_sort: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    element_title: Mapped[str | None] = mapped_column(Text)
    block_title: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    haystack: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ProtocolDisplaySnapshot(Base, TimestampMixin):
    __tablename__ = "protocol_display_snapshot"
    __table_args__ = (
        Index("idx_protocol_display_snapshot_protocol_element_block", "protocol_element_block_id"),
        Index("idx_protocol_display_snapshot_json_gin", "snapshot_json", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    protocol_element_block_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol_element_block.id", ondelete="CASCADE"), nullable=False, unique=True)
    source_type: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[str | None] = mapped_column(Text)
    compiled_text: Mapped[str | None] = mapped_column(Text)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)


class TodoStatus(Base):
    __tablename__ = "todo_status"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)


class ProtocolTodo(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "protocol_todo"
    __table_args__ = (
        # Reihenfolge im Block nur für sichtbare Zeilen: Kinder einer Sammelpendenz teilen die
        # Position der Eltern-Pendenz (Migration 0960)
        Index(
            "uq_protocol_todo_block_sort", "protocol_element_block_id", "sort_index",
            unique=True, postgresql_where=text("parent_id IS NULL"),
        ),
        Index("idx_protocol_todo_protocol_element_block", "protocol_element_block_id"),
        Index("idx_protocol_todo_status_due_date", "todo_status_id", "due_date"),
        Index("idx_protocol_todo_assigned_user", "assigned_user_id"),
        Index("idx_protocol_todo_assigned_participant", "assigned_participant_id"),
        Index("idx_protocol_todo_closed_in_protocol", "closed_in_protocol_id"),
        Index("idx_protocol_todo_created_by", "created_by"),
        Index(
            "uq_protocol_todo_package_occurrence",
            "task_package_item_id", "cycle_config_id", "cycle_year", "occurrence_key",
            unique=True,
            postgresql_where=text("task_package_item_id IS NOT NULL"),
        ),
        Index("idx_protocol_todo_cycle", "cycle_config_id", "cycle_year"),
        Index("idx_protocol_todo_parent", "parent_id", postgresql_where=text("parent_id IS NOT NULL")),
        UniqueConstraint("id", "tenant_id", name="uq_protocol_todo_id_tenant"),
        # Kind und Eltern-Pendenz immer im selben Mandanten (Migration 0960)
        ForeignKeyConstraint(
            ["parent_id", "tenant_id"], ["protocol_todo.id", "protocol_todo.tenant_id"],
            name="fk_protocol_todo_parent", ondelete="CASCADE",
        ),
        CheckConstraint("completion_mode IN ('shared', 'individual')", name="ck_protocol_todo_completion_mode"),
        CheckConstraint("parent_id IS NULL OR completion_mode = 'shared'", name="ck_protocol_todo_child_not_collective"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    # Jedes Todo gehört fest einem Mandanten (Migration 0131); der Protokollblock ist optional.
    # Bei Todos mit Block setzt der Trigger trg_protocol_todo_tenant_from_block den Wert aus dem
    # Protokoll - ohne Angabe lässt das ORM die Spalte im INSERT weg und liest sie danach nach.
    tenant_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False, server_default=FetchedValue()
    )
    protocol_element_block_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol_element_block.id", ondelete="CASCADE"))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    task: Mapped[str] = mapped_column(Text, nullable=False)
    assigned_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    assigned_participant_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    todo_status_id: Mapped[int] = mapped_column(SmallInteger, ForeignKey("todo_status.id", ondelete="RESTRICT"), nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date)
    due_event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    due_marker: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reference_link: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    closed_in_protocol_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="SET NULL"))
    submission_assignment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("submission_assignment.id", ondelete="CASCADE"))
    element_ref: Mapped[str | None] = mapped_column(Text)
    tracked_change: Mapped[str | None] = mapped_column(Text)
    tracked_change_before_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    pending_delete: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Instanz einer Paket-Aufgabe (Migration 0111_task_packages): eine Zeile je
    # (Paket-Aufgabe, Zyklus, Zyklusjahr, Wiederholung). overridden_fields listet die Felder,
    # die von Hand geändert wurden und die das Paket darum nicht mehr überschreibt.
    task_package_item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("task_package_item.id", ondelete="SET NULL"))
    cycle_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cycle_config.id", ondelete="SET NULL"))
    cycle_year: Mapped[int | None] = mapped_column(Integer)
    occurrence_key: Mapped[str | None] = mapped_column(Text)
    overridden_fields: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    # Freier Markdown-Text (Migration 0128) - nur im Todo-Popup, nie in Übersicht oder Export.
    notes: Mapped[str | None] = mapped_column(Text)
    # Busse bei Verspätung (Migration 0169): auto = Regeln, rule = feste Regel, fixed = fixer
    # Betrag, none = keine Busse. Siehe app/services/todo_fine_service.py.
    fine_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'auto'"), default="auto")
    fine_rule_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("todo_fine_rule.id", ondelete="SET NULL"))
    fine_fixed_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 2))
    fine_split_mode: Mapped[str | None] = mapped_column(Text)
    # Wann die Busse für den aktuellen Abschluss bewertet (eingefroren) wurde (Migration 0177).
    # NULL = noch nicht bewertet; beim Wiedereröffnen wieder NULL. Ersetzt das Zeitfenster für
    # Abschlüsse durch den Datenbank-Trigger (Abgabebox).
    fine_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Sammelpendenz (Migration 0960, app/services/todo_collective_service.py): «individual» = Eltern-
    # Pendenz ohne eigene Verantwortliche, je Person eine Kind-Pendenz mit parent_id; «shared» = eine
    # Pendenz für alle (bisheriges Verhalten, auch jede Kind-Pendenz).
    parent_id: Mapped[int | None] = mapped_column(BigInteger)
    completion_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'shared'"), default="shared")
    # 1.16 T1 (Migration 1200): Kind einer Sammelpendenz mit eigener Frist (nur ein Datum, von
    # Bearbeitenden gesetzt). Das Verteilen der gemeinsamen Frist überspringt es (todo_collective_service).
    due_is_own: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Projekt (1.19 P1, Migration 2000_project_core): typisierte Verknüpfung, mandantengleicher FK, ON DELETE SET NULL
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    # Übernahme aus einem früheren Termin (1.20, Migration 3040, services/todo_takeover_service.py):
    # Termin, in den übernommen wurde (Pendenz gehört dazu, auch mit eigener Frist), früherer Termin
    # und frühere Pendenz (Verweis statt Dateikopie, Schutz vor doppelter Übernahme). Mandantengleiche
    # FKs, ON DELETE SET NULL nur für die eigene Spalte.
    takeover_event_id: Mapped[int | None] = mapped_column(BigInteger)
    takeover_source_event_id: Mapped[int | None] = mapped_column(BigInteger)
    takeover_source_todo_id: Mapped[int | None] = mapped_column(BigInteger)


class ProtocolTodoAssignee(Base):
    """Weitere Verantwortliche eines Todos (z. B. alle Personen eines Ämtlis). Die erste Person
    steht zusätzlich in protocol_todo.assigned_participant_id, damit ältere Leser weiter
    funktionieren."""

    __tablename__ = "protocol_todo_assignee"
    __table_args__ = (
        PrimaryKeyConstraint("protocol_todo_id", "participant_id", name="pk_protocol_todo_assignee"),
        Index("idx_protocol_todo_assignee_participant", "participant_id"),
    )

    protocol_todo_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol_todo.id", ondelete="CASCADE"), nullable=False)
    participant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)


class ProtocolTodoFile(Base, TimestampMixin):
    """Mit einem Todo verknüpfte, bereits hochgeladene Datei (Migration 0128). Nur im
    Todo-Popup sichtbar, siehe ProtocolTodoService.get_details."""

    __tablename__ = "protocol_todo_file"
    __table_args__ = (
        PrimaryKeyConstraint("protocol_todo_id", "stored_file_id", name="pk_protocol_todo_file"),
        Index("idx_protocol_todo_file_stored_file", "stored_file_id"),
    )

    protocol_todo_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol_todo.id", ondelete="CASCADE"), nullable=False)
    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="CASCADE"), nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)


class AgendaItem(Base, TimestampMixin, UpdatedAtMixin):
    """Anliegen für eine kommende Sitzung (Migration 0153). Wartet ohne protocol_id auf das
    nächste passende Protokoll seiner Vorlage und wird beim Durchführen fest daran gebunden,
    siehe app/services/agenda_item_service.py."""

    __tablename__ = "agenda_item"
    __table_args__ = (
        CheckConstraint("schedule_kind IN ('next_meeting', 'month')", name="ck_agenda_item_schedule_kind"),
        CheckConstraint("origin IN ('submitted', 'editor')", name="ck_agenda_item_origin"),
        Index("idx_agenda_item_tenant", "tenant_id"),
        Index("idx_agenda_item_protocol", "protocol_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    template_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("template.id", ondelete="CASCADE"), nullable=False)
    template_element_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("template_element.id", ondelete="SET NULL"))
    protocol_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="SET NULL"))
    protocol_element_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol_element.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    schedule_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'next_meeting'"))
    scheduled_month: Mapped[date | None] = mapped_column(Date)
    earliest_date: Mapped[date] = mapped_column(Date, nullable=False)
    postponed_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Herkunft (Entscheid E1, Migration 1050): «submitted» = vorab eingereicht (wartet auf ein Protokoll),
    # «editor» = im Editor eines Protokolls erfasst. Bestand gilt als «submitted».
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'submitted'"), default="submitted")


class UserAgendaTemplatePreference(Base):
    """Zuletzt im Anliegen-Popup gewählte Vorlage je Person und Mandant (Migration 0153)."""

    __tablename__ = "user_agenda_template_preference"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("template.id", ondelete="SET NULL"))


class UserDashboardPreference(Base):
    """Persönliches Layout der Übersicht je Person und Mandant (Dashboard-System 1.12, Migration 0600).
    ``layout``: aktiver Schwerpunkt und je Schwerpunkt die Widgets (``services/dashboard_service.py``)."""

    __tablename__ = "user_dashboard_preference"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    layout: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    layout_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class UserUiPreference(Base):
    """Persönliche UI-Einstellung je Person, Mandant und Schlüssel (1.14, Migration 0970), z. B. der
    Ein-/Ausklappzustand der Studio-Leisten. Schlüssel und Wertform nur aus der Allowlist in
    ``services/ui_preference_service.py``."""

    __tablename__ = "user_ui_preference"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class TaskPackage(Base, TimestampMixin, UpdatedAtMixin):
    """Aufgabenpaket (z. B. "Sommerlager"): Sammlung wiederkehrender Aufgaben, die pro Zyklus
    als Todos erzeugt werden. Siehe app/services/task_package_service.py."""

    __tablename__ = "task_package"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_task_package_tenant_name"),
        Index("idx_task_package_tenant", "tenant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"), default=True)


class TaskPackageCycle(Base, TimestampMixin, UpdatedAtMixin):
    """Zuweisung eines Pakets an einen Zyklus ab start_cycle_year (inklusive)."""

    __tablename__ = "task_package_cycle"
    __table_args__ = (
        UniqueConstraint("task_package_id", "cycle_config_id", name="uq_task_package_cycle_package_config"),
        Index("idx_task_package_cycle_config", "cycle_config_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    task_package_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("task_package.id", ondelete="CASCADE"), nullable=False)
    cycle_config_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cycle_config.id", ondelete="CASCADE"), nullable=False)
    start_cycle_year: Mapped[int] = mapped_column(Integer, nullable=False)


class TaskPackageItem(Base, TimestampMixin, UpdatedAtMixin):
    """Eine Aufgabe im Paket. responsible_json hat dieselbe Form wie die Verantwortlichen im
    Protokoll: [{"list_definition_id", "list_entry_id"}] (Ämtli, live aufgelöst) oder
    [{"participant_id"}] (feste Person), jeweils interne IDs."""

    __tablename__ = "task_package_item"
    __table_args__ = (Index("idx_task_package_item_package_sort", "task_package_id", "sort_index"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    task_package_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("task_package.id", ondelete="CASCADE"), nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    task: Mapped[str] = mapped_column(Text, nullable=False)
    reference_link: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    responsible_json: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    recurrence_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{\"type\": \"once\"}'::jsonb"), default=lambda: {"type": "once"}
    )
    due_rule_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{\"type\": \"none\"}'::jsonb"), default=lambda: {"type": "none"}
    )


class ProtocolImage(Base, TimestampMixin):
    __tablename__ = "protocol_image"
    __table_args__ = (
        UniqueConstraint("protocol_element_block_id", "sort_index", name="uq_protocol_image_block_sort"),
        Index("idx_protocol_image_protocol_element_block", "protocol_element_block_id"),
        Index("idx_protocol_image_stored_file", "stored_file_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    protocol_element_block_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol_element_block.id", ondelete="CASCADE"), nullable=False)
    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="RESTRICT"), nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    title: Mapped[str | None] = mapped_column(Text)
    caption: Mapped[str | None] = mapped_column(Text)


class GalleryImage(Base, TimestampMixin):
    """Marks a StoredFile as having been uploaded directly through the "Dateien"/"Fotos"
    gallery upload window - not tied to a protocol block or
    submission upload, the other origins in StoredFileRepository._files_overview_branches.
    Exists as its own join table (rather than a boolean/enum column on StoredFile) purely to
    follow that same "one join table per origin" convention the other three branches use."""
    __tablename__ = "gallery_image"
    __table_args__ = (
        Index("idx_gallery_image_tenant", "tenant_id"),
        Index("idx_gallery_image_event", "event_id"),
        Index("idx_gallery_image_stored_file", "stored_file_id"),
        Index("idx_gallery_image_live_video", "live_video_stored_file_id"),
        Index("idx_gallery_image_cycle_config", "cycle_config_id"),
        Index("idx_gallery_image_submission_assignment", "submission_assignment_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="RESTRICT"), nullable=False)
    # Live Photo: the short H.264 clip (its own StoredFile, no gallery_image row of its own) the
    # Fotos grid plays on hover - see apple_media.py. NULL for every ordinary photo.
    live_video_stored_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="SET NULL"))
    # The Termin this photo belongs to - either the one the uploader targeted in
    # GalleryUploadModal (event_auto_linked False), or one photo_event_link_service matched
    # automatically by comparing the photo's capture date against every Termin's
    # event_date..event_end_date range (event_auto_linked True), either right after upload
    # or retroactively when a matching Termin is created/its dates change. Kept around (it
    # used to be discarded once the file landed in that Termin's auto-album) so the Fotos
    # page's date-grouped headers can show which Termin/Zyklus a given date belongs to.
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    # True when event_id was set by photo_event_link_service's date matching rather than
    # picked explicitly by the uploader - lets that service re-sync (link/unlink) as Termine
    # are created or their dates edited without ever overriding a manual choice.
    event_auto_linked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Bezug of a direct *document* upload on the "Dateien" page (POST /files/document-uploads) -
    # at most one of event_id / cycle_config_id / submission_assignment_id (+ element ref/label)
    # is ever set. Photo uploads don't write these: they link through auto-albums instead
    # (see photo_album_service.py). The element label is snapshotted, like
    # GalleryUploadJob.upload_element_label, so the Bezug column needn't re-resolve it.
    cycle_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cycle_config.id", ondelete="SET NULL"))
    submission_assignment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("submission_assignment.id", ondelete="SET NULL")
    )
    submission_element_ref: Mapped[str | None] = mapped_column(Text)
    submission_element_label: Mapped[str | None] = mapped_column(Text)
    # Über den persönlichen Link zurückgezogen (0181): zählt nicht mehr zum Element
    submission_withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


# ── Finance ───────────────────────────────────────────────────────────────────

class FinanceBook(Base):
    """Finanzbuch einer Organisation (FB, 1730): ein Verein führt beliebig viele unabhängige Bücher
    (Kassen), jedes mit eigener Methode (``cashbook`` = Milchbüchlein oder ``double`` = doppelte
    Buchhaltung), eigenem Kontenrahmen/Kategorienliste, eigenem Geschäftsjahr-Zyklus und eigenem
    Bericht. Genau ein Standard-Buch «Hauptbuch» je Verein (``is_default``, Teilindex
    ``uq_finance_book_default``). Das Buch ist ein fachlicher Filter, **keine** Sicherheitsgrenze
    (RLS bleibt ``tenant_isolation``). Rechte mandantenweit (keine Buch-Mitgliedschaft)."""

    __tablename__ = "finance_book"
    __table_args__ = (
        Index("idx_finance_book_tenant", "tenant_id", "sort_index", "id"),
        Index("idx_finance_book_cycle", "cycle_config_id", postgresql_where=text("cycle_config_id IS NOT NULL")),
        Index("uq_finance_book_default", "tenant_id", unique=True, postgresql_where=text("is_default")),
        CheckConstraint("method IN ('cashbook', 'double')", name="ck_finance_book_method"),
        CheckConstraint("chart IS NULL OR chart IN ('jugendverein', 'verein')", name="ck_finance_book_chart"),
        CheckConstraint("method <> 'double' OR chart IS NOT NULL", name="ck_finance_book_double_chart"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    # Methode je Buch: cashbook (einfaches Kassenbuch) oder double (doppelte Buchhaltung).
    method: Mapped[str] = mapped_column(Text, nullable=False)
    # Kontenrahmen-Vorlage nur bei method=double (jugendverein | verein).
    chart: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"))
    # Eigener Geschäftsjahr-Zyklus je Buch (ohne Kaskade); Standardzyklus löst der Dienst auf.
    cycle_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cycle_config.id"))
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    # Buchweite Rechnungs-Einstellungen (F4, 1740): QR-IBAN (QR-IBAN mit IID 30000-31999 => QRR, sonst
    # SCOR), Nummernkürzel und Zahlungsfrist in Tagen. Gehören zum Buch, nicht zum Mandanten.
    qr_iban: Mapped[str | None] = mapped_column(Text)
    invoice_prefix: Mapped[str | None] = mapped_column(Text)
    payment_terms_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("30"), default=30)
    # Bankabgleich/Erinnerungen je Buch (F6, 1770): Abgleich- und Erinnerungs-Modus (suggest|auto)
    # sowie die Erinnerungsstufen in Tagen nach Fälligkeit (höchstens zwei, keine Gebühren).
    bank_match_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'suggest'"), default="suggest")
    reminder_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'suggest'"), default="suggest")
    reminder_after_days: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, server_default=text("'{10,30}'"), default=lambda: [10, 30]
    )
    # 1.19 M-a (2300): Frist je Mahnung in Tagen (5-60, Standard 10)
    reminder_deadline_days: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("10"), default=10)
    # 1.19 M2 (Migration dunning_fees): Mahngebühr je Stufe in Rappen (Index 0 = Stufe 1), fehlend/0 = keine Gebühr
    reminder_fees_rappen: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, server_default=text("'{}'"), default=list
    )
    # 1.19 Ü4 (2330): Überzahlungs-Rest bis zu diesem Betrag automatisch als Einnahme (0 = aus, Standard)
    overpayment_threshold_rappen: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    # Einfacher MWST-Ausweis (1.19 MW, 2050): MWST-pflichtig, MWST-Nummer «CHE-123.456.789 MWST», Steuerkonto
    # (Passivkonto dieses Buchs, Trigger hocx_finance_book_vat_check) und Rundung der Steuer je Satz (1 | 5 Rappen,
    # invoice_math.vat_amount_rappen). Keine MWST-Abrechnung.
    vat_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    vat_number: Mapped[str | None] = mapped_column(Text)
    # FK auf ledger_account nur in der Datenbank (ledger_account verweist schon auf finance_book; ein zweiter
    # ORM-Fremdschlüssel ergäbe einen Zyklus in der Flush-Reihenfolge).
    vat_account_id: Mapped[int | None] = mapped_column(BigInteger)
    vat_rounding_rappen: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"), default=1)
    # MWST abgerechnet bis (2230): bis zu diesem Tag entsteht/ändert sich keine MWST-relevante Zahl mehr
    # (fiscal_year_service.locked_until, Trigger hocx_vat_settled_guard); NULL = nichts festgehalten
    vat_settled_until: Mapped[date | None] = mapped_column(Date)
    # Vier-Augen bei Lieferantenrechnungen (1.19 GP6, 2100): eine andere Person gibt frei, bevor bezahlt wird
    supplier_four_eyes: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Einmal-Job finance_opening_backfill (2190): offene Posten dieses doppischen Buchs noch zu eröffnen (Bestand vor 1.19)
    opening_due: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Rückweg doppelt -> Kassenbuch (1.19, finance_method_back_service): erster Tag im Kassenbuch nach einer Umstellung
    # (Geschäftsjahr-Beginn; frühere, abgeschlossene Jahre bleiben doppelt; ab hier keine Buchung der doppelten
    # Buchhaltung, Trigger HX030).
    cashbook_since: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class FinanceVatRate(Base):
    """Steuersatz eines Buchs (1.19 MW, 2050) mit «gültig ab»: je Code (z. B. ``normal``) gilt am Rechnungsdatum
    die Zeile mit dem jüngsten ``valid_from``. Satz in Basispunkten (8.1 % = 810). Ausgestellte Rechnungen tragen
    den Satz als Schnappschuss (``invoice_line.vat_rate_bp``) und hängen nicht mehr an dieser Tabelle."""

    __tablename__ = "finance_vat_rate"
    __table_args__ = (
        UniqueConstraint("book_id", "code", "valid_from", name="uq_finance_vat_rate_valid"),
        Index("idx_finance_vat_rate_book", "book_id", "code", "valid_from"),
        Index("idx_finance_vat_rate_tenant", "tenant_id"),
        CheckConstraint("code ~ '^[a-z0-9_]{1,32}$'", name="ck_finance_vat_rate_code"),
        CheckConstraint("char_length(label) BETWEEN 1 AND 60", name="ck_finance_vat_rate_label"),
        CheckConstraint("rate_bp BETWEEN 0 AND 10000", name="ck_finance_vat_rate_bp"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    rate_bp: Mapped[int] = mapped_column(Integer, nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class FinanceAccount(Base, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "finance_account"
    __table_args__ = (
        Index("idx_finance_account_tenant", "tenant_id"),
        Index("idx_finance_account_book", "book_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): das Geldkonto gehört zu genau einem Buch.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    currency_label: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"))
    description: Mapped[str | None] = mapped_column(Text)
    # Gemerkte CSV-Spaltenzuordnung des Bankabgleichs (F6, 1770): Zielfeld -> Spaltenkopf.
    bank_csv_map: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class FinanceTransaction(Base, TimestampMixin):
    __tablename__ = "finance_transaction"
    __table_args__ = (
        Index("idx_finance_transaction_account", "account_id", "transaction_date"),
        Index("idx_finance_transaction_event", "event_id", "transaction_date", postgresql_where=text("event_id IS NOT NULL")),
        Index("idx_finance_transaction_task_package", "task_package_id", "transaction_date", postgresql_where=text("task_package_id IS NOT NULL")),
        Index("idx_finance_transaction_project", "project_id", "transaction_date", postgresql_where=text("project_id IS NOT NULL")),
        Index("idx_finance_transaction_book", "book_id", "transaction_date"),
        Index("idx_finance_transaction_transfer_group", "transfer_group", postgresql_where=text("transfer_group IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): denormalisiert (finance_transaction hat kein eigenes tenant_id). Der Trigger
    # hocx_finance_tx_book füllt es aus dem Konto bzw. prüft Gleichheit (HX003).
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    transaction_date: Mapped[date] = mapped_column(Date, nullable=False)
    protocol_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="SET NULL"))
    # Termin der Buchung (1.16, Migration 1150): Abrechnung je Termin, Filter in der Kasse. Reine
    # Verknüpfung ausserhalb des Hauptbuchs; später zählt die Buchung über den Termin zum Projekt.
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    # Aufgabenpaket als zweite, zum Termin orthogonale Kostenstelle (1.18, Paket 3b, Migration 1890):
    # eine Buchung kann einen Termin UND/ODER ein Aufgabenpaket tragen (unabhängige Kostenobjekte). Reine
    # Verknüpfung; das Ist je Aufgabenpaket rechnet task_package_budget_service aus den Hauptbuch-Zeilen.
    task_package_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("task_package.id", ondelete="SET NULL"))
    # Projekt als dritte Kostenstelle (1.19 P3, Migration 2030): FK ohne Löschaktion, Mandant des Kontos per
    # Trigger (hocx_finance_tx_project). Einzige Quelle der Projektrechnung (project_finance_service), nie
    # zusätzlich über den Termin; nie geändert in einem abgeschlossenen Jahr oder an einer Journalbuchung.
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    # Hauptbuch 1.13 (0860): Kategorie = Gegenkonto (Ertrag/Aufwand/Umbuchung). Ohne Kategorie bucht
    # der Trigger auf «Übrige Einnahmen/Ausgaben».
    category_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_account.id"))
    # Storno statt Löschen nach dem Abschluss: Gegenbuchung mit Verweis auf die Original-Buchung
    reversal_of_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id"))
    reversal_reason: Mapped[str | None] = mapped_column(Text)
    # Journal F2 (1710): eine Journalbuchung mit Geldkonto schreibt je Geldkonto-Zeile eine einfache
    # Buchung für den Kassenbuch-Saldo. Der Spiegel-Trigger überspringt sie (Zeilen stehen im Journal),
    # der Schutz lässt sie im Kassenbuch nicht direkt ändern (nur das Journal, per Storno, HX007).
    journal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="CASCADE"))
    # Finanzbeschluss (1860, Paket 2): eine Ausgabe/Buchung kann einen Bezug zum Finanzbeschluss
    # tragen. SET NULL beim Löschen des Beschlusses; der Trigger hocx_finance_tx_decision erzwingt
    # dasselbe Buch (HX013). Das Ist gegen den beschlossenen Betrag rechnet der Dienst unabhängig aus
    # den Hauptbuch-Zeilen des Kontos, nie aus diesem Tag.
    decision_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_decision.id", ondelete="SET NULL"))
    # Buchübergreifende Umbuchung / Innentransfer (Paket 5, 1910): Geld von einem Buch ins andere ist
    # eine Umbuchung je Buch (zwei verknüpfte Buchungen). Beide Beine teilen dieselbe transfer_group und
    # buchen über das System-Umbuchungskonto («transfer», clearing) ihres Buchs. Die Konsolidierung
    # eliminiert die über transfer_group verbundenen Gegenpositionen (accounting_reports). Reine
    # Referenz; die Gruppen-Invariante (Summe = 0 über genau zwei Bücher) stellt finance_transfer_service
    # atomar her und der Integritätsjob prüft sie (kein Trigger, weil zeilenübergreifend).
    transfer_group: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    # Versionsprüfung beim gleichzeitigen Bearbeiten (Entscheid E12, Migration 1050)
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class FinanceReceipt(Base, TimestampMixin):
    """Beleg einer Buchung (1.16, Migration 1190): Verknüpfung Buchung ↔ Datei (``stored_file`` aus
    der gemeinsamen Upload-Pipeline, Kontext «finanzen»). Eine Datei hängt an höchstens einer
    Buchung. Regeln (Lesen, Hochladen, Löschen, gesperrte Buchungen): services/finance_receipt_service.py.
    Später (Finanzplan F1) erweitert, nicht ersetzt."""

    __tablename__ = "finance_receipt"
    __table_args__ = (
        UniqueConstraint("stored_file_id", name="uq_finance_receipt_stored_file"),
        Index("idx_finance_receipt_transaction", "transaction_id", "created_at"),
        Index("idx_finance_receipt_tenant", "tenant_id"),
        Index("idx_finance_receipt_created_by", "created_by", postgresql_where=text("created_by IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Belege hängen an einer Buchung ODER (Journal, 1710) an einer Journalbuchung; genau eines von
    # beidem (CHECK ck_finance_receipt_target). Vor 1710 war transaction_id Pflicht.
    transaction_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id", ondelete="CASCADE"))
    ledger_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="CASCADE"))
    # Beleg einer Lieferantenrechnung (1.19 GP6, 2100); genau ein Ziel je Beleg (ck_finance_receipt_target)
    supplier_invoice_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("supplier_invoice.id", ondelete="CASCADE"))
    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="CASCADE"), nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class CashHandover(Base):
    """Kassenübergabe / Kassenprüfung (Paket 6, 1.18, Migration 1920): eingefrorener Übergabe-Snapshot
    beim Wechsel des Kassiers oder zur Prüfung durch den Revisor. Der Saldo je Geldkonto zum Stichtag
    steht in ``cash_handover_line`` (unabhängig aus ``finance_transaction`` gerechnet, Rappen). Beide
    Seiten (übergebend/übernehmend) bestätigen; den Akteur (``*_confirmed_by``) setzt der Server
    (fälschungssicher). Nach der Bestätigung (``status='confirmed'``) ist die Übergabe unveränderlich
    (Trigger ``hocx_cash_handover_frozen_guard``). Regeln: services/finance_handover_service.py."""

    __tablename__ = "cash_handover"
    __table_args__ = (
        Index("idx_cash_handover_tenant", "tenant_id"),
        Index("idx_cash_handover_book", "book_id", "as_of_date"),
        CheckConstraint("status IN ('open', 'confirmed', 'cancelled')", name="ck_cash_handover_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): die Übergabe gehört zu genau einem Buch (Kassenbuch oder doppisches Buch).
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    # Stichtag: der Snapshot zählt Buchungen mit transaction_date <= as_of_date.
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"), default="open")
    # Übergebende/übernehmende Person (app_user = Person, Participant); FK SET NULL, der Name bleibt
    # als eingefrorener Anzeigename erhalten.
    outgoing_person_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    incoming_person_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    outgoing_name: Mapped[str | None] = mapped_column(Text)
    incoming_name: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    # Bestätigung je Seite: Zeitpunkt + Akteur (serverseitig gesetzt, nie aus dem Client).
    outgoing_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outgoing_confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    incoming_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    incoming_confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Gesetzt, sobald beide Seiten bestätigt haben und der Status 'confirmed' ist.
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class CashHandoverLine(Base):
    """Eingefrorener Saldo (Rappen, kann negativ sein) je Geldkonto zum Stichtag einer Kassenübergabe
    (Paket 6, 1.18, Migration 1920). Der Kontoname und die Währung sind mit eingefroren. Schreibweise
    einmalig: der Trigger ``hocx_cash_handover_line_frozen_guard`` lässt keine Änderung zu (Löschen nur
    bei Neuberechnung einer noch offenen Übergabe)."""

    __tablename__ = "cash_handover_line"
    __table_args__ = (
        UniqueConstraint("handover_id", "finance_account_id", name="uq_cash_handover_line_account"),
        Index("idx_cash_handover_line_tenant", "tenant_id"),
        Index("idx_cash_handover_line_handover", "handover_id"),
        Index("idx_cash_handover_line_account", "finance_account_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    handover_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cash_handover.id", ondelete="CASCADE"), nullable=False)
    finance_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="CASCADE"), nullable=False)
    balance_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_name: Mapped[str] = mapped_column(Text, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class LedgerAccount(Base, TimestampMixin, UpdatedAtMixin):
    """Konto des Hauptbuchs (0860). Geldkonten (Kasse/Bank) sind Aktivkonten mit
    ``finance_account_id``, Kategorien Ertrags-/Aufwandkonten (``clearing`` = Umbuchung zwischen
    Geldkonten). Vorlagen-Konten haben ``template_key`` und nur optional einen eigenen Namen."""

    __tablename__ = "ledger_account"
    __table_args__ = (
        Index("idx_ledger_account_tenant", "tenant_id", "kind"),
        Index("idx_ledger_account_book", "book_id", "kind"),
        Index("uq_ledger_account_template", "book_id", "template_key", unique=True, postgresql_where=text("template_key IS NOT NULL")),
        UniqueConstraint("finance_account_id", name="uq_ledger_account_finance_account"),
        CheckConstraint(
            "kind IN ('asset', 'liability', 'equity', 'income', 'expense', 'clearing')", name="ck_ledger_account_kind"
        ),
        Index(
            "uq_ledger_account_number", "book_id", "number", unique=True,
            postgresql_where=text("number IS NOT NULL AND NOT is_archived"),
        ),
        Index("idx_ledger_account_parent", "parent_id", postgresql_where=text("parent_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): Kontenplan/Kategorien gehören zu genau einem Buch.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    number: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    template_key: Mapped[str | None] = mapped_column(Text)
    finance_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="CASCADE"))
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    # Kontenrahmen (1700): Gruppe (gleicher Mandant, gleiche Kontoart-Familie, höchstens zwei Ebenen,
    # Trigger trg_ledger_account_guard); Gruppen tragen keine Buchungen (HX005)
    parent_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_account.id"))
    is_group: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    description: Mapped[str | None] = mapped_column(Text)


class TenantFinanceSettings(Base):
    """Finanz-Einstellungen einer Organisation (1700, 1:1, RLS): Buchhaltungs-Schalter und Vorlage
    (core/accounting_switch.py). Spätere Finanzpakete ergänzen ihre Spalten mit eigener Migration."""

    __tablename__ = "tenant_finance_settings"
    __table_args__ = (
        CheckConstraint(
            "accounting_chart IS NULL OR accounting_chart IN ('jugendverein', 'verein')", name="ck_tenant_finance_settings_chart"
        ),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    accounting_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    accounting_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accounting_chart: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class LedgerEntry(Base, TimestampMixin):
    """Buchung im Hauptbuch (0860); je einfacher Buchung genau eine (``finance_transaction_id``)."""

    __tablename__ = "ledger_entry"
    __table_args__ = (
        Index("idx_ledger_entry_tenant_date", "tenant_id", "entry_date"),
        Index("idx_ledger_entry_book", "book_id", "entry_date"),
        UniqueConstraint("finance_transaction_id", name="uq_ledger_entry_transaction"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): die Buchung gehört zu genau einem Buch (laufende Nummer je Buch).
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'simple'"))
    finance_transaction_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id", ondelete="CASCADE"))
    # Journal F2 (1710): laufende Buchungsnummer je Geschäftsjahr (Trigger trg_ledger_entry_number),
    # Storno im Journal (Verweis + Pflichtgrund), wer gebucht hat, Versionsstempel.
    entry_number: Mapped[int | None] = mapped_column(Integer)
    reversal_of_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id"))
    reversal_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class LedgerLine(Base):
    """Soll- oder Habenzeile einer Buchung in Rappen (0860). Soll = Haben je Buchung prüft ein
    verzögerter Constraint-Trigger; in abgeschlossenen Geschäftsjahren unveränderlich."""

    __tablename__ = "ledger_line"
    __table_args__ = (
        Index("idx_ledger_line_entry", "entry_id"),
        Index("idx_ledger_line_account", "ledger_account_id"),
        Index("idx_ledger_line_tenant", "tenant_id"),
        Index("idx_ledger_line_book", "book_id"),
        Index("idx_ledger_line_task_package", "task_package_id", postgresql_where=text("task_package_id IS NOT NULL")),
        Index("idx_ledger_line_project", "project_id", postgresql_where=text("project_id IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): denormalisiert wie tenant_id; der Guard füllt/prüft es aus der Buchung.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    entry_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="CASCADE"), nullable=False)
    ledger_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id"), nullable=False)
    debit_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    credit_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    # Währung des Geldkontos der Buchung (0880); Soll = Haben gilt je Währung
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    # Journal F2 (1710): Termin als Kostenstelle und freier Zeilentext
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    # Aufgabenpaket als zweite, zum Termin orthogonale Kostenstelle (1.18, Paket 3b, Migration 1890).
    task_package_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("task_package.id", ondelete="SET NULL"))
    # Projekt einer Journalzeile (1.19 P3, Migration 2030): FK (tenant_id, project_id), nie an der Spiegelzeile
    # einer einfachen Buchung (dort auf finance_transaction, Trigger hocx_ledger_line_project).
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    text: Mapped[str | None] = mapped_column(Text)


class FiscalYear(Base):
    """Geschäftsjahr am Hauptzyklus (0860): feste Einträge, Status offen/abgeschlossen. Ein Zyklus
    mit Geschäftsjahren lässt sich nicht löschen (FK ohne Kaskade)."""

    __tablename__ = "fiscal_year"
    __table_args__ = (
        UniqueConstraint("book_id", "start_date", name="uq_fiscal_year_start"),
        Index("idx_fiscal_year_tenant_range", "tenant_id", "start_date", "end_date"),
        Index("idx_fiscal_year_book", "book_id", "start_date", "end_date"),
        CheckConstraint("status IN ('open', 'closed')", name="ck_fiscal_year_status"),
        CheckConstraint("status = 'closed' OR account_snapshot IS NULL", name="ck_fiscal_year_snapshot"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): Geschäftsjahre sind je Buch (eigener Abschlusszyklus).
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    cycle_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cycle_config.id"))
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"), default="open")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reopened_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    reopen_reason: Mapped[str | None] = mapped_column(Text)
    # 0880: beim Abschluss eingefrorene Kontennamen (nur abgeschlossene Jahre, siehe
    # hocx_fiscal_year_snapshot) und «angenommen» = rückwirkend mit heutigem Stichtag angelegt
    account_snapshot: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    assumed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class LedgerEntryTemplate(Base, TimestampMixin):
    """Buchungsvorlage fürs Journal (F2, 1710): wiederkehrende Buchung als Muster (z. B. «Umbuchung
    Bank → Kasse», «Rückstellung bilden»). ``lines`` ist eine JSON-Liste von Zeilen mit Konto
    (``public_id``), Seite (``debit``/``credit``), festem Betrag in Rappen (oder frei) und Zeilentext;
    geprüft wird sie im Dienst (journal_service)."""

    __tablename__ = "ledger_entry_template"
    __table_args__ = (
        Index("idx_ledger_entry_template_tenant", "tenant_id", "sort_index", "id"),
        Index("idx_ledger_entry_template_book", "book_id", "sort_index", "id"),
        Index("idx_ledger_entry_template_created_by", "created_by", postgresql_where=text("created_by IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): Buchungsvorlagen gehören zum Journal eines Buchs.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    lines: Mapped[list] = mapped_column(JSONB(none_as_null=True), nullable=False, server_default=text("'[]'::jsonb"))
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class FinanceAsset(Base):
    """Anlagegut einer Organisation (Abschreibungen, 1.18 Paket 4, Migration 1900): wird linear über
    die Nutzungsdauer abgeschrieben, nur in doppischen Büchern (``finance_book.method = 'double'``;
    im Kassenbuch gibt es keine Abschreibung). Der Abschreibungsplan ist nicht gespeichert, sondern
    jederzeit aus Anschaffungswert, Nutzungsdauer, Datum und Modus gerechnet (services/
    depreciation_math.py). Die tatsächlichen Jahresbuchungen stehen in ``finance_asset_depreciation``.

    Das Buch ist ein fachlicher Filter (RLS bleibt ``tenant_isolation``). Der Trigger
    ``hocx_finance_asset_guard`` erzwingt gleiches Buch/gleichen Mandant für Anlage- und
    Abschreibungskonto und die Kontoarten (Anlagekonto = Aktivkonto ohne Geldkonto, Abschreibungskonto
    = Aufwand); er lässt das Buch/die Konten nach der ersten Buchung nicht mehr ändern (HX014)."""

    __tablename__ = "finance_asset"
    __table_args__ = (
        Index("idx_finance_asset_tenant", "tenant_id", "is_archived", "sort_index", "id"),
        Index("idx_finance_asset_book", "book_id", "is_archived"),
        Index("idx_finance_asset_asset_account", "asset_account_id"),
        Index("idx_finance_asset_depreciation_account", "depreciation_account_id"),
        Index("idx_finance_asset_created_by", "created_by", postgresql_where=text("created_by IS NOT NULL")),
        CheckConstraint("acquisition_value_rappen > 0", name="ck_finance_asset_value_positive"),
        CheckConstraint("useful_life_years BETWEEN 1 AND 100", name="ck_finance_asset_useful_life"),
        CheckConstraint("first_year_mode IN ('full', 'prorata')", name="ck_finance_asset_first_year_mode"),
        CheckConstraint("method = 'linear'", name="ck_finance_asset_method"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    # Anschaffungswert in Rappen (Ganzzahl), Anschaffungsdatum und Nutzungsdauer in Jahren.
    acquisition_value_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    acquisition_date: Mapped[date] = mapped_column(Date, nullable=False)
    useful_life_years: Mapped[int] = mapped_column(Integer, nullable=False)
    # Abschreibungsmethode (heute nur linear) und Anschaffungsjahr voll oder anteilig (pro rata).
    method: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'linear'"), default="linear")
    first_year_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'full'"), default="full")
    # Anlagekonto (Aktivkonto, Haben bei Abschreibung) und Abschreibungskonto (Aufwand, Soll).
    asset_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id"), nullable=False)
    depreciation_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id"), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class FinanceAssetDepreciation(Base):
    """Eine gebuchte Jahres-Abschreibung einer Anlage (1900). Je Anlage und Jahr höchstens eine aktive
    Buchung (Teilindex ``uq_finance_asset_depreciation_year`` auf nicht stornierte Zeilen) – damit ist
    die Jahresbuchung idempotent (kein Doppelbuchen). Die eigentliche Finanzbuchung ist die
    Journalbuchung ``ledger_entry_id`` (Soll Abschreibungsaufwand / Haben Anlagekonto); diese Zeile ist
    die nachvollziehbare Verknüpfung Anlage ↔ Jahr ↔ Buchung. Korrigiert wird per Storno der
    Journalbuchung (``reversal_entry_id`` gesetzt, ``reversed_at``); danach ist das Jahr wieder
    buchbar. ``amount_rappen`` ist der tatsächlich gebuchte Betrag (= Plan zum Zeitpunkt der Buchung)."""

    __tablename__ = "finance_asset_depreciation"
    __table_args__ = (
        Index(
            "uq_finance_asset_depreciation_year", "asset_id", "fiscal_period_year", unique=True,
            postgresql_where=text("reversed_at IS NULL"),
        ),
        Index("idx_finance_asset_depreciation_asset", "asset_id", "fiscal_period_year"),
        Index("idx_finance_asset_depreciation_tenant", "tenant_id"),
        Index("idx_finance_asset_depreciation_entry", "ledger_entry_id"),
        CheckConstraint("amount_rappen > 0", name="ck_finance_asset_depreciation_amount_positive"),
        CheckConstraint(
            "(reversed_at IS NULL) = (reversal_entry_id IS NULL)", name="ck_finance_asset_depreciation_reversal"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    asset_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_asset.id", ondelete="CASCADE"), nullable=False)
    # Kalenderjahr der Periode (= Anschaffungsjahr + Index im Plan).
    fiscal_period_year: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Journalbuchung der Abschreibung (Soll Abschreibungsaufwand / Haben Anlagekonto).
    ledger_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="SET NULL"))
    # Storno: Verweis auf die Gegen-Journalbuchung und Zeitpunkt (dann wird das Jahr wieder buchbar).
    reversal_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="SET NULL"))
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class Budget(Base):
    """Jahresbudget je Finanzbuch und Geschäftsjahr (Budget-Kern, 1850). Die Budgetwerte stehen in
    ``budget_line`` je Ertrags-/Aufwandkonto **oder** -Gruppe (Entscheid 18.12.: beide Ebenen). Genau
    ein Budget je Buch und Geschäftsjahr (``uq_budget_book_year``). Das Budget ist ein fachlicher
    Filter innerhalb des Mandanten (RLS ``tenant_isolation``), keine Sicherheitsgrenze.

    Erweiterbar für die Folgepakete: ``source`` unterscheidet schon jetzt ein manuell erfasstes Budget
    von einem künftig aus einem Finanzbeschluss abgeleiteten; die Verknüpfungen Beschluss↔Budget bzw.
    Budget↔Termin/Aufgabenpaket bringen die Pakete 2/3 mit eigener Migration (nullbare Spalten)."""

    __tablename__ = "budget"
    __table_args__ = (
        UniqueConstraint("book_id", "fiscal_year_id", name="uq_budget_book_year"),
        Index("idx_budget_tenant", "tenant_id"),
        Index("idx_budget_book", "book_id"),
        Index("idx_budget_fiscal_year", "fiscal_year_id"),
        CheckConstraint("source IN ('manual', 'decision')", name="ck_budget_source"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730) und Geschäftsjahr (0860): Budget je Buch und Jahr.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    fiscal_year_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fiscal_year.id", ondelete="CASCADE"), nullable=False)
    # Herkunft: manuell erfasst oder (spätere Pakete) aus einem Finanzbeschluss abgeleitet.
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'manual'"), default="manual")
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class BudgetLine(Base):
    """Budgetwert eines Ertrags-/Aufwandkontos oder einer -Gruppe im Jahresbudget (Budget-Kern, 1850).
    ``amount_rappen`` ist der geplante Betrag in Rappen (Ganzzahl, nie Float) in der natürlichen
    Richtung der Kontoart (Ertrag = erwarteter Ertrag, Aufwand = erwarteter Aufwand), immer ≥ 0. Je
    Konto höchstens eine Zeile je Budget (``uq_budget_line_account``). Der Trigger
    ``hocx_budget_line_guard`` füllt/prüft ``tenant_id``/``book_id`` aus dem Budget, erzwingt dasselbe
    Buch wie das Konto (HX010) und lässt nur Ertrags-/Aufwandkonten zu (HX011). Das Ist rechnet der
    Dienst aus den Hauptbuch-Zeilen (``ledger_line``) desselben Buchs und Jahres, unabhängig nach."""

    __tablename__ = "budget_line"
    __table_args__ = (
        UniqueConstraint("budget_id", "ledger_account_id", name="uq_budget_line_account"),
        Index("idx_budget_line_tenant", "tenant_id"),
        Index("idx_budget_line_budget", "budget_id"),
        Index("idx_budget_line_account", "ledger_account_id"),
        CheckConstraint("amount_rappen >= 0", name="ck_budget_line_amount"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): denormalisiert wie bei ledger_line; der Guard füllt/prüft es aus dem Budget.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    budget_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("budget.id", ondelete="CASCADE"), nullable=False)
    ledger_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id", ondelete="CASCADE"), nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Finanzbeschluss (1860, Paket 2): eine aus Beschlüssen abgeleitete Budgetzeile trägt diesen
    # Rückverweis (``source = decision``; manuelle Zeilen bleiben NULL). Der Guard
    # ``hocx_budget_line_guard`` erzwingt, dass sie dasselbe Konto und Buch wie der Beschluss trägt
    # (HX012). Ab 1870 (Paket 2b) ist die Zeile eine **Projektion** mehrerer Beschlüsse: ``amount_rappen``
    # = Summe aller Beschlüsse des Kontos, ``decision_id`` = kleinste Beschluss-Id; gepflegt vom Trigger
    # ``trg_finance_decision_budget_sync``. CASCADE bleibt: fällt der eingetragene (kleinste) Beschluss
    # weg, räumt die CASCADE die Zeile ab und der Trigger legt sie - solange Nachträge bleiben - sofort
    # mit neuer kleinster Id und reduzierter Summe wieder an (beim letzten Beschluss bleibt sie weg).
    decision_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_decision.id", ondelete="CASCADE"))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class FinanceDecision(Base):
    """Finanzbeschluss im Protokoll (1860, Paket 2): ein Beschluss, der ein **Budget schafft**. Er
    gehört zu genau einem Protokoll-Element (``protocol_element_id``, Element-Typ 18
    ``finance_decision``; ``uq_finance_decision_element``) und budgetiert ein Ertrags-/Aufwandkonto
    **oder** eine -Gruppe (``ledger_account_id``) im Buch (``book_id``) und Geschäftsjahr
    (``fiscal_year_id``) mit ``amount_rappen`` (Rappen, Ganzzahl, nie Float, ≥ 0). Der Dienst legt
    beim Speichern eine ``budget_line`` mit Rückverweis ``decision_id`` an bzw. gleicht sie ab.

    ``status`` (draft|decided): Mit dem Abschluss des Protokolls friert
    ``finance_decision_service.freeze_for_protocol`` den Beschluss ein (``decided`` + ``decided_at``),
    wie andere Protokoll-Blöcke; danach ist er unveränderlich. Der Guard
    ``hocx_finance_decision_guard`` erzwingt Konto im Buch (HX010), nur Ertrags-/Aufwandkonten
    (HX011) und Geschäftsjahr desselben Buchs (HX014). RLS ``tenant_isolation``."""

    __tablename__ = "finance_decision"
    __table_args__ = (
        UniqueConstraint("protocol_element_id", name="uq_finance_decision_element"),
        Index("idx_finance_decision_tenant", "tenant_id"),
        Index("idx_finance_decision_book", "book_id"),
        Index("idx_finance_decision_fiscal_year", "fiscal_year_id"),
        Index("idx_finance_decision_account", "ledger_account_id"),
        CheckConstraint("amount_rappen >= 0", name="ck_finance_decision_amount"),
        CheckConstraint("status IN ('draft', 'decided')", name="ck_finance_decision_status"),
        CheckConstraint("status = 'draft' OR decided_at IS NOT NULL", name="ck_finance_decision_decided"),
        CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_finance_decision_title"),
        CheckConstraint("note IS NULL OR char_length(note) <= 2000", name="ck_finance_decision_note"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    fiscal_year_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fiscal_year.id", ondelete="CASCADE"), nullable=False)
    protocol_element_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol_element.id", ondelete="CASCADE"), nullable=False)
    ledger_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"), default="draft")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
    # Dieser Beschluss hat beim Anlegen ein bestehendes manuelles Budget desselben Kontos übernommen
    # (1870, Paket 2b): die vormals manuelle Budgetzeile wurde auf ``source = decision`` umgestellt. Nur
    # ein Hinweis für die Oberfläche (keine stille Datenänderung); setzt der Dienst beim Anlegen.
    replaced_manual_budget: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false"), default=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class ProjectBudget(Base):
    """Projekt-/Lagerbudget je Termin (Anlass) als Kostenstelle (Paket 3, 1880). Während der
    Budget-Kern (1850) das Budget je Buch und Geschäftsjahr führt, budgetiert dieses eine je
    **Termin** (``event_id``, z. B. ein J+S-Lager). Genau ein Projekt-/Lagerbudget je Buch,
    Geschäftsjahr und Termin (``uq_project_budget_book_year_event``). Die Werte stehen in
    ``project_budget_line`` je Ertrags-/Aufwandkonto oder -Gruppe (beide Ebenen wie der Kern). Das
    **Ist** rechnet der Dienst unabhängig aus den Hauptbuch-Zeilen dieses Anlasses
    (``ledger_line.event_id``, 1710) desselben Buchs und Jahres, nie aus diesen Tabellen. Der Guard
    ``hocx_project_budget_guard`` erzwingt Termin im selben Mandanten (HX020, keine Cross-Tenant-
    Termine) und Geschäftsjahr im selben Buch (HX021). RLS ``tenant_isolation``."""

    __tablename__ = "project_budget"
    __table_args__ = (
        UniqueConstraint("book_id", "fiscal_year_id", "event_id", name="uq_project_budget_book_year_event"),
        Index("idx_project_budget_tenant", "tenant_id"),
        Index("idx_project_budget_book", "book_id"),
        Index("idx_project_budget_fiscal_year", "fiscal_year_id"),
        Index("idx_project_budget_event", "event_id"),
        CheckConstraint("note IS NULL OR char_length(note) <= 2000", name="ck_project_budget_note"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730), Geschäftsjahr (0860) und Termin (Anlass, Kostenstelle): je Buch/Jahr/Termin.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    fiscal_year_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fiscal_year.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="CASCADE"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class ProjectBudgetLine(Base):
    """Budgetwert eines Ertrags-/Aufwandkontos oder einer -Gruppe in einem Projekt-/Lagerbudget
    (Paket 3, 1880). ``amount_rappen`` ist der geplante Betrag in Rappen (Ganzzahl, nie Float, ≥ 0) in
    der natürlichen Richtung der Kontoart; je Konto höchstens eine Zeile je Projekt-Budget
    (``uq_project_budget_line_account``). Der Guard ``hocx_project_budget_line_guard`` füllt/prüft
    ``tenant_id``/``book_id`` aus dem Projekt-Budget, erzwingt dasselbe Buch wie das Konto (HX010) und
    nur Ertrags-/Aufwandkonten (HX011). Das Ist rechnet der Dienst unabhängig aus den Hauptbuch-Zeilen
    dieses Anlasses, Buchs und Jahres."""

    __tablename__ = "project_budget_line"
    __table_args__ = (
        UniqueConstraint("project_budget_id", "ledger_account_id", name="uq_project_budget_line_account"),
        Index("idx_project_budget_line_tenant", "tenant_id"),
        Index("idx_project_budget_line_budget", "project_budget_id"),
        Index("idx_project_budget_line_account", "ledger_account_id"),
        CheckConstraint("amount_rappen >= 0", name="ck_project_budget_line_amount"),
        CheckConstraint("note IS NULL OR char_length(note) <= 2000", name="ck_project_budget_line_note"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): denormalisiert wie bei ledger_line; der Guard füllt/prüft es aus dem Budget.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    project_budget_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("project_budget.id", ondelete="CASCADE"), nullable=False)
    ledger_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id", ondelete="CASCADE"), nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class TaskPackageBudget(Base):
    """Aufgabenpaket-Budget je Aufgabenpaket (Kostenstelle) als zweite, zum Termin orthogonale Achse
    (Paket 3b, 1890). Baut genau wie ``ProjectBudget`` (je Termin) auf, nur mit dem Aufgabenpaket
    (``task_package_id``, Feature TASK_PACKAGES) statt dem Termin: genau ein Budget je Buch,
    Geschäftsjahr und Aufgabenpaket (``uq_task_package_budget_book_year_package``). Die Werte stehen in
    ``task_package_budget_line`` je Ertrags-/Aufwandkonto oder -Gruppe. Das **Ist** rechnet der Dienst
    unabhängig aus den Hauptbuch-Zeilen dieses Aufgabenpakets
    (``COALESCE(ledger_line.task_package_id, finance_transaction.task_package_id)``, 1890) desselben
    Buchs und Jahres, nie aus diesen Tabellen. Der Guard ``hocx_task_package_budget_guard`` erzwingt
    Aufgabenpaket im selben Mandanten (HX023), Geschäftsjahr im selben Buch (HX021) und Buch im selben
    Mandanten (HX022). RLS ``tenant_isolation``."""

    __tablename__ = "task_package_budget"
    __table_args__ = (
        UniqueConstraint("book_id", "fiscal_year_id", "task_package_id", name="uq_task_package_budget_book_year_package"),
        Index("idx_task_package_budget_tenant", "tenant_id"),
        Index("idx_task_package_budget_book", "book_id"),
        Index("idx_task_package_budget_fiscal_year", "fiscal_year_id"),
        Index("idx_task_package_budget_package", "task_package_id"),
        CheckConstraint("note IS NULL OR char_length(note) <= 2000", name="ck_task_package_budget_note"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730), Geschäftsjahr (0860) und Aufgabenpaket (Kostenstelle): je Buch/Jahr/Paket.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    fiscal_year_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fiscal_year.id", ondelete="CASCADE"), nullable=False)
    task_package_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("task_package.id", ondelete="CASCADE"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class TaskPackageBudgetLine(Base):
    """Budgetwert eines Ertrags-/Aufwandkontos oder einer -Gruppe in einem Aufgabenpaket-Budget
    (Paket 3b, 1890). ``amount_rappen`` ist der geplante Betrag in Rappen (Ganzzahl, nie Float, ≥ 0) in
    der natürlichen Richtung der Kontoart; je Konto höchstens eine Zeile je Aufgabenpaket-Budget
    (``uq_task_package_budget_line_account``). Der Guard ``hocx_task_package_budget_line_guard``
    füllt/prüft ``tenant_id``/``book_id`` aus dem Aufgabenpaket-Budget, erzwingt dasselbe Buch wie das
    Konto (HX010) und nur Ertrags-/Aufwandkonten (HX011)."""

    __tablename__ = "task_package_budget_line"
    __table_args__ = (
        UniqueConstraint("task_package_budget_id", "ledger_account_id", name="uq_task_package_budget_line_account"),
        Index("idx_task_package_budget_line_tenant", "tenant_id"),
        Index("idx_task_package_budget_line_budget", "task_package_budget_id"),
        Index("idx_task_package_budget_line_account", "ledger_account_id"),
        CheckConstraint("amount_rappen >= 0", name="ck_task_package_budget_line_amount"),
        CheckConstraint("note IS NULL OR char_length(note) <= 2000", name="ck_task_package_budget_line_note"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    # Finanzbuch (FB, 1730): denormalisiert wie bei ledger_line; der Guard füllt/prüft es aus dem Budget.
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    task_package_budget_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("task_package_budget.id", ondelete="CASCADE"), nullable=False)
    ledger_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id", ondelete="CASCADE"), nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class Invoice(Base):
    """Rechnung mit QR-Zahlteil (F4, 1740), buch-fähig. Empfänger- und Gläubiger-Adresse sowie IBAN
    liegen als Snapshot (jsonb) auf der Rechnung, damit spätere Änderungen an Stammdaten die
    ausgestellte Rechnung nicht verfälschen. Nach ``status <> 'draft'`` ist die Rechnung unveränderlich
    (Trigger ``hocx_invoice_guard``, HX006); Korrektur nur über Gutschrift/Storno. Die Nummer
    ``{prefix}{Jahr}-{laufend}`` vergibt der Trigger ``hocx_invoice_number`` beim Ausstellen
    (lückenlos je Mandant). Referenz (QRR/SCOR) entsteht serverseitig, nie vom Client."""

    __tablename__ = "invoice"
    __table_args__ = (
        Index("idx_invoice_tenant", "tenant_id", "status", "due_date"),
        Index("idx_invoice_book", "book_id", "status"),
        Index("idx_invoice_recipient", "recipient_user_id", postgresql_where=text("recipient_user_id IS NOT NULL")),
        Index("idx_invoice_event", "event_id", postgresql_where=text("event_id IS NOT NULL")),
        Index("idx_invoice_due", "tenant_id", "due_date", postgresql_where=text("status IN ('issued','partially_paid')")),
        Index("idx_invoice_ledger_entry", "ledger_entry_id", postgresql_where=text("ledger_entry_id IS NOT NULL")),
        Index("uq_invoice_number", "tenant_id", "number", unique=True, postgresql_where=text("number IS NOT NULL")),
        Index("uq_invoice_reference", "tenant_id", "reference", unique=True, postgresql_where=text("reference IS NOT NULL")),
        CheckConstraint(
            "status IN ('draft','issued','partially_paid','paid','cancelled','credited','written_off')",
            name="ck_invoice_status",
        ),
        CheckConstraint("currency IN ('CHF','EUR')", name="ck_invoice_currency"),
        CheckConstraint("reference_type IN ('QRR','SCOR','NON')", name="ck_invoice_reference_type"),
        CheckConstraint("message IS NULL OR char_length(message) <= 140", name="ck_invoice_message_len"),
        CheckConstraint("total_rappen >= 0 AND paid_rappen >= 0", name="ck_invoice_amounts"),
        CheckConstraint("fees_rappen >= 0 AND fees_paid_rappen >= 0 AND fees_paid_rappen <= fees_rappen", name="ck_invoice_fees"),
        CheckConstraint("status = 'draft' OR number IS NOT NULL", name="ck_invoice_issued_fields"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    number: Mapped[str | None] = mapped_column(Text)
    number_year: Mapped[int | None] = mapped_column(Integer)
    number_seq: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"), default="draft")
    recipient_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Rechnung an Geschäftspartner (1.19 GP3): mandantengleicher FK auf business_partner, schliesst
    # recipient_user_id aus (ck_invoice_one_recipient). Nach dem Ausstellen eingefroren (HX006).
    partner_id: Mapped[int | None] = mapped_column(BigInteger)
    # «Betrifft Mitglied» (z. B. das Kind, wenn die Eltern zahlen; gesetzt ab GP4), nur mit partner_id.
    subject_user_id: Mapped[int | None] = mapped_column(BigInteger)
    # Beitragslauf, der die Rechnung ausgestellt hat (Rest C), mandantengleicher FK auf dues_run.
    dues_run_id: Mapped[int | None] = mapped_column(BigInteger)
    # Projekt (Projekt-Modul P3/P8); FK folgt mit der Projekt-Tabelle.
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    recipient_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    creditor_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"), default="CHF")
    total_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    paid_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    issue_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    # Geplantes Rechnungsdatum im Entwurf (Rechnungs-Editor v2); beim Ausstellen wird es zu issue_date.
    draft_issue_date: Mapped[date | None] = mapped_column(Date)
    reference: Mapped[str | None] = mapped_column(Text)
    reference_type: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'NON'"), default="NON")
    message: Mapped[str | None] = mapped_column(Text)
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    ledger_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="SET NULL"))
    # 2190 (Altfehler 1.19): Eröffnung des offenen Teils nach Kassenbuch → doppelt (finance_open_items) und Storno-Buchung;
    # beide einmal gesetzt fest (Guard HX006)
    opening_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="SET NULL"))
    cancel_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="SET NULL"))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    pdf_sha256: Mapped[str | None] = mapped_column(Text)
    reminder_level: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"), default=0)
    # 1.19 M-a (2300): Mahnsperre (Grund Pflicht, bis und mit Datum oder unbefristet)
    reminder_block_reason: Mapped[str | None] = mapped_column(Text)
    reminder_block_until: Mapped[date | None] = mapped_column(Date)
    last_reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issued_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    # MWST-Ausweis (1.19 MW, 2050): alle leer = Rechnung ohne MWST. Gesetzt: total_rappen = net_rappen + vat_rappen
    # (ck_invoice_vat), Aufstellung je Satz [{rate_bp, net_rappen, vat_rappen}] (Trigger hocx_invoice_vat_check rechnet
    # nach), Nummer/Steuerkonto/Rundung als Schnappschuss des Buchs. Nach dem Ausstellen eingefroren (HX006).
    vat_number: Mapped[str | None] = mapped_column(Text)
    vat_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_account.id"))
    vat_rounding_rappen: Mapped[int | None] = mapped_column(SmallInteger)
    net_rappen: Mapped[int | None] = mapped_column(BigInteger)
    vat_rappen: Mapped[int | None] = mapped_column(BigInteger)
    vat_breakdown: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))  # None = SQL NULL
    # Beilage «Stundennachweis» (1.19 P8): None = keine, full = mit Personen, no_persons = ohne Namen
    timesheet_mode: Mapped[str | None] = mapped_column(Text)
    # MWST-Nachgang (1.19 MW2, 2060): Leistungsdatum (bestimmt den Satz, sonst Rechnungsdatum), Rundung des Zahlbetrags
    # auf 5 Rappen (−2…+2; total = netto + steuer + rundung, ck_invoice_vat) mit Konto «Rundungsdifferenzen» und
    # Stornodatum. Nach dem Ausstellen eingefroren (HX006; cancelled_on nur beim Storno).
    service_date: Mapped[date | None] = mapped_column(Date)
    payable_rounding_rappen: Mapped[int | None] = mapped_column(SmallInteger)
    rounding_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_account.id"))
    cancelled_on: Mapped[date | None] = mapped_column(Date)
    # Mahngebühren (1.19 M2): Summe der belasteten Gebühren abzüglich erlassener (``invoice_fee``) und davon bezahlt
    # (``invoice_payment.fee_rappen``), gepflegt von invoice_service._recompute_status (Prüflauf rechnet nach).
    # Offener Betrag = total − paid + fees − fees_paid (ck_invoice_fees: 0 ≤ fees_paid ≤ fees).
    fees_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    fees_paid_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)


class InvoiceLine(Base):
    """Rechnungsposition (F4, 1740). Betrag in Rappen (Integer); ``income_account_id`` ist das
    Ertragskonto/die Kategorie der Position (ledger_account, kind income). Nach dem Ausstellen
    eingefroren (Trigger ``hocx_invoice_line_frozen``, HX006)."""

    __tablename__ = "invoice_line"
    __table_args__ = (
        Index("idx_invoice_line_invoice", "invoice_id", "position"),
        Index("idx_invoice_line_income", "income_account_id", postgresql_where=text("income_account_id IS NOT NULL")),
        UniqueConstraint("invoice_id", "position", name="uq_invoice_line_position"),
        CheckConstraint("quantity > 0", name="ck_invoice_line_quantity"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("invoice.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default=text("1"), default=1)
    unit_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    income_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_account.id"))
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    # Projekt der Position (Projekt-Modul P3/P8); FK folgt mit der Projekt-Tabelle.
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    # MWST (1.19 MW): gewählter Satz-Code und Satz-Schnappschuss in Basispunkten (beim Ausstellen mit dem
    # Rechnungsdatum festgelegt). amount_rappen ist der NETTO-Betrag. Leer = ohne MWST.
    vat_code: Mapped[str | None] = mapped_column(Text)
    vat_rate_bp: Mapped[int | None] = mapped_column(Integer)
    # Verrechnung (1.19 P8, 2390): Herkunftsmarke einer aus Projekt-Leistungen erzeugten Zeile. Menge und Satz kommen
    # immer aus ``billing_item`` (gleicher ``line_key``); Invariante als Constraint-Trigger (HX016).
    billing_key: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    billing_source: Mapped[str | None] = mapped_column(Text)


class InvoicePayment(Base):
    """Zahlung/Rückzahlung einer Rechnung (F4, 1740). ``amount_rappen`` positiv = Zahlung, negativ =
    Rückzahlung/Storno. ``finance_transaction_id`` verweist auf die einfache Buchung (Bank an
    Debitoren bzw. Bank an Ertrag), ``ledger_entry_id`` auf eine Journalbuchung (Gutschrift bei
    doppelter Buchhaltung). ``bank_line_id`` kommt in F6 dazu."""

    __tablename__ = "invoice_payment"
    __table_args__ = (
        Index("idx_invoice_payment_invoice", "invoice_id", "paid_on"),
        CheckConstraint("source IN ('manual','bank','credit','write_off','credit_balance')", name="ck_invoice_payment_source"),
        CheckConstraint("amount_rappen <> 0 OR fee_rappen <> 0", name="ck_invoice_payment_amount"),
        CheckConstraint(
            "fee_rappen = 0 OR (source <> 'credit' AND ((fee_rappen > 0 AND amount_rappen >= 0) "
            "OR (fee_rappen < 0 AND amount_rappen <= 0)))",
            name="ck_invoice_payment_fee",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("invoice.id", ondelete="CASCADE"), nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    finance_transaction_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id", ondelete="SET NULL"))
    ledger_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="SET NULL"))
    auto: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    reversed_payment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice_payment.id"))
    note: Mapped[str | None] = mapped_column(Text)
    # Gutschrift auf MWST-Rechnung (1.19 MW2, 2060): Aufteilung je Satz [{rate_bp, net_rappen, vat_rappen}] und
    # Rundungsanteil; Summe = amount_rappen (Trigger hocx_invoice_payment_vat_check), danach fest.
    vat_breakdown: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    payable_rounding_rappen: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Kassenbuch (1.19 MW3, 2080): gebuchte Aufteilung {"income": [{"account_id", "rappen"}], "vat_rappen",
    # "rounding_rappen"} (Summe = amount_rappen, Trigger hocx_invoice_payment_split_check) und alle Buchungen der Zahlung
    # bzw. der Rückbuchung inkl. Neuaufteilung. Danach fest. NULL = doppelte Buchhaltung, Gutschrift oder Altbestand.
    booked_split: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    transaction_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    # 2190: ALLE Kassenbuch-Buchungen der Zahlung bzw. Rückbuchung (inkl. Gegen- und Neuaufteilungsbuchungen) - Sperrgrund
    # «invoice_payment» und Prüflauf finance_receivables_consistency. Einmal gesetzt fest. NULL = Gutschrift bzw. Altbestand,
    # dessen Aufteilung sich nicht eindeutig zuordnen liess (dann ist nur finance_transaction_id gesperrt).
    booking_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    # Mahngebühren (1.19 M2): Anteil dieser Zahlung, der Gebühren tilgt (OR 85: zuerst die Gebühren). ``amount_rappen`` ist
    # nur der Rechnungsanteil; Geldbetrag der Zahlung = amount_rappen + fee_rappen. Rückbuchung = Spiegelbild. Fest.
    fee_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)


class InvoiceDelivery(Base):
    """Versand/Zustellung einer Rechnung (F4, 1740): E-Mail (mit QR-PDF), Druck (Sammeldruck) oder
    «in der App» (Meine Rechnungen). Der Versand-Loop ``finance_invoice_dispatch`` arbeitet die
    E-Mail-Zeilen mit ``status='queued'`` und fälligem ``deliver_after`` ab (Rate-Limit je Mandant)."""

    __tablename__ = "invoice_delivery"
    __table_args__ = (
        Index("idx_invoice_delivery_invoice", "invoice_id", "created_at"),
        Index(
            "idx_invoice_delivery_queue", "deliver_after",
            postgresql_where=text("channel = 'email' AND status = 'queued'"),
        ),
        CheckConstraint("channel IN ('email','print','app')", name="ck_invoice_delivery_channel"),
        CheckConstraint("status IN ('queued','sent','failed','cancelled')", name="ck_invoice_delivery_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("invoice.id", ondelete="CASCADE"), nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    to_address: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    deliver_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class PaymentOrder(Base, TimestampMixin, UpdatedAtMixin):
    """Zahlungsauftrag (Paket 9, 1940): eine Sammlung ausgehender Zahlungen eines Buchs, die der Nutzer
    als ``pain.001.001.09`` ins E-Banking hochlädt (hocX sendet nichts an die Bank). Debitor ist das
    Vereins-Geldkonto (``debtor_iban``, CH/LI); jede Zeile ist eine Überweisung. Rein
    export-orientiert; es wird keine Buchung ausgelöst. ``status`` merkt nur, ob die Datei schon
    heruntergeladen wurde (``exported``), bleibt aber änderbar (erneuter Download möglich)."""

    __tablename__ = "payment_order"
    __table_args__ = (
        Index("idx_payment_order_tenant", "tenant_id", "status", "id"),
        Index("idx_payment_order_book", "book_id", "id"),
        CheckConstraint("status IN ('draft','exported')", name="ck_payment_order_status"),
        CheckConstraint("currency = 'CHF'", name="ck_payment_order_currency"),
        CheckConstraint("char_length(title) BETWEEN 1 AND 140", name="ck_payment_order_title_len"),
        CheckConstraint("char_length(debtor_name) BETWEEN 1 AND 70", name="ck_payment_order_debtor_len"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    # Geldkonto des Vereins (Debitor). IBAN als Snapshot, damit der Auftrag reproduzierbar bleibt; das
    # optionale Geldkonto verknüpft fachlich nur (keine Buchung).
    account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="SET NULL"))
    debtor_name: Mapped[str] = mapped_column(Text, nullable=False)
    debtor_iban: Mapped[str] = mapped_column(Text, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"), default="CHF")
    execution_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"), default="draft")
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class PaymentOrderLine(Base):
    """Eine Zahlung im Zahlungsauftrag (Paket 9, 1940): Empfänger (Name + strukturierte Adresse),
    Empfänger-IBAN/QR-IBAN, Betrag in Rappen und entweder eine QRR-/SCOR-Referenz oder eine
    unstrukturierte Mitteilung. ``tenant_id`` wird aus dem Auftrag gefüllt und gegen ihn geprüft
    (Wächter ``hocx_payment_order_line_tenant_guard``)."""

    __tablename__ = "payment_order_line"
    __table_args__ = (
        Index("idx_payment_order_line_order", "order_id", "position"),
        CheckConstraint("amount_rappen BETWEEN 1 AND 99999999999", name="ck_payment_order_line_amount"),
        CheckConstraint("reference_type IN ('QRR','SCOR','NON')", name="ck_payment_order_line_ref_type"),
        CheckConstraint("char_length(creditor_name) BETWEEN 1 AND 70", name="ck_payment_order_line_name_len"),
        CheckConstraint("message IS NULL OR char_length(message) <= 140", name="ck_payment_order_line_message_len"),
        UniqueConstraint("order_id", "position", name="uq_payment_order_line_position"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("payment_order.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    creditor_name: Mapped[str] = mapped_column(Text, nullable=False)
    creditor_street: Mapped[str | None] = mapped_column(Text)
    creditor_building: Mapped[str | None] = mapped_column(Text)
    creditor_postal_code: Mapped[str] = mapped_column(Text, nullable=False)
    creditor_town: Mapped[str] = mapped_column(Text, nullable=False)
    creditor_country: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CH'"), default="CH")
    creditor_iban: Mapped[str] = mapped_column(Text, nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reference_type: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'NON'"), default="NON")
    reference: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    # Zeile aus einer Lieferantenrechnung (1.19 GP6, 2100): Empfänger/Betrag gesperrt, eine Rechnung höchstens einmal
    supplier_invoice_id: Mapped[int | None] = mapped_column(BigInteger)
    # 2150: beim Übernehmen abgezogenes Skonto (Betrag + Skonto <= offen)
    supplier_discount_rappen: Mapped[int | None] = mapped_column(BigInteger)
    # Rückzahlung eines Guthabens (1.19 Ü3, 2330): Abgleich der Belastung über die EndToEndId
    # FK nur in der Datenbank (finance_credit_balance verweist zurück auf die Zeile; zweiter ORM-FK ergäbe einen Zyklus)
    credit_balance_id: Mapped[int | None] = mapped_column(BigInteger)


class FinanceCreditBalance(Base):
    """Guthaben eines Zahlers aus einer Überzahlung (1.19 Ü1-Ü5, 2330): Geld auf «Vorauszahlungen» des Buchs, bis es
    verrechnet, zurückbezahlt oder als Einnahme behalten wird (``credit_balance_service``). Betrag, Herkunft und
    Eingangsbuchung fest (``hocx_credit_balance_guard``)."""

    __tablename__ = "finance_credit_balance"
    __table_args__ = (
        Index("idx_finance_credit_balance_book", "book_id", "status"),
        Index("idx_finance_credit_balance_tenant", "tenant_id"),
        CheckConstraint("amount_rappen > 0 AND amount_rappen <= 99999999999", name="ck_finance_credit_balance_amount"),
        CheckConstraint("status IN ('open', 'refund_pending', 'applied', 'refunded', 'kept', 'voided')",
                        name="ck_finance_credit_balance_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    # Zahler: Geschäftspartner (mandantengleicher FK nur in der DB) bzw. Mitglied aus der Rechnung
    partner_id: Mapped[int | None] = mapped_column(BigInteger)
    recipient_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    source_invoice_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice.id", ondelete="SET NULL"))
    source_bank_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("bank_statement_line.id", ondelete="SET NULL"))
    parent_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_credit_balance.id"))
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"), default="open")
    ledger_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id"), nullable=False)
    money_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_account.id"), nullable=False)
    finance_transaction_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id", ondelete="SET NULL"))
    resolve_transaction_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    applied_invoice_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice.id", ondelete="SET NULL"))
    applied_payment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice_payment.id", ondelete="SET NULL"))
    payment_order_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("payment_order_line.id", ondelete="SET NULL"))
    refund_iban: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class DuesType(Base):
    """Beitragsart (F5, 1750), buch-fähig. Betrag in Rappen, Ertragskonto (``income_account_id``,
    Standard «Mitgliederbeiträge»). Zuordnung **ohne Personenfelder** (Grundsatz 1/2): entweder über
    eine Liste (``assign_list_id``) oder über eine Funktion/Rolle (``assign_role_id`` -> tenant_role);
    genau eine der beiden ist gesetzt. ``priority`` entscheidet bei mehreren Treffern (höchste gewinnt).
    Der Live-Resolver (``dues_service.resolve_type_users``) löst die betroffenen Mitglieder erst beim
    Lauf auf (keine denormalisierten Personenbezüge)."""

    __tablename__ = "dues_type"
    __table_args__ = (
        Index("idx_dues_type_book", "book_id", "is_archived", text("priority DESC")),
        Index("idx_dues_type_tenant", "tenant_id"),
        Index("idx_dues_type_income", "income_account_id"),
        Index("idx_dues_type_list", "assign_list_id", postgresql_where=text("assign_list_id IS NOT NULL")),
        Index("idx_dues_type_role", "assign_role_id", postgresql_where=text("assign_role_id IS NOT NULL")),
        CheckConstraint("amount_rappen >= 0", name="ck_dues_type_amount"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="ck_dues_type_name_len"),
        CheckConstraint(
            "(assign_list_id IS NOT NULL)::int + (assign_role_id IS NOT NULL)::int = 1",
            name="ck_dues_type_assign",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    income_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id"), nullable=False)
    assign_list_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("list_definition.id", ondelete="SET NULL"))
    assign_role_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("tenant_role.id", ondelete="SET NULL"))
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"), default=0)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class DuesRun(Base):
    """Beitragslauf (F5, 1750), buch-fähig. Legt für ein Geschäftsjahr (``fiscal_year_id``, je Buch)
    aus den gewählten Beitragsarten eine Vorschau an (``preview_snapshot``: Anzahl, Summe, Ausnahmen;
    ``preview_hash``) und stellt sie im Job ``finance_dues_issue`` als Rechnungen (F4) aus. Status:
    draft -> ready (Vorschau da) -> issuing (Job läuft) -> issued. ``is_followup`` = «Nachlauf»
    (umgeht den Doppelrechnungs-Schutz je Jahr). Ausstellen nur mit aktuellem ``preview_hash``."""

    __tablename__ = "dues_run"
    __table_args__ = (
        Index("idx_dues_run_book", "book_id", "status", text("id DESC")),
        Index("idx_dues_run_tenant", "tenant_id", "status"),
        Index("idx_dues_run_fiscal_year", "fiscal_year_id"),
        Index("idx_dues_run_issuing", "id", postgresql_where=text("status = 'issuing'")),
        CheckConstraint("status IN ('draft','ready','issuing','issued','cancelled')", name="ck_dues_run_status"),
        CheckConstraint("char_length(title) BETWEEN 1 AND 160", name="ck_dues_run_title_len"),
        CheckConstraint("status = 'draft' OR preview_hash IS NOT NULL", name="ck_dues_run_ready_hash"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    fiscal_year_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fiscal_year.id"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"), default="draft")
    issue_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    is_followup: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    preview_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    preview_hash: Mapped[str | None] = mapped_column(Text)
    issued_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issued_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class DuesRunItem(Base):
    """Eine Zeile je Mitglied im Beitragslauf (F5, 1750). ``user_id`` ist das app_user-Mitglied,
    ``dues_type_id`` die gewählte Beitragsart (höchste Priorität bei mehreren Treffern), ``amount_rappen``
    der (ggf. angepasste) Betrag. ``excluded`` schliesst die Person aus. Nach dem Ausstellen verweist
    ``invoice_id`` auf die erzeugte Rechnung (F4); ``delivery`` hält den gewählten Weg (email/print).
    ``book_id``/``fiscal_year_id``/``is_followup`` sind aus dem Lauf denormalisiert, damit der
    Teilindex ``uq_dues_run_item_year`` (nur eigene Spalten) die Doppelrechnung je Jahr verhindert."""

    __tablename__ = "dues_run_item"
    __table_args__ = (
        Index("idx_dues_run_item_run", "run_id", "id"),
        Index("idx_dues_run_item_invoice", "invoice_id", postgresql_where=text("invoice_id IS NOT NULL")),
        Index("idx_dues_run_item_user", "tenant_id", "user_id"),
        Index(
            "uq_dues_run_item_year", "fiscal_year_id", "dues_type_id", "user_id", unique=True,
            postgresql_where=text("invoice_id IS NOT NULL AND NOT is_followup"),
        ),
        UniqueConstraint("run_id", "user_id", name="uq_dues_run_item_user"),
        CheckConstraint("amount_rappen >= 0", name="ck_dues_run_item_amount"),
        CheckConstraint("delivery IS NULL OR delivery IN ('email','print')", name="ck_dues_run_item_delivery"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dues_run.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    fiscal_year_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fiscal_year.id"), nullable=False)
    dues_type_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("dues_type.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    excluded: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    exclude_reason: Mapped[str | None] = mapped_column(Text)
    is_followup: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    invoice_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice.id", ondelete="SET NULL"))
    delivery: Mapped[str | None] = mapped_column(Text)
    # Aufgelöster Zahler (1.19 GP4, Migration 2020): Geschäftspartner, an den die Rechnung geht (NULL =
    # Mitglied selbst). In der Vorschau eingefroren, Teil des Vorschau-Hashs; mandantengleicher FK.
    payer_partner_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class BankStatementImport(Base):
    """Ein importierter Kontoauszug (F6, 1770), buch-fähig. Die Rohdatei wird NIE gespeichert - nur
    ihr ``file_sha256`` (UNIQUE je Mandant, erkennt den Doppelimport) und die geparsten Zeilen. Das
    Buch leitet sich aus dem Geldkonto ab (Trigger ``hocx_bank_statement_book``). Status: parsed
    (geparst, noch nichts gebucht) -> matched (Vorschläge da) -> done (alle Zeilen entschieden)."""

    __tablename__ = "bank_statement_import"
    __table_args__ = (
        Index("idx_bank_statement_import_account", "finance_account_id", "imported_at"),
        Index("idx_bank_statement_import_book", "book_id", "imported_at"),
        Index("idx_bank_statement_import_tenant", "tenant_id", "imported_at"),
        UniqueConstraint("tenant_id", "file_sha256", name="uq_bank_statement_import_sha"),
        CheckConstraint("format IN ('camt053','camt054','csv')", name="ck_bank_statement_import_format"),
        CheckConstraint("status IN ('parsed','matched','done')", name="ck_bank_statement_import_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    finance_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="CASCADE"), nullable=False)
    format: Mapped[str] = mapped_column(Text, nullable=False)
    file_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    message_id: Mapped[str | None] = mapped_column(Text)
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    auto_booked_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'parsed'"), default="parsed")
    imported_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class BankStatementLine(Base):
    """Eine Buchung eines Kontoauszugs (F6, 1770). UNIQUE ``(finance_account_id, bank_ref)`` verhindert,
    dass zwei überlappende Auszüge dieselbe Buchung doppelt anlegen. ``amount_rappen`` ist vorzeichen-
    behaftet (Gutschrift +, Lastschrift -). Gegenpartei-Name/IBAN sind mandanten-vertraulich (RLS).
    ``suggestion`` hält den Abgleichsvorschlag (Typ, Rechnung, Konfidenz, Grund). ``status``:
    new -> suggested -> matched -> booked / ignored."""

    __tablename__ = "bank_statement_line"
    __table_args__ = (
        Index("idx_bank_statement_line_import", "import_id", "id"),
        Index("idx_bank_statement_line_account", "finance_account_id", "status"),
        Index("idx_bank_statement_line_book", "book_id", "status"),
        Index("idx_bank_statement_line_tenant", "tenant_id", "status"),
        Index("idx_bank_statement_line_payment", "invoice_payment_id", postgresql_where=text("invoice_payment_id IS NOT NULL")),
        UniqueConstraint("finance_account_id", "bank_ref", name="uq_bank_statement_line_ref"),
        CheckConstraint("status IN ('new','suggested','matched','booked','ignored')", name="ck_bank_statement_line_status"),
        CheckConstraint("remittance IS NULL OR char_length(remittance) <= 140", name="ck_bank_statement_line_remittance_len"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    import_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("bank_statement_import.id", ondelete="CASCADE"), nullable=False)
    finance_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="CASCADE"), nullable=False)
    bank_ref: Mapped[str] = mapped_column(Text, nullable=False)
    booking_date: Mapped[date | None] = mapped_column(Date)
    value_date: Mapped[date | None] = mapped_column(Date)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"))
    reference: Mapped[str | None] = mapped_column(Text)
    remittance: Mapped[str | None] = mapped_column(Text)
    counterparty_name: Mapped[str | None] = mapped_column(Text)
    counterparty_iban: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'new'"), default="new")
    suggestion: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    invoice_payment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice_payment.id", ondelete="SET NULL"))
    finance_transaction_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id", ondelete="SET NULL"))
    # Alle beim Bestätigen erzeugten Buchungen (Zahlung inkl. Kassenbuch-Splits + Überzahlungs-Rest);
    # «Rückgängig» storniert genau diese (F6, 1770).
    booked_transaction_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    # 1.19 GP6 (2100): EndToEndId aus camt (Abgleich mit der Zahlungsauftrag-Zeile) und gebuchte Lieferantenzahlung
    end_to_end_id: Mapped[str | None] = mapped_column(Text)
    supplier_invoice_payment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("supplier_invoice_payment.id", ondelete="SET NULL"))
    # 2150: mitgebuchtes Skonto der Lieferantenzahlung (für «Rückgängig»)
    supplier_discount_payment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("supplier_invoice_payment.id", ondelete="SET NULL"))
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auto: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class InvoiceReminder(Base):
    """Zahlungserinnerung je Rechnung und Stufe (F6, 1770). ``level`` 1 oder 2 (höchstens zwei Stufen,
    keine Gebühren). ``mode``: manual (Kasse sendet mit Klick) / auto (Job versendet). ``status``:
    proposed -> sent / cancelled. ``delivery_id`` verweist auf die ausgelöste ``invoice_delivery``."""

    __tablename__ = "invoice_reminder"
    __table_args__ = (
        Index("idx_invoice_reminder_invoice", "invoice_id", "level"),
        Index("idx_invoice_reminder_tenant", "tenant_id", "status"),
        Index(
            "uq_invoice_reminder_level", "invoice_id", "level", unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
        CheckConstraint("status IN ('proposed','sent','cancelled')", name="ck_invoice_reminder_status"),
        CheckConstraint("mode IN ('manual','auto')", name="ck_invoice_reminder_mode"),
        CheckConstraint("level BETWEEN 1 AND 3", name="ck_invoice_reminder_level"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("invoice.id", ondelete="CASCADE"), nullable=False)
    level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'proposed'"), default="proposed")
    mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'manual'"), default="manual")
    delivery_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice_delivery.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 1.19 M-a (2300): neue Zahlungsfrist dieser Mahnung (Versandtag + Frist des Buchs); nächste Stufe erst danach
    due_on: Mapped[date | None] = mapped_column(Date)


class InvoiceFee(Base):
    """Mahngebühr einer Rechnung (1.19 M2): ``charge`` (beim Versand einer Mahnstufe mit Gebühr, je Mahnung höchstens
    einmal) oder ``waiver`` (Erlass der offenen Gebühren mit Grund, negativer Betrag). Unveränderlich; Summe = invoice.fees_rappen.
    Doppelte Buchhaltung: ``ledger_entry_id`` = «Debitoren an Mahngebühren» bzw. Gegenbuchung; Kassenbuch: keine Buchung
    (Einnahme erst bei Zahlung, Kategorie ``ledger_account_id``). Keine MWST."""

    __tablename__ = "invoice_fee"
    __table_args__ = (
        Index("idx_invoice_fee_invoice", "invoice_id", "id"),
        Index("idx_invoice_fee_tenant", "tenant_id"),
        Index("uq_invoice_fee_reminder", "reminder_id", unique=True,
              postgresql_where=text("kind = 'charge' AND reminder_id IS NOT NULL")),
        CheckConstraint("kind IN ('charge','waiver')", name="ck_invoice_fee_kind"),
        CheckConstraint(
            "(kind = 'charge' AND amount_rappen > 0 AND amount_rappen <= 100000 AND amount_rappen % 5 = 0) "
            "OR (kind = 'waiver' AND amount_rappen < 0 AND reason IS NOT NULL)",
            name="ck_invoice_fee_amount",
        ),
        CheckConstraint("reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000", name="ck_invoice_fee_reason"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("invoice.id", ondelete="CASCADE"), nullable=False)
    reminder_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("invoice_reminder.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fee_on: Mapped[date] = mapped_column(Date, nullable=False)
    ledger_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id"), nullable=False)
    ledger_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id", ondelete="SET NULL"))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class UserProtocolTemplatePreference(Base):
    __tablename__ = "user_protocol_template_preference"

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("template.id", ondelete="SET NULL"))


class UserProtocolScroll(Base):
    __tablename__ = "user_protocol_scroll"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "protocol_id"),
        Index("idx_user_protocol_scroll_protocol", "protocol_id"),
    )

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    protocol_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"), nullable=False)
    last_element_id: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class FineTariff(Base):
    """Zentraler Bussentarif eines Mandanten (0113_element_config_schema).

    Vorher trug jeder Anwesenheitsblock eigene Beträge und ein eigenes Konto, sodass zwei
    Vorlagen verschiedene Tarife haben konnten. Der Block wählt jetzt nur noch
    «Bussen aktiv» (configuration_json.fines_enabled); Konto und Beträge kommen von hier.
    """

    __tablename__ = "fine_tariff"
    __table_args__ = (Index("idx_fine_tariff_account", "account_id"),)

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="SET NULL"))
    amount_late: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False, server_default=text("0"))
    amount_absent: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class AttendanceFine(Base, TimestampMixin):
    __tablename__ = "attendance_fine"
    __table_args__ = (
        Index("idx_attendance_fine_protocol", "protocol_id"),
        Index("idx_attendance_fine_participant", "participant_id"),
        Index("idx_attendance_fine_account", "account_id"),
        Index("idx_attendance_fine_collected_by", "collected_by_user_id"),
        Index("idx_attendance_fine_collected_transaction", "collected_transaction_id"),
        Index("idx_attendance_fine_deleted_by", "deleted_by_user_id"),
        # Migration 0116 (MAIN-BE-016): eine Busse pro Protokoll, Teilnehmer und Typ.
        Index(
            "uq_attendance_fine_participant", "protocol_id", "participant_id", "fine_type",
            unique=True, postgresql_where=text("participant_id IS NOT NULL"),
        ),
        Index(
            "uq_attendance_fine_name", "protocol_id", "participant_name_snapshot", "fine_type",
            unique=True, postgresql_where=text("participant_id IS NULL"),
        ),
        # Baseline bzw. Migration 0115 (MAIN-BE-002/-016)
        CheckConstraint("status IN ('pending', 'collected', 'deleted', 'refunded')", name="attendance_fine_status_check"),
        Index("idx_attendance_fine_refunded_by", "refunded_by_user_id"),
        Index("idx_attendance_fine_refund_transaction", "refund_transaction_id"),
        CheckConstraint("fine_type IN ('late', 'absent')", name="attendance_fine_fine_type_check"),
        CheckConstraint(
            "status <> 'deleted' OR (delete_comment IS NOT NULL AND btrim(delete_comment) <> '')",
            name="ck_attendance_fine_deleted_reason",
        ),
        CheckConstraint(
            "status <> 'refunded' OR (refund_reason IS NOT NULL AND btrim(refund_reason) <> '' AND refunded_at IS NOT NULL)",
            name="ck_attendance_fine_refund_reason",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    protocol_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="CASCADE"), nullable=False)
    participant_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    participant_name_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    fine_type: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False)
    account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    collected_transaction_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id", ondelete="SET NULL"))
    closed_in_protocol_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="SET NULL"))
    collected_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Soft-Delete mit Begründung (MAIN-BE-002, Migration 0115): nur für Bussen, deren
    # Ursprungsprotokoll abgeschlossen ist; closed_in_protocol_id zeigt dann auf das
    # Protokoll, in dem die Löschung aufgeführt wird.
    delete_comment: Mapped[str | None] = mapped_column(Text)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Zurückerstattet (0880): Gegenbuchung im offenen Jahr, Pflicht-Begründung
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refunded_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    refund_reason: Mapped[str | None] = mapped_column(Text)
    refund_transaction_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id", ondelete="SET NULL"))


class FineTariffGroup(Base, TimestampMixin, UpdatedAtMixin):
    """Bussentarif für Pendenzen-Bussen (Migration 0169), z. B. "Lernende" oder "Vollverdiener".
    Jede Regel hat je Tarif eigene Beträge; Personen ohne Tarif zahlen nach dem Standardtarif."""

    __tablename__ = "fine_tariff_group"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_fine_tariff_group_tenant_name"),
        Index("uq_fine_tariff_group_default", "tenant_id", unique=True, postgresql_where=text("is_default")),
        CheckConstraint("amount_late IS NULL OR amount_late >= 0", name="ck_fine_tariff_group_amount_late"),
        CheckConstraint("amount_absent IS NULL OR amount_absent >= 0", name="ck_fine_tariff_group_amount_absent"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Anwesenheitsbussen je Tarif (Migration 0172); NULL = Vereinstarif (fine_tariff)
    amount_late: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    amount_absent: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))


class TodoFineRule(Base, TimestampMixin, UpdatedAtMixin):
    """Regel für Bussen auf zu spät erledigte Pendenzen (Migration 0169).

    Filter: Tags (filter_tags), Aufgabenpakete, Verantwortliche und Rollen (Untertabellen). Innerhalb
    einer Art genügt ein Treffer, alle gesetzten Arten müssen passen; eine leere Art schränkt nicht
    ein. Betrag je Person: Grundbetrag + (volle Intervalle seit Fälligkeit) x Intervallbetrag.
    """

    __tablename__ = "todo_fine_rule"
    __table_args__ = (
        Index("idx_todo_fine_rule_tenant", "tenant_id", "sort_index"),
        Index("idx_todo_fine_rule_account", "account_id"),
        CheckConstraint("interval_days BETWEEN 1 AND 365", name="ck_todo_fine_rule_interval"),
        CheckConstraint("split_mode IN ('each', 'split')", name="ck_todo_fine_rule_split_mode"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    applies_from: Mapped[date] = mapped_column(Date, nullable=False, server_default=text("CURRENT_DATE"))
    interval_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    split_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'each'"), default="each")
    account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="SET NULL"))
    filter_tags: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)


class TodoFineRuleRate(Base):
    __tablename__ = "todo_fine_rule_rate"
    __table_args__ = (
        PrimaryKeyConstraint("rule_id", "tariff_group_id", name="todo_fine_rule_rate_pkey"),
        Index("idx_todo_fine_rule_rate_group", "tariff_group_id"),
    )

    rule_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("todo_fine_rule.id", ondelete="CASCADE"), nullable=False)
    tariff_group_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fine_tariff_group.id", ondelete="CASCADE"), nullable=False)
    base_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, server_default=text("0"))
    interval_amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, server_default=text("0"))


class TodoFineRuleTaskPackage(Base):
    __tablename__ = "todo_fine_rule_task_package"
    __table_args__ = (
        PrimaryKeyConstraint("rule_id", "task_package_id", name="todo_fine_rule_task_package_pkey"),
        Index("idx_todo_fine_rule_task_package_target", "task_package_id"),
    )

    rule_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("todo_fine_rule.id", ondelete="CASCADE"), nullable=False)
    task_package_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("task_package.id", ondelete="CASCADE"), nullable=False)


class TodoFineRuleParticipant(Base):
    __tablename__ = "todo_fine_rule_participant"
    __table_args__ = (
        PrimaryKeyConstraint("rule_id", "participant_id", name="todo_fine_rule_participant_pkey"),
        Index("idx_todo_fine_rule_participant_target", "participant_id"),
    )

    rule_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("todo_fine_rule.id", ondelete="CASCADE"), nullable=False)
    participant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)


class TodoFineRuleRole(Base):
    __tablename__ = "todo_fine_rule_role"
    __table_args__ = (
        PrimaryKeyConstraint("rule_id", "role_id", name="todo_fine_rule_role_pkey"),
        Index("idx_todo_fine_rule_role_target", "role_id"),
    )

    rule_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("todo_fine_rule.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant_role.id", ondelete="CASCADE"), nullable=False)


class TodoFine(Base, TimestampMixin, UpdatedAtMixin):
    """Beim Erledigen eingefrorene Busse einer Person für eine verspätete Pendenz (Migration 0169).
    Offene Pendenzen haben keine Zeile; ihre laufende Busse rechnet todo_fine_service jedes Mal."""

    __tablename__ = "todo_fine"
    __table_args__ = (
        Index(
            "uq_todo_fine_todo_participant", "protocol_todo_id", "participant_id", unique=True,
            postgresql_where=text("protocol_todo_id IS NOT NULL AND participant_id IS NOT NULL"),
        ),
        Index("idx_todo_fine_tenant_id", "tenant_id"),
        Index("idx_todo_fine_protocol_todo_id", "protocol_todo_id"),
        Index("idx_todo_fine_rule_id", "rule_id"),
        Index("idx_todo_fine_participant_id", "participant_id"),
        Index("idx_todo_fine_account_id", "account_id"),
        Index("idx_todo_fine_collected_transaction_id", "collected_transaction_id"),
        Index("idx_todo_fine_collected_by_user_id", "collected_by_user_id"),
        Index("idx_todo_fine_deleted_by_user_id", "deleted_by_user_id"),
        CheckConstraint("status IN ('pending', 'collected', 'deleted', 'refunded')", name="ck_todo_fine_status"),
        Index("idx_todo_fine_refunded_by", "refunded_by_user_id"),
        Index("idx_todo_fine_refund_transaction", "refund_transaction_id"),
        CheckConstraint(
            "status <> 'deleted' OR (delete_comment IS NOT NULL AND btrim(delete_comment) <> '')",
            name="ck_todo_fine_deleted_reason",
        ),
        CheckConstraint(
            "status <> 'refunded' OR (refund_reason IS NOT NULL AND btrim(refund_reason) <> '' AND refunded_at IS NOT NULL)",
            name="ck_todo_fine_refund_reason",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    protocol_todo_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol_todo.id", ondelete="SET NULL"))
    rule_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("todo_fine_rule.id", ondelete="SET NULL"))
    participant_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    participant_name_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    task_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    # Eigene Stufe der Busse (Migration 1240, K8): Stufe der Pendenz beim Erzeugen, beim Löschen der
    # Pendenz deren letzte Stufe (Trigger) - die Busse behält sie, auch ohne Pendenz
    classification: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("1"), default=1)
    rule_name_snapshot: Mapped[str | None] = mapped_column(Text)
    tariff_name_snapshot: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    completed_on: Mapped[date] = mapped_column(Date, nullable=False)
    days_late: Mapped[int] = mapped_column(Integer, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_account.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    collected_transaction_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id", ondelete="SET NULL"))
    collected_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    delete_comment: Mapped[str | None] = mapped_column(Text)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Zurückerstattet (0880): Gegenbuchung im offenen Jahr, Pflicht-Begründung
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refunded_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    refund_reason: Mapped[str | None] = mapped_column(Text)
    refund_transaction_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_transaction.id", ondelete="SET NULL"))


class SubmissionAssignment(Base, TimestampMixin, UpdatedAtMixin, ClassificationMixin, PublicationMixin):
    """Konfiguration einer Abgabe (Upload-Box), gekoppelt an Termine (per Tag-Filter + Offset), eine Liste (+ Stichtag)
    oder manuell (weder Termine noch Liste: genau ein Element, optional mit Stichtag)."""

    __tablename__ = "submission_assignment"
    __table_args__ = (
        UniqueConstraint("tenant_id", "public_slug", name="uq_submission_assignment_tenant_slug"),
        # Ziel mandantengleicher Fremdschlüssel (resource_assignment, Migration 0195)
        UniqueConstraint("tenant_id", "id", name="uq_submission_assignment_tenant_id"),
        CheckConstraint("source_type IN ('events', 'list', 'manual')", name="ck_submission_assignment_source_type"),
        CheckConstraint("owner_access IN ('off', 'view', 'manage')", name="ck_submission_assignment_owner_access"),
        CheckConstraint("owner_access_days BETWEEN 1 AND 90", name="ck_submission_assignment_owner_access_days"),
        CheckConstraint(
            # Tage vor/nach Termin bzw. Stichtag sind bewusst optional (siehe Migration
            # 0056_submission_flexible_window): NULL = kein Zeitfenster, die Abgabe bleibt offen,
            # bis sie manuell geschlossen wird (SubmissionUpload.status = 'closed').
            "(source_type = 'events' AND tag_filter IS NOT NULL "
            "AND list_definition_id IS NULL AND deadline IS NULL) OR "
            "(source_type = 'list' AND list_definition_id IS NOT NULL "
            "AND tag_filter IS NULL AND offset_days_before IS NULL AND offset_days_after IS NULL) OR "
            "(source_type = 'manual' AND tag_filter IS NULL AND list_definition_id IS NULL "
            "AND offset_days_before IS NULL AND offset_days_after IS NULL)",
            name="ck_submission_assignment_source_fields",
        ),
        CheckConstraint("offset_days_before IS NULL OR offset_days_before >= 0", name="ck_submission_assignment_offset_before"),
        CheckConstraint("offset_days_after IS NULL OR offset_days_after >= 0", name="ck_submission_assignment_offset_after"),
        CheckConstraint(
            # Zyklus-Filter nur fuer Termin-Abgaben: cycle_config_id und cycle_offsets gehoeren
            # zusammen (Migration 0079_submission_cycle_filter).
            "(cycle_config_id IS NULL AND jsonb_array_length(cycle_offsets) = 0) OR "
            "(cycle_config_id IS NOT NULL AND source_type = 'events' AND jsonb_array_length(cycle_offsets) > 0)",
            name="ck_submission_assignment_cycle_filter",
        ),
        CheckConstraint("max_files_per_element IS NULL OR max_files_per_element >= 1", name="ck_submission_assignment_max_files"),
        CheckConstraint("max_file_size_mb >= 1", name="ck_submission_assignment_max_size"),
        CheckConstraint("max_video_size_mb IS NULL OR max_video_size_mb BETWEEN 1 AND 1024", name="ck_submission_assignment_max_video_size"),
        CheckConstraint("sort_order IN ('alphabetical', 'date', 'proximity')", name="ck_submission_assignment_sort_order"),
        CheckConstraint("auto_close IN ('never', 'first_upload', 'max_files')", name="ck_submission_assignment_auto_close"),
        # «Nur intern» oder «intern und über einen Link» (Migration 0980); intern ohne persönlichen Link
        CheckConstraint("access_mode IN ('internal', 'link')", name="ck_submission_assignment_access_mode"),
        CheckConstraint("access_mode = 'link' OR owner_access = 'off'", name="ck_submission_assignment_internal_owner_access"),
        # Meldung bei neuen Abgaben (1.19 D4, Migration 2220)
        CheckConstraint("notify_mode IN ('off', 'instant', 'daily')", name="ck_submission_assignment_notify_mode"),
        CheckConstraint(
            "jsonb_typeof(notify_recipient_ids) = 'array' AND jsonb_array_length(notify_recipient_ids) <= 100",
            name="ck_submission_assignment_notify_recipients",
        ),
        Index("idx_submission_assignment_tenant_active", "tenant_id", "is_active"),
        Index("idx_submission_assignment_list_definition", "list_definition_id"),
        Index("idx_submission_assignment_cycle_config", "cycle_config_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    public_slug: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    tag_filter: Mapped[str | None] = mapped_column(Text)
    offset_days_before: Mapped[int | None] = mapped_column(Integer)
    offset_days_after: Mapped[int | None] = mapped_column(Integer)
    # Optionaler Zyklus-Filter der Termin-Quelle: nur Termine, die per event_cycle einem der
    # Zyklen (cycle_config + aktuelles Zyklusjahr + Offset) zugeordnet sind. cycle_offsets:
    # 0 = aktueller Zyklus, -1 = vorheriger usw. Ohne cycle_config_id: alle Termine mit dem Tag.
    cycle_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cycle_config.id", ondelete="RESTRICT"))
    cycle_offsets: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    list_definition_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("list_definition.id", ondelete="RESTRICT"))
    deadline: Mapped[date | None] = mapped_column(Date)
    allowed_file_types: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    max_files_per_element: Mapped[int | None] = mapped_column(Integer, server_default=text("5"))
    max_file_size_mb: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("20"))
    # Eigene Grenze für Videos (.mp4/.m4v/.mov), bis zur Galerie-Grenze 1 GiB (Migration 0410).
    # NULL = die öffentliche Abgabebox nimmt keine Videos an (Bestand vor 1.10: erst auf Wunsch)
    max_video_size_mb: Mapped[int | None] = mapped_column(Integer, server_default=text("1024"), default=1024)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    sort_order: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'date'"))
    # Element nach einer Abgabe ueber die Abgabebox automatisch schliessen: 'never',
    # 'first_upload' oder 'max_files' (Migration 0099_submission_auto_close).
    auto_close: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'never'"))
    # Nach dem Ende des Fensters/Stichtag offen halten, bis auto_close oder Schliessen von Hand
    # greift (Migration 0173); die Pendenz bleibt am Enddatum fällig.
    keep_open_after_end: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Tags für jede Pendenz der Abgabe; todo_own_tag = zusätzlich ein Tag mit dem Titel der Abgabe
    # (Migration 0202, Abgleich in submission_service.sync_submission_todos)
    todo_tags: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    todo_own_tag: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    responsible_participant_source: Mapped[str | None] = mapped_column(Text)
    # Persönlicher Link für Verantwortliche (Migration 0181): off · view · manage
    owner_access: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'off'"), default="off")
    # Gültigkeit des persönlichen Links in Tagen (0182)
    owner_access_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("30"), default=30)
    # Nach dem Zurückziehen nur noch über den persönlichen Link abgeben (0182, Abgabebox sperrt das Element)
    owner_resubmit_only_personal: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    # Alle Elemente abgegeben oder geschlossen, nichts kommt mehr dazu (0182, Reiter «Abgeschlossen»)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # «internal» = nur angemeldet aus der Pendenz, ohne Abgabe-Link (die Abgabebox findet sie nicht,
    # Trigger trg_submission_assignment_link_internal); «link» = zusätzlich über Abgabe-Links (0980)
    access_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'link'"), default="link")
    # Ueber welche Abgabe-Links (SubmissionLink) diese Abgabe oeffentlich erreichbar ist. Ohne
    # Link ist sie ueber die Abgabebox nicht erreichbar.
    links: Mapped[list["SubmissionLink"]] = relationship(
        "SubmissionLink",
        secondary="submission_assignment_link",
        order_by="SubmissionLink.id",
        lazy="selectin",
        passive_deletes=True,
    )
    # Projekt (1.19 P1, Migration 2000_project_core): typisierte Verknüpfung, mandantengleicher FK, ON DELETE SET NULL
    project_id: Mapped[int | None] = mapped_column(BigInteger)
    # Meldung bei neuen Abgaben (1.19 D4, Migration 2220, notifications/submissions.py): off · instant ·
    # daily (18:00 Ortszeit); bestimmte Empfänger als interne Konto-IDs (leer = Prüfer bzw. Verwaltung);
    # Cursor = ab wann gemeldet wird (Einschalten setzt jetzt, ältere Eingänge nie)
    notify_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'off'"), default="off")
    notify_recipient_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    notify_cursor_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SubmissionManualElement(Base, TimestampMixin, UpdatedAtMixin):
    """Von Hand angelegtes Element einer Einzelabgabe (source_type 'manual', Migration 0198).

    Name, optionales Zeitfenster und Verantwortliche (Personen-IDs des Mandanten als JSONB wie bei
    Terminen). Das Standard-Element (``is_default``) behält die Referenz ``manual`` und den alten
    Einreichungs-Schlüssel (alle Ziele NULL); alle anderen heissen ``manual-<public_id>`` und ihre
    Einreichungen tragen ``submission_upload.manual_element_id``. Geschrieben nur über
    SubmissionService (prüft Mandant der Verantwortlichen)."""

    __tablename__ = "submission_manual_element"
    __table_args__ = (
        UniqueConstraint("assignment_id", "id", name="uq_submission_manual_element_assignment_id"),
        ForeignKeyConstraint(
            ["tenant_id", "assignment_id"], ["submission_assignment.tenant_id", "submission_assignment.id"],
            ondelete="CASCADE", name="fk_submission_manual_element_assignment",
        ),
        CheckConstraint("length(btrim(name)) BETWEEN 1 AND 200", name="ck_submission_manual_element_name"),
        CheckConstraint(
            "window_start IS NULL OR window_end IS NULL OR window_start <= window_end", name="ck_submission_manual_element_window"
        ),
        CheckConstraint("jsonb_typeof(responsible_participant_ids) = 'array'", name="ck_submission_manual_element_responsible"),
        Index("uq_submission_manual_element_default", "assignment_id", unique=True, postgresql_where=text("is_default")),
        Index("idx_submission_manual_element_tenant", "tenant_id"),
        Index("idx_submission_manual_element_assignment", "assignment_id", "sort_index"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    assignment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    window_start: Mapped[date | None] = mapped_column(Date)
    window_end: Mapped[date | None] = mapped_column(Date)
    responsible_participant_ids: Mapped[list[int]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list
    )
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)


class SubmissionLink(Base, TimestampMixin, UpdatedAtMixin):
    """Zugangslink zur oeffentlichen Abgabebox. `token` ist ein zufaelliger, nicht erratbarer
    Wert, der selbst die Authentifizierung ist (Teil der URL: <abgabebox-domain>/<token>);
    `name` ist nur die Klartext-Bezeichnung im Admin-Bereich.

    Der Link legt den Mandanten fest (der separate abgabebox-backend-Service loest ueber das
    Token den Mandanten und die freigegebenen Abgaben auf - der Mandanten-public_slug spielt
    dort keine Rolle mehr). Die restricted Rolle hocx_abgabebox darf nur (id, tenant_id, token)
    lesen, siehe Migration 0075_submission_link."""

    __tablename__ = "submission_link"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_submission_link_tenant_name"),
        # Hoechstens ein Standard-Link je Mandant (wird beim Anlegen einer Abgabe vorausgewaehlt).
        Index("uq_submission_link_tenant_default", "tenant_id", unique=True, postgresql_where=text("is_default")),
        # «verify» ist die Route der Prüfseite in der Abgabebox (/verify) und nie ein Token.
        CheckConstraint("lower(token) <> 'verify'", name="ck_submission_link_token_reserved"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    token: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    # Ablauf (Migration 0333): NULL = unbefristet. Ein abgelaufener Link ist für die Abgabebox
    # unsichtbar (hocx_rls_abgabebox_tenant + Policy), antwortet also wie ein unbekannter.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


submission_assignment_link_table = Table(
    "submission_assignment_link",
    Base.metadata,
    Column("assignment_id", BigInteger, ForeignKey("submission_assignment.id", ondelete="CASCADE"), primary_key=True),
    Column("link_id", BigInteger, ForeignKey("submission_link.id", ondelete="CASCADE"), primary_key=True),
    Index("idx_submission_assignment_link_link", "link_id"),
)


class SubmissionUpload(Base, TimestampMixin):
    """Append-only Log der Abgabe-Ereignisse (Erstabgabe/Reopen/erneute Abgabe) je Element.

    Bewusst append-only statt mutierbar: die restricted Postgres-Rolle des separaten
    abgabebox-backend-Service darf auf dieser Tabelle nur INSERT (kein UPDATE/DELETE),
    damit ein kompromittierter öffentlicher Prozess frühere Abgaben nicht verändern kann.
    Der aktuelle Zustand eines Elements ist der Status der Zeile mit der höchsten id
    je (assignment_id, event_id, list_entry_id, manual_element_id). Uploads des Standard-Elements
    einer manuellen Abgabe tragen kein Ziel (Migration 0080), die der weiteren Elemente
    ``manual_element_id`` (Migration 0198).
    """

    __tablename__ = "submission_upload"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(event_id, list_entry_id, manual_element_id) <= 1",
            name="ck_submission_upload_at_most_one_target",
        ),
        # Element einer Einzelabgabe gehört zur selben Abgabe (Migration 0198)
        ForeignKeyConstraint(
            ["assignment_id", "manual_element_id"],
            ["submission_manual_element.assignment_id", "submission_manual_element.id"],
            ondelete="CASCADE", name="fk_submission_upload_manual_element",
        ),
        # 'reopened' bleibt in der CHECK-Liste fuer historische Zeilen aus vor der 2026-08-17
        # Umstellung auf kumulative Uploads (siehe submission_service.py) - der Service erzeugt
        # diesen Wert nicht mehr neu, behandelt ihn aber weiterhin gleichwertig zu 'submitted'.
        CheckConstraint("status IN ('submitted', 'reopened', 'closed')", name="ck_submission_upload_status"),
        Index("idx_submission_upload_assignment_event", "assignment_id", "event_id"),
        Index("idx_submission_upload_assignment_list_entry", "assignment_id", "list_entry_id"),
        Index("idx_submission_upload_event", "event_id"),
        Index("idx_submission_upload_list_entry", "list_entry_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    assignment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("submission_assignment.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="CASCADE"))
    list_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("list_entry.id", ondelete="CASCADE"))
    # Zusätzliches Element einer Einzelabgabe (0198); NULL beim Standard-Element «manual»
    manual_element_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SubmissionUploadFile(Base, TimestampMixin):
    __tablename__ = "submission_upload_file"
    __table_args__ = (
        UniqueConstraint("upload_id", "sort_index", name="uq_submission_upload_file_sort"),
        Index("idx_submission_upload_file_upload", "upload_id"),
        Index("idx_submission_upload_file_stored_file", "stored_file_id"),
        Index("idx_submission_upload_file_arrival_open", "upload_id", postgresql_where=text("arrival_notified_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    upload_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("submission_upload.id", ondelete="CASCADE"), nullable=False)
    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="RESTRICT"), nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    delete_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Set by photo_album_service.sync_submission_uploads once this file has been folded
    # into its target album(s) - NULL means "not yet synced" (or synced before this column
    # existed, in which case the next tick treats it as new; harmless, add_items is
    # idempotent). Bounds that periodic sweep to new-since-last-tick rows instead of
    # re-scanning every clean image submission ever uploaded on every tick, forever.
    album_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Über den persönlichen Link zurückgezogen (0181): zählt nicht mehr, wiederherstellbar
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Meldung bei neuen Abgaben (1.19 D4, Migration 2220): schon gemeldet bzw. bewusst übergangen
    arrival_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Anzeigedatum aufs Termin-Datum (1.19 B++, Migration 2350): von submission_display_date_service
    # geprüft. NULL = noch offen (auch der Bestand vor 2350, den der Lauf photo_album_sync nachholt).
    display_date_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OverloadRejection(Base):
    """Abgewiesene neue Nutzer bei Überlast (0151_overload_priority), je Prozess alle ~15 s
    zusammengefasst. Plattformdaten ohne RLS wie system_error_log - nur /admin/system liest sie."""

    __tablename__ = "overload_rejection"
    __table_args__ = (
        Index("idx_overload_rejection_created", "created_at"),
        Index("idx_overload_rejection_tenant", "tenant_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    instance: Mapped[str] = mapped_column(Text, nullable=False)
    tenant_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"))
    load_priority: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rejected: Mapped[int] = mapped_column(Integer, nullable=False)
    users: Mapped[int] = mapped_column(Integer, nullable=False)
    pressure_percent: Mapped[int] = mapped_column(Integer, nullable=False)


class SubmissionDisplayDateNotice(Base):
    """Hinweis im Upload-Verlauf (1.19 B++, Migration 2350): hocX hat das Anzeigedatum der Bilder einer
    Einreichung (``upload_id``) auf das Termin-Datum ``target_date`` gesetzt. ``file_count`` = Zahl der
    geänderten Bilder. Stand: pending (offen) · confirmed (so lassen) · undone (Anzeigedatum entfernt) ·
    capture_written (zusätzlich das Aufnahmedatum über die Korrektur gesetzt). Geschrieben nur über
    submission_display_date_service."""

    __tablename__ = "submission_display_date_notice"
    __table_args__ = (
        UniqueConstraint("upload_id", name="uq_submission_display_date_notice_upload"),
        ForeignKeyConstraint(
            ["tenant_id", "assignment_id"], ["submission_assignment.tenant_id", "submission_assignment.id"],
            ondelete="CASCADE", name="fk_submission_display_date_notice_assignment",
        ),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'undone', 'capture_written')", name="ck_submission_display_date_notice_status"
        ),
        CheckConstraint("file_count >= 0 AND failed_count >= 0", name="ck_submission_display_date_notice_counts"),
        CheckConstraint("char_length(element_ref) BETWEEN 1 AND 200", name="ck_submission_display_date_notice_element_ref"),
        Index("idx_submission_display_date_notice_assignment", "tenant_id", "assignment_id", "element_ref"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    assignment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    upload_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("submission_upload.id", ondelete="CASCADE"), nullable=False)
    element_ref: Mapped[str] = mapped_column(Text, nullable=False)
    # Mandantengleicher FK auf event (Migration: ON DELETE SET NULL (event_id))
    event_id: Mapped[int | None] = mapped_column(BigInteger)
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class SubmissionUploadLog(Base):
    __tablename__ = "submission_upload_log"
    __table_args__ = (
        Index("idx_upload_log_assignment_element", "assignment_id", "element_ref"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    assignment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("submission_assignment.id", ondelete="CASCADE"), nullable=False)
    element_ref: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    # Ablehnungs-Zeilen der Abgabebox für den Upload-Verlauf (Migration 0254): schreibt nur die
    # Abgabebox; der Trigger trg_submission_upload_log_history überträgt sie und leert Name/Grösse.
    request_ref: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    upload_id: Mapped[int | None] = mapped_column(BigInteger)
    reason_code: Mapped[str | None] = mapped_column(Text)
    file_name: Mapped[str | None] = mapped_column(Text)
    file_size: Mapped[int | None] = mapped_column(BigInteger)


class SystemErrorLog(Base):
    """App-wide captured backend errors - visible only in the platform-admin panel, never
    surfaced to a customer/public request (see the global exception handlers in
    backend/app/main.py and abgabebox-backend/app/main.py, and app/core/error_log.py)."""

    __tablename__ = "system_error_log"
    __table_args__ = (
        CheckConstraint("source IN ('backend', 'abgabebox-backend')", name="ck_system_error_log_source"),
        Index("idx_system_error_log_created", "created_at"),
        Index("idx_system_error_log_tenant", "tenant_id", "created_at"),
        Index("idx_system_error_log_type", "error_type", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    tenant_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="SET NULL"))
    # Veraltet (0139): neue Einträge verweisen über actor_user_id/actor_admin_id auf das Konto, damit
    # nach dem Löschen einer Person keine E-Mail-Adresse im Protokoll zurückbleibt (PRIV-002).
    actor_email: Mapped[str | None] = mapped_column(Text)
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    actor_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    request_method: Mapped[str | None] = mapped_column(Text)
    request_path: Mapped[str | None] = mapped_column(Text)
    status_code: Mapped[int | None] = mapped_column(Integer)
    error_type: Mapped[str] = mapped_column(Text, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    traceback: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    # Fehlergruppe (0441): Hash aus Typ + normalisierter Route, gesetzt vom Datenbank-Trigger.
    fingerprint: Mapped[str | None] = mapped_column(Text)



class SystemJobStatus(Base):
    """Aktueller Stand eines periodischen Jobs (Loop, Worker, Host-Cron) für /admin/jobs. Wird
    nur über die SQL-Funktionen record_job_run/record_job_start/record_job_heartbeat geschrieben
    (Migration 0105), damit auch die eingeschränkten DB-Rollen melden können - hier nur lesen."""

    __tablename__ = "system_job_status"
    __table_args__ = (
        CheckConstraint("last_status IN ('running', 'success', 'failure')", name="ck_system_job_status_last_status"),
    )

    job_name: Mapped[str] = mapped_column(Text, primary_key=True)
    last_status: Mapped[str | None] = mapped_column(Text)
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_duration_ms: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    run_count: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    failure_count: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class SystemRuntimeMetric(Base):
    """Laufzeitkennzahlen je Dienstprozess (core/runtime_metrics.py, Migration 0148). Geschrieben
    nur über record_runtime_metrics, gelesen von system_health_service._check_runtime."""

    __tablename__ = "system_runtime_metric"

    instance: Mapped[str] = mapped_column(Text, primary_key=True)
    process_kind: Mapped[str] = mapped_column(Text, nullable=False)
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, nullable=False)


class SystemJobRun(Base):
    """Verlauf der Läufe eines Jobs (siehe SystemJobStatus). Bei hochfrequenten Jobs nur Fehler und
    der erste Erfolg danach, Aufräumen über log_cleanup_loop."""

    __tablename__ = "system_job_run"
    __table_args__ = (
        CheckConstraint("status IN ('success', 'failure')", name="ck_system_job_run_status"),
        Index("idx_system_job_run_job_id", "job_name", "id"),
        Index("idx_system_job_run_finished", "finished_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)


class SystemAlertState(Base):
    """Aktuell offenes Problem aus dem Systemmonitoring (siehe app/services/system_alert_service.py)."""

    __tablename__ = "system_alert_state"
    __table_args__ = (CheckConstraint("severity IN ('warning', 'critical')", name="ck_system_alert_state_severity"),)

    problem_key: Mapped[str] = mapped_column(Text, primary_key=True)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    notified_severity: Mapped[str | None] = mapped_column(Text)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Quittung durch einen Plattform-Admin (0209_admin_alert_ack); verfällt mit der Zeile, wenn das
    # Problem verschwindet.
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    acknowledged_note: Mapped[str | None] = mapped_column(Text)


class SystemHealthEvent(Base):
    """Verlauf des Systemmonitorings für /admin/system: Problem aufgetreten/behoben, Container neu gestartet."""

    __tablename__ = "system_health_event"
    __table_args__ = (
        CheckConstraint("kind IN ('problem', 'resolved', 'container_restart')", name="ck_system_health_event_kind"),
        CheckConstraint("severity IN ('info', 'warning', 'critical')", name="ck_system_health_event_severity"),
        Index("idx_system_health_event_created", "created_at"),
        Index("idx_system_health_event_subject", "subject", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlatformNotificationSettings(Base):
    """ntfy-Konfiguration aus /admin/notifications - genau eine Zeile (id = 1, DB-CHECK). Tokens
    nur verschlüsselt (secret_crypto); status_token_hash prüft der öffentliche Summary-Endpoint."""

    __tablename__ = "platform_notification_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_platform_notification_settings_singleton"),
        CheckConstraint("reminder_hours BETWEEN 0 AND 168", name="ck_platform_notification_settings_reminder_hours"),
        CheckConstraint("smtp_security IN ('starttls', 'ssl', 'none')", name="ck_platform_notification_settings_smtp_security"),
        CheckConstraint("smtp_port BETWEEN 1 AND 65535", name="ck_platform_notification_settings_smtp_port"),
        CheckConstraint(
            "email_failure_reason IS NULL OR email_failure_reason IN ('connection', 'timeout', 'tls', 'auth', 'sender_rejected', 'recipient_rejected', 'message_rejected', 'rejected', 'other')",
            name="ck_platform_notification_settings_email_failure_reason",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ntfy_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    ntfy_server_url: Mapped[str | None] = mapped_column(Text)
    ntfy_topic: Mapped[str | None] = mapped_column(Text)
    ntfy_token_encrypted: Mapped[str | None] = mapped_column(Text)
    admin_url: Mapped[str | None] = mapped_column(Text)
    reminder_hours: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("6"))
    status_token_hash: Mapped[str | None] = mapped_column(Text)
    status_token_encrypted: Mapped[str | None] = mapped_column(Text)
    # Letzte Abfrage des Statusendpunkts mit gültigem Token (Migration 0390, Check alert_channel)
    status_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_send_error: Mapped[str | None] = mapped_column(Text)
    last_send_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    # E-Mail-Versand (Migration 0170): SMTP, Passwort nur verschlüsselt (secret_crypto)
    email_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    smtp_host: Mapped[str | None] = mapped_column(Text)
    smtp_port: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("587"), default=587)
    smtp_security: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'starttls'"), default="starttls")
    smtp_username: Mapped[str | None] = mapped_column(Text)
    smtp_password_encrypted: Mapped[str | None] = mapped_column(Text)
    email_from_address: Mapped[str | None] = mapped_column(Text)
    email_from_name: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'hocX'"), default="hocX")
    email_link_base_url: Mapped[str | None] = mapped_column(Text)
    email_last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    email_last_error: Mapped[str | None] = mapped_column(Text)
    email_last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Versandstatus (Migration 0210, notifications/delivery_status.py): Fehler seit dem letzten Erfolg
    email_failure_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    email_failure_reason: Mapped[str | None] = mapped_column(Text)
    email_failing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Notification(Base):
    """Benachrichtigung je Empfänger: Warteschlange und Versandprotokoll (Migration 0170).
    Anlegen nur über app.notifications.publish; versenden nur der Loop notification_dispatch."""

    __tablename__ = "notification"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'sent', 'skipped', 'failed')", name="ck_notification_status"),
        UniqueConstraint("dedupe_key", name="uq_notification_dedupe_key"),
        Index("idx_notification_tenant", "tenant_id"),
        Index("idx_notification_recipient", "recipient_id", "created_at"),
        Index("idx_notification_pending", "deliver_after", postgresql_where=text("status = 'pending'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    recipient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    group_key: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[int | None] = mapped_column(BigInteger)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    dedupe_key: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), default="pending")
    skip_reason: Mapped[str | None] = mapped_column(Text)
    deliver_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class InboxItem(Base):
    """Benachrichtigung in der App je Person und Subjekt (Migration 0540, app/notifications/inbox.py).
    Anlegen nur über app.notifications.publish; gleiche Ereignisse zum selben offenen Subjekt
    werden gebündelt (event_count)."""

    __tablename__ = "inbox_item"
    __table_args__ = (
        CheckConstraint("char_length(title) <= 300", name="ck_inbox_item_title"),
        CheckConstraint("jsonb_typeof(params) = 'object'", name="ck_inbox_item_params"),
        CheckConstraint("event_count >= 1", name="ck_inbox_item_count"),
        CheckConstraint(
            "char_length(subject_type) BETWEEN 1 AND 40 AND char_length(subject_ref) BETWEEN 1 AND 80", name="ck_inbox_item_subject",
        ),
        Index(
            "idx_inbox_item_open", "user_id", "bundle_key", unique=True,
            postgresql_where=text("read_at IS NULL AND resolved_at IS NULL"),
        ),
        Index("idx_inbox_item_user", "user_id", text("updated_at DESC"), text("id DESC")),
        Index("idx_inbox_item_subject", "subject_type", "subject_ref", postgresql_where=text("read_at IS NULL AND resolved_at IS NULL")),
        Index("idx_inbox_item_tenant", "tenant_id"),
        Index("idx_inbox_item_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    subject_type: Mapped[str] = mapped_column(Text, nullable=False)
    subject_ref: Mapped[str] = mapped_column(Text, nullable=False)
    bundle_key: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    event_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SubmissionAccessToken(Base):
    """Persönlicher Link einer verantwortlichen Person auf ihr Element einer Abgabe (Migration
    0181, docs/SUBMISSION_OWNER_ACCESS.md). Nur der SHA-256-Hash wird gespeichert; das Token
    entsteht beim Versand der Mail (notifications/submission_access.py)."""

    __tablename__ = "submission_access_token"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_submission_access_token_hash"),
        Index("idx_submission_access_token_tenant", "tenant_id"),
        Index("idx_submission_access_token_element", "assignment_id", "element_ref", "participant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    assignment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("submission_assignment.id", ondelete="CASCADE"), nullable=False)
    element_ref: Mapped[str] = mapped_column(Text, nullable=False)
    participant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResourceAssignment(Base):
    """Zuweisung eines Kontos zu einem Objekt in einer Funktion (Migration 0195), vorerst nur Prüfer
    eines Abgabe-Auftrags. Grundlage der Reichweite «nur zugewiesene» (Plan «Berechtigungen»,
    Phase 4); geschrieben nur über services/submission_reviewer_service.py."""

    __tablename__ = "resource_assignment"
    __table_args__ = (
        CheckConstraint("resource_type IN ('submission_assignment')", name="ck_resource_assignment_type"),
        CheckConstraint("function IN ('reviewer')", name="ck_resource_assignment_function"),
        UniqueConstraint("tenant_id", "resource_type", "resource_id", "user_id", "function", name="uq_resource_assignment"),
        ForeignKeyConstraint(["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE", name="fk_resource_assignment_user"),
        ForeignKeyConstraint(
            ["tenant_id", "resource_id"], ["submission_assignment.tenant_id", "submission_assignment.id"],
            ondelete="CASCADE", name="fk_resource_assignment_submission",
        ),
        Index("idx_resource_assignment_user", "user_id", "resource_type"),
        Index("idx_resource_assignment_resource", "resource_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    resource_type: Mapped[str] = mapped_column(Text, nullable=False)
    resource_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    function: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'reviewer'"), default="reviewer")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class ContextVisibility(Base):
    """Kontext-Freigabe (Migration 0196, Plan «Berechtigungen» Phase 5): Modul-Standard
    (``context_id`` NULL) oder Override je Abgabe-Auftrag. Gibt nur zusätzlichen Lesezugriff;
    geschrieben nur über services/context_visibility_service.py."""

    __tablename__ = "context_visibility"
    __table_args__ = (
        CheckConstraint("module IN ('abgabe', 'protokoll', 'album')", name="ck_context_visibility_module"),
        CheckConstraint("audience IN ('role_only', 'all_participants', 'own_submissions')", name="ck_context_visibility_audience"),
        CheckConstraint("file_filter IN ('all', 'images')", name="ck_context_visibility_file_filter"),
        CheckConstraint("module <> 'protokoll' OR audience = 'role_only'", name="ck_context_visibility_protocol"),
        CheckConstraint("audience <> 'own_submissions' OR module = 'abgabe'", name="ck_context_visibility_own"),
        CheckConstraint("context_id IS NULL OR module = 'abgabe'", name="ck_context_visibility_override"),
        ForeignKeyConstraint(
            ["tenant_id", "context_id"], ["submission_assignment.tenant_id", "submission_assignment.id"],
            ondelete="CASCADE", name="fk_context_visibility_assignment",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    module: Mapped[str] = mapped_column(Text, nullable=False)
    context_id: Mapped[int | None] = mapped_column(BigInteger)
    audience: Mapped[str] = mapped_column(Text, nullable=False)
    file_filter: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'all'"), default="all")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class AccountToken(Base):
    """Einmal-Link für «Passwort vergessen» und Einladungen (Migration 0171), seit 1.10 auch
    Bestätigung einer neuen Login-Adresse (``email_change``, Adresse in ``new_email``) und eines von
    der Verwaltung eingerichteten Logins (``login_confirm``, Migration 0450). Nur der SHA-256-Hash
    wird gespeichert; das Token entsteht erst beim Versand (notifications/account.py)."""

    __tablename__ = "account_token"
    __table_args__ = (
        CheckConstraint("purpose IN ('password_reset', 'invite', 'email_change', 'login_confirm', 'passkey_reset')", name="ck_account_token_purpose"),
        CheckConstraint("(purpose = 'email_change') = (new_email IS NOT NULL AND new_email <> '')", name="ck_account_token_new_email"),
        UniqueConstraint("token_hash", name="uq_account_token_hash"),
        UniqueConstraint("veto_token_hash", name="uq_account_token_veto_hash"),
        Index("idx_account_token_held", "effective_at", postgresql_where=text(
            "purpose = 'email_change' AND confirmed_at IS NOT NULL AND used_at IS NULL AND revoked_at IS NULL")),
        Index("idx_account_token_tenant", "tenant_id"),
        Index("idx_account_token_open", "user_id", "purpose", postgresql_where=text("used_at IS NULL AND revoked_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str | None] = mapped_column(Text)
    new_email: Mapped[str | None] = mapped_column(Text)
    # Adresse, an die der Link beim Versand ging (0450); Einlösen nur, solange sie noch gilt
    sent_to: Mapped[str | None] = mapped_column(Text)
    created_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 0801: «Das war ich nicht»-Link an die bisherige Adresse (nur Hash) und Haltefrist für Konten
    # ohne zweiten Faktor (bestätigt, aber erst ab effective_at wirksam)
    veto_token_hash: Mapped[str | None] = mapped_column(Text)
    veto_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationPreference(Base):
    """Kategorie je Person ein/aus (Migration 0170). Ohne Zeile gilt der Standard des Katalogs."""

    __tablename__ = "notification_preference"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "category", name="notification_preference_pkey"),
        Index("idx_notification_preference_tenant", "tenant_id"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Kanal «In hocX» (Migration 0540); ``enabled`` ist der Kanal E-Mail
    app_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class PhotoAlbum(Base, TimestampMixin, ClassificationMixin, PublicationMixin):
    """`kind` distinguishes an admin-created album ("manual") from the three auto-generated
    kinds this table also holds (see photo_album_service.py): one per Zyklus+Periode
    ("cycle"), one per Abgabe ("submission"), one per Abgabe-Element ("submission_element").
    Exactly one of (cycle_config_id, cycle_year) / submission_assignment_id (+ optionally
    submission_element_ref) is set, matching `kind` - see migration 0068's
    ck_photo_album_kind_fields, enforced in Postgres rather than just in Python since
    get_or_create_*_album()'s uniqueness guarantee (the partial unique indexes from that
    same migration) depends on it."""

    __tablename__ = "photo_album"

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'manual'"))
    cycle_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cycle_config.id", ondelete="CASCADE"))
    cycle_year: Mapped[int | None] = mapped_column(SmallInteger)
    submission_assignment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("submission_assignment.id", ondelete="CASCADE"))
    # "event-<public_id>" / "entry-<public_id>", same format as SubmissionUploadLog.element_ref
    # (see submission_service.py's _element_ref) - only set when kind == "submission_element".
    submission_element_ref: Mapped[str | None] = mapped_column(Text)
    # Projekt (1.19 P1, Migration 2000_project_core): typisierte Verknüpfung, mandantengleicher FK, ON DELETE SET NULL
    project_id: Mapped[int | None] = mapped_column(BigInteger)


class PhotoAlbumItem(Base):
    __tablename__ = "photo_album_item"
    __table_args__ = (Index("idx_photo_album_item_share_pending", "album_id", postgresql_where=text("share_pending")),)

    album_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("photo_album.id", ondelete="CASCADE"), primary_key=True)
    # Overview IDs cover both StoredFile and SubmissionUploadFile. Kein gewöhnlicher Fremdschlüssel
    # (zwei Zieltabellen); Migration 1050 sichert dasselbe per Trigger: Einfügen nur für vorhandene
    # Dateien, Löschen der Datei entfernt ihre Album-Einträge.
    file_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    # Current resolved best-of ("Stern") state - auto-recomputed (see
    # photo_album_service.recompute_best_of) except where best_override pins it.
    is_best: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # A user's manual "immer im Best-of" / "nie im Best-of" pick, surviving future
    # recomputes. NULL = automatically managed (the common case).
    best_override: Mapped[str | None] = mapped_column(Text)
    # TRUE = automatisch in ein geteiltes Album einsortiert, aber noch nicht freigegeben: nur
    # der Besitzer-Mandant sieht das Foto im Album, Partner und Album-Links erst nach der
    # Freigabe (siehe photo_album_share_service.release_pending).
    share_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    # Herkunft eines automatischen Eintrags (Migration 0218): "capture_date" = nur wegen des
    # Aufnahmedatums in diesem Perioden-Album (Upload mit Ziel Zyklus), wird bei einer
    # Datumskorrektur nachgezogen (photo_album_service.follow_capture_date_change). NULL =
    # manuell oder nicht datumsabhängig - wird nie automatisch verschoben.
    auto_source: Mapped[str | None] = mapped_column(Text)


class PhotoAlbumTenantShare(Base, TimestampMixin):
    """Ladet einen ANDEREN Mandanten in ein eigenes ("manual") Fotoalbum ein - der Besitzer
    bleibt `photo_album.tenant_id`, hier steht nur der eingeladene Partner-Mandant und der
    Stand der Einladung. Erst nach `status = 'accepted'` darf der eingeladene Mandant das
    Album sehen bzw. eigene Fotos hinzufuegen/loeschen (siehe access_service.py,
    photo_album_share_service.py)."""

    __tablename__ = "photo_album_tenant_share"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'accepted', 'declined')", name="ck_photo_album_tenant_share_status"),
    )

    album_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("photo_album.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    invited_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    responded_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Standort (GPS) der Fotos dieses Albums mit dem Partner teilen - Standard an (Partner
    # vertrauen sich), vom Besitzer abschaltbar. Aus: Originale und Downloads ohne Standort
    # (siehe photo_album_share_service.location_shared_with, files.py).
    share_location: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    # Öffentliche Links (Migration 0130, Security-Audit SEC-002) - jede Seite schützt ihre Fotos:
    # vom Besitzer gesetzt: der Partner darf dieses Album öffentlich verlinken.
    partner_public_links: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    # vom Partner gesetzt: seine Fotos in diesem Album dürfen in öffentlichen Links erscheinen.
    partner_photos_public: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)


class TenantTrust(Base, TimestampMixin):
    """Vertrauensbeziehung zwischen zwei Mandanten, entsteht beim ersten Annehmen einer
    Album-Freigabe (photo_album_share_service.respond) und bleibt danach bestehen, auch wenn
    die Freigabe selbst wieder endet. Symmetrisch: pro Paar genau eine Zeile mit
    tenant_low_id < tenant_high_id. Erst mit Trust sehen sich die Mandanten gegenseitig mit
    Namen und Profilbild und koennen sich per Namen suchen (siehe tenant_trust_service.py);
    ohne Trust ist ein Mandant nur ueber seine ID auffindbar und bleibt anonym."""

    __tablename__ = "tenant_trust"
    __table_args__ = (CheckConstraint("tenant_low_id < tenant_high_id", name="ck_tenant_trust_ordered"),)

    tenant_low_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    tenant_high_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)


class ShareLink(Base, TimestampMixin):
    """Oeffentlicher Download-Link fuer Dateien/Fotos - `token` ist selbst die Authentifizierung
    (Teil der URL: <app-domain>/share/<token>), analog zu SubmissionLink. Zeigt entweder auf ein
    Album (`album_id` gesetzt - "live", immer der aktuelle Album-Inhalt) oder auf eine feste
    Dateiauswahl (`share_link_file`, wenn `album_id` NULL ist)."""

    __tablename__ = "share_link"

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    token: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    album_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("photo_album.id", ondelete="CASCADE"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Widerruf ist soft (statt DELETE), damit die Uebersicht "Geteilte Links" auch widerrufene
    # Links mit ihrem Status weiter anzeigen kann.
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Welche Foto-Metadaten oeffentlich mitgehen (siehe photo_metadata_privacy.py) - Standort und
    # Kamera/Geraet standardmaessig nicht, das Aufnahmedatum schon.
    share_location: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    share_capture_date: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    share_camera: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)


class ShareLinkFile(Base):
    """Feste Dateiauswahl eines ShareLink - nur relevant, wenn share_link.album_id NULL ist.
    Wie PhotoAlbumItem.file_id bewusst ohne FK: deckt sowohl StoredFile.public_id als auch
    SubmissionUploadFile-Overview-IDs ab."""

    __tablename__ = "share_link_file"

    share_link_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("share_link.id", ondelete="CASCADE"), primary_key=True)
    file_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)


class CalendarFeed(Base, TimestampMixin, UpdatedAtMixin):
    """Abonnierbarer iCal-Feed eines Benutzers ("Verknuepfungen") - je einer fuer Termine und
    Todos (`kind`). Der Token in der URL ist die Authentifizierung; gespeichert werden nur sein
    Hash (Nachschlagen) und eine verschluesselte Kopie (erneutes Anzeigen), siehe
    calendar_feed_service.py und Migration 0102."""

    __tablename__ = "calendar_feed"
    __table_args__ = (
        UniqueConstraint("user_id", "kind", name="uq_calendar_feed_user_kind"),
        CheckConstraint("kind IN ('events', 'todos')", name="ck_calendar_feed_kind"),
        CheckConstraint("todo_scope IN ('mine', 'all')", name="ck_calendar_feed_todo_scope"),
        Index("idx_calendar_feed_tenant", "tenant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    calendar_name: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    # Gegen app_user.session_revoke_at geprueft: "ueberall abmelden"/Passwortwechsel macht auch
    # vorher ausgestellte Feed-URLs ungueltig (wie App-Passwoerter bei Google/Apple).
    token_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    todo_scope: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'mine'"), default="mine")
    include_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    hide_details: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    # Tag-Filter (0350): ein Eintrag erscheint, wenn er mindestens einen dieser Tags trägt; leer = alles.
    filter_tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    # Info-Termine «Ferien & Feiertage» mitliefern (Migration 0360_openholidays)
    include_holidays: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    last_accessed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PhotoAnalysisJob(Base, TimestampMixin):
    """Phase 3 of the photo-culling feature: a batch of stored_file rows queued for the
    separate photo-analysis-worker container to score (currently: face_quality_score).
    Written/read here by the backend (hocx_app); the worker itself connects as the
    separate, minimally-privileged hocx_photo_worker role (see migration 0067) and only
    ever transitions status/started_at/finished_at/error on a row it already sees."""

    __tablename__ = "photo_analysis_job"
    __table_args__ = (
        Index("idx_photo_analysis_job_tenant", "tenant_id"),
        Index("idx_photo_analysis_job_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    stored_file_ids: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PhotoSimilarityResult(Base):
    """Vorberechnete Gruppen der Tabs "Duplikate"/"Ähnliche" je Mandant und Art (Migration 0152).
    Schreibt der job-worker (FileService.refresh_similarity_results); `groups` sind Listen von
    public_ids, nur Gruppen mit mindestens zwei Bildern."""

    __tablename__ = "photo_similarity_result"
    __table_args__ = (
        CheckConstraint("kind IN ('duplicate', 'series')", name="ck_photo_similarity_result_kind"),
        CheckConstraint("status IN ('ready', 'incomplete', 'too_many')", name="ck_photo_similarity_result_status"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ready'"), default="ready")
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    image_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    groups: Mapped[list[list[str]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class PhotoSearchDoc(Base):
    """Suchdokument je Datei für die Fotosuche (Migration 0204, app/services/photo_search.py).
    Schreiben nur die Datenbank-Trigger (hocx_photo_search_refresh), nie die Anwendung."""

    __tablename__ = "photo_search_doc"
    __table_args__ = (
        Index("idx_photo_search_doc_tenant", "tenant_id"),
        Index("idx_photo_search_doc_terms", "terms", postgresql_using="gin"),
        Index("idx_photo_search_doc_capture", "tenant_id", "capture_on"),
        Index("idx_photo_search_doc_context", "tenant_id", "context_from", "context_to"),
    )

    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    terms: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    strong_terms: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    name_terms: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    meta_terms: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    haystack: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    capture_on: Mapped[date | None] = mapped_column(Date)
    context_from: Mapped[date | None] = mapped_column(Date)
    context_to: Mapped[date | None] = mapped_column(Date)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class PhotoSearchTerm(Base):
    """Wortschatz je Mandant für die unscharfe Fotosuche (Migration 0204): Begriff und seine
    sortierten Buchstaben (Buchstabendreher). Schreiben nur die Datenbank-Trigger."""

    __tablename__ = "photo_search_term"

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    term: Mapped[str] = mapped_column(Text(collation="C"), primary_key=True)
    sorted: Mapped[str] = mapped_column(Text, nullable=False)


class SearchSynonymGroup(Base):
    """Mandanteneigene Synonymgruppe für die Suche (Migration 0217, services/search_synonyms.py):
    gleichbedeutende Wörter wie eingegeben (``words``) und normalisiert (``terms``)."""

    __tablename__ = "search_synonym_group"
    __table_args__ = (Index("idx_search_synonym_group_tenant", "tenant_id", "position"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    words: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    terms: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class GalleryUploadJob(Base, TimestampMixin):
    """Backs the "Bilder hochladen" gallery upload window's async ingestion (see
    app/main.py's gallery_upload_ingest_loop and FileService.process_pending_gallery_upload_jobs) -
    the upload request only stages the raw file(s) to disk and creates this row; scanning,
    ZIP extraction, thumbnailing and StoredFile/GalleryImage creation all happen later, off
    the request's event loop, so a multi-GB ZIP doesn't have to be buffered or fully
    processed before the upload dialog can close. Stays inside hocx_app (unlike
    PhotoAnalysisJob, no separate worker/role - this reuses the backend's own ClamAV
    connectivity and DB access)."""

    __tablename__ = "gallery_upload_job"
    __table_args__ = (Index("idx_gallery_upload_job_tenant_status", "tenant_id", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    reserved_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    # Storage-relative paths of the raw upload(s) staged by the request handler - see
    # upload_pipeline.stage_upload_to_disk. Filenames on disk are randomized
    # (uuid4().hex + suffix), so original_filenames (same order) carries each one's real
    # client-supplied name - used for a non-ZIP entry's StoredFile.original_name (a ZIP's
    # own entries keep their in-archive names instead, see iter_gallery_zip_entries).
    staged_paths: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    original_filenames: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    # «GPS-Daten des Bildes mitsenden» (0147, Datenschutz-Audit Paket 9.3)
    include_gps: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    # At most one of these three targets is ever set - mirrors upload_gallery_images' own
    # mutual-exclusion check.
    upload_event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    upload_assignment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("submission_assignment.id", ondelete="SET NULL")
    )
    upload_element_ref: Mapped[str | None] = mapped_column(Text)
    # Resolved once, at request time, from upload_assignment_id + upload_element_ref (see
    # upload_gallery_images) - saves the ingest loop from re-resolving it via
    # submission_service on every job it processes.
    upload_element_label: Mapped[str | None] = mapped_column(Text)
    upload_cycle_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cycle_config.id", ondelete="SET NULL"))
    # Beim Upload bestaetigt: Fotos, die dabei in ein geteiltes Auto-Album fallen, gleich
    # freigeben statt sie als share_pending einzusortieren.
    release_to_shared_albums: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"), default=False)
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    # Unknown until a ZIP is opened and its matching entries counted; known immediately for
    # a batch of individually-selected images.
    total_files: Mapped[int | None] = mapped_column(Integer)
    processed_files: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # StoredFile.public_id values (as str, not the internal bigint PhotoAnalysisJob.
    # stored_file_ids uses) - this job's whole purpose downstream is building the
    # FileOverviewItem list a job-detail response returns, which needs public ids anyway
    # (see FileService.list_tenant_files' file_ids param).
    imported_file_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    # Per-file problems (too large, unsupported format, infected, corrupt ZIP entry, ...) -
    # same partial-success shape the old synchronous route's GalleryUploadResult had.
    errors: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    # Fatal/unexpected exception text, distinct from the per-file `errors` above.
    error: Mapped[str | None] = mapped_column(Text)
    # Im Upload-Popup angegebenes Schaetzdatum - gilt fuer jedes Bild dieses Auftrags, fuer
    # das der Server kein echtes Aufnahmedatum findet (auch ZIP-Eintraege).
    estimated_taken_on: Mapped[date | None] = mapped_column(Date)
    # Vorgang im Upload-Verlauf (Migration 0250): alle Pakete eines Dialog-Durchgangs zeigen hierhin.
    upload_job_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    # Clientseitig extrahierte Metadaten je SHA-256 (Browser-Analyse vor dem Upload, nur fuer
    # HEIC/HEIF). Nur Hinweise: angewendet wird ein Eintrag ausschliesslich, wenn der
    # serverseitig neu berechnete Hash der Datei passt (siehe FileService._apply_upload_metadata
    # und _enrich_duplicates). Wird bei Jobende (done/failed) geleert - keine Zweitablage von GPS.
    file_hints: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    # Ergebnis je Datei fuer die Upload-Ergebnisanzeige: {name, status, file_id?, applied?, message?}
    # mit status in uploaded/skipped/metadata_updated/failed.
    file_results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TenantDataExport(Base):
    """Vereinsexport (Migration 0145, services/data_export/tenant.py): bestellt vom Mandanten-Admin,
    gebaut vom Job tenant_data_export, 7 Tage abrufbar. password_encrypted nur bis zum Bau."""

    __tablename__ = "tenant_data_export"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed', 'expired')", name="ck_tenant_data_export_status"),
        Index("idx_tenant_data_export_tenant", "tenant_id", text("created_at DESC")),
        Index("idx_tenant_data_export_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    include_files: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    language: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'de'"))
    password_encrypted: Mapped[str | None] = mapped_column(Text)
    object_key: Mapped[str | None] = mapped_column(Text)
    filename: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FinanceArchiveExport(Base):
    """Finanzarchiv vor der Organisations-Löschung, asynchron (1.18, Paket 7, Migration 1930).

    Vorher baute die Admin-Route das AES-ZIP synchron (konnte Minuten dauern). Jetzt stösst der
    Plattform-Admin im Löschdialog den Bau an (POST), der Hintergrundjob ``finance_archive_export``
    baut das Archiv (services/data_export/finance_archive.py), legt es im Objektspeicher ab und leert
    das Passwort; nach ``FINANCE_ARCHIVE_TTL`` löscht derselbe Job die Datei. ``password_encrypted``
    hält das ZIP-Passwort nur bis zum Bau (secret_crypto). Mandantengebunden wie der Vereinsexport."""

    __tablename__ = "finance_archive_export"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed', 'expired')", name="ck_finance_archive_export_status"),
        Index("idx_finance_archive_export_tenant", "tenant_id", text("created_at DESC")),
        Index("idx_finance_archive_export_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    requested_by_admin: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    language: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'de'"))
    password_encrypted: Mapped[str | None] = mapped_column(Text)
    object_key: Mapped[str | None] = mapped_column(Text)
    filename: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    # Fortschritts-/Ergebniszähler (nur Zahlen, nie Inhalte oder Namen - wie im Audit-Log des Baus).
    books: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    years: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    invoices: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    receipts_missing: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TenantRetentionPolicy(Base):
    """Aufbewahrungsfristen des Vereins (Migration 0146, services/tenant_retention_service.py).
    NULL = Regel aus."""

    __tablename__ = "tenant_retention_policy"
    __table_args__ = (
        CheckConstraint("submissions_months > 0", name="tenant_retention_policy_submissions_months_check"),
        CheckConstraint("unlinked_gallery_years > 0", name="tenant_retention_policy_unlinked_gallery_years_check"),
        CheckConstraint(
            "contact_history_months IS NULL OR contact_history_months BETWEEN 1 AND 600", name="ck_tenant_retention_contact_history",
        ),
        CheckConstraint(
            "contact_exit_months IS NULL OR contact_exit_months BETWEEN 1 AND 600", name="ck_tenant_retention_contact_exit",
        ),
        CheckConstraint("finance_years >= 10", name="ck_tenant_retention_finance_years"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True)
    submissions_months: Mapped[int | None] = mapped_column(SmallInteger)
    unlinked_gallery_years: Mapped[int | None] = mapped_column(SmallInteger)
    # Verlauf der Kontaktdaten (1.17, Migration 1500): Monate; NULL = unbegrenzt (ab Werk)
    contact_history_months: Mapped[int | None] = mapped_column(SmallInteger)
    # Löschfrist Kontaktdaten Ausgetretener (P7, Migration 1800): Monate nach Austritt; NULL = aus (ab Werk)
    contact_exit_months: Mapped[int | None] = mapped_column(SmallInteger)
    # Aufbewahrung Finanzen (FX, 1790): Pflichtfrist in Jahren, immer aktiv, nie unter 10 (OR 958f).
    finance_years: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("10"), default=10)
    auto_apply: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class RetentionProposal(Base):
    """Vorschlag des Jobs retention_proposals (Migration 0146). subject_id: submission_upload.id,
    stored_file.id, (FX, 1790) fiscal_year.id bzw. (P7, 1800) app_user.id je nach kind."""

    __tablename__ = "retention_proposal"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('submission_upload', 'gallery_image', 'finance_year', 'contact_exit', 'finance_archive')", name="ck_retention_proposal_kind",
        ),
        CheckConstraint("status IN ('open', 'applied', 'dismissed')", name="ck_retention_proposal_status"),
        UniqueConstraint("tenant_id", "kind", "subject_id", name="uq_retention_proposal_subject"),
        Index("idx_retention_proposal_open", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    label: Mapped[str | None] = mapped_column(Text)
    reference_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


# ── Kreise aus Listen (1.16, Paket L1, Migration 1160) ─────────────────────────────────────────
# Eigener Block (parallele Pakete hängen ihre Klassen ebenfalls nur an): die neuen Spalten von
# ``circle`` und ``circle_member`` werden hier nachträglich gemappt, die Klassen oben bleiben
# unverändert. Regeln und Abgleich: services/circle_source_service.py.


class CircleSource(Base, TimestampMixin, UpdatedAtMixin):
    """Quelle der Mitglieder eines Kreises: Personenspalte einer Liste (``list_column``, ein Kreis,
    optional gefiltert) oder Gruppenliste (``list_entries``, je Eintrag ein Kreis). Die Mitglieder
    stehen materialisiert in ``circle_member`` (``source_id``). ``list_definition_id`` NULL = Quelle
    fehlt (Import ohne die Liste): der Kreis behält die letzten Mitglieder."""

    __tablename__ = "circle_source"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_circle_source_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "list_definition_id"], ["list_definition.tenant_id", "list_definition.id"], name="fk_circle_source_list"),
        CheckConstraint("kind IN ('list_column', 'list_entries', 'matrix_row', 'matrix_columns')", name="ck_circle_source_kind"),
        Index("idx_circle_source_tenant", "tenant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    list_definition_id: Mapped[int | None] = mapped_column(BigInteger)
    person_column_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("list_column.id"))
    label_column_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("list_column.id"))
    filter_column_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("list_column.id"))
    filter_value: Mapped[str | None] = mapped_column(Text)
    # Filter auf Auswahl-Spalte (ID der Option, nie der Text) bzw. Ja/Nein-Spalte (1.17, Migration 1440)
    filter_option_id: Mapped[str | None] = mapped_column(Text)
    filter_bool: Mapped[bool | None] = mapped_column(Boolean)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Matrix-Quelle (1.17, Paket L4, Migration 1420, services/circle_source_matrix.py): Anker
    # Traktandum der Vorlage + Block-ID der Element-Definition + Zeilen-ID (+ Spalte); NULL-Traktandum
    # = Quelle fehlt. source_protocol_id: Stand, der gilt; pending_protocol_id: zurückgehaltener Abgleich.
    template_element_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("template_element.id", ondelete="SET NULL"))
    matrix_block_key: Mapped[str | None] = mapped_column(Text)
    matrix_row_id: Mapped[str | None] = mapped_column(Text)
    matrix_column_id: Mapped[str | None] = mapped_column(Text)
    source_protocol_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="SET NULL"))
    pending_protocol_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("protocol.id", ondelete="SET NULL"))


# circle: Quelle (NULL = von Hand), Eintrag der Gruppenliste, eingefrorene Kopie (Paket L2)
Circle.source_id = mapped_column("source_id", BigInteger)
Circle.source_entry_id = mapped_column("source_entry_id", BigInteger, ForeignKey("list_entry.id", ondelete="SET NULL"))
Circle.frozen_from_id = mapped_column("frozen_from_id", BigInteger)
Circle.frozen_at = mapped_column("frozen_at", DateTime(timezone=True))
Circle.member_hash = mapped_column("member_hash", Text)
# Matrix «je Spalte ein Kreis» (1.17, L4): Spalten-ID der Matrix (Gegenstück zu source_entry_id)
Circle.source_key = mapped_column("source_key", Text)
# circle_member: abgeleitete Zeile aus einer Quelle (NULL = von Hand gesetzt)
CircleMember.source_id = mapped_column("source_id", BigInteger)


# ── Kreis beim Abschluss einfrieren (1.16, Paket L2, Migration 1210) ───────────────────────────
# circle_member.frozen: Person gehört fest zum eingefrorenen Stand einer Kopie (beim Abschluss aus der
# Liste oder nachträglich zugelassen); übrige Zeilen der Kopie spiegeln den Ursprungskreis.
# Regeln: services/circle_freeze.py.
CircleMember.frozen = mapped_column("frozen", Boolean, nullable=False, server_default=text("FALSE"), default=False)
