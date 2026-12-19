from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.locale_config_generated import SUPPORTED_LOCALES
from app.schemas.base import clean_display_name, reject_null
from app.schemas.role import RoleRef

# Standardrollen je Mandant (tenant_role.system_key, permissions/catalog.json).
SystemRoleKey = Literal["admin", "president", "writer", "kassier", "reader"]


# Austritt vor Eintritt (F-291): stabiler Code für Schema (422) und Services (400), übersetzt in
# security.apiErrors.left_before_joined
LEFT_BEFORE_JOINED = {"code": "left_before_joined", "message": "Das Austrittsdatum darf nicht vor dem Eintrittsdatum liegen"}


def left_before_joined_error() -> PydanticCustomError:
    return PydanticCustomError(LEFT_BEFORE_JOINED["code"], LEFT_BEFORE_JOINED["message"])


def _validate_preferred_language(value: str | None) -> str | None:
    # ValueError ist hier bewusst die kuratierte Konvention (siehe CLAUDE.md, Abschnitt
    # "Zentrale Fehlererfassung"): eine unbekannte Locale ist ein erwarteter Validierungsfehler,
    # kein unerwarteter Serverfehler, und landet deshalb nicht in system_error_log.
    if value is not None and value not in SUPPORTED_LOCALES:
        raise ValueError(f"Unbekannte Sprache: {value!r} (unterstützt: {sorted(SUPPORTED_LOCALES)})")
    return value


# Längen der Anmeldedaten (SEC-AUTH-002): RFC 5321 erlaubt 320 Zeichen für eine Adresse;
# Passwörter bis 1024 Zeichen (mehr braucht kein Passwortmanager, PBKDF2 über Megabytes wäre ein
# CPU-DoS). Zu lange Eingaben enden mit 422, bevor Redis oder die Datenbank etwas sehen.
EMAIL_MAX_LENGTH = 320
PASSWORD_MAX_LENGTH = 1024

class TenantRead(BaseModel):
    # Built via explicit keyword construction (tenant_service.py, auth_service.session())
    # in every call site - id is set from the tenant row's public_id there directly.
    id: uuid.UUID
    name: str
    profile_image_path: str | None = None
    profile_image_url: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    tag_config_json: dict[str, Any] = {}
    enabled_features: list[str] = []
    # Währung des Vereins für Bussen und Konten (Mandanten-Einstellungen)
    finance_currency: str = "CHF"
    # Nach Downgrade nur noch lesend gebuchte Features (permissions/features.json)
    read_only_features: list[str] = []
    # MFA-Pflicht für alle Logins der Organisation (tenant.require_mfa, Migration 0188)
    require_mfa: bool = False
    # Organisation ist durch hocX bestätigt: der Name ist dann gesperrt und nur über den Support
    # änderbar (1.12, identity_verification_service.rename_by_tenant -> 409 tenant_name_verified).
    identity_verified: bool = False
    # Sprache der Organisation (NULL = Standard), Einrichtung 1.11
    default_language: str | None = None
    # Ältere, abweichende Dokumentsprache (Ausnahme seit 1.16, Migration 1350); NULL = wie die
    # Sprache der Organisation. Nur noch zurücksetzbar (PATCH /api/document-settings).
    document_language: str | None = None


class TenantLookupRead(BaseModel):
    """Minimal cross-tenant result for GET /tenants/lookup - just enough to confirm "is this
    the right organisation?" before sending it a photo-album share invitation, never more."""

    id: uuid.UUID
    # Ohne Trust (tenant_trust_service) bleibt der Mandant anonym: nur id, trusted=False,
    # alles andere None - bestaetigt also lediglich, dass die ID existiert.
    trusted: bool = False
    name: str | None = None
    participant_count: int | None = None
    profile_image_url: str | None = None


class TenantSubscriptionFeatureRead(BaseModel):
    code: str
    name: str
    description: str | None = None
    standalone_price_monthly_rp: int | None = None
    # Teil des aktuellen Plans (kostet nicht zusaetzlich) vs. einzeln zugebucht.
    included_in_plan: bool = False
    # Nach einem Downgrade nur noch lesbar (Daten bleiben, Ändern gesperrt; Audit 08).
    read_only: bool = False


class TenantSubscriptionRead(BaseModel):
    """Fuer den Abo-Abschnitt in TenantSettingsManager (Phase 4) - eigenes Schema statt einer
    Erweiterung von TenantRead, weil das hier eine bewusst separate, seltener aufgerufene
    Abfrage ist (Plan-Join, Nutzerzahl, Speicherverbrauch), nicht Teil von jedem Session-Fetch."""

    plan_code: str | None = None
    plan_name: str | None = None
    billing_cycle: Literal["monthly", "yearly"] = "monthly"
    plan_price_monthly_rp: int | None = None
    plan_price_yearly_rp: int | None = None
    included_user_limit: int | None = None
    included_storage_bytes: int | None = None
    user_limit_override: int | None = None
    effective_user_limit: int | None = None
    user_count: int = 0
    # Offene Einladungen belegen schon einen Platz (user_limit_service, Entscheid 18.11.2026)
    pending_invite_count: int = 0
    storage_used_bytes: int = 0
    storage_quota_bytes: int | None = None
    # Aufschluesselung des Kontingents (0087_storage_packages): included_storage_bytes oben ist
    # bereits der Plan-Anteil, package_storage_bytes die Summe der zugewiesenen Zusatzpakete.
    package_storage_bytes: int = 0
    features: list[TenantSubscriptionFeatureRead] = []
    # None, wenn der Plan selbst keinen Preis hat (z.B. 'legacy') und keine zusaetzlichen
    # bepreisten Features gebucht sind - dann gibt es schlicht nichts zu beziffern.
    estimated_monthly_cost_rp: int | None = None
    estimated_yearly_cost_rp: int | None = None
    # Rabatt aus dem Adminportal (Prozent, bis 4 Nachkommastellen) und die Kosten davor -
    # estimated_* oben sind bereits rabattiert.
    discount_percent: float = 0
    list_monthly_cost_rp: int | None = None
    list_yearly_cost_rp: int | None = None


class UserBase(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    display_name: str = Field(min_length=1)
    email: str | None = None
    joined_at: date | None = None
    left_at: date | None = None
    preferred_language: str = "de"
    is_active: bool = True
    external_identity_json: dict[str, Any] = Field(default_factory=dict)

    _validate_preferred_language = field_validator("preferred_language")(_validate_preferred_language)


class UserCreate(UserBase):
    # Obergrenze nur in den Schreib-Schemas (UserRead erbt UserBase und muss Altbestand lesen
    # können): app_user.email ist indexiert, ein Wert ab rund 2700 Bytes sprengte den Index
    # (400 plus Eintrag im Fehlerprotokoll statt 422).
    email: str | None = Field(default=None, max_length=EMAIL_MAX_LENGTH)
    password: str | None = Field(default=None, min_length=12, max_length=1024)
    # Rollen des Mandanten (public_id). system_role: genau eine Standardrolle (Plattform-Admin-
    # Panel). Ohne beides: Standardrolle reader ("Mitglied").
    role_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    system_role: SystemRoleKey | None = None
    # Only the platform-admin panel picks the tenant; a tenant admin always creates users in
    # their own tenant (a differing tenant_id is rejected there).
    tenant_id: uuid.UUID | None = None
    login_enabled: bool = False
    # Ohne Angabe: Vereinssprache (tenant.default_language, Einrichtung 1.11), sonst Standard
    preferred_language: str | None = None

    _clean_display_name = field_validator("display_name")(clean_display_name)

    @model_validator(mode="after")
    def _login_credentials(self) -> "UserCreate":
        # Fehlertyp = stabiler Code (F-291): das Frontend übersetzt security.apiErrors.<type>
        if self.login_enabled and (not self.email or not self.email.strip() or not self.password):
            raise PydanticCustomError("login_credentials_required", "E-Mail-Adresse und Passwort sind für einen Login erforderlich")
        if self.joined_at and self.left_at and self.left_at < self.joined_at:
            raise left_before_joined_error()
        return self


class UserUpdate(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    display_name: str | None = None
    email: str | None = Field(default=None, max_length=EMAIL_MAX_LENGTH)
    joined_at: date | None = None
    left_at: date | None = None
    preferred_language: str | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=1024)
    external_identity_json: dict[str, Any] | None = None
    # Setzt die Rollen vollständig (siehe UserCreate).
    role_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    # Ablaufdaten je Rolle (public_id -> Zeitpunkt oder null = unbefristet), 1.18 Paket 7: befristetes
    # Revisor-Recht. Nur für zugewiesene, benutzerdefinierte Rollen; Systemrollen werden abgelehnt.
    role_expirations: dict[uuid.UUID, datetime | None] | None = Field(default=None, max_length=50)
    system_role: SystemRoleKey | None = None
    login_enabled: bool | None = None
    # E-Mail-Benachrichtigungen für Personen ohne Login (Migration 0170). Muss hier stehen, weil
    # PATCH /participants Admin-Speicherungen (mit login_enabled) über UserUpdate leitet - fehlte
    # das Feld, verwarf Pydantic den Schalter stillschweigend (Bereichs-Audit 05, 2026-11).
    notify_without_login: bool | None = None

    _validate_preferred_language = field_validator("preferred_language")(_validate_preferred_language)
    _clean_display_name = field_validator("display_name")(clean_display_name)
    _reject_null = field_validator("is_active")(reject_null)


class UserSelfUpdate(BaseModel):
    preferred_language: str | None = None
    # Veraltet seit 1.6 (Akkordeon und Rad-Effekt im Protokoll-Editor entfallen): ältere Clients
    # senden die Felder noch, sie werden ignoriert. In 1.7 entfernen.
    protocol_accordion_enabled: bool | None = None
    protocol_wheel_enabled: bool | None = None

    _validate_preferred_language = field_validator("preferred_language")(_validate_preferred_language)


class UserPasswordChange(BaseModel):
    """Self-service password change while logged in - requires the current password as
    confirmation. «Passwort vergessen» per E-Mail-Link: app/notifications/account.py."""

    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=12, max_length=PASSWORD_MAX_LENGTH)


class UserRead(UserBase):
    # Built via explicit keyword construction in user_service.py - id and tenant_id are set
    # from the rows' public_id there directly.
    id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_name: str
    roles: list[RoleRef] = Field(default_factory=list)
    login_enabled: bool = True
    # Mindestens ein MFA-Faktor eingerichtet (Status-Anzeige, keine Faktordetails)
    mfa_enabled: bool = False
    # Neue Login-Adresse, die noch auf die Bestätigung per Link wartet (1.10); die bisherige gilt weiter
    pending_email: str | None = None
    pending_email_expires_at: datetime | None = None
    # Haltefrist (1.13): bestätigt, wirksam ab diesem Zeitpunkt (Konto ohne zweiten Faktor)
    pending_email_effective_at: datetime | None = None
    # Datenhoheit hitobito (1.12): verknüpfte Person - diese Felder führt hitobito (nur lesend),
    # Instanzschlüssel, Link zur Person in hitobito, offene Login-Adresse stammt aus hitobito
    external_source: str | None = None
    # Anzeigename der Datenbank (MiData, jubla.db, cevi.db bzw. Name der Verbindung), für Texte statt «hitobito»
    external_source_name: str | None = None
    external_managed_fields: list[str] = Field(default_factory=list)
    external_url: str | None = None
    external_pending_email: bool = False
    # Vorschlag aus hitobito für die Login-Adresse (1.12, nie automatisch übernommen)
    external_email_suggestion: str | None = None
    # «Ignorieren»: Hinweis ausgeblendet, Adresse bleibt über eine dezente Aktion übernehmbar
    external_email_suggestion_hidden: bool = False
    created_at: datetime
    updated_at: datetime


class EmailChangeRequest(BaseModel):
    """Eigene Login-Adresse ändern (Profil): wird erst mit dem Link an die neue Adresse wirksam."""

    email: str = Field(min_length=3, max_length=EMAIL_MAX_LENGTH)


class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=EMAIL_MAX_LENGTH)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)


class TenantByDomainRead(BaseModel):
    tenant_id: uuid.UUID
    tenant_name: str
    profile_image_url: str | None = None


class SessionUserRead(BaseModel):
    id: uuid.UUID
    first_name: str | None
    last_name: str | None
    display_name: str
    email: str
    preferred_language: str


class SessionRead(BaseModel):
    authenticated: bool
    user: SessionUserRead | None = None
    current_tenant: TenantRead | None = None
    # Effektive Berechtigungen (inkl. Implikationen, ohne Feature-Filter - das Frontend prüft
    # Feature und Permission gemeinsam, siehe frontend/lib/permissions.ts) und Rollen des Kontos.
    permissions: list[str] = Field(default_factory=list)
    # Rechte mit Reichweite, die nur für zugewiesene Objekte gelten (Migration 0195) - nur zur
    # Benutzerführung, durchgesetzt wird im Backend.
    assigned_only: list[str] = Field(default_factory=list)
    # Der Verein gibt Abgabe-Dateien über Kontext-Freigaben frei (Migration 0196) - nur zur
    # Benutzerführung (Menüpunkt «Fotos aus Abgaben»), durchgesetzt wird im Backend.
    shared_submission_photos: bool = False
    roles: list[RoleRef] = Field(default_factory=list)
    bridge_redirect_url: str | None = None
    # MFA ist Pflicht, aber das bestehende Konto hat noch Frist bis hierhin (Migration 0192)
    mfa_grace_until: datetime | None = None
    # Passkey-Pflicht (1.13): Frist, bis zu der ein bestehendes Konto einen Passkey einrichten muss
    passkey_grace_until: datetime | None = None
    # Nach «Passwort vergessen» ohne zweiten Faktor: sensible Aktionen gesperrt bis (1.13)
    sensitive_locked_until: datetime | None = None
    # Passwort aus einem Datenleck bekannt (Migration 0219): Pflicht zur Änderung, nur Hinweis
    password_breached: bool = False
    # Betriebsschalter VIDEO_UPLOADS_ENABLED (1.8.0) - nur zur Benutzerführung im Upload-Dialog
    video_uploads_enabled: bool = False
    # Nicht angemeldet, weil die Sitzung eben beendet wurde (z. B. «device_binding_required»: Gerätebindung
    # DBSC im Modus enforce, 1.14) - nur für den kurzen Hinweis auf der Anmeldeseite
    ended_reason: str | None = None


class BridgePreviewRead(BaseModel):
    """Bestätigungsseite des Domain-Wechsels (MAIN-SEC-006): wer würde angemeldet."""

    display_name: str
    email: str
    tenant_name: str


class BridgeRedeemRequest(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class TenantUpdate(BaseModel):
    name: str | None = None
    # Einrichtung 1.11: nur gesetzt, wenn mitgeschickt (model_fields_set); "" = zurücksetzen.
    # Geprüft in services/tenant_locale.py (Locale-Konfiguration). Der Kanton der Organisation ist
    # seit 1.12 entfernt; ein mitgeschicktes region_code ignoriert das Modell (extra = ignore).
    default_language: str | None = Field(default=None, max_length=10)


class TenantDomainCreate(BaseModel):
    purpose: str = Field(pattern=r"^(app|abgabebox|verify)$")
    domain: str = Field(min_length=1, max_length=253)


class TenantDomainRead(BaseModel):
    # Built via explicit keyword construction (tenants.py's own domain-listing helper) -
    # not from_attributes, since challenge_record_name/target_host aren't ORM columns.
    id: uuid.UUID
    purpose: str
    domain: str
    status: str
    verification_token: str
    challenge_record_name: str
    target_host: str | None = None
    verified_at: datetime | None = None
    is_healthy: bool = True
    last_checked_at: datetime | None = None
    # Ausstehende Domain, die nach erfolgreicher Prüfung die aktive Domain desselben Zwecks
    # ersetzt (Migration 0179) - bis dahin läuft die bisherige Domain unverändert weiter.
    replaces_domain: str | None = None

    model_config = {"from_attributes": True}
