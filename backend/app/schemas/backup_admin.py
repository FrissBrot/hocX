"""Schemas der Backup-Verwaltung im Plattform-Admin (/api/admin/backups, /api/admin/restores).
Nie Secrets: Schlüssel, Passphrasen und Zugangsdaten existieren nur beim backup-worker.
Für Support-Admins (nur lesen) entfernt backup_admin_service.redact_* zusätzlich Adresse und
Benutzer der Storage Box sowie rohe Fehlermeldungen - die Oberfläche übersetzt dann den Code."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


Severity = Literal["warning", "critical"]


class BackupProblemRead(BaseModel):
    code: str
    severity: Severity
    params: dict[str, Any] = Field(default_factory=dict)


class BackupSetRead(BaseModel):
    id: uuid.UUID
    # Backup-Ziel, in dessen Repository der Punkt liegt (1.14, H-08)
    target_id: int = 1
    archive_name: str
    state: str
    trigger: str
    protected: bool
    protected_reason: str | None
    # Ablauf des Schutzes; danach gelten die normalen Aufbewahrungsregeln (DEL-02).
    protected_until: datetime | None = None
    snapshot_at: datetime
    finished_at: datetime | None
    app_version: str | None
    alembic_revision: str | None
    generation: int | None
    profile_name: str | None
    profile_provider: str | None
    db_dump_bytes: int | None
    object_count: int
    object_bytes: int
    new_object_count: int
    new_object_bytes: int
    deduplicated_bytes: int | None
    duration_seconds: int | None
    verify_state: str
    verified_at: datetime | None
    restore_test_state: str
    restore_tested_at: datetime | None
    warnings: list[dict[str, Any]]
    tenant_count: int
    reconstructed: bool
    # Backup-Auftrag, der diesen Punkt geschrieben hat (Prüfen/Details aus Übersicht und Assistent).
    job_id: uuid.UUID | None = None


class BackupTenantRead(BaseModel):
    id: int
    public_id: str | None = None
    name: str
    users: int = 0
    objects: int = 0
    bytes: int = 0


class BackupJobRead(BaseModel):
    id: uuid.UUID
    target_id: int = 1
    kind: str
    trigger: str
    state: str
    requested_by_email: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    heartbeat_at: datetime | None
    worker_active: bool
    attempt: int
    cancel_requested: bool
    progress: dict[str, Any]
    error_code: str | None
    error_message: str | None
    warning_count: int
    duration_seconds: int | None
    backup_set: BackupSetRead | None = None
    # Kuratierte Kurzfassung des Ergebnisses (nur Zahlen/Flags, z. B. entfernte Punkte, geprüfte Inhalte).
    summary: dict[str, Any] = Field(default_factory=dict)


class BackupEventRead(BaseModel):
    id: int
    created_at: datetime
    level: str
    kind: str
    actor_email: str | None
    message: str | None
    details: dict[str, Any]


class BackupJobDetailRead(BackupJobRead):
    result: dict[str, Any] | None
    events: list[BackupEventRead]
    tenants: list[BackupTenantRead] = Field(default_factory=list)


class BackupJobPage(BaseModel):
    items: list[BackupJobRead]
    total: int
    offset: int
    limit: int
    # Anzahl je Zustand für denselben Filter ohne Zustandsfilter (Zähler der Filter-Reiter).
    counts: dict[str, int] = Field(default_factory=dict)


class RepositoryStatusRead(BaseModel):
    ok: bool | None = None
    checked_at: str | None = None
    last_ok_at: str | None = None
    error_code: str | None = None
    error: str | None = None
    repository_id: str | None = None
    encryption: str | None = None
    borg_version: str | None = None
    stored_bytes: int | None = None
    original_bytes: int | None = None
    deduplicated_bytes: int | None = None
    quota_bytes: int | None = None
    used_percent: float | None = None
    staging_free_bytes: int | None = None
    staging_total_bytes: int | None = None
    last_gc_at: str | None = None
    last_verify_at: str | None = None
    last_verify_ok: bool | None = None
    last_restore_test_at: str | None = None
    last_restore_test_ok: bool | None = None


class RestoreJobRead(BaseModel):
    id: uuid.UUID
    target_id: int = 1
    kind: str
    state: str
    archive_name: str
    backup_set_id: uuid.UUID | None
    options: dict[str, Any]
    plan: dict[str, Any]
    requested_by_email: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    heartbeat_at: datetime | None
    worker_active: bool
    progress: dict[str, Any]
    error_code: str | None
    error_message: str | None
    result: dict[str, Any] | None
    cancel_requested: bool
    events: list[BackupEventRead] = Field(default_factory=list)


class RecoveryMeasureRead(BaseModel):
    at: datetime
    duration_seconds: int | None = None


class RecoveryDrillRead(RecoveryMeasureRead):
    scenario: Literal["new_server", "database", "full_restore", "tenant_copy"]
    succeeded: bool
    source: Literal["cli", "deploy_restore"]


class RecoveryTimeRead(BaseModel):
    """Wiederherstellungsdauer (1.20, Register H-01, services/recovery_time_service.py)."""

    state: Literal["ok", "no_drill", "drill_overdue", "over_target"]
    rto_seconds: int
    drill_interval_days: int
    last_restore_test: RecoveryMeasureRead | None = None
    last_full_restore: RecoveryMeasureRead | None = None
    last_tenant_copy: RecoveryMeasureRead | None = None
    last_drill: RecoveryDrillRead | None = None
    estimate_seconds: int | None = None


class BackupStatusRead(BaseModel):
    enabled: bool
    overall: Literal["ok", "warning", "critical", "disabled"]
    problems: list[BackupProblemRead]
    last_success: BackupSetRead | None
    last_failure: BackupJobRead | None
    next_backup_at: datetime | None
    restore_point_count: int
    protected_count: int
    latest_object_bytes: int | None
    latest_db_bytes: int | None
    repository: RepositoryStatusRead
    last_verified_at: datetime | None
    last_verified_archive: str | None
    last_restore_test_at: datetime | None
    last_restore_test_archive: str | None
    current_job: BackupJobRead | None
    current_restore: RestoreJobRead | None
    worker_heartbeat_at: datetime | None
    worker_alive: bool
    # Alle Backup-Ziele als Karten (Ziel 1 eingeschlossen); overall ist der schlechteste Zustand aller Ziele,
    # problems und die Felder oben beziehen sich auf Ziel 1 (Hauptziel).
    targets: list["BackupTargetRead"] = Field(default_factory=list)
    recovery_time: RecoveryTimeRead | None = None


class BackupProbeStepRead(BaseModel):
    state: Literal["ok", "failed", "skipped"]
    code: str | None = None


class BackupProbeRead(BaseModel):
    """«Verbindung jetzt prüfen» (0291): Lesen, Schreiben, Sperren auf der Storage Box. Nur Codes."""
    # idle: nie angefordert · pending: angefordert, Worker prüft noch · done: Ergebnis zur letzten Anfrage
    state: Literal["idle", "pending", "done"]
    requested_at: datetime | None = None
    requested_by_email: str | None = None
    finished_at: datetime | None = None
    ok: bool | None = None
    # nur bei pending: Art des laufenden Auftrags, auf dessen Ende die Prüfung wartet (sonst None)
    waiting_for: Literal["backup", "verify", "restore_test", "retention", "restore", "job"] | None = None
    steps: dict[Literal["read", "write", "lock"], BackupProbeStepRead] = Field(default_factory=dict)


class BackupTargetRead(BaseModel):
    """Ein Backup-Ziel (Karte im Adminportal). Eingerichtet wird es nur auf dem Server (.env,
    deploy.sh --add-backup-target); hier gibt es weder Adresse noch Zugangsdaten zum Ändern."""
    id: int
    name: str | None
    configured: bool
    immutable: bool
    overall: Literal["ok", "warning", "critical", "disabled"]
    problems: list[BackupProblemRead]
    interval_hours: int
    schedule_offset_minutes: int
    keep_within_days: int
    keep_daily: int
    keep_weekly: int
    keep_monthly: int
    next_backup_at: datetime | None
    last_success_at: datetime | None
    last_success_archive: str | None
    last_failure_at: datetime | None
    last_failure_code: str | None
    restore_point_count: int
    last_verified_at: datetime | None
    last_restore_test_at: datetime | None
    # Adresse (ssh://benutzer@host:port/pfad) - für Support entfernt
    repository_url: str | None = None
    repository: RepositoryStatusRead
    probe: "BackupProbeRead"
    first_seen_at: datetime | None
    removed_at: datetime | None


class BackupSettingsRead(BaseModel):
    schedule_enabled: bool
    interval_hours: int
    schedule_offset_minutes: int
    keep_within_days: int
    keep_daily: int
    keep_weekly: int
    keep_monthly: int
    verify_interval_hours: int
    verify_sample_objects: int
    restore_test_interval_days: int
    success_notification: Literal["off", "daily", "each"]
    worker_config: dict[str, Any]
    repository: RepositoryStatusRead
    ntfy_configured: bool
    updated_at: datetime
    updated_by_email: str | None
    probe: BackupProbeRead = Field(default_factory=lambda: BackupProbeRead(state="idle"))


class BackupSettingsUpdate(BaseModel):
    schedule_enabled: bool
    interval_hours: int = Field(ge=1, le=168)
    schedule_offset_minutes: int = Field(ge=0, le=1439)
    keep_within_days: int = Field(ge=0, le=3650)
    keep_daily: int = Field(ge=0, le=3650)
    keep_weekly: int = Field(ge=0, le=520)
    keep_monthly: int = Field(ge=0, le=240)
    verify_interval_hours: int = Field(ge=1, le=8760)
    verify_sample_objects: int = Field(ge=0, le=100000)
    restore_test_interval_days: int = Field(ge=1, le=365)
    success_notification: Literal["off", "daily", "each"]

    @field_validator("keep_monthly")
    @classmethod
    def _some_retention(cls, value: int, info) -> int:
        data = info.data
        if value + data.get("keep_within_days", 0) + data.get("keep_daily", 0) + data.get("keep_weekly", 0) == 0:
            raise ValueError("Mindestens eine Aufbewahrungsregel muss Sicherungen behalten")
        return value


class BackupCreate(BaseModel):
    target_id: int = Field(default=1, ge=1, le=9)
    idempotency_key: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")
    protected: bool = False
    # Pflicht, wenn protected: letzter Tag des Schutzes (von Hand geschützte Punkte laufen nie «für immer»).
    protected_until: date | None = None
    reason: str | None = Field(default=None, max_length=300)


class BackupSetProtection(BaseModel):
    """Schutz eines vorhandenen Sicherungspunkts setzen, verlängern (protected + Datum) oder aufheben."""

    protected: bool
    protected_until: date | None = None
    reason: str | None = Field(default=None, max_length=300)


class VerifyCreate(BaseModel):
    deep: bool = False
    # Nur Restore-Test ohne Bezugsauftrag: Ziel, dessen jüngster Punkt getestet wird
    target_id: int = Field(default=1, ge=1, le=9)
    idempotency_key: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")


class RestorePreviewRequest(BaseModel):
    # Ausdrückliche Wahl des Ziels (1.14): der Punkt muss in genau diesem Repository liegen.
    target_id: int = Field(ge=1, le=9)
    backup_set_id: uuid.UUID
    kind: Literal["full", "tenant_copy"]
    target_profile_id: uuid.UUID | None = None
    source_tenant_id: int | None = Field(default=None, ge=1)
    new_name: str | None = Field(default=None, min_length=1, max_length=200)


class RestorePreviewRead(BaseModel):
    kind: str
    target_id: int = 1
    target_name: str | None = None
    backup_set: BackupSetRead
    schema_state: str
    schema_revision: str | None
    schema_head: str | None
    target_profile_name: str | None = None
    target_profile_provider: str | None = None
    tenant: BackupTenantRead | None = None
    new_name: str | None = None
    name_conflict: bool = False
    steps: list[str]
    risks: list[str]
    blockers: list[str]
    confirmation_phrase: str
    # Frische Passkey-Bestätigung (Step-up, Zweck backup-restore)
    requires_passkey: bool = True
    estimated_bytes: int


class RestoreCreate(RestorePreviewRequest):
    confirmation: str = Field(min_length=1, max_length=200)
    skip_rescue_backup: bool = False
    skip_rescue_reason: str | None = Field(default=None, max_length=500)
    # Löschungen nach dem Sicherungspunkt erneut anwenden (Löschjournal, PRIV-010); aus nur mit Begründung.
    replay_erasures: bool = True
    replay_erasures_reason: str | None = Field(default=None, max_length=500)
    idempotency_key: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")


# --- Notfallmappe (0366) ---------------------------------------------------------------------


class RecoveryKitStatusRead(BaseModel):
    """Stand der Notfallmappe - nur Namen und Zeitpunkte, nie Werte."""
    confirmed_at: datetime | None
    confirmed_by_email: str | None
    confirmed_version: str | None
    current_version: str | None
    # Erwartungsliste hat sich seit der letzten Bestätigung geändert (neuer/entfernter Schlüssel)
    keys_changed: bool
    added_keys: list[str]
    removed_keys: list[str]
    key_fingerprint: str
    env_key_count: int
    secret_file_count: int


class RecoveryKitScriptRead(BaseModel):
    script: str
    file_name: str
    key_fingerprint: str
    generated_at: datetime
    environment: Literal["prod", "test"]


class RecoveryKitConfirm(BaseModel):
    key_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


BackupStatusRead.model_rebuild()
BackupTargetRead.model_rebuild()
