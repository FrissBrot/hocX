from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.base import PublicIdModel
from app.schemas.mfa import MfaPendingLoginRead
from app.schemas.role import RoleRef
from app.schemas.user import EMAIL_MAX_LENGTH, SystemRoleKey, UserBase, UserRead, UserUpdate

# Spaltenbereiche des Katalogs: INTEGER-Zähler, Preise in Rappen (Jahrespreis = 10 x Monat, bleibt
# im INTEGER), Speicher in BIGINT (Summe mit Paketen x Menge bleibt darunter).
MAX_COUNT = 1_000_000_000
MAX_PRICE_RP = 100_000_000
MAX_STORAGE_BYTES = 2**50


class AdminLoginRequest(BaseModel):
    # Längen wie LoginRequest (SEC-AUTH-002)
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


# Rollen-Codes der Plattform-Admins (1.20, core/platform_admin_catalog.py::ROLES). Eingabe «support»
# (bis 1.19 = nur lesen) gilt eine Version lang weiter als «readonly».
PlatformRoleCode = Literal["owner", "technical", "customer_support", "billing", "readonly"]
PlatformRoleInput = Literal["owner", "technical", "customer_support", "billing", "readonly", "support"]


class AdminSelfRead(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    # Wert bis 1.19 (owner/support) für ältere Oberflächen; massgeblich sind roles/permissions
    role: Literal["owner", "support"] = "owner"
    roles: list[PlatformRoleCode] = Field(default_factory=list)
    # Rechte des Kontos (Benutzerführung im Panel; durchgesetzt wird im Backend je Route)
    permissions: list[str] = Field(default_factory=list)


class AdminSessionRead(BaseModel):
    authenticated: bool
    admin: AdminSelfRead | None = None
    # Mirrors LoginResponse.mfa (schemas/mfa.py) for the tenant-user login flow - set instead
    # of `admin` whenever password auth succeeded but MFA verification/enrollment is still
    # pending (audit finding, 2026-08-27). Same shape on purpose so the frontend's existing
    # tenant-login MFA-challenge UI can be reused for the admin panel with minimal changes.
    mfa: MfaPendingLoginRead | None = None
    # Passwort aus einem Datenleck bekannt (Migration 0219): Pflicht zur Änderung
    password_breached: bool = False


class PlatformAdminCreate(BaseModel):
    email: str
    display_name: str
    password: str = Field(min_length=12, max_length=1024)
    is_active: bool = True
    # Default Deny (RBAC Phase 1, Befund B-3, Entscheid R8): ohne bewusste Wahl «Nur lesen», nie Vollzugriff
    role: PlatformRoleInput = "readonly"


class PlatformAdminUpdate(BaseModel):
    display_name: str | None = None
    password: str | None = Field(default=None, min_length=12, max_length=1024)
    is_active: bool | None = None
    role: PlatformRoleInput | None = None


class PlatformAdminRead(PublicIdModel):
    id: uuid.UUID
    email: str
    display_name: str
    is_active: bool
    # Wert bis 1.19 (owner/support); massgeblich ist roles
    role: Literal["owner", "support"]
    roles: list[PlatformRoleCode] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    # Admin-Liste (1.5.1): Anzahl Passkeys und letzte erfolgreiche Anmeldung (auth_event, sonst
    # audit_log). Nur in der Liste gefüllt.
    passkey_count: int | None = None
    last_login_at: datetime | None = None


class AdminUserCreate(UserBase):
    """Konto anlegen im Plattform-Admin (1.5.1): ohne Passwort. Ein Login entsteht nur über die
    Einladung (``send_invite``), deren Link die Person selbst einlöst. ``password``/``login_enabled``
    werden abgelehnt (extra=forbid) statt still ignoriert."""

    model_config = ConfigDict(extra="forbid")

    email: str | None = Field(default=None, max_length=EMAIL_MAX_LENGTH)
    role_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    system_role: SystemRoleKey | None = None
    tenant_id: uuid.UUID
    send_invite: bool = False


class AdminUserUpdate(UserUpdate):
    """Wie UserUpdate, aber ohne Passwort: der Plattform-Admin sendet einen Zurücksetzungslink
    (POST /api/admin/users/{id}/password-reset) statt ein Passwort zu kennen."""

    @model_validator(mode="after")
    def _no_password(self) -> "AdminUserUpdate":
        if self.password is not None:
            raise ValueError("Passwörter setzt der Plattform-Admin nicht mehr - Zurücksetzungslink senden")
        return self


class AdminAccessLinkRead(BaseModel):
    """Ergebnis von POST /api/admin/users/{id}/password-reset: welcher Link verschickt wird."""

    purpose: Literal["password_reset", "invite"]


class AdminTenantCreate(BaseModel):
    name: str
    # Optional seit dem neuen "Neuer Mandant"-Dialog: Plan und Abrechnung koennen direkt
    # beim Anlegen gesetzt werden (sonst wie bisher spaeter in den Mandant-Einstellungen).
    plan_code: str | None = None
    billing_cycle: Literal["monthly", "yearly"] = "monthly"


class AdminTenantStoragePackageRead(BaseModel):
    package_code: str
    name: str
    bytes: int
    quantity: int
    total_bytes: int


class AdminTenantRead(BaseModel):
    # Built via explicit keyword construction (AdminTenantService - participant_count/
    # user_count are aggregate query results, not plain ORM attributes).
    id: uuid.UUID
    name: str
    profile_image_path: str | None = None
    profile_image_url: str | None = None
    participant_count: int = 0
    user_count: int = 0
    created_at: datetime
    storage_used_bytes: int = 0
    storage_quota_bytes: int | None = None
    enabled_features: list[str] = []
    # Nach Downgrade nur noch lesend (tenant_feature.access = 'read_only')
    read_only_features: list[str] = []
    # Voll gebuchte Features, die nicht aus dem Plan kommen (Zusatzmodule, Bestandsschutz)
    addon_features: list[str] = []
    plan_code: str | None = None
    plan_name: str | None = None
    billing_cycle: Literal["monthly", "yearly"] = "monthly"
    user_limit_override: int | None = None
    # override ?? plan.included_user_limit - None bedeutet "kein Limit". Durchgesetzt beim
    # Aktivieren von Logins (user_limit_service).
    effective_user_limit: int | None = None
    # Aufschluesselung des Speicherkontingents (0087_storage_packages): plan_storage_bytes ist
    # das Plan-Kontingent, package_storage_bytes die Summe der zugewiesenen Zusatzpakete
    # (bytes * quantity). storage_quota_bytes bleibt der tatsaechlich durchgesetzte Wert -
    # effective_storage_quota_bytes ist derselbe Wert, hier nur explizit benannt, damit die UI
    # nicht raten muss, ob "das enforcte Kontingent" gemeint ist. Weichen sie je auseinander,
    # war das ein Bug in recompute_effective_storage_quota().
    plan_storage_bytes: int | None = None
    package_storage_bytes: int = 0
    effective_storage_quota_bytes: int | None = None
    assigned_storage_packages: list[AdminTenantStoragePackageRead] = []
    discount_percent: float = 0
    billing_note: str | None = None
    # Abo-Start für die Forderungen im Cashflow (0127_cashflow). None = Erstellungsdatum.
    billing_start_date: date | None = None
    # Vertragsende für das Offboarding (0146); None = unbefristet
    contract_ends_on: date | None = None
    show_on_website: bool = False
    # Identitätsprüfung (tenant.identity_verified_at) - für den abgeleiteten Status «nicht verifiziert»
    # in Liste und Detailseite (Admin-Redesign §2 B).
    identity_verified_at: datetime | None = None
    # hocX Nonprofit: Zulassung, Berechtigung (Zulassung + Verifizierung) und ob der Plan ein
    # Nonprofit-Plan ist (ohne Berechtigung: Meldung «umbuchen»)
    nonprofit_approved_at: datetime | None = None
    nonprofit_eligible: bool = False
    plan_nonprofit_only: bool = False
    # Zur Löschung vorgemerkt (1.13, Migration 0810): gesperrt bis zur endgültigen Löschung ab deletion_due_at
    deletion_scheduled_at: datetime | None = None
    deletion_due_at: datetime | None = None


class AdminTenantWebsiteListingUpdate(BaseModel):
    show_on_website: bool


class AdminFeatureRead(BaseModel):
    code: str
    name: str
    description: str | None = None
    # Rappen, nicht Franken. None = nur gebuendelt ueber einen Plan verfuegbar, nie einzeln
    # zubuchbar (z.B. 'finance' heute).
    standalone_price_monthly_rp: int | None = None
    # Anzahl Mandanten, die das Feature gebucht haben (voll oder nur lesen; Plan oder Add-on).
    tenant_count: int = 0


class AdminFeatureUpdate(BaseModel):
    # Full-Replace wie bei AdminTenantSubscriptionUpdate - der Code selbst (PK) bleibt fest,
    # alles andere wird komplett ersetzt.
    name: str
    description: str | None = None
    standalone_price_monthly_rp: int | None = Field(default=None, ge=0)


class AdminTenantFeaturesUpdate(BaseModel):
    # Full-Replace wie bei AdminTenantSubscriptionUpdate: der gesamte gebuchte Featureumfang,
    # kein Teil-Patch.
    enabled_codes: list[str]
    # Features im Zustand «nur lesen» (Daten lesbar, Änderungen gesperrt); ein Code in beiden
    # Listen gilt als voll gebucht.
    read_only_codes: list[str] = []


class AdminPlanRead(BaseModel):
    code: str
    name: str
    price_monthly_rp: int | None = None
    price_yearly_rp: int | None = None
    included_user_limit: int | None = None
    included_storage_bytes: int | None = None
    # KI-Assistent B1: Gratis-Kontingent je Monat in «Fragen» (None = keines)
    included_assistant_credits: int | None = None
    # Kostendeckel des KI-Assistenten je Monat in Rappen Einkauf (1605; None = keiner)
    assistant_cost_cap_rp: int | None = None
    sort_order: int = 0
    feature_codes: list[str] = []
    description: str | None = None
    is_bookable: bool = True
    is_featured: bool = False
    # Priorität bei Überlast: 0 niedrig, 1 normal, 2 hoch (app/core/db_admission.py).
    load_priority: int = 1
    # hocX Nonprofit: nur für zugelassene und verifizierte Organisationen buchbar.
    nonprofit_only: bool = False
    # Anzahl Mandanten mit diesem Plan (Karten auf der Preisseite, Filter der Mandantenliste).
    tenant_count: int = 0


class AdminPlanWrite(BaseModel):
    # Full-Replace, auch fuers Anlegen (PUT /api/admin/plans/{code}, Code kommt aus dem Pfad,
    # nicht aus dem Body - analog zu AdminTenantSubscriptionUpdate).
    name: str
    price_monthly_rp: int | None = Field(default=None, ge=0, le=MAX_PRICE_RP)
    price_yearly_rp: int | None = Field(default=None, ge=0, le=MAX_PRICE_RP)
    included_user_limit: int | None = Field(default=None, ge=0, le=MAX_COUNT)
    included_storage_bytes: int | None = Field(default=None, ge=0, le=MAX_STORAGE_BYTES)
    included_assistant_credits: int | None = Field(default=None, ge=0, le=10_000_000)
    assistant_cost_cap_rp: int | None = Field(default=None, ge=0, le=10_000_000)
    sort_order: int = Field(default=0, ge=-MAX_COUNT, le=MAX_COUNT)
    feature_codes: list[str] = []
    description: str | None = None
    is_bookable: bool = True
    # "Beliebteste Wahl" auf der oeffentlichen Website; setzt beim Speichern alle anderen zurueck.
    is_featured: bool = False
    # Wer bei Überlast zuerst die Überlast-Seite sieht: 0 niedrig, 1 normal, 2 hoch (nie vorab).
    load_priority: int = Field(default=1, ge=0, le=2)
    # hocX Nonprofit: nur für zugelassene und verifizierte Organisationen buchbar (bleibt davon
    # unabhängig «buchbar»/öffentlich, siehe is_bookable).
    nonprofit_only: bool = False
    # Nur bei POST /api/admin/plans ausgewertet: gewuenschter Code. Leer = aus dem Namen erzeugt.
    code: str | None = Field(default=None, pattern=r"^[a-z0-9_]+$")


class AdminStoragePackageRead(BaseModel):
    code: str
    name: str
    bytes: int
    price_monthly_rp: int | None = None
    price_yearly_rp: int | None = None
    sort_order: int = Field(default=0, ge=-MAX_COUNT, le=MAX_COUNT)
    is_bookable: bool = True
    # Anzahl Mandanten, denen das Paket zugewiesen ist.
    tenant_count: int = 0


class AdminStoragePackageWrite(BaseModel):
    # Full-Replace wie bei AdminPlanWrite - der Code (PK) kommt aus dem Pfad.
    name: str
    bytes: int = Field(ge=0, le=MAX_STORAGE_BYTES)
    price_monthly_rp: int | None = Field(default=None, ge=0, le=MAX_PRICE_RP)
    price_yearly_rp: int | None = Field(default=None, ge=0, le=MAX_PRICE_RP)
    sort_order: int = Field(default=0, ge=-MAX_COUNT, le=MAX_COUNT)
    # False = kann nicht mehr neu zugebucht werden, bestehende Zuweisungen bleiben.
    is_bookable: bool = True


class AdminTenantStoragePackageItem(BaseModel):
    package_code: str
    quantity: int = Field(ge=1, le=1000, default=1)


class AdminTenantStoragePackagesUpdate(BaseModel):
    # Full-Replace wie bei AdminTenantFeaturesUpdate: die gesamte Paketzuweisung des Mandanten,
    # kein Teil-Patch.
    items: list[AdminTenantStoragePackageItem] = []


class AdminTenantSubscriptionUpdate(BaseModel):
    plan_code: str | None = None
    billing_cycle: Literal["monthly", "yearly"] = "monthly"
    user_limit_override: int | None = Field(default=None, ge=0, le=MAX_COUNT)
    # Prozent mit bis zu 4 Nachkommastellen (0161); das Adminportal rechnet einen eingegebenen
    # Preis in Prozent um.
    discount_percent: Decimal = Field(default=Decimal(0), ge=0, le=100, max_digits=7, decimal_places=4)
    billing_note: str | None = None
    # Full-Replace wie die übrigen Felder: None = Erstellungsdatum des Mandanten.
    billing_start_date: date | None = None
    contract_ends_on: date | None = None


class AdminTenantStatusCounts(BaseModel):
    """Zähler der Status-Filter der Mandantenliste: alle Mandanten, unabhängig von Suche und Filter."""

    all: int = 0
    read_only: int = 0
    contract_ending: int = 0
    unverified: int = 0
    # Mandanten mit Kontingent, deren Belegung die Warnschwelle (85 %) erreicht hat.
    storage_full: int = 0


class AdminTenantPage(BaseModel):
    items: list[AdminTenantRead]
    total: int
    status_counts: AdminTenantStatusCounts = Field(default_factory=AdminTenantStatusCounts)


class AdminDomainRead(BaseModel):
    # Built via explicit keyword construction (AdminDomainService - tenant_name is a join
    # column, not a plain ORM attribute).
    id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_name: str
    purpose: str
    domain: str
    status: str
    is_healthy: bool
    last_checked_at: datetime | None = None
    verified_at: datetime | None = None
    created_at: datetime
    # Prüf-Job (1.10): Ablauf des ausgelieferten Zertifikats und Ergebnis der letzten Prüfung
    cert_expires_at: datetime | None = None
    check_code: str | None = None


class AdminDomainDetail(AdminDomainRead):
    """Drawer im Adminportal: erwartetes/gefundenes DNS-Ziel und Fehlercode der letzten Prüfung."""

    expected_host: str | None = None
    expected_ips: list[str] = []
    found_ips: list[str] = []
    tls: str | None = None
    detail_checked_at: datetime | None = None


class AdminDomainCounts(BaseModel):
    """Kennzahlen der Domain-Übersicht (alle Domains, unabhängig von Suche und Filter)."""

    total: int = 0
    active: int = 0
    pending: int = 0
    unreachable: int = 0


class AdminDomainPage(BaseModel):
    items: list[AdminDomainRead]
    total: int
    counts: AdminDomainCounts = Field(default_factory=AdminDomainCounts)


class AdminUserRead(UserRead):
    """Zeile der mandantenübergreifenden Benutzersuche (nur owner, auditiert): UserRead plus drei
    Angaben aus vorhandenen Daten - keine Faktordetails, keine Geräte, keine Netze."""

    # Letzte erfolgreiche Anmeldung laut Anmeldeprotokoll (auth_event); None = keine innerhalb der
    # Aufbewahrungsfrist oder noch nie.
    last_login_at: datetime | None = None
    # Art der eingerichteten Faktoren: Anzahl Passkeys und ob eine Authenticator-App eingerichtet ist.
    mfa_passkey_count: int = 0
    mfa_totp: bool = False
    # Offene, nicht abgelaufene Einladung (account_token) für ein Konto ohne Login.
    invite_pending: bool = False


class AdminUserPage(BaseModel):
    items: list[AdminUserRead]
    total: int


class TenantCloneRequest(BaseModel):
    new_name: str
    mode: Literal["structure", "full"] = "structure"


class TenantExportRequest(BaseModel):
    scope: Literal["structure", "structure_lists", "full", "full_abgabebox"] = "structure"
    # Passwort-Hashes, MFA-Secrets und Link-Tokens nur auf ausdrücklichen Wunsch (Umzug, bei dem
    # alle Logins und Links weiter gelten sollen). Datenschutz-Audit Paket 6.
    include_credentials: bool = False
    # Optional: ohne Passwort wird mit dem Server-Schlüssel verschlüsselt (nur auf diesem Server
    # importierbar, app/services/export_crypto.py). Im Body, nie in der URL.
    password: str | None = Field(default=None, max_length=1024)


class TenantImportResult(BaseModel):
    tenant: AdminTenantRead
    warnings: list[str] = []


class AdminTenantUserRead(BaseModel):
    user_id: uuid.UUID
    email: str | None
    display_name: str
    roles: list[RoleRef] = Field(default_factory=list)
    login_enabled: bool
    is_active: bool


class AdminTenantUserGrant(BaseModel):
    # Plattform-Admin setzt genau eine Standardrolle (ersetzt alle Rollen des Kontos), z. B. im
    # Notfall "Administrator" - eigene Rollen verwaltet der Mandant selbst.
    role_code: Literal["admin", "president", "writer", "kassier", "reader"]


class SystemErrorLogRead(BaseModel):
    # Built via explicit keyword construction (AdminErrorLogService - tenant_name is a
    # join column, not a plain ORM attribute).
    id: uuid.UUID
    source: str
    tenant_id: uuid.UUID | None = None
    tenant_name: str | None = None
    actor_email: str | None = None
    request_method: str | None = None
    request_path: str | None = None
    status_code: int | None = None
    error_type: str
    error_message: str
    traceback: str | None = None
    created_at: datetime


class NotificationLogEntry(BaseModel):
    """Eine Zeile des E-Mail-Versandprotokolls (Admin-Portal): ohne Mailinhalt."""

    id: uuid.UUID
    created_at: datetime
    deliver_after: datetime
    sent_at: datetime | None = None
    tenant_name: str
    recipient_name: str
    recipient_email: str | None = None
    kind: str
    status: str
    skip_reason: str | None = None
    attempts: int = 0
    last_error: str | None = None
    # «Erneut senden» (1.10): nur fehlgeschlagene Mails, deren Art es noch gibt
    can_retry: bool = False


class NotificationLogPage(BaseModel):
    items: list[NotificationLogEntry]
    total: int
    # Anzahl je Ergebnis über das ganze Protokoll (Kennzahlen), unabhängig von Suche und Filtern.
    counts: dict[str, int] = Field(default_factory=dict)


class SystemErrorLogPage(BaseModel):
    items: list[SystemErrorLogRead]
    total: int


ErrorGroupStatus = Literal["open", "resolved", "ignored"]


class SystemErrorLogGroup(BaseModel):
    error_type: str
    # Nur bei group_by=route: Methode und Pfad mit «{id}» statt Kennungen (z. B. «GET /api/photos/{id}»).
    route: str | None = None
    count: int
    tenants: int
    first_at: datetime
    last_at: datetime
    # Nur bei group_by=route (1.10, Fehlergruppen mit Status): Fingerabdruck und Bearbeitungsstand.
    fingerprint: str | None = None
    status: ErrorGroupStatus | None = None
    status_changed_at: datetime | None = None
    status_changed_by: str | None = None
    regressed_at: datetime | None = None
    note: str | None = None


class SystemErrorGroupUpdate(BaseModel):
    status: ErrorGroupStatus
    note: str | None = Field(default=None, max_length=500)


class SystemErrorLogSummary(BaseModel):
    """Kennzahlen der letzten 24 Stunden - nur Zählwerte und der häufigste Fehlertyp."""

    last_24h: int = 0
    previous_24h: int = 0
    tenants_24h: int = 0
    top_error_type: str | None = None
    top_error_count: int = 0
    # Fehlergruppen mit Status «offen» (1.10); ignorierte Gruppen zählen in keiner Kennzahl.
    open_groups: int = 0


class SystemErrorLogFilterOptions(BaseModel):
    error_types: list[str]
    sources: list[str]


UploadPipelineSource = Literal["protocol_image", "gallery_upload", "submission_upload"]


class UploadPipelineFileRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    tenant_name: str
    original_name: str
    mime_type: str | None = None
    file_size_bytes: int | None = None
    source: UploadPipelineSource
    origin_tag: str
    scan_status: str
    created_at: datetime


class UploadPipelineStatusPage(BaseModel):
    items: list[UploadPipelineFileRead]
    total: int


class UploadPipelineSummaryEntry(BaseModel):
    source: UploadPipelineSource
    scan_status: str
    count: int


class AbgabeboxQuarantineEntry(BaseModel):
    tenant_id: uuid.UUID | None = None
    tenant_name: str | None = None
    assignment_id: int | None = None
    file_name: str
    age_seconds: int
    file_size_bytes: int


class UploadPipelineOverview(BaseModel):
    summary: list[UploadPipelineSummaryEntry]
    files: UploadPipelineStatusPage
    abgabebox_quarantine: list[AbgabeboxQuarantineEntry]


JobState = Literal["ok", "running", "failing", "overdue", "never_run"]


class JobStatusRead(BaseModel):
    name: str
    # False = Job meldet sich, steht aber nicht in job_registry.py (z. B. neuer Host-Cronjob).
    registered: bool
    kind: str | None = None
    service: str | None = None
    category: str | None = None
    interval_seconds: int | None = None
    max_silence_seconds: int | None = None
    state: JobState
    last_status: str | None = None
    last_started_at: datetime | None = None
    last_finished_at: datetime | None = None
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_heartbeat_at: datetime | None = None
    last_duration_ms: int | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    run_count: int = 0
    failure_count: int = 0
    # Handaktion (1.10): darf von Hand angestossen werden; offene Anforderung seit
    manual: bool = False
    trigger_pending_since: datetime | None = None


class JobStatusOverview(BaseModel):
    items: list[JobStatusRead]
    generated_at: datetime


class JobRunRead(BaseModel):
    id: int
    status: str
    started_at: datetime
    finished_at: datetime
    duration_ms: int
    error: str | None = None


class JobRunPage(BaseModel):
    items: list[JobRunRead]
    total: int

HealthStatus = Literal["ok", "warning", "critical", "unknown"]
ProblemSeverity = Literal["warning", "critical"]


class ContainerStatusRead(BaseModel):
    name: str
    service: str
    container_id: str
    state: str
    health: str | None = None
    health_output: str | None = None
    restart_count: int = 0
    started_at: datetime | None = None
    exit_code: int | None = None
    oom_killed: bool = False
    image: str | None = None
    version: str | None = None
    cpu_percent: float | None = None
    memory_bytes: int | None = None
    memory_limit_bytes: int | None = None
    # Davon aktiver Page-Cache (freigebbar) und nicht freigebbarer Teil (anon + shmem, Basis von
    # "memory_high"); None bei alten Snapshots oder fehlenden Docker-Zählern.
    memory_cache_bytes: int | None = None
    memory_unreclaimable_bytes: int | None = None
    status: HealthStatus
    # Strukturierte Gründe für status != ok, z. B. "unhealthy", "not_running", "memory_high".
    reasons: list[str] = Field(default_factory=list)


class HealthCheckRead(BaseModel):
    key: str
    status: HealthStatus
    # Werte für die übersetzten Detailtexte im Frontend (admin.system.checks.<key>.detail).
    params: dict[str, str | int | float | None] = Field(default_factory=dict)
    error: str | None = None


class SystemHealthSnapshot(BaseModel):
    collected_at: datetime
    docker_configured: bool
    docker_available: bool
    docker_error: str | None = None
    compose_project: str | None = None
    containers: list[ContainerStatusRead] = Field(default_factory=list)
    checks: list[HealthCheckRead] = Field(default_factory=list)


class SystemProblemRead(BaseModel):
    key: str
    source: str
    subject: str
    reason: str
    severity: ProblemSeverity
    title: str
    message: str
    first_seen_at: datetime | None = None


class SystemHealthEventRead(BaseModel):
    id: int
    kind: str
    subject: str
    reason: str | None = None
    severity: str
    title: str
    message: str
    created_at: datetime
    # Von ntfy angenommen (system_alert_service); None = (noch) nicht zugestellt. Für den Verlauf
    # unter Einstellungen › Benachrichtigungen.
    notified_at: datetime | None = None


class OverloadTenantRead(BaseModel):
    """Abweisungen wegen Überlast je Mandant (overload_rejection, letzte OVERLOAD_HISTORY_DAYS)."""

    tenant_id: str | None = None
    tenant_name: str | None = None
    plan_name: str | None = None
    load_priority: int
    rejected: int
    users: int
    first_at: datetime
    last_at: datetime


class SystemStatusRead(BaseModel):
    snapshot: SystemHealthSnapshot | None = None
    stale: bool
    problems: list[SystemProblemRead]
    events: list[SystemHealthEventRead]
    overload: list[OverloadTenantRead] = []


class NotificationSettingsRead(BaseModel):
    ntfy_enabled: bool
    ntfy_server_url: str | None = None
    ntfy_topic: str | None = None
    # Das Token selbst verlässt das Backend nie wieder - nur ob eins gesetzt ist.
    ntfy_token_set: bool
    admin_url: str | None = None
    reminder_hours: int
    # Klartext-Token und fertige URL für den HTTP-Monitor in Uptime Kuma kommen nur in der Antwort
    # auf das Rotieren (einmalige Anzeige); beim normalen Lesen bleiben sie leer.
    status_token: str | None = None
    status_url: str | None = None
    status_token_set: bool = False
    status_token_hint: str | None = None
    last_sent_at: datetime | None = None
    last_send_error: str | None = None
    last_send_error_at: datetime | None = None


class NotificationSettingsWrite(BaseModel):
    ntfy_enabled: bool
    ntfy_server_url: str | None = Field(default=None, max_length=500)
    ntfy_topic: str | None = Field(default=None, max_length=64)
    # None = unverändert lassen, "" = entfernen, sonst neues Token.
    ntfy_token: str | None = Field(default=None, max_length=500)
    admin_url: str | None = Field(default=None, max_length=500)
    reminder_hours: int = Field(default=6, ge=0, le=168)


class NotificationTestResult(BaseModel):
    ok: bool
    error: str | None = None


class EmailSettingsRead(BaseModel):
    """SMTP-Versand (Migration 0170). Das Passwort verlässt das Backend nie - nur ob eins gesetzt ist."""

    email_enabled: bool
    smtp_host: str | None = None
    smtp_port: int
    smtp_security: Literal["starttls", "ssl", "none"]
    smtp_username: str | None = None
    smtp_password_set: bool
    email_from_address: str | None = None
    email_from_name: str
    email_link_base_url: str | None = None
    # Basis-URL, die Mails tatsächlich verwenden (eigene Angabe oder Plattform-Domain)
    effective_link_base_url: str | None = None
    email_last_sent_at: datetime | None = None
    email_last_error: str | None = None
    email_last_error_at: datetime | None = None
    pending_count: int = 0
    failed_count: int = 0


class EmailSettingsWrite(BaseModel):
    email_enabled: bool
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str | None = Field(default=None, max_length=255)
    # None = unverändert lassen, "" = entfernen, sonst neues Passwort.
    smtp_password: str | None = Field(default=None, max_length=500)
    email_from_address: str | None = Field(default=None, max_length=255)
    email_from_name: str = Field(default="hocX", min_length=1, max_length=100)
    email_link_base_url: str | None = Field(default=None, max_length=500)


class EmailTestRequest(BaseModel):
    to: str = Field(min_length=3, max_length=255)

TenantCleanupCategory = Literal[
    "protocols", "list_entries", "lists_full", "events", "todos", "participants", "documents"
]


class TenantCleanupCounts(BaseModel):
    protocols: int = 0
    list_entries: int = 0
    lists_full: int = 0
    events: int = 0
    todos: int = 0
    participants: int = 0
    documents: int = 0


class TenantCleanupRequest(BaseModel):
    categories: list[TenantCleanupCategory]
    confirm_name: str


class AuditLogEntryRead(BaseModel):
    """Eintrag im Audit-Log für /admin/audit (Datenschutz-Audit PRIV-013)."""

    id: int
    created_at: datetime
    action: str
    outcome: str
    tenant_id: uuid.UUID | None = None
    tenant_name: str | None = None
    actor_email: str | None = None
    actor_name: str | None = None
    # 1.5.1: Art und öffentliche ID des Akteurs (Konto bzw. Plattform-Admin) für «Alle von …»
    actor_kind: Literal["user", "admin", "system"] | None = None
    actor_id: uuid.UUID | None = None
    ip_hash: str | None = None
    entity_type: str | None = None
    entity_id: int | None = None
    details: dict = {}


class AuditLogPage(BaseModel):
    items: list[AuditLogEntryRead]
    total: int
    retention_days: int | None = None
    # Hash-Kette (1.14, TM-06): Zeitpunkt des letzten Siegels; Altbestand von vor 1.14 noch in Arbeit
    sealed_until: datetime | None = None
    seal_legacy_pending: bool = False
