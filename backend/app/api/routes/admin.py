import tempfile
from types import SimpleNamespace
from dataclasses import dataclass
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from app.core import platform_authz
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from app.schemas.base import MAX_QUERY_OFFSET
from app.auth_security import admin_action_alert
from app.auth_security import events as auth_events
from app.core.admin_origin import admin_request_hostname, expected_admin_origin
from app.core.admin_step_up import normalize_step_up_path, require_step_up
from app.core.admin_security import CurrentAdmin, get_current_admin, keep_current_admin_session, require_admin_owner, require_admin_write
from app.core.config import settings
from app.core.db import get_db, release_for_stream
from app.models.entities import AppUser, PlatformAdmin, SystemHealthEvent, Tenant, TenantDomain, UserMfaFactor
from app.services import export_crypto, public_id_service
from app.schemas.admin import (
    AdminAccessLinkRead,
    AdminUserCreate,
    AdminUserUpdate,
    NotificationLogPage,
    AuditLogEntryRead,
    AuditLogPage,
    AdminDomainPage,
    AdminDomainRead,
    AdminFeatureRead,
    AdminFeatureUpdate,
    AdminPlanRead,
    AdminPlanWrite,
    AdminStoragePackageRead,
    AdminStoragePackageWrite,
    AdminTenantCreate,
    AdminTenantFeaturesUpdate,
    AdminTenantPage,
    AdminTenantRead,
    AdminTenantStoragePackagesUpdate,
    AdminTenantSubscriptionUpdate,
    AdminTenantWebsiteListingUpdate,
    AdminTenantUserGrant,
    AdminTenantUserRead,
    AdminUserPage,
    JobRunPage,
    JobStatusOverview,
    NotificationSettingsRead,
    NotificationSettingsWrite,
    NotificationTestResult,
    EmailSettingsRead,
    EmailSettingsWrite,
    EmailTestRequest,
    PlatformAdminCreate,
    PlatformAdminRead,
    PlatformAdminUpdate,
    SystemErrorLogFilterOptions,
    SystemErrorLogGroup,
    SystemErrorLogSummary,
    SystemErrorLogPage,
    SystemHealthEventRead,
    SystemStatusRead,
    TenantCleanupCounts,
    TenantCleanupRequest,
    TenantCloneRequest,
    TenantExportRequest,
    TenantImportResult,
    UploadPipelineOverview,
)
from app.schemas.mfa import (
    AdminStepUpStart,
    PasskeyAssertionStartRead,
    PasskeyRegistrationComplete,
    PasskeyRegistrationStartRead,
    SupportResetRequest,
    UserMfaRead,
)
from app.schemas.catalog_config import CatalogImportPreview, CatalogImportRequest
from app.schemas.storage import StorageUsageRead
from app.schemas.user import TenantUpdate, UserCreate, UserRead
from app.services.admin_domain_service import AdminDomainService
from app.services.admin_error_log_service import AdminErrorLogService
from app.services.admin_job_status_service import AdminJobStatusService
from app.services import ntfy_client, system_alert_service, system_health_service, tenant_deletion_service
from app.core.sql_like import prefix_pattern
from app.core.rate_limit import enforce_rate_limit
from app.services.notification_settings_service import NotificationSettingsService
from app.services.admin_upload_pipeline_status_service import AdminUploadPipelineStatusService
from app.services.admin_tenant_service import AdminTenantService
from app.services.admin_tenant_user_service import AdminTenantUserService
from app.services.admin_mfa_service import AdminMfaService
from app.services.admin_user_service import AdminUserService, PlatformAdminService
from app.services.mfa_service import MfaService
from app.services.audit_service import AuditService
from app.services.catalog_config_service import CatalogChangedError, CatalogConfigService
from app.services.tenant_service import tenant_profile_image_response
from app.services.upload_pipeline import stage_upload_to_disk
from app.services.storage_service import StorageService
from app.services.tenant_clone_service import TenantCloneService
from app.services.tenant_cleanup_service import TenantCleanupService
from app.services.tenant_export_service import TenantExportService
from app.services.tenant_import_service import TenantImportService
from app.core.offload import run_coroutine_in_thread

router = APIRouter(dependencies=[Depends(get_current_admin)])

tenant_service = AdminTenantService()
catalog_config_service = CatalogConfigService(tenant_service)
tenant_user_service = AdminTenantUserService()
user_service = AdminUserService()
admin_account_service = PlatformAdminService()
clone_service = TenantCloneService()
cleanup_service = TenantCleanupService()
domain_service = AdminDomainService()
error_log_service = AdminErrorLogService()
upload_pipeline_status_service = AdminUploadPipelineStatusService()
job_status_service = AdminJobStatusService()
notification_settings_service = NotificationSettingsService()
export_service = TenantExportService()
import_service = TenantImportService()
storage_service = StorageService()
mfa_service = MfaService()
admin_mfa_service = AdminMfaService()
audit = AuditService()


def _resolve_tenant_id(db: Session, tenant_id: uuid.UUID) -> int:
    internal_id = public_id_service.resolve_internal_id(db, Tenant, tenant_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return internal_id


def _resolve_user_id(db: Session, user_id: uuid.UUID) -> int:
    internal_id = public_id_service.resolve_internal_id(db, AppUser, user_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="User not found")
    return internal_id


def _resolve_factor_id(db: Session, factor_id: uuid.UUID) -> int:
    internal_id = public_id_service.resolve_internal_id(db, UserMfaFactor, factor_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="MFA factor not found")
    return internal_id


@router.get("/tenants", response_model=AdminTenantPage)
def list_tenants(
    limit: int | None = Query(None, gt=0, le=500),
    offset: int = Query(0, ge=0, le=MAX_QUERY_OFFSET),
    q: str | None = Query(None),
    plan: Annotated[str | None, Query()] = None,
    needs_rebooking: Annotated[bool, Query()] = False,
    sort: Annotated[Literal["name", "created", "users", "storage", "plan"], Query()] = "name",
    dir: Annotated[Literal["asc", "desc"], Query()] = "asc",
    status: Annotated[Literal["read_only", "contract_ending", "unverified"] | None, Query()] = None,
    storage_min_ratio: Annotated[float | None, Query(ge=0, le=10)] = None,
    db: Session = Depends(get_db),
):
    return tenant_service.list_tenants(
        db, limit=limit, offset=offset, q=q, plan_code=plan, needs_rebooking=needs_rebooking,
        sort=sort, descending=dir == "desc", status=status, storage_min_ratio=storage_min_ratio,
    )


@router.get("/tenant-list/export")
def export_tenant_list(
    q: str | None = Query(None, max_length=200),
    plan: Annotated[str | None, Query(max_length=64)] = None,
    sort: Annotated[Literal["name", "created", "users", "storage", "plan"], Query()] = "name",
    dir: Annotated[Literal["asc", "desc"], Query()] = "asc",
    status: Annotated[Literal["read_only", "contract_ending", "unverified"] | None, Query()] = None,
    storage_min_ratio: Annotated[float | None, Query(ge=0, le=10)] = None,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Mandantenliste als CSV (1.7), mit denselben Filtern wie die Liste. Enthält keine Personendaten
    (siehe admin_csv_export) und darf darum unverschlüsselt sein; nur owner, gedrosselt, auditiert
    (Anzahl und Filter-Codes, nie der Suchbegriff)."""
    from app.services import admin_csv_export

    enforce_rate_limit(f"admin-tenant-list-export:{current_admin.admin_id}", limit=20, period_seconds=60 * 60)
    page = tenant_service.list_tenants(
        db, limit=None, offset=0, q=q, plan_code=plan, sort=sort, descending=dir == "desc", status=status, storage_min_ratio=storage_min_ratio,
    )
    content = admin_csv_export.render_csv(admin_csv_export.TENANT_HEADER, admin_csv_export.tenant_rows(page.items))
    audit.log(
        db, action="admin.tenant_list_exported", actor_email=current_admin.email,
        details={"rows": len(page.items), "status": status, "plan": plan, "storage_filter": storage_min_ratio is not None, "search": bool(q and q.strip())},
    )
    filename = f"hocx-mandanten-{datetime.now(timezone.utc).date().isoformat()}.csv"
    return Response(content=content, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.get("/domains", response_model=AdminDomainPage)
def list_domains(
    limit: int | None = Query(None, gt=0, le=500),
    offset: int = Query(0, ge=0, le=MAX_QUERY_OFFSET),
    q: str | None = Query(None),
    tenant_id: uuid.UUID | None = None,
    purpose: Annotated[Literal["app", "abgabebox", "verify"] | None, Query()] = None,
    state: Annotated[Literal["active", "pending", "unreachable"] | None, Query()] = None,
    db: Session = Depends(get_db),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id) if tenant_id is not None else None
    return domain_service.list_domains(db, limit=limit, offset=offset, q=q, tenant_id=internal_tenant_id, purpose=purpose, state=state)


@router.delete("/domains/{domain_id}", status_code=204)
def delete_domain(
    domain_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_domain_id = public_id_service.resolve_internal_id(db, TenantDomain, domain_id)
    if internal_domain_id is None:
        raise HTTPException(status_code=404, detail="Domain not found")
    domain = domain_service.delete_domain(db, internal_domain_id)
    if domain is None:
        raise HTTPException(status_code=404, detail="Domain not found")
    audit.log(
        db, action="admin.domain_deleted", actor_email=current_admin.email, tenant_id=domain.tenant_id,
        entity_type="tenant_domain", entity_id=internal_domain_id, details={"domain": domain.domain, "purpose": domain.purpose},
    )


@router.get("/error-logs", response_model=SystemErrorLogPage)
def list_error_logs(
    tenant_id: uuid.UUID | None = None,
    error_type: str | None = None,
    source: str | None = None,
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    # Suche in Typ, Meldung und Pfad (redigierte Felder); der Begriff wird nicht auditiert.
    q: str | None = Query(None, max_length=200),
    limit: int = Query(50, gt=0),
    offset: int = Query(0, ge=0, le=MAX_QUERY_OFFSET),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id) if tenant_id is not None else None
    # Lesezugriff auf mandantenübergreifende Fehlerdaten nachvollziehbar machen (PRIV-013).
    audit.log(db, action="admin.error_logs_viewed", actor_email=current_admin.email, tenant_id=internal_tenant_id,
              details={"offset": offset, "search": bool(q and q.strip())})
    page = error_log_service.list_errors(
        db, tenant_id=internal_tenant_id, error_type=error_type, source=source, date_from=date_from, date_to=date_to, q=q,
        limit=min(limit, 200), offset=offset,
    )
    return _redact_error_page(page) if not current_admin.can("tenants.read") else page


def _masked_file_name(name: str | None) -> str:
    """Dateiname ohne Inhalt (kann Personennamen tragen): nur die Endung bleibt."""
    suffix = Path(name or "").suffix[:12]
    return f"…{suffix}" if suffix else "…"


def _redact_error_page(page):
    """Technische Sicht ohne Zugriff auf Organisationen (RBAC Phase 1, REDACTED_WITHOUT_TENANT_ACCESS):
    kein Organisationsname, E-Mail nur maskiert. Meldung und Pfad sind bereits redigiert gespeichert."""
    from app.services.admin_overview_service import mask_email

    return page.model_copy(update={"items": [
        item.model_copy(update={"tenant_name": None, "actor_email": mask_email(item.actor_email)}) for item in page.items
    ]})


def _redact_upload_overview(overview):
    files = overview.files.model_copy(update={"items": [
        item.model_copy(update={"tenant_name": "…", "original_name": _masked_file_name(item.original_name)}) for item in overview.files.items
    ]})
    quarantine = [entry.model_copy(update={"tenant_name": None, "file_name": _masked_file_name(entry.file_name)})
                  for entry in overview.abgabebox_quarantine]
    return overview.model_copy(update={"files": files, "abgabebox_quarantine": quarantine})


@router.get("/error-logs/summary", response_model=SystemErrorLogSummary)
def error_log_summary(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Kennzahlen der letzten 24 Stunden (Anzahl, Vergleich mit den 24 Stunden davor, betroffene
    Mandanten, häufigster Fehlertyp) - nur Zählwerte, darum wie die Gruppenansicht ohne Ansichts-Audit."""
    return error_log_service.summary(db)


@router.get("/error-logs/groups", response_model=list[SystemErrorLogGroup])
def list_error_log_groups(
    tenant_id: uuid.UUID | None = None,
    source: str | None = None,
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    q: str | None = Query(None, max_length=200),
    group_by: Annotated[Literal["type", "route"], Query()] = "type",
    # Fehlergruppen mit Status (1.10): nur Einträge von Gruppen mit diesem Status
    status: Annotated[Literal["open", "resolved", "ignored"] | None, Query()] = None,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Fehler gruppiert nach Typ oder nach Typ und Route (Anzahl, betroffene Mandanten, erstes/letztes
    Auftreten) - nur Zählwerte, keine Meldungen oder Tracebacks; darum ohne eigenes Ansichts-Audit.
    Routen erscheinen mit «{id}» statt Kennungen; ``q`` sucht in Typ, Meldung und Pfad."""
    internal_tenant_id = _resolve_tenant_id(db, tenant_id) if tenant_id is not None else None
    return error_log_service.group_errors(
        db, tenant_id=internal_tenant_id, source=source, date_from=date_from, date_to=date_to, q=q, by_route=group_by == "route",
        status=status,
    )


@dataclass
class AuditFilter:
    """Gemeinsame Filter für Liste, Zeitleiste und Einzeleintrag des Audit-Logs (Owner-Regeln wie die Liste)."""

    tenant_id: int | None = None
    action: str | None = None
    outcome: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    actor_kind: str | None = None
    actor_email: str | None = None
    actor_user_id: int | None = None
    entity_type: str | None = None
    entity_id: int | None = None
    categories: list[str] | None = None
    source: str | None = None
    verb: str | None = None

    def params(self) -> dict:
        return {
            "tenant_id": self.tenant_id, "action": prefix_pattern(self.action) if self.action else None, "outcome": self.outcome,
            "start": self.start, "end": self.end, "actor_kind": self.actor_kind, "actor_email": self.actor_email,
            "actor_user_id": self.actor_user_id, "entity_type": self.entity_type, "entity_id": self.entity_id,
            "categories": self.categories, "source": prefix_pattern(self.source) if self.source else None,
            "verb_pattern": AUDIT_VERB_PATTERNS[self.verb] if self.verb else None,
        }


# Vorgang (1.6, Token «vorgang:») wie frontend lib/audit-labels.ts::auditVerb - feste Muster auf das
# letzte Segment der Aktion; der Wert kommt nur aus dieser Tabelle (gebunden, kein Benutzertext).
AUDIT_VERB_PATTERNS: dict[str, str] = {
    "deleted": "(deleted|^delete$|purge|cleanup)",
    "created": "(created|^create$|upserted|added|requested|^upload$|duplicate)",
    "updated": "(updated|^update$|changed|synced|reordered|assigned|edit|reverted|regenerated|rotated|render)",
    "viewed": "viewed",
    "exported": "exported",
    "restored": "(restored|^restore$)",
    "revoked": "(revoked|withdrawn|cancel|rejected|reopened)",
    "published": "(publish|approved)",
    "login": "^login$",
    "loginFailed": "login_failed",
}
AuditVerb = Literal["deleted", "created", "updated", "viewed", "exported", "restored", "revoked", "published", "login", "loginFailed"]


# Akteur-Art: Plattform-Admins schreiben nur actor_email (ohne actor_user_id), Konten
# actor_user_id, System/Hintergrund keines von beiden. Bereich = Teil der Aktion vor dem ersten Punkt.
AUDIT_FILTER_SQL = """
    WHERE (CAST(:tenant_id AS bigint) IS NULL OR l.tenant_id = :tenant_id)
      AND (CAST(:action AS text) IS NULL OR l.action LIKE :action ESCAPE '\\')
      AND (CAST(:outcome AS text) IS NULL OR l.outcome = :outcome)
      AND (CAST(:start AS timestamptz) IS NULL OR l.created_at >= :start)
      AND (CAST(:end AS timestamptz) IS NULL OR l.created_at < :end)
      AND (CAST(:actor_kind AS text) IS NULL
           OR (:actor_kind = 'user' AND l.actor_user_id IS NOT NULL)
           OR (:actor_kind = 'admin' AND l.actor_user_id IS NULL AND l.actor_email IS NOT NULL)
           OR (:actor_kind = 'system' AND l.actor_user_id IS NULL AND l.actor_email IS NULL))
      AND (CAST(:actor_email AS text) IS NULL OR l.actor_email = :actor_email)
      AND (CAST(:actor_user_id AS bigint) IS NULL OR l.actor_user_id = :actor_user_id)
      AND (CAST(:entity_type AS text) IS NULL OR l.entity_type = :entity_type)
      AND (CAST(:entity_id AS bigint) IS NULL OR l.entity_id = :entity_id)
      AND (CAST(:categories AS text[]) IS NULL OR split_part(l.action, '.', 1) = ANY(CAST(:categories AS text[])))
      AND (CAST(:source AS text) IS NULL OR l.ip_hash LIKE :source ESCAPE '\\')
      AND (CAST(:verb_pattern AS text) IS NULL OR substring(l.action from '[^.]*$') ~ :verb_pattern)"""

AUDIT_RANGES = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30), "90d": timedelta(days=90)}
AuditRange = Literal["24h", "7d", "30d", "90d"]


def audit_filter(
    # Rechte zuerst (Security-Review 1.5.1, I-1): sonst löst ein Support-Admin die IDs unten auf
    # und erfährt per 404/403, ob ein Mandant bzw. Plattform-Admin existiert. FastAPI teilt die
    # Dependency mit der Route, die Prüfung läuft nur einmal.
    _owner: CurrentAdmin = Depends(require_admin_owner),
    db: Session = Depends(get_db),
    tenant_id: uuid.UUID | None = None,
    action: str | None = Query(default=None, max_length=100),
    outcome: str | None = Query(default=None, pattern="^(success|failure)$"),
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    range_: AuditRange | None = Query(None, alias="range"),
    actor_kind: Literal["admin", "user", "system"] | None = None,
    actor_id: uuid.UUID | None = None,
    entity_type: str | None = Query(default=None, max_length=64, pattern=r"^[a-z0-9_.]+$"),
    entity_id: int | None = Query(default=None, ge=1),
    category: list[str] | None = Query(default=None, max_length=60),
    source: str | None = Query(default=None, pattern=r"^[0-9a-f]{4,64}$"),
    verb: AuditVerb | None = None,
) -> AuditFilter:
    """Filter aus der Anfrage: nur IDs und Codes (Akteur über öffentliche ID, nie über die E-Mail;
    Quelle als Präfix des gekürzten Hashes). ``range`` (24h/7d/30d/90d) geht vor from/to."""
    for code in category or []:
        if not code or len(code) > 64 or not all(ch.isalnum() or ch == "_" for ch in code):
            raise HTTPException(status_code=422, detail="Ungültiger Bereich")
    actor_email = None
    actor_user_id = None
    if actor_id is not None:
        if actor_kind == "admin":
            actor_email = db.scalar(select(PlatformAdmin.email).where(PlatformAdmin.public_id == actor_id))
            if actor_email is None:
                raise HTTPException(status_code=404, detail="Admin account not found")
        elif actor_kind == "user":
            actor_user_id = _resolve_user_id(db, actor_id)
        else:
            raise HTTPException(status_code=422, detail="actor_id braucht actor_kind admin oder user")
    if range_ is not None:
        start, end = datetime.now(timezone.utc) - AUDIT_RANGES[range_], None
    else:
        start = datetime.combine(date_from, datetime.min.time(), tzinfo=_ZURICH) if date_from else None
        end = datetime.combine(date_to + timedelta(days=1), datetime.min.time(), tzinfo=_ZURICH) if date_to else None
    return AuditFilter(
        tenant_id=_resolve_tenant_id(db, tenant_id) if tenant_id is not None else None, action=action, outcome=outcome,
        start=start, end=end, actor_kind=actor_kind, actor_email=actor_email, actor_user_id=actor_user_id,
        entity_type=entity_type, entity_id=entity_id, categories=list(category) if category else None, source=source, verb=verb,
    )


_AUDIT_SELECT = """
    SELECT l.id, l.created_at, l.action, l.outcome, t.public_id AS tenant_public_id, t.name AS tenant_name,
           COALESCE(u.email, l.actor_email) AS actor_email,
           COALESCE(u.display_name, pa.display_name) AS actor_name,
           CASE WHEN l.actor_user_id IS NOT NULL THEN 'user' WHEN l.actor_email IS NOT NULL THEN 'admin' ELSE 'system' END AS actor_kind,
           COALESCE(u.public_id, pa.public_id) AS actor_public_id,
           l.ip_hash, l.entity_type, l.entity_id, l.details_json
    FROM audit_log l
    LEFT JOIN tenant t ON t.id = l.tenant_id
    LEFT JOIN app_user u ON u.id = l.actor_user_id
    LEFT JOIN platform_admin pa ON l.actor_user_id IS NULL AND pa.email = l.actor_email"""


def _audit_entry(row) -> AuditLogEntryRead:
    return AuditLogEntryRead(
        id=row.id, created_at=row.created_at, action=row.action, outcome=row.outcome,
        tenant_id=row.tenant_public_id, tenant_name=row.tenant_name, actor_email=row.actor_email,
        actor_name=row.actor_name, actor_kind=row.actor_kind, actor_id=row.actor_public_id, ip_hash=row.ip_hash,
        entity_type=row.entity_type, entity_id=row.entity_id, details=row.details_json or {},
    )


@router.get("/audit-log", response_model=AuditLogPage)
def list_audit_log(
    filters: AuditFilter = Depends(audit_filter),
    limit: int = Query(50, gt=0, le=200),
    offset: int = Query(0, ge=0, le=MAX_QUERY_OFFSET),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Sicherheits- und Änderungsereignisse aller Mandanten (PRIV-013). ``action`` filtert nach
    Präfix (``user.login`` trifft auch ``user.login_failed``). 1.5.1: Zeitraum (``range`` bzw.
    ``from``/``to``), Akteur (Art und öffentliche ID), Entität, Bereich (``category``) und Quelle."""
    params = {**filters.params(), "limit": limit, "offset": offset}
    rows = db.execute(
        text(_AUDIT_SELECT + AUDIT_FILTER_SQL + " ORDER BY l.created_at DESC, l.id DESC LIMIT :limit OFFSET :offset"), params,
    ).all()
    total = db.scalar(text("SELECT count(*) FROM audit_log l" + AUDIT_FILTER_SQL), params) or 0
    from app.services import log_chain_service

    seal = log_chain_service.sealed_until(db)
    page = AuditLogPage(
        items=[_audit_entry(row) for row in rows], total=total, retention_days=settings.audit_log_retention_days,
        sealed_until=seal["sealed_until"], seal_legacy_pending=seal["legacy_pending"],
    )
    # Ansehen protokollieren (Admin-Redesign §8.1 Nr. 3), gedrosselt: höchstens ein Eintrag pro
    # Admin in 10 Minuten. Erst am Ende, weil audit.log committet.
    _audit_audit_log_view(db, current_admin, filters.tenant_id)
    return page


# Zeitleiste: höchstens so viele Balken; Breite je Zeitraum
AUDIT_TIMELINE_BUCKETS = {"24h": 24, "7d": 28, "30d": 30, "90d": 30}


@router.get("/audit-log/timeline")
def audit_log_timeline(
    filters: AuditFilter = Depends(audit_filter),
    range_: AuditRange = Query("7d", alias="range"),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Schlanke Aggregate für Zeitleiste, Kennzahlen und Bereichs-Zähler - dieselben Filter und
    Rechte wie die Liste, nur Zählwerte (keine Einträge, keine Personendaten). Die Bereichs-Zähler
    ignorieren den Bereichsfilter selbst (sonst zeigten abgewählte Chips 0)."""
    buckets = AUDIT_TIMELINE_BUCKETS[range_]
    span = AUDIT_RANGES[range_]
    now = datetime.now(timezone.utc)
    start = now - span
    width_seconds = span.total_seconds() / buckets
    params = {**filters.params(), "start": start, "end": None, "bucket_start": start, "width": width_seconds, "buckets": buckets}
    bars = [{"start": (start + timedelta(seconds=width_seconds * index)).isoformat(), "success": 0, "failure": 0} for index in range(buckets)]
    for index, outcome, count in db.execute(
        text(
            "SELECT LEAST(:buckets - 1, floor(extract(epoch FROM (l.created_at - CAST(:bucket_start AS timestamptz))) / :width))::int AS bucket, "
            "l.outcome, count(*) FROM audit_log l" + AUDIT_FILTER_SQL + " GROUP BY 1, 2"
        ),
        params,
    ):
        if 0 <= index < buckets and outcome in ("success", "failure"):
            bars[index][outcome] += int(count)
    totals = db.execute(
        text(
            "SELECT count(*) AS events, count(*) FILTER (WHERE l.outcome = 'failure') AS failures, "
            "count(DISTINCT coalesce(CAST(l.actor_user_id AS text), l.actor_email)) AS persons, count(DISTINCT l.ip_hash) AS sources "
            "FROM audit_log l" + AUDIT_FILTER_SQL
        ),
        params,
    ).mappings().one()
    by_category = dict(db.execute(
        text("SELECT split_part(l.action, '.', 1), count(*) FROM audit_log l" + AUDIT_FILTER_SQL + " GROUP BY 1"),
        {**params, "categories": None},
    ).all())
    return {
        "range": range_, "bucket_seconds": int(width_seconds), "buckets": bars, "totals": dict(totals),
        "by_category": {key: int(value) for key, value in by_category.items()}, "retention_days": settings.audit_log_retention_days,
    }


# Gespeicherte Ansichten des Audit-Logs (1.6, Design «hocX Audit-Log»): feste Filter, Zähler je
# Zeitraum (und Mandant). Bereiche wie frontend lib/audit-labels.ts (auth = user, Datenschutz).
AUDIT_VIEW_PRIVACY_CATEGORIES = ("personal_data", "privacy_settings", "public_link", "retention", "activity")
_AUDIT_VIEW_CACHE_SECONDS = 60
_audit_view_cache: dict[tuple, tuple[float, dict]] = {}


@router.get("/audit-log/views")
def audit_log_views(
    range_: AuditRange = Query("7d", alias="range"),
    tenant_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Zähler der gespeicherten Ansichten (Alle, Fehlgeschlagen, Anmeldungen, Löschungen,
    Plattform-Admin, Datenschutz) im Zeitraum - nur Zahlen, 60 s zwischengespeichert."""
    import time as _time

    internal_tenant_id = _resolve_tenant_id(db, tenant_id) if tenant_id is not None else None
    key = (range_, internal_tenant_id)
    now = _time.monotonic()
    cached = _audit_view_cache.get(key)
    if cached and now - cached[0] < _AUDIT_VIEW_CACHE_SECONDS:
        return cached[1]
    row = db.execute(
        text(
            "SELECT count(*) AS total, count(*) FILTER (WHERE l.outcome = 'failure') AS failures, "
            "count(*) FILTER (WHERE split_part(l.action, '.', 1) = 'user') AS auth, "
            "count(*) FILTER (WHERE substring(l.action from '[^.]*$') ~ :deleted) AS deletions, "
            "count(*) FILTER (WHERE l.actor_user_id IS NULL AND l.actor_email IS NOT NULL) AS admin, "
            "count(*) FILTER (WHERE split_part(l.action, '.', 1) = ANY(:privacy)) AS privacy "
            "FROM audit_log l WHERE l.created_at >= :start AND (CAST(:tenant_id AS bigint) IS NULL OR l.tenant_id = :tenant_id)"
        ),
        {"start": datetime.now(timezone.utc) - AUDIT_RANGES[range_], "tenant_id": internal_tenant_id,
         "deleted": AUDIT_VERB_PATTERNS["deleted"], "privacy": list(AUDIT_VIEW_PRIVACY_CATEGORIES)},
    ).mappings().one()
    counts = {name: int(value or 0) for name, value in row.items()}
    counts["all"] = counts.pop("total")
    result = {"range": range_, "counts": counts}
    if len(_audit_view_cache) > 64:
        _audit_view_cache.clear()
    _audit_view_cache[key] = (now, result)
    return result


AUDIT_CONTEXT_HOURS = 6


@router.get("/audit-log/entries/{entry_id}")
def get_audit_log_entry(entry_id: int, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_owner)):
    """Einzeleintrag für den Link zum Eintrag (?entry=<id>) und «Im Zusammenhang · gleiche Person»
    (gleicher Akteur, ±6 h, höchstens 9 Einträge). Ansehen wie die Liste protokolliert."""
    row = db.execute(text(_AUDIT_SELECT + " WHERE l.id = :id"), {"id": entry_id}).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    raw = db.execute(text("SELECT actor_user_id, actor_email, tenant_id FROM audit_log WHERE id = :id"), {"id": entry_id}).one()
    context = []
    if raw.actor_user_id is not None or raw.actor_email is not None:
        context = [
            _audit_entry(item)
            for item in db.execute(
                text(
                    _AUDIT_SELECT + " WHERE l.created_at BETWEEN CAST(:at AS timestamptz) - make_interval(hours => :hours) "
                    "AND CAST(:at AS timestamptz) + make_interval(hours => :hours) "
                    "AND ((CAST(:user_id AS bigint) IS NOT NULL AND l.actor_user_id = :user_id) "
                    "  OR (CAST(:user_id AS bigint) IS NULL AND l.actor_user_id IS NULL AND l.actor_email = :email)) "
                    "ORDER BY abs(extract(epoch FROM (l.created_at - CAST(:at AS timestamptz)))) LIMIT 9"
                ),
                {"at": row.created_at, "hours": AUDIT_CONTEXT_HOURS, "user_id": raw.actor_user_id, "email": raw.actor_email},
            )
        ]
        context.sort(key=lambda item: item.created_at)
    _audit_audit_log_view(db, current_admin, raw.tenant_id)
    return {"entry": _audit_entry(row), "context": context}


_ZURICH = ZoneInfo("Europe/Zurich")
_AUDIT_FILTER_CACHE_SECONDS = 600
_audit_entity_types_cache: tuple[float, list[str]] | None = None


@router.get("/audit-log/filter-options")
def audit_log_filter_options(db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_owner)):
    """Auswahllisten der Audit-Filter: Entitätstypen (Codes, 10 min zwischengespeichert) und
    Plattform-Admins (öffentliche ID + Anzeigename - in die URL kommt nur die ID)."""
    global _audit_entity_types_cache
    import time as _time

    now = _time.monotonic()
    if _audit_entity_types_cache is None or now - _audit_entity_types_cache[0] > _AUDIT_FILTER_CACHE_SECONDS:
        types = list(db.execute(text(
            "SELECT DISTINCT entity_type FROM audit_log WHERE entity_type IS NOT NULL ORDER BY entity_type LIMIT 200"
        )).scalars())
        _audit_entity_types_cache = (now, types)
    admins = db.execute(select(PlatformAdmin.public_id, PlatformAdmin.display_name).order_by(PlatformAdmin.display_name)).all()
    return {
        "entity_types": _audit_entity_types_cache[1],
        "admins": [{"id": str(public_id), "display_name": name} for public_id, name in admins],
    }


AUDIT_VIEW_INTERVAL_MINUTES = 10


def _audit_audit_log_view(db: Session, current_admin: CurrentAdmin, tenant_id: int | None) -> None:
    """Gedrosselt pro Admin und Mandant (bzw. globaler Ansicht), damit sichtbar bleibt, wessen
    Verlauf gelesen wurde (Security-Review N3)."""
    recent = db.scalar(
        text(
            "SELECT 1 FROM audit_log WHERE tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS bigint)"
            " AND action = 'admin.audit_log_viewed' AND actor_email = :email"
            " AND created_at > now() - make_interval(mins => :minutes) LIMIT 1"
        ),
        {"tenant_id": tenant_id, "email": current_admin.email, "minutes": AUDIT_VIEW_INTERVAL_MINUTES},
    )
    if recent is None:
        audit.log(db, action="admin.audit_log_viewed", actor_email=current_admin.email, tenant_id=tenant_id, entity_type="audit_log")


@router.get("/error-logs/filter-options", response_model=SystemErrorLogFilterOptions)
def error_log_filter_options(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    return error_log_service.filter_options(db)


@router.get("/jobs", response_model=JobStatusOverview)
def get_job_status(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    return job_status_service.get_overview(db)


@router.get("/jobs/{job_name}/runs", response_model=JobRunPage)
def list_job_runs(
    job_name: Annotated[str, PathParam(pattern=r"^[a-z0-9][a-z0-9_.-]{0,99}$")],
    limit: int = Query(50, gt=0),
    offset: int = Query(0, ge=0, le=MAX_QUERY_OFFSET),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    return job_status_service.list_runs(db, job_name=job_name, limit=min(limit, 200), offset=offset)


@router.get("/system-status", response_model=SystemStatusRead)
def get_system_status(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    now = datetime.now(timezone.utc)
    snapshot = system_health_service.load_snapshot()
    events = db.scalars(select(SystemHealthEvent).order_by(SystemHealthEvent.id.desc()).limit(50))
    return SystemStatusRead(
        snapshot=snapshot,
        stale=system_health_service.is_stale(snapshot, now),
        problems=system_alert_service.current_problems(db, snapshot, now=now),
        events=[SystemHealthEventRead.model_validate(event, from_attributes=True) for event in events],
        overload=system_health_service.overload_by_tenant(db, now),
    )


@router.get("/notifications", response_model=NotificationSettingsRead)
def get_notification_settings(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    return notification_settings_service.read(db)


@router.put("/notifications", dependencies=[Depends(require_step_up("platform-settings"))], response_model=NotificationSettingsRead)
def update_notification_settings(
    payload: NotificationSettingsWrite,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    # Admin-Alarm über den Kanal von vorher: wer ntfy abstellt, löst ihn noch dort aus
    channels_before = admin_action_alert.safe_snapshot(db)
    try:
        result = notification_settings_service.update(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.log(
        db, action="admin.notification_settings_updated", actor_email=current_admin.email,
        details={
            "ntfy_enabled": payload.ntfy_enabled,
            "ntfy_server_url": result.ntfy_server_url,
            "ntfy_topic": result.ntfy_topic,
            "ntfy_token_changed": payload.ntfy_token is not None,
        },
    )
    admin_action_alert.alert(db, "security_settings_changed", actor=current_admin, area="ntfy", before=channels_before)
    return result


@router.post("/notifications/test", response_model=NotificationTestResult)
def send_test_notification(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    try:
        notification_settings_service.send(db, ntfy_client.NtfyMessage(
            title="hocX: Testnachricht",
            message=f"Benachrichtigungen funktionieren. Ausgelöst von {current_admin.email}.",
            tags=["white_check_mark"],
            click="/admin/notifications",
        ))
    except ntfy_client.NtfyError as exc:
        # Erwarteter, kuratierter Fehler (falsche URL/Token) - gehört auf die Seite, nicht ins
        # Fehlerprotokoll.
        return NotificationTestResult(ok=False, error=str(exc))
    return NotificationTestResult(ok=True)


@router.get("/notifications/email", response_model=EmailSettingsRead)
def get_email_settings(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    return notification_settings_service.read_email(db)


@router.put("/notifications/email", dependencies=[Depends(require_step_up("platform-settings"))], response_model=EmailSettingsRead)
def update_email_settings(
    payload: EmailSettingsWrite,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    channels_before = admin_action_alert.safe_snapshot(db)
    try:
        result = notification_settings_service.update_email(db, payload)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.log(
        db, action="admin.email_settings_updated", actor_email=current_admin.email,
        details={
            "email_enabled": result.email_enabled, "smtp_host": result.smtp_host, "smtp_port": result.smtp_port,
            "smtp_security": result.smtp_security, "from": result.email_from_address,
            "smtp_password_changed": payload.smtp_password is not None,
        },
    )
    admin_action_alert.alert(db, "security_settings_changed", actor=current_admin, area="email", before=channels_before)
    return result


@router.post("/notifications/email/test", response_model=NotificationTestResult)
def send_test_email(
    payload: EmailTestRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    from app.notifications.email_transport import EmailError

    try:
        from app.core.locale_config_generated import LOCALE_COOKIE_NAME

        from app.core.locale_config_generated import is_supported_locale

        # Wie das Admin-Frontend (i18n/request.ts): Cookie, sonst Browser-Sprache. Der Cookie
        # hocx_locale wird nur für Mandanten-Konten gesetzt und ist host-bezogen - die Admin-Domain
        # sieht ihn meist nie, Accept-Language dagegen immer.
        ui_locale = request.cookies.get(LOCALE_COOKIE_NAME)
        if not is_supported_locale(ui_locale):
            ui_locale = next(
                (code for part in request.headers.get("accept-language", "").split(",")
                 if is_supported_locale(code := part.split(";")[0].strip().split("-")[0].lower())),
                None,
            )
        lang = notification_settings_service.test_mail_language(db, current_admin.email, ui_locale)
        notification_settings_service.send_test_email(db, payload.to, lang=lang)
    except (ValueError, EmailError) as exc:
        # Erwartet (Konfiguration/Server) - gehört auf die Seite, nicht ins Fehlerprotokoll.
        return NotificationTestResult(ok=False, error=str(exc))
    audit.log(db, action="admin.email_test_sent", actor_email=current_admin.email, details={})
    return NotificationTestResult(ok=True)


@router.get("/notifications/log", response_model=NotificationLogPage)
def list_notification_log(
    status: str | None = Query(default=None, pattern="^(pending|sent|skipped|failed)$"),
    search: str | None = Query(default=None, max_length=100),
    # Art der Mail als Code (z. B. «todo.due_soon»); unbekannte Codes liefern einfach keine Zeilen.
    kind: str | None = Query(default=None, max_length=64, pattern=r"^[a-z_]+(\.[a-z_]+)*$"),
    limit: int = Query(50, gt=0, le=200),
    offset: int = Query(0, ge=0, le=MAX_QUERY_OFFSET),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Versandprotokoll aller E-Mails (90 Tage): Mandant, Empfänger, Art, Zeitpunkt, Ergebnis -
    ohne Mailinhalt. Lesen personenbezogener Daten aller Mandanten wird protokolliert (PRIV-013)."""
    from app.notifications import log as notification_log

    audit.log(db, action="admin.notification_log_viewed", actor_email=current_admin.email, details={"offset": offset, "status": status, "kind": kind})
    return notification_log.list_log(db, status=status, search=search, kind=kind, limit=limit, offset=offset)


@router.post("/notifications/status-token", dependencies=[Depends(require_step_up("platform-settings"))], response_model=NotificationSettingsRead)
def rotate_status_token(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    result = notification_settings_service.rotate_status_token(db)
    audit.log(db, action="admin.status_token_rotated", actor_email=current_admin.email, details={})
    admin_action_alert.alert(db, "security_settings_changed", actor=current_admin, area="status_token")
    return result


@router.get("/upload-pipeline-status", response_model=UploadPipelineOverview)
def get_upload_pipeline_status(
    tenant_id: uuid.UUID | None = None,
    source: str | None = None,
    scan_status: str | None = None,
    limit: int = Query(50, gt=0),
    offset: int = Query(0, ge=0, le=MAX_QUERY_OFFSET),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id) if tenant_id is not None else None
    overview = upload_pipeline_status_service.get_overview(
        db,
        tenant_id=internal_tenant_id,
        source=source,
        scan_status=scan_status,
        limit=min(limit, 200),
        offset=offset,
    )
    return _redact_upload_overview(overview) if not current_admin.can("tenants.read") else overview


@router.post("/tenants", response_model=AdminTenantRead, status_code=201)
def create_tenant(
    payload: AdminTenantCreate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    try:
        tenant = tenant_service.create_tenant(db, payload, admin_id=current_admin.admin_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Tenant could not be created") from exc
    internal_tenant_id = public_id_service.resolve_internal_id(db, Tenant, tenant.id)
    audit.log(
        db, action="admin.tenant_created", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id,
        details={"name": payload.name, "plan_code": payload.plan_code},
    )
    return tenant


@router.get("/tenants/{tenant_id}", response_model=AdminTenantRead)
def get_tenant(tenant_id: uuid.UUID, db: Session = Depends(get_db)):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    tenant = tenant_service.get_tenant(db, internal_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


@router.patch("/tenants/{tenant_id}", response_model=AdminTenantRead)
async def update_tenant(
    tenant_id: uuid.UUID,
    name: str | None = Form(default=None),
    profile_image: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    # Ganze Verarbeitung im Worker-Thread (Concurrency-Audit CONC-001): sie mischt synchrone
    # DB-Zugriffe mit awaits und blockierte sonst den Event-Loop des ganzen Workers.
    return await run_coroutine_in_thread(_update_tenant_impl, tenant_id=tenant_id, name=name, profile_image=profile_image, db=db, current_admin=current_admin)


async def _update_tenant_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    tenant_id: uuid.UUID,
    name: str | None = Form(default=None),
    profile_image: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    try:
        tenant = await tenant_service.update_tenant(
            db, internal_tenant_id, TenantUpdate(name=name), profile_image,
            admin_email=current_admin.email,
        )
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Tenant could not be updated") from exc
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    audit.log(
        db, action="admin.tenant_updated", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id,
        details={"name": name, "profile_image_changed": profile_image is not None},
    )
    return tenant


@router.delete("/tenants/{tenant_id}", dependencies=[Depends(require_step_up("tenant-delete"))], response_model=AdminTenantRead)
def delete_tenant(tenant_id: uuid.UUID, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_write)):
    """Merkt die Organisation zur Löschung vor (1.13, TM-05): gesperrt, Daten unverändert, endgültig
    löscht der Job tenant_deletion_purge nach ``tenant_deletion_grace_days`` (Standard 7 Tage).
    Sofort löschen nur über die Server-Konsole (admin_cli delete-tenant --immediately)."""
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    try:
        tenant = tenant_deletion_service.schedule(db, internal_tenant_id, admin_id=current_admin.admin_id)
    except tenant_deletion_service.DeletionStateError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from None  # kuratiert, kein unerwarteter Fehler
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Tenant could not be scheduled for deletion") from exc
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    audit.log(db, action="admin.tenant_deletion_scheduled", actor_email=current_admin.email, tenant_id=internal_tenant_id,
              entity_type="tenant", entity_id=internal_tenant_id, details={"due_at": tenant.deletion_due_at.isoformat()})
    admin_action_alert.alert(db, "tenant_deletion_scheduled", actor=current_admin, tenant_id=internal_tenant_id, due_at=tenant.deletion_due_at)
    result = tenant_service.get_tenant(db, internal_tenant_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return result


@router.post("/tenants/{tenant_id}/deletion/cancel", dependencies=[Depends(require_step_up("tenant-delete"))], response_model=AdminTenantRead)
def cancel_tenant_deletion(tenant_id: uuid.UUID, db: Session = Depends(get_db), current_admin: CurrentAdmin = Depends(require_admin_write)):
    """Vormerkung zur Löschung aufheben (jeder Owner, mit Passkey-Bestätigung): die Sperre fällt weg."""
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    try:
        tenant = tenant_deletion_service.cancel(db, internal_tenant_id)
    except tenant_deletion_service.DeletionStateError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from None  # kuratiert, kein unerwarteter Fehler
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    audit.log(db, action="admin.tenant_deletion_cancelled", actor_email=current_admin.email, tenant_id=internal_tenant_id,
              entity_type="tenant", entity_id=internal_tenant_id)
    admin_action_alert.alert(db, "tenant_deletion_cancelled", actor=current_admin, tenant_id=internal_tenant_id)
    result = tenant_service.get_tenant(db, internal_tenant_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return result


@router.get("/tenants/{tenant_id}/cleanup/preview", response_model=TenantCleanupCounts)
def preview_tenant_cleanup(tenant_id: uuid.UUID, db: Session = Depends(get_db)):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    tenant = tenant_service.get_tenant(db, internal_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return cleanup_service.preview(db, internal_tenant_id)


@router.post("/tenants/{tenant_id}/cleanup", dependencies=[Depends(require_step_up("tenant-delete"))], response_model=TenantCleanupCounts)
def cleanup_tenant(
    tenant_id: uuid.UUID,
    payload: TenantCleanupRequest,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    tenant = tenant_service.get_tenant(db, internal_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    if payload.confirm_name.strip() != tenant.name:
        raise HTTPException(status_code=400, detail="Mandantenname stimmt nicht überein")
    if tenant_deletion_service.tenant_locked(db, internal_tenant_id):
        # Vormerkung (1.13, TM-05): Daten bleiben bis zum Ablauf der Frist unverändert - kein
        # sofortiges Aufräumen als Umweg um die 7 Tage
        raise HTTPException(status_code=409, detail={"code": "tenant_deletion_scheduled", "message": "Die Organisation ist zur Löschung vorgemerkt"})
    if not payload.categories:
        raise HTTPException(status_code=400, detail="Keine Kategorien ausgewählt")
    try:
        counts = cleanup_service.cleanup(db, internal_tenant_id, payload.categories)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Aufräumen fehlgeschlagen") from exc
    if counts is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    audit.log(
        db, action="admin.tenant_cleanup", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id,
        details={"categories": payload.categories, "counts": counts.model_dump()},
    )
    admin_action_alert.alert(db, "tenant_data_cleanup", actor=current_admin, tenant_id=internal_tenant_id)
    return counts


@router.get("/tenants/{tenant_id}/storage", response_model=StorageUsageRead)
def get_tenant_storage(tenant_id: uuid.UUID, db: Session = Depends(get_db)):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    tenant = tenant_service.get_tenant(db, internal_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return storage_service.breakdown_for_tenant(db, internal_tenant_id)


@router.put("/tenants/{tenant_id}/website-listing", response_model=AdminTenantRead)
def update_tenant_website_listing(
    tenant_id: uuid.UUID,
    payload: AdminTenantWebsiteListingUpdate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    result = tenant_service.set_tenant_website_listing(db, internal_tenant_id, payload.show_on_website)
    if result is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    audit.log(
        db, action="admin.tenant_website_listing_updated", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id, details={"show_on_website": payload.show_on_website},
    )
    return result


@router.get("/features", response_model=list[AdminFeatureRead])
def list_features(db: Session = Depends(get_db)):
    return tenant_service.list_features(db)


@router.put("/features/{code}", dependencies=[Depends(require_step_up("catalog-change"))], response_model=AdminFeatureRead)
def update_feature(
    code: str,
    payload: AdminFeatureUpdate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    result = tenant_service.update_feature(db, code, payload)
    if result is None:
        raise HTTPException(status_code=404, detail="Feature not found")
    audit.log(
        db, action="admin.feature_updated", actor_email=current_admin.email,
        entity_type="feature", entity_id=None, details={"code": code, "standalone_price_monthly_rp": payload.standalone_price_monthly_rp},
    )
    return result


@router.get("/plans", response_model=list[AdminPlanRead])
def list_plans(db: Session = Depends(get_db)):
    return tenant_service.list_plans(db)


@router.post("/plans", response_model=AdminPlanRead, status_code=201)
def create_plan(
    payload: AdminPlanWrite,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    # Code optional aus dem Formular, sonst aus dem Namen abgeleitet.
    try:
        result = tenant_service.create_plan(db, payload, admin_id=current_admin.admin_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit.log(
        db, action="admin.plan_upserted", actor_email=current_admin.email,
        entity_type="plan", entity_id=None, details={"code": result.code, "assistant_cost_cap_rp": payload.assistant_cost_cap_rp},
    )
    return result


@router.put("/plans/{code}", response_model=AdminPlanRead)
def upsert_plan(
    code: str,
    payload: AdminPlanWrite,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    try:
        result = tenant_service.upsert_plan(db, code, payload, admin_id=current_admin.admin_id)
    except ValueError as exc:
        # Gleichzeitig ein anderer Plan als empfohlen markiert (ex_plan_single_featured)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    audit.log(
        db, action="admin.plan_upserted", actor_email=current_admin.email,
        entity_type="plan", entity_id=None, details={"code": code, "assistant_cost_cap_rp": payload.assistant_cost_cap_rp},
    )
    return result


@router.get("/storage-packages", response_model=list[AdminStoragePackageRead])
def list_storage_packages(db: Session = Depends(get_db)):
    return tenant_service.list_storage_packages(db)


@router.post("/storage-packages", response_model=AdminStoragePackageRead, status_code=201)
def create_storage_package(
    payload: AdminStoragePackageWrite,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    result = tenant_service.create_storage_package(db, payload)
    audit.log(
        db, action="admin.storage_package_upserted", actor_email=current_admin.email,
        entity_type="storage_package", entity_id=None, details={"code": result.code},
    )
    return result


@router.put("/storage-packages/{code}", response_model=AdminStoragePackageRead)
def upsert_storage_package(
    code: str,
    payload: AdminStoragePackageWrite,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    result = tenant_service.upsert_storage_package(db, code, payload)
    audit.log(
        db, action="admin.storage_package_upserted", actor_email=current_admin.email,
        entity_type="storage_package", entity_id=None, details={"code": code},
    )
    return result


@router.delete("/plans/{code}", dependencies=[Depends(require_step_up("catalog-change"))], status_code=204)
def delete_plan(
    code: str,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    try:
        removed = tenant_service.delete_plan(db, code)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail="Plan not found")
    audit.log(db, action="admin.plan_deleted", actor_email=current_admin.email,
              entity_type="plan", entity_id=None, details={"code": code})


@router.delete("/storage-packages/{code}", dependencies=[Depends(require_step_up("catalog-change"))], status_code=204)
def delete_storage_package(
    code: str,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    try:
        removed = tenant_service.delete_storage_package(db, code)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail="Storage package not found")
    audit.log(db, action="admin.storage_package_deleted", actor_email=current_admin.email,
              entity_type="storage_package", entity_id=None, details={"code": code})


@router.get("/catalog/export")
def export_catalog(db: Session = Depends(get_db)):
    """Preiskatalog (Module, Pläne, Speicherpakete) als bearbeitbares JSON inkl. Anleitung."""
    return catalog_config_service.export_config(db)


@router.post("/catalog/import/preview", response_model=CatalogImportPreview)
def preview_catalog_import(
    payload: CatalogImportRequest,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    return catalog_config_service.preview(db, payload.config, overwrite=payload.overwrite)


@router.post("/catalog/import", dependencies=[Depends(require_step_up("catalog-change"))], response_model=CatalogImportPreview)
def apply_catalog_import(
    payload: CatalogImportRequest,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    try:
        result = catalog_config_service.apply(
            db, payload.config, overwrite=payload.overwrite, base_fingerprint=payload.base_fingerprint,
            admin_id=current_admin.admin_id,
        )
    except CatalogChangedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.log(
        db, action="admin.catalog_imported", actor_email=current_admin.email,
        entity_type="catalog", entity_id=None,
        details={
            "overwrite": payload.overwrite,
            "changes": [
                {"entity": change.entity, "code": change.code, "action": change.action, "fields": [c.field for c in change.changes]}
                for change in result.changes
            ],
        },
    )
    return result


@router.put("/tenants/{tenant_id}/features", response_model=AdminTenantRead)
def update_tenant_features(
    tenant_id: uuid.UUID,
    payload: AdminTenantFeaturesUpdate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    try:
        result = tenant_service.update_tenant_features(
            db, internal_tenant_id, payload.enabled_codes, admin_id=current_admin.admin_id, read_only_codes=payload.read_only_codes
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    audit.log(
        db, action="admin.tenant_features_updated", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id, details={"enabled_codes": payload.enabled_codes, "read_only_codes": payload.read_only_codes},
    )
    return result


@router.patch("/tenants/{tenant_id}/subscription", response_model=AdminTenantRead)
def update_tenant_subscription(
    tenant_id: uuid.UUID,
    payload: AdminTenantSubscriptionUpdate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    try:
        result = tenant_service.update_tenant_subscription(db, internal_tenant_id, payload, admin_id=current_admin.admin_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Subscription could not be updated") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    audit.log(
        db, action="admin.tenant_subscription_updated", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id,
        details={
            "plan_code": payload.plan_code,
            "billing_cycle": payload.billing_cycle,
            "user_limit_override": payload.user_limit_override,
            "discount_percent": float(payload.discount_percent),
            "billing_start_date": payload.billing_start_date.isoformat() if payload.billing_start_date else None,
        },
    )
    return result


@router.put("/tenants/{tenant_id}/storage-packages", response_model=AdminTenantRead)
def update_tenant_storage_packages(
    tenant_id: uuid.UUID,
    payload: AdminTenantStoragePackagesUpdate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    result = tenant_service.update_tenant_storage_packages(db, internal_tenant_id, payload.items, admin_id=current_admin.admin_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    audit.log(
        db, action="admin.tenant_storage_packages_updated", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id,
        details={"items": [item.model_dump() for item in payload.items]},
    )
    return result


@router.post("/tenants/{tenant_id}/clone", dependencies=[Depends(require_step_up("tenant-export"))], response_model=AdminTenantRead, status_code=201)
def clone_tenant(
    tenant_id: uuid.UUID,
    payload: TenantCloneRequest,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    try:
        if payload.mode == "full":
            new_tenant = clone_service.clone_full(db, internal_tenant_id, payload.new_name)
        else:
            new_tenant = clone_service.clone_structure(db, internal_tenant_id, payload.new_name)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Tenant could not be cloned") from exc
    result = tenant_service.get_tenant(db, new_tenant.id)
    if result is None:
        raise HTTPException(status_code=500, detail="Cloned tenant could not be reloaded")
    audit.log(
        db, action="admin.tenant_cloned", actor_email=current_admin.email, tenant_id=new_tenant.id,
        entity_type="tenant", entity_id=new_tenant.id,
        details={"source_tenant_id": internal_tenant_id, "new_name": payload.new_name, "mode": payload.mode},
    )
    admin_action_alert.alert(db, "tenant_cloned", actor=current_admin, tenant_id=internal_tenant_id, new_name=payload.new_name)
    return result


@router.post("/tenants/{tenant_id}/export", dependencies=[Depends(require_step_up("tenant-export"))])
def export_tenant(
    tenant_id: uuid.UUID,
    payload: TenantExportRequest,
    db: Session = Depends(get_db),
    # Was get_current_admin (audit finding, 2026-08-25) - a "full"/"full_abgabebox" scope
    # export includes every member's real, immediately-usable password hash (see
    # TenantExportService), so this must be gated the same as every other sensitive
    # mutation in this file: require_admin_write, not merely being any authenticated
    # admin. A read-only "support" admin could otherwise download live credentials for
    # any tenant.
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    """Der Export verlässt den Server nur verschlüsselt (export_crypto.py): mit dem Passwort aus
    dem Body, sonst mit dem Server-Schlüssel. POST, damit das Passwort nie in einer URL steht."""
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    try:
        password = export_crypto.validate_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        zip_path, filename = export_service.export(db, internal_tenant_id, payload.scope, include_credentials=payload.include_credentials)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    encrypted_path = zip_path.with_name(zip_path.name + export_crypto.ENCRYPTED_SUFFIX)
    try:
        export_crypto.encrypt_file(zip_path, encrypted_path, password=password)
    finally:
        zip_path.unlink(missing_ok=True)
    audit.log(
        db, action="admin.tenant_exported", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id,
        details={"scope": payload.scope, "encryption": "password" if password else "server", "credentials": payload.include_credentials},
    )
    # Sofort (eigener Thread), nicht erst nach dem Download
    admin_action_alert.alert(db, "tenant_exported", actor=current_admin, tenant_id=internal_tenant_id,
                             credentials=bool(payload.include_credentials))
    return release_for_stream(db, FileResponse(
        encrypted_path,
        filename=filename + export_crypto.ENCRYPTED_SUFFIX,
        media_type="application/octet-stream",
        background=BackgroundTask(lambda: encrypted_path.unlink(missing_ok=True)),
    ))


class FinanceArchiveRequest(BaseModel):
    password: str = Field(min_length=12, max_length=256)


class FinanceArchiveExportRead(BaseModel):
    id: uuid.UUID
    status: Literal["queued", "running", "done", "failed", "expired"]
    created_at: datetime
    finished_at: datetime | None = None
    expires_at: datetime | None = None
    size_bytes: int | None = None
    books: int = 0
    years: int = 0
    invoices: int = 0
    receipts_missing: int = 0


def _finance_archive_read(job: "FinanceArchiveExport") -> FinanceArchiveExportRead:
    return FinanceArchiveExportRead(
        id=job.id, status=job.status, created_at=job.created_at, finished_at=job.finished_at,
        expires_at=job.expires_at, size_bytes=job.size_bytes, books=job.books, years=job.years,
        invoices=job.invoices, receipts_missing=job.receipts_missing,
    )


@router.post("/tenants/{tenant_id}/finance-archive", status_code=202, response_model=FinanceArchiveExportRead,
             dependencies=[Depends(require_step_up("tenant-delete"))])
def request_finance_archive(
    tenant_id: uuid.UUID,
    payload: FinanceArchiveRequest,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    """Finanzarchiv vor der Organisations-Löschung (FX/Paket 7, 1.18): Buchhaltung, Rechnungen und
    Belege aller Bücher als AES-ZIP, zur gesetzlichen Aufbewahrung (10 Jahre, OR 958f). Nach dem
    Vormerken zur Löschung ist kein Login mehr möglich, darum erzeugt es der Plattform-Admin hier -
    vor oder nach dem Vormerken. Der Bau läuft asynchron im Hintergrundjob finance_archive_export
    (kann bei vielen Belegen Minuten dauern); dieser Aufruf stösst ihn nur an (202) und blockiert
    den Löschfluss nicht mehr. POST, damit das Passwort nie in einer URL steht; AES-ZIP (§4.4)."""
    from app.services.data_export import finance_archive

    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == internal_tenant_id))
    if tenant_name is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    try:
        job = finance_archive.request_archive(
            db, tenant_id=internal_tenant_id, admin_id=current_admin.admin_id, password=payload.password, language="de",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except finance_archive.ArchiveInProgress as exc:
        raise HTTPException(status_code=409, detail="Es entsteht bereits ein Finanzarchiv") from exc
    audit.log(
        db, action="admin.finance_archive_requested", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id,
    )
    db.commit()
    db.refresh(job)
    return _finance_archive_read(job)


@router.get("/tenants/{tenant_id}/finance-archives", response_model=list[FinanceArchiveExportRead])
def list_finance_archives(
    tenant_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    """Stand der Finanzarchiv-Aufträge dieses Mandanten (der Löschdialog fragt den Fortschritt ab)."""
    from app.services.data_export import finance_archive

    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    return [_finance_archive_read(job) for job in finance_archive.list_archives(db, internal_tenant_id)]


@router.get("/tenants/{tenant_id}/finance-archives/{archive_id}/download")
def download_finance_archive(
    tenant_id: uuid.UUID,
    archive_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    """Lädt das fertige, verschlüsselte Finanzarchiv (AES-ZIP) herunter. GET (nur Lesen); das POST-
    Anstossen war bereits mit Passkey (tenant-delete) bestätigt. Das Archiv ist ohnehin passwort-
    verschlüsselt (§4.4) - ohne das beim Anstossen gewählte Passwort nutzlos."""
    from app.core.storage import MAIN, object_response
    from app.models import FinanceArchiveExport

    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    job = db.scalar(
        select(FinanceArchiveExport).where(
            FinanceArchiveExport.id == archive_id, FinanceArchiveExport.tenant_id == internal_tenant_id
        )
    )
    if job is None or job.status != "done" or not job.object_key:
        raise HTTPException(status_code=404, detail="Finance archive not found")
    if job.expires_at is not None and job.expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=404, detail="Finance archive not found")
    audit.log(
        db, action="admin.finance_archive_downloaded", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="tenant", entity_id=internal_tenant_id,
    )
    db.commit()
    # Datenabfluss wie Export/Klon (1.20 RB3): die anderen Owner erfahren es sofort
    admin_action_alert.alert(db, "tenant_exported", actor=current_admin, tenant_id=internal_tenant_id)
    return release_for_stream(db, object_response(
        request, MAIN, job.object_key, media_type="application/zip", filename=job.filename, attachment=True,
    ))



# Generous (tenant exports can legitimately be large - full history, abgabebox files) but
# finite, so a single request can't buffer an unbounded amount into memory before any check
# runs (audit S13, 2026-08-16) - only "owner"-role admins can hit this route at all, so this
# is a self-DoS guard rather than a real attacker-facing one. Matches the abgabebox public
# upload ceiling.
MAX_TENANT_IMPORT_UPLOAD_BYTES = 2000 * 1024 * 1024


# ── Import-Ticket (1.5.1, Security-Review M2; 1.19 Register B-09) ─────────────────────────
# Der Import lädt bis 2 GiB hoch; FastAPI liest das Formular, bevor Dependencies laufen. Die
# Passkey-Bestätigung gilt deshalb nicht dem Upload selbst, sondern einem kleinen JSON-Aufruf, der ein
# einmaliges Ticket (nur im Header) ausstellt. Das Ticket ist an Admin, Mandantennamen UND die Datei
# gebunden: der Browser berechnet SHA-256 und Grösse der gewählten Datei vor der Bestätigung; nach dem
# Upload vergleicht der Server beides mit der abgelegten Datei, bevor er sie entschlüsselt oder
# entpackt (eine andere Datei wird ohne Verarbeitung abgelehnt). Gültig nur so lange, wie der Upload
# im Admin-Panel höchstens dauern darf (10 min Timeout) plus Reserve.
IMPORT_TICKET_HEADER = "X-Hocx-Import-Ticket"
IMPORT_TICKET_TTL_SECONDS = 15 * 60


class TenantImportAuthorize(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_name: str = Field(min_length=1, max_length=200)
    # Bestätigt wird genau diese Datei (im Browser berechnet, frontend/lib/file-sha256.ts)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    file_size: int = Field(ge=1, le=MAX_TENANT_IMPORT_UPLOAD_BYTES)


def _import_ticket_key(ticket: str) -> str:
    import hashlib

    return "admin-import-ticket:" + hashlib.sha256(ticket.encode()).hexdigest()


@router.post("/tenants/import/authorize", dependencies=[Depends(require_step_up("tenant-import"))])
def authorize_tenant_import(payload: TenantImportAuthorize, current_admin: CurrentAdmin = Depends(require_admin_write),
                            db: Session = Depends(get_db)):
    import json as _json
    import secrets as _secrets

    from app.core.redis_client import get_redis_sync

    ticket = _secrets.token_urlsafe(32)
    get_redis_sync().set(
        _import_ticket_key(ticket),
        _json.dumps({
            "admin_id": current_admin.admin_id, "new_name": payload.new_name.strip(),
            "file_sha256": payload.file_sha256, "file_size": payload.file_size,
        }),
        ex=IMPORT_TICKET_TTL_SECONDS,
    )
    admin_action_alert.alert(db, "tenant_import_authorized", actor=current_admin, new_name=payload.new_name.strip())
    return {"ticket": ticket, "expires_in": IMPORT_TICKET_TTL_SECONDS}


@dataclass(frozen=True)
class ImportTicket:
    """Was die Passkey-Bestätigung freigegeben hat: genau diese Datei (SHA-256, Grösse)."""

    file_sha256: str
    file_size: int


def require_import_ticket(
    request: Request,
    new_name: str = Form(...),
    current_admin: CurrentAdmin = Depends(require_admin_write),
) -> ImportTicket:
    """Dependency der Upload-Route: einmaliges Ticket aus /tenants/import/authorize (an Admin, Namen
    und Datei gebunden). Formularfelder teilt FastAPI mit der Route (einmal geparst)."""
    return _consume_import_ticket(request, current_admin.admin_id, new_name)


def _consume_import_ticket(request: Request, admin_id: int, new_name: str) -> ImportTicket:
    import json as _json

    from app.core.redis_client import get_redis_sync

    ticket = request.headers.get(IMPORT_TICKET_HEADER) or ""
    raw = get_redis_sync().getdel(_import_ticket_key(ticket)) if 16 <= len(ticket) <= 200 else None
    data = _json.loads(raw) if raw else None
    if (
        not isinstance(data, dict) or data.get("admin_id") != admin_id or data.get("new_name") != new_name.strip()
        or not isinstance(data.get("file_sha256"), str) or not isinstance(data.get("file_size"), int)
    ):
        # Tickets ohne Dateibindung (vor 1.19 ausgestellt) gelten nicht mehr
        raise HTTPException(status_code=403, detail={"code": "admin_step_up_required", "message": "Diese Aktion muss mit einem Passkey bestätigt werden"})
    return ImportTicket(file_sha256=data["file_sha256"], file_size=data["file_size"])


def _ensure_confirmed_import_file(path: Path, ticket: ImportTicket) -> None:
    """Die abgelegte Datei muss genau die bestätigte sein (Grösse, SHA-256) - geprüft vor jedem
    Entschlüsseln oder Entpacken. Sonst 409 ohne Verarbeitung (das Ticket ist verbraucht)."""
    import hashlib
    import hmac

    matches = path.stat().st_size == ticket.file_size
    if matches:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        matches = hmac.compare_digest(digest.hexdigest(), ticket.file_sha256)
    if not matches:
        raise HTTPException(status_code=409, detail={
            "code": "import_file_mismatch",
            "message": "Die hochgeladene Datei ist nicht die bestätigte Datei. Bitte den Import neu starten.",
        })


@router.post("/tenants/import", response_model=TenantImportResult, status_code=201)
async def import_tenant(
    new_name: str = Form(...),
    file: UploadFile = File(...),
    password: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
    ticket: ImportTicket = Depends(require_import_ticket),
):
    # Ganze Verarbeitung im Worker-Thread (Concurrency-Audit CONC-001): sie mischt synchrone
    # DB-Zugriffe mit awaits und blockierte sonst den Event-Loop des ganzen Workers.
    return await run_coroutine_in_thread(
        _import_tenant_impl, new_name=new_name, file=file, password=password, db=db, current_admin=current_admin, ticket=ticket,
    )


async def _import_tenant_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    new_name: str,
    file: UploadFile,
    password: str | None,
    db: Session,
    current_admin: CurrentAdmin,
    ticket: ImportTicket,
):
    if file.size is not None and file.size > MAX_TENANT_IMPORT_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"Datei zu gross. Maximum {MAX_TENANT_IMPORT_UPLOAD_BYTES // 1024 // 1024} MB")
    # Audit MAIN-BE-010: Upload in Blöcken auf die Platte statt komplett in den RAM, und der
    # minutenlange, synchrone Import (Entpacken, ClamAV, viele Commits) läuft im Threadpool -
    # vorher blockierte er den Event-Loop des Workers für alle anderen Requests.
    tmp_path = await stage_upload_to_disk(
        file,
        target_dir=Path(tempfile.gettempdir()) / "hocx-import-uploads",
        max_bytes=MAX_TENANT_IMPORT_UPLOAD_BYTES,
        suffix=".zip",
    )
    # Starlettes Zwischenspeicher des Uploads lebt sonst bis zum Ende der Antwort - also über
    # den ganzen, minutenlangen Import: bis 2 GiB doppelt auf der Platte (Concurrency-Audit).
    await file.close()
    zip_path = tmp_path
    try:
        # B-09: erst die Bindung an die bestätigte Datei prüfen, dann entschlüsseln/entpacken
        try:
            await run_in_threadpool(_ensure_confirmed_import_file, tmp_path, ticket)
        except HTTPException:
            # Abweichung kann auf Manipulation hindeuten: im Audit-Log festhalten (ohne Inhalt)
            audit.log(db, action="admin.tenant_import_file_mismatch", actor_email=current_admin.email,
                      entity_type="tenant", details={"new_name": new_name})
            raise
        # Verschlüsselte Exporte (export_crypto.py) erst entschlüsseln; ältere, unverschlüsselte
        # ZIP-Exporte bleiben importierbar.
        if export_crypto.is_encrypted(tmp_path):
            zip_path = tmp_path.with_name(tmp_path.name + ".zip")
            try:
                await run_in_threadpool(export_crypto.decrypt_file, tmp_path, zip_path, password=password or None)
            except export_crypto.ExportDecryptionError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            # Verschlüsselte Fassung wird nicht mehr gebraucht - vor dem Entpacken freigeben.
            tmp_path.unlink(missing_ok=True)
        new_tenant, warnings = await run_in_threadpool(import_service.import_zip, db, zip_path, new_name)
    except HTTPException:
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Tenant could not be imported") from exc
    finally:
        tmp_path.unlink(missing_ok=True)
        if zip_path != tmp_path:
            zip_path.unlink(missing_ok=True)
    result = tenant_service.get_tenant(db, new_tenant.id)
    if result is None:
        raise HTTPException(status_code=500, detail="Imported tenant could not be reloaded")
    audit.log(
        db, action="admin.tenant_imported", actor_email=current_admin.email, tenant_id=new_tenant.id,
        entity_type="tenant", entity_id=new_tenant.id, details={"new_name": new_name, "warning_count": len(warnings)},
    )
    return TenantImportResult(tenant=result, warnings=warnings)


@router.get("/tenants/{tenant_id}/users", response_model=list[AdminTenantUserRead])
def list_tenant_users(
    tenant_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    audit.log(db, action="admin.tenant_users_viewed", actor_email=current_admin.email, tenant_id=internal_tenant_id,
              entity_type="tenant", entity_id=internal_tenant_id)
    return tenant_user_service.list_users(db, internal_tenant_id)


@router.put("/tenants/{tenant_id}/users/{user_id}", dependencies=[Depends(require_step_up("user-manage"))], response_model=AdminTenantUserRead)
def set_tenant_user_role(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: AdminTenantUserGrant,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    internal_user_id = _resolve_user_id(db, user_id)
    from app.services import role_service

    roles_before = sorted(str(role.system_key or role.id) for role in role_service.roles_by_user(db, [internal_user_id]).get(internal_user_id, []))
    try:
        result = tenant_user_service.set_role(db, internal_tenant_id, internal_user_id, payload.role_code)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Role could not be changed") from exc
    audit.log(
        db, action="admin.tenant_user_role_changed", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="user", entity_id=internal_user_id, details={"role_code": payload.role_code},
    )
    if roles_before != [payload.role_code]:
        admin_action_alert.alert(db, "user_access_changed", actor=current_admin, tenant_id=internal_tenant_id)
    return result


@router.delete("/tenants/{tenant_id}/users/{user_id}", dependencies=[Depends(require_step_up("user-manage"))], status_code=204)
def delete_tenant_user(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    internal_user_id = _resolve_user_id(db, user_id)
    try:
        removed = tenant_user_service.delete_user(db, internal_tenant_id, internal_user_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="User could not be deleted") from exc
    if not removed:
        raise HTTPException(status_code=404, detail="User not found in this tenant")
    audit.log(
        db, action="admin.tenant_user_deleted", actor_email=current_admin.email, tenant_id=internal_tenant_id,
        entity_type="user", entity_id=internal_user_id,
    )


@router.get("/tenants/{tenant_id}/profile-image")
def tenant_profile_image(tenant_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    internal_tenant_id = _resolve_tenant_id(db, tenant_id)
    tenant = tenant_service.get_tenant(db, internal_tenant_id)
    if tenant is None or tenant.profile_image_path is None:
        raise HTTPException(status_code=404, detail="Tenant profile image not found")
    return tenant_profile_image_response(request, tenant.profile_image_path)


@router.get("/users", response_model=AdminUserPage)
def list_users(
    limit: int | None = Query(None, gt=0, le=500),
    offset: int = Query(0, ge=0, le=MAX_QUERY_OFFSET),
    q: str | None = Query(None, max_length=200),
    tenant_id: uuid.UUID | None = None,
    mfa: Annotated[Literal["on", "off"] | None, Query()] = None,
    role: Annotated[Literal["admin", "president", "writer", "kassier", "reader"] | None, Query()] = None,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    """1.5.1: optional auf einen Mandanten eingeschränkt (Remote-Mandanten-Picker, ID in der URL).
    1.7: zusätzlich nach MFA-Status und Standardrolle filterbar (nur Codes)."""
    internal_tenant_id = _resolve_tenant_id(db, tenant_id) if tenant_id is not None else None
    audit.log(db, action="admin.users_viewed", actor_email=current_admin.email, tenant_id=internal_tenant_id,
              details={"offset": offset, "search": bool(q)})
    return user_service.list_users(db, limit=limit, offset=offset, q=q, tenant_public_id=tenant_id, mfa=mfa, role=role)


@router.post("/users", dependencies=[Depends(require_step_up("user-manage"))], response_model=UserRead, status_code=201)
def create_user(
    payload: AdminUserCreate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    """Konto ohne Passwort anlegen (1.5.1); mit ``send_invite`` bekommt die Person eine Einladung
    und setzt ihr Passwort selbst. Die Einladung braucht eine eigene Bestätigung nicht: sie gehört
    zur bestätigten Anlage (gleicher Body)."""
    if payload.send_invite:
        if not (payload.email or "").strip():
            raise HTTPException(status_code=400, detail={"code": "email_required", "message": "Für eine Einladung braucht das Konto eine E-Mail-Adresse."})
        _ensure_email_sending(db)
        # Adresse vorab prüfen, damit nicht ein Konto entsteht und die Einladung danach scheitert
        # (Security-Review N4); die Kapazität prüft die Einladung erst beim Einlösen erneut.
        from app.services.user_service import UserService

        UserService().ensure_login_email_available(db, payload.email, excluding_user_id=None)
    try:
        result = user_service.create_user(db, UserCreate(**payload.model_dump(exclude={"send_invite"}), login_enabled=False))
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="User could not be created") from exc
    internal_user_id = public_id_service.resolve_internal_id(db, AppUser, result.id)  # nosemgrep: public-id-lookup-without-tenant -- Plattform-Admin, eben angelegtes Konto
    audit.log(
        db, action="admin.user_created", actor_email=current_admin.email,
        entity_type="user", entity_id=internal_user_id, details={"invite": payload.send_invite},
    )
    if payload.send_invite and internal_user_id is not None:
        _send_access_link(db, internal_user_id, current_admin)
    return result


def _ensure_email_sending(db: Session) -> None:
    from app.models import PlatformNotificationSettings

    row = db.get(PlatformNotificationSettings, 1)
    if not (row and row.email_enabled and row.smtp_host and row.email_from_address):
        raise HTTPException(status_code=409, detail={"code": "email_not_configured", "message": "Der E-Mail-Versand ist nicht eingerichtet."})


def _send_access_link(db: Session, internal_user_id: int, current_admin: CurrentAdmin) -> str:
    from app.notifications import account as account_links

    user = db.get(AppUser, internal_user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    # Je Konto höchstens 5 Links pro Stunde (kein Mail-Bombing über das Admin-Panel)
    enforce_rate_limit(f"admin-access-link:{internal_user_id}", limit=5, period_seconds=60 * 60)
    purpose = account_links.issue_by_platform_admin(db, user)
    audit.log(
        db, action="admin.user_password_reset_sent" if purpose == "password_reset" else "admin.user_invited",
        actor_email=current_admin.email, tenant_id=user.tenant_id, entity_type="user", entity_id=internal_user_id,
    )
    auth_events.record(
        event_type="reset.request", outcome="info", user_id=user.id, tenant_id=user.tenant_id,
        platform_admin_id=current_admin.admin_id, actor_kind="admin", details={"by_admin": True, "purpose": purpose},
    )
    return purpose


@router.post("/users/{user_id}/password-reset", dependencies=[Depends(require_step_up("user-credentials"))], response_model=AdminAccessLinkRead)
def send_user_password_reset(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    """Ersetzt das Passwort-Setzen durch den Admin (Plan §8.1 Nr. 6): Konto mit Login bekommt einen
    Zurücksetzungslink (60 min), Konto ohne Login eine Einladung (7 Tage). Der Admin sieht weder
    Link noch Passwort; Sitzungen enden erst, wenn die Person das neue Passwort setzt."""
    internal_user_id = _resolve_user_id(db, user_id)
    _ensure_email_sending(db)
    purpose = _send_access_link(db, internal_user_id, current_admin)
    admin_action_alert.alert(db, "user_password_reset", actor=current_admin,
                             tenant_id=db.scalar(select(AppUser.tenant_id).where(AppUser.id == internal_user_id)))
    return AdminAccessLinkRead(purpose=purpose)


@router.get("/users/{user_id}", response_model=UserRead)
def get_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    internal_user_id = _resolve_user_id(db, user_id)
    user = user_service.get_user(db, internal_user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    audit.log(db, action="admin.user_viewed", actor_email=current_admin.email, entity_type="user", entity_id=internal_user_id)
    return user


@router.patch("/users/{user_id}", dependencies=[Depends(require_step_up("user-manage"))], response_model=UserRead)
def update_user(
    user_id: uuid.UUID,
    payload: AdminUserUpdate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_user_id = _resolve_user_id(db, user_id)
    before = db.execute(select(AppUser.email, AppUser.login_enabled).where(AppUser.id == internal_user_id)).first()
    old_email = before.email if before is not None else None
    try:
        user = user_service.update_user(db, internal_user_id, payload)
    except ValueError as exc:
        # Kuratierter Eingabefehler (Austritt vor Eintritt) - wie PATCH /users/{id} der Vereine
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="User could not be updated") from exc
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    audit.log(
        db, action="admin.user_updated", actor_email=current_admin.email,
        entity_type="user", entity_id=internal_user_id,
        details={"is_active": payload.is_active, "login_enabled": payload.login_enabled,
                 "email_changed": (user.email or "") != (old_email or ""), "roles_changed": payload.system_role is not None or payload.role_ids is not None},
    )
    # Login-Adresse oder Login an/aus geändert: Kontoübernahme über «Passwort vergessen» möglich
    if before is not None and ((user.email or "") != (old_email or "") or bool(user.login_enabled) != bool(before.login_enabled)):
        admin_action_alert.alert(db, "user_access_changed", actor=current_admin,
                                 tenant_id=db.scalar(select(AppUser.tenant_id).where(AppUser.id == internal_user_id)))
    return user


def _audit_after_commit(db: Session, admin: CurrentAdmin, tenant_id: int | None, action: str, *, entity_id: int | None = None) -> None:
    """Audit-Eintrag nach der bereits committeten Aktion: scheitert er, gibt es kein 500 (die Aktion ist
    durch, ein Retry ergäbe 404), der Fehler geht ins Fehlerprotokoll."""
    try:
        audit.log(db, action=action, actor_email=admin.email, tenant_id=tenant_id, entity_type="user", entity_id=entity_id)
    except Exception as exc:  # noqa: BLE001 - Aktion ist bereits durch; Fehler wird protokolliert
        db.rollback()
        from app.core.error_log import record_system_error

        record_system_error(db, exc=exc, tenant_id=tenant_id, actor_admin_id=admin.admin_id)


@router.post("/users/{user_id}/remove-login", dependencies=[Depends(require_step_up("user-manage"))], status_code=204)
def remove_user_login(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    """«Login entfernen»: Person bleibt, Login/Sitzungen/Passwort/Faktoren fallen weg. Der letzte
    handlungsfähige Administrator einer Organisation bleibt geschützt (409)."""
    internal_user_id = _resolve_user_id(db, user_id)
    tenant_id = db.scalar(select(AppUser.tenant_id).where(AppUser.id == internal_user_id))
    try:
        found = user_service.remove_login(db, internal_user_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Login could not be removed") from exc
    if not found:
        raise HTTPException(status_code=404, detail="User not found")
    _audit_after_commit(db, current_admin, tenant_id, "admin.user_login_removed", entity_id=internal_user_id)
    admin_action_alert.alert(db, "user_access_changed", actor=current_admin, tenant_id=tenant_id)


@router.post("/users/{user_id}/erase", dependencies=[Depends(require_step_up("user-manage"))], status_code=204)
def erase_user_person(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    """«Person löschen»: bestehende Personenlöschung samt Vergessen in Audit-Log und
    Anmeldeereignissen. Nicht umkehrbar; der letzte Administrator einer Organisation bleibt geschützt (409)."""
    internal_user_id = _resolve_user_id(db, user_id)
    tenant_id = db.scalar(select(AppUser.tenant_id).where(AppUser.id == internal_user_id))
    try:
        found = user_service.erase_person(db, internal_user_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Person could not be deleted") from exc
    if not found:
        raise HTTPException(status_code=404, detail="User not found")
    # Ohne Inhalte: nur Aktion und Organisation; die Kennung der gelöschten Person bleibt nicht im Audit-Log
    _audit_after_commit(db, current_admin, tenant_id, "admin.user_person_erased")
    admin_action_alert.alert(db, "user_access_changed", actor=current_admin, tenant_id=tenant_id)


@router.get("/users/{user_id}/mfa", response_model=UserMfaRead)
def get_user_mfa(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    internal_user_id = _resolve_user_id(db, user_id)
    return mfa_service.get_platform_admin_user_overview(db, internal_user_id)


@router.delete("/users/{user_id}/mfa/factors/{factor_id}", dependencies=[Depends(require_step_up("user-mfa-reset"))], response_model=UserMfaRead)
def delete_user_mfa_factor(
    user_id: uuid.UUID,
    factor_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_user_id = _resolve_user_id(db, user_id)
    internal_factor_id = _resolve_factor_id(db, factor_id)
    result = mfa_service.delete_platform_admin_user_factor(db, internal_user_id, internal_factor_id)
    audit.log(
        db,
        action="admin.user_mfa_factor_deleted",
        actor_email=current_admin.email,
        entity_type="user_mfa_factor",
        entity_id=internal_factor_id,
        details={"target_user_id": internal_user_id},
    )
    admin_action_alert.alert(db, "user_mfa_reset", actor=current_admin,
                             tenant_id=db.scalar(select(AppUser.tenant_id).where(AppUser.id == internal_user_id)))
    return result


@router.post("/users/{user_id}/mfa/support-reset", dependencies=[Depends(require_step_up("user-mfa-reset"))], response_model=UserMfaRead)
def schedule_user_support_reset(
    user_id: uuid.UUID,
    payload: SupportResetRequest,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    """Passkey-Pflicht (1.15, Notweg): Rücksetzung durch den hocX-Support nur mit Grund und
    Prüfvermerk (Identität über einen bei hocX hinterlegten Rückkanal bestätigt, RUNBOOK), nur ohne
    weitere Person mit Rechteverwaltung, ausgeführt erst nach 24 h (Job mfa_support_reset). Die
    Organisation wird informiert und kann abbrechen."""
    from app.services import passkey_reset_service

    internal_user_id = _resolve_user_id(db, user_id)
    target = db.scalar(select(AppUser).where(AppUser.id == internal_user_id).with_for_update())
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    tenant_id = target.tenant_id
    due = passkey_reset_service.schedule_support_reset(
        db, target, admin_id=current_admin.admin_id, admin_name="hocX-Support",
        reason=payload.reason, note=payload.verification_note,
    )
    audit.log(
        db, action="admin.user_mfa_support_reset_scheduled", actor_email=current_admin.email, tenant_id=tenant_id,
        entity_type="app_user", entity_id=internal_user_id,
        details={"due_at": due.isoformat(), "reason": payload.reason.strip(), "verification_note": payload.verification_note.strip()},
        commit=False,
    )
    db.commit()
    admin_action_alert.alert(db, "user_mfa_reset", actor=current_admin, tenant_id=tenant_id)
    return mfa_service.get_platform_admin_user_overview(db, internal_user_id)


# ── Passkeys (Selbstverwaltung des angemeldeten Admins) ───────────────────────────────────
# Admins melden sich nur mit Passwort + Passkey an (AdminMfaService). Den ersten Passkey richtet ein
# Konto im Login ein (/api/admin/auth/mfa/passkey/setup/*), weitere hier. Der letzte ist nicht
# entfernbar; verloren → Notausgang `python -m app.admin_cli reset-passkeys` (RUNBOOK).

@router.get("/mfa", response_model=UserMfaRead)
def get_my_admin_mfa(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(get_current_admin),
):
    return admin_mfa_service.get_self_overview(db, current_admin)


@router.post("/mfa/passkeys/start", dependencies=[Depends(require_step_up("passkey-manage"))], response_model=PasskeyRegistrationStartRead)
def start_my_admin_passkey_registration(
    request: Request,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(get_current_admin),
):
    return admin_mfa_service.start_self_passkey_registration(
        db,
        current_admin,
        request_host=admin_request_hostname(request),
        request_origin=expected_admin_origin(request),
    )


@router.post("/mfa/passkeys/complete", response_model=UserMfaRead)
def complete_my_admin_passkey_registration(
    payload: PasskeyRegistrationComplete,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(get_current_admin),
):
    factor = admin_mfa_service.complete_self_passkey_registration(
        db,
        current_admin,
        flow_token=payload.flow_token,
        label=payload.label,
        credential=payload.credential,
    )
    audit.log(db, action="admin.passkey_enrolled", actor_email=current_admin.email, entity_type="user_mfa_factor", entity_id=factor.id)
    auth_events.record(event_type="admin.mfa.enroll", outcome="success", platform_admin_id=current_admin.admin_id, details={"factor": "passkey", "stage": "account"})
    admin_action_alert.alert(db, "admin_passkey_added", actor=current_admin, target_admin=current_admin.display_name or None)
    return admin_mfa_service.get_self_overview(db, current_admin)


@router.delete("/mfa/factors/{factor_id}", dependencies=[Depends(require_step_up("passkey-manage"))], response_model=UserMfaRead)
def delete_my_admin_mfa_factor(
    factor_id: uuid.UUID,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(get_current_admin),
):
    internal_factor_id = _resolve_factor_id(db, factor_id)
    result = admin_mfa_service.delete_self_factor(db, current_admin, internal_factor_id)
    # Übrige Sitzungen sind beendet (R-2); diese läuft mit unverändertem Ende weiter
    keep_current_admin_session(request, response, current_admin.admin_id)
    audit.log(db, action="admin.passkey_removed", actor_email=current_admin.email, entity_type="user_mfa_factor", entity_id=internal_factor_id)
    auth_events.record(event_type="admin.mfa.remove", outcome="success", platform_admin_id=current_admin.admin_id, details={"factor": "passkey"})
    admin_action_alert.alert(db, "admin_passkey_removed", actor=current_admin, target_admin=current_admin.display_name or None)
    return result


@router.post("/mfa/step-up/start", response_model=PasskeyAssertionStartRead)
def start_my_admin_step_up(
    payload: AdminStepUpStart,
    request: Request,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(get_current_admin),
):
    """Frische Passkey-Bestätigung für kritische Aktionen (app/core/admin_step_up.py)."""
    return admin_mfa_service.start_step_up(
        db,
        admin_id=current_admin.admin_id,
        purpose=payload.purpose,
        binding=f"{payload.method} {normalize_step_up_path(payload.path)} {payload.body_sha256}",
        request_host=admin_request_hostname(request),
        request_origin=expected_admin_origin(request),
    )


@router.get("/admins", response_model=list[PlatformAdminRead])
def list_admins(
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_owner),
):
    return admin_account_service.list_admins(db)


@router.post("/admins", dependencies=[Depends(require_step_up("admin-manage"))], response_model=PlatformAdminRead, status_code=201)
def create_admin(
    payload: PlatformAdminCreate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    try:
        result = admin_account_service.create_admin(db, payload, actor_email=current_admin.email, actor_admin_id=current_admin.admin_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Admin account could not be created (email already in use?)") from exc
    audit.log(
        db, action="admin.admin_created", actor_email=current_admin.email,
        entity_type="platform_admin", entity_id=public_id_service.resolve_internal_id(db, PlatformAdmin, result.id),
        details={"email": payload.email, "role": result.role, "roles": result.roles},
    )
    admin_action_alert.alert(db, "admin_created", actor=current_admin, target_admin=payload.display_name, role=_role_label(result.roles))
    return result


def _role_label(roles) -> str:
    """Rollen-Code(s) für Audit und Alarm (Phase 1: genau eine Rolle)."""
    return ",".join(roles) if roles else "-"


def _admin_update_details(previous, admin: PlatformAdminRead, *, password_changed: bool, is_active: bool | None) -> dict:
    """Audit-Detail einer Admin-Änderung mit Vorher/Nachher von Rolle und Status (RBAC Phase 1, Befund B-6):
    «wer hatte wann welche Rolle» bleibt aus dem Audit-Log beantwortbar. Keine Passwörter, keine E-Mail."""
    details: dict = {"password_changed": password_changed, "is_active": is_active}
    if previous is not None and list(previous.roles) != list(admin.roles):
        details["role_from"], details["role_to"] = _role_label(previous.roles), _role_label(admin.roles)
    if previous is not None and previous.is_active != admin.is_active:
        details["active_from"], details["active_to"] = previous.is_active, admin.is_active
    return details


@router.patch("/admins/{admin_id}", dependencies=[Depends(require_step_up("admin-manage"))], response_model=PlatformAdminRead)
def update_admin(
    admin_id: uuid.UUID,
    payload: PlatformAdminUpdate,
    db: Session = Depends(get_db),
    current_admin: CurrentAdmin = Depends(require_admin_write),
):
    internal_admin_id = public_id_service.resolve_internal_id(db, PlatformAdmin, admin_id)
    if internal_admin_id is None:
        raise HTTPException(status_code=404, detail="Admin account not found")
    previous_row = db.execute(select(PlatformAdmin.is_active).where(PlatformAdmin.id == internal_admin_id)).first()
    previous = (
        SimpleNamespace(is_active=previous_row.is_active, roles=platform_authz.load_roles(db, internal_admin_id)) if previous_row else None
    )
    admin = admin_account_service.update_admin(db, internal_admin_id, payload, current_admin_id=current_admin.admin_id)
    if admin is None:
        raise HTTPException(status_code=404, detail="Admin account not found")
    audit.log(
        db, action="admin.admin_updated", actor_email=current_admin.email,
        entity_type="platform_admin", entity_id=internal_admin_id,
        details=_admin_update_details(previous, admin, password_changed=bool(payload.password), is_active=payload.is_active),
    )
    # Admin-Alarm je geänderter sensibler Angabe (Anzeigename allein meldet nichts)
    if previous is not None and list(admin.roles) != list(previous.roles):
        admin_action_alert.alert(db, "admin_role_changed", actor=current_admin, target_admin=admin.display_name, role=_role_label(admin.roles))
    if previous is not None and admin.is_active != previous.is_active:
        admin_action_alert.alert(db, "admin_status_changed", actor=current_admin, target_admin=admin.display_name, active=admin.is_active)
    if payload.password:
        admin_action_alert.alert(db, "admin_password_reset", actor=current_admin, target_admin=admin.display_name)
    return admin
