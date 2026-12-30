import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, select, text
from sqlalchemy.pool import NullPool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import ClientDisconnect, cookie_parser
from starlette.responses import Response
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from app.api.routes import caldav, caldav_connections
from app.api.routes import protocol_close_check
from app.api.routes import activity, admin, business_partners, finance_payers, projects, project_billing, time_tracking, finance_decision, admin_analytics, classification, admin_cloud_import, agenda_items, admin_approvals, admin_auth, admin_auth_security, admin_backups, admin_cashflow, admin_document_templates, admin_identity_verification, admin_maintenance, admin_nonprofit, admin_overview, admin_console, admin_storage, maintenance_public, nonprofit, auth, auth_security, calendar_feeds, cloud_import, cloud_import_google, cloud_import_oauth, collaboration_ws, context_visibility, event_attendance, cycle_configs, document_studio, document_verification, documents, events, files, managed_documents, finance, finance_accounting, finance_book, finance_budget, finance_project_budget, finance_project_finances, finance_task_package_budget, finance_assets, finance_journal, finance_ledger, finance_receipts, finance_reports, finance_archive, finance_transfer, finance_handover, finance_charts, finance_settings, finance_invoices, finance_payment_orders, finance_supplier_invoices, finance_dues, finance_bank, fines, lists, list_profiles, media_settings, participants, person_contacts, photo_places, privacy_settings, protocol_elements, protocols, public_catalog, reading_circles, public_links, public_share, public_submission_access, public_event_rsvp, retention, roles, search, search_synonyms, share_links, statistics, storage, submission_assignments, system_status, table_snapshots, tag_config, event_field_config, external_sources, hitobito_sources, hitobito_events, holiday_sources, setup, task_packages, templates, tenant_data_export, tenants, time_markers, todo_assign_groups, todo_fines, todo_takeover, todos, upload_jobs, users, organization_details, admin_dpa, admin_subprocessors, admin_privacy_breaches, dpa, claude_access, admin_claude_access, assistant, member_import, admin_assistant, admin_package_requests, package_requests, admin_actions, inbox, dashboard, ui_preferences, meeting_dispatch, approvals, expenses, public_expense_link
from app.core import runtime_metrics
from app.core.loops import BACKEND_LOOPS
from app.core.db import engine, system_session
from app.core.config import settings
from app.core.validation_errors import validation_error_response
from app.core.objstore_client import StorageUnavailable, StorageWriteFenced
from app.documents.locking import RowGoneError
from app.core import admin_gate as admin_gate_module
from app.core import db_role_guard
from app.core.admin_gate import AdminGateMiddleware, log_gate_configuration
from app.core.admin_security import parse_admin_session_token, require_platform_route_permission
from app.core.audit_context import AuditContextMiddleware
from app.core.db_admission import (
    PRIORITY_LOW,
    PRIORITY_NORMAL,
    ActiveUsers,
    DbAdmissionMiddleware,
    OverloadGuard,
    PriorityDirectory,
    RejectionLog,
    run_overload_upkeep,
)
from app.core.error_log import record_request_error
from app.core.redis_client import close_redis_pool, get_redis
from app.core.security import hash_password, parse_session_token, session_cookie_names
from app.models import AppUser, ElementType, PlatformAdmin, Tenant
from app.services import traefik_config_service
from app.services.file_service import FileService, ThumbnailBusy
from app.services.upload_lock import UploadLockBusy
from app.services import storage_profile_service


def ensure_platform_admin_bootstrap() -> None:
    """Creates the first platform-admin account from env vars if the table is still empty.

    Deliberate one-time bootstrap instead of a hardcoded seed password: operators set
    INITIAL_ADMIN_EMAIL/INITIAL_ADMIN_PASSWORD before the first deploy, then manage
    further admins through the panel itself.
    """
    if not settings.initial_admin_email or not settings.initial_admin_password:
        return
    from app.core.db import admin_system_session

    # Eigene Rolle der Plattform-Konsole (1.20, A-10): hocx_app legt keine Admin-Konten an
    with admin_system_session("startup:platform_admin") as db:
        if db.query(PlatformAdmin).first() is not None:
            return
        db.add(
            PlatformAdmin(
                email=settings.initial_admin_email,
                password_hash=hash_password(settings.initial_admin_password),
                display_name="Admin",
                is_active=True,
            )
        )
        db.commit()


def ensure_no_production_demo_data() -> None:
    """Fail closed if legacy/accidentally seeded demo identities remain in production."""
    if not settings.is_production:
        return
    demo_emails = {
        "superadmin@hocx.local",
        "admin@hocx.local",
        "writer@hocx.local",
        "reader@hocx.local",
    }
    with system_session("startup:demo_accounts") as db:
        active = set(
            db.scalars(
                select(AppUser.email).where(
                    AppUser.is_active.is_(True),
                    AppUser.email.in_(demo_emails),
                )
            )
        )
        demo_tenants = set(
            db.scalars(
                select(Tenant.name).where(
                    Tenant.name.in_({"hocX Workspace", "Regional Workspace"})
                )
            )
        )
    if active or demo_tenants:
        raise RuntimeError(
            "Production startup blocked: local demo identities exist: accounts="
            + ",".join(sorted(active))
            + "; tenants="
            + ",".join(sorted(demo_tenants))
        )


def ensure_local_storage_profile() -> None:
    """Legt das Profil für das lokale Garage-S3 an bzw. hält es aktuell, solange LOCAL_S3_* in
    der Umgebung steht (docker-compose stellt den Dienst beim ersten Deployment bereit). Unter
    einem Advisory-Lock, weil mehrere uvicorn-Worker gleichzeitig starten."""
    if not settings.local_s3_access_key:
        return
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": RESERVED_LOCK_IDS["startup_local_storage_profile"]})
        with system_session("startup:local_storage_profile") as db:
            storage_profile_service.ensure_local_profile(db)


def ensure_startup_seed_data() -> None:
    """Runs the idempotent startup seed functions under an advisory lock so that a
    fresh database being seeded by multiple concurrent uvicorn workers (--workers 2)
    can't race on the same check-then-insert (e.g. two workers both seeing an empty
    platform_admin table and both trying to insert the bootstrap admin)."""
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": RESERVED_LOCK_IDS["startup_seed_data"]})
        ensure_platform_admin_bootstrap()
        ensure_lookup_values()


def ensure_lookup_values() -> None:
    with system_session("startup:lookup_values") as db:
        existing_codes = set(db.scalars(select(ElementType.code)))
        # Feste ids: das Frontend (lib/constants/element-types.ts, Vorlagen-Editor) adressiert
        # Blocktypen per id. Ein max(id)+1-Anhaengen hatte auf frischen Installationen die
        # Finanz-/Chart-Typen verschoben (siehe Migration 0098_canonical_element_type_ids).
        desired = [
            (1, "text", "Editable text"),
            (2, "todo", "Todo element"),
            (3, "image", "Image element"),
            (4, "display", "Read-only display element"),
            (5, "static_text", "Static text element"),
            (6, "form", "Structured form block"),
            (7, "event_list", "Filtered event list"),
            (8, "bullet_list", "Bullet point list"),
            (9, "attendance", "Attendance control block"),
            (10, "session_date", "Next session date block"),
            (11, "matrix", "Responsive matrix block"),
            (12, "finance_balance", "Finance account balance"),
            (13, "finance_transactions", "Finance transaction table"),
            (14, "fine_list", "Attendance fine list"),
            (15, "chart", "Statistics chart block"),
            (16, "entry_exit", "Participant entry/exit block"),
            (17, "session_notes", "Session notes block"),
        ]
        changed = False
        existing_ids = set(db.scalars(select(ElementType.id)))
        for element_type_id, code, description in desired:
            if code in existing_codes:
                continue
            if element_type_id in existing_ids:
                logging.getLogger(__name__).error("element_type id %s ist belegt, Code %s fehlt - Typen manuell pruefen", element_type_id, code)
                continue
            db.add(ElementType(id=element_type_id, code=code, description=description))
            changed = True
        if changed:
            db.commit()


def ensure_runtime_columns() -> None:
    # All schema changes are now managed via Alembic (alembic upgrade head runs before uvicorn).
    # This function is kept as a no-op for backwards compatibility.
    pass


def ensure_document_studio() -> None:
    """Systemvorlagen synchronisieren und jedem Mandanten ein Standard-Brand-Profil geben
    (Document Studio). Advisory-Lock: mehrere Worker starten gleichzeitig."""
    from app.documents import brand_service
    from app.documents.system_templates import sync_system_templates

    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": RESERVED_LOCK_IDS["startup_system_templates"]})
        with system_session("startup:system_templates") as db:
            result = sync_system_templates(db)
            for tenant in db.scalars(select(Tenant).order_by(Tenant.id.asc())):
                brand_service.ensure_default_brand(db, tenant.id)
            db.commit()
            if result["created"] or result["updated"]:
                logging.getLogger(__name__).info("Systemvorlagen synchronisiert: %s", result)


def ensure_traefik_dynamic_config() -> None:
    try:
        with system_session("startup:traefik_config") as db:
            traefik_config_service.regenerate(db)
    except PermissionError as exc:
        # 1.10.2 (Prod-Vorfall): gehört tenant-domains.yml nicht mehr dem Backend (z. B. nach einem
        # versehentlichen Start mit der Dev-Compose), verbietet das Sticky-Verzeichnis (3770) das
        # Ersetzen. Bisher brach dann der ganze Start ab. Jetzt startet das Backend weiter, aber:
        # Traefik routet nach einer Datei, deren Inhalt NICHT vom Backend stammen muss (ein fremder
        # Prozess kann sie geschrieben haben) und die bei Domain-Änderungen nicht nachgeführt wird.
        # Deshalb ist der Systemstatus «Routing-Datei» (traefik_routing) kritisch und löst einen
        # Alarm aus, bis scripts/deploy.sh Besitz und Rechte repariert. Andere Fehler brechen den
        # Start weiter ab.
        info = traefik_config_service.routing_file_info()
        message = (
            f"Traefik-Datei für Mandanten-Domains nicht schreibbar ({exc}); Besitzer uid {info['owner']} "
            f"(Backend uid {info['own_uid']}), zuletzt geändert vor {info['age_minutes']} Minuten. Traefik nutzt den "
            "veralteten Stand, Systemstatus «Routing-Datei» ist kritisch. scripts/deploy.sh erneut ausführen "
            "(repariert Besitz und Rechte von infra/traefik/dynamic)."
        )
        logging.getLogger(__name__).error(message)
        from app.core.error_log import record_system_error

        with system_session("startup:traefik_config_error") as db:
            record_system_error(db, exc=RuntimeError(message))


def _scope_cookie(scope, name: str) -> str | None:
    raw = "; ".join(value.decode("latin-1") for key, value in scope.get("headers", ()) if key == b"cookie")
    return cookie_parser(raw).get(name) if raw else None


def _session_user_id(scope) -> int | None:
    """Nutzer aus dem signierten Session-Cookie, ohne Datenbank (nur für die Priorität bei
    Überlast - die eigentliche Prüfung samt Sperre/Widerruf macht get_current_user)."""
    data = parse_session_token(next((value for name in session_cookie_names() if (value := _scope_cookie(scope, name))), None))
    try:
        return int(data["user_id"]) if data else None
    except (KeyError, TypeError, ValueError):
        return None


OVERLOAD_GUARD = OverloadGuard(
    directory=PriorityDirectory(),
    active_users=ActiveUsers(settings.overload_active_minutes * 60, get_redis),
    rejections=RejectionLog(),
    thresholds={PRIORITY_LOW: settings.overload_threshold_low, PRIORITY_NORMAL: settings.overload_threshold_normal},
    identify=_session_user_id,
    is_admin=lambda scope: parse_admin_session_token(_scope_cookie(scope, settings.admin_session_cookie)) is not None,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    from app.documents.renderer import shutdown_renderer

    FileService().ensure_storage()
    try:
        # Vor allem anderen: nie als Superuser/BYPASSRLS-Rolle arbeiten (A-02)
        db_role_guard.validate_startup()
        ensure_runtime_columns()
        ensure_no_production_demo_data()
        ensure_startup_seed_data()
        ensure_document_studio()
        ensure_traefik_dynamic_config()
        admin_gate_module.validate_startup()
        log_gate_configuration()
        ensure_local_storage_profile()
        # Leichte Loops im Backend; die schweren laufen im job-worker (core/loops.py, Paket 10).
        loop_tasks = [asyncio.create_task(factory()) for factory in BACKEND_LOOPS]
        runtime_metrics_task = asyncio.create_task(
            runtime_metrics.run_monitor(
                runtime_metrics.RuntimeReporter(settings.app_database_url or settings.database_url, settings.process_kind), engine
            )
        )
        overload_task = asyncio.create_task(
            run_overload_upkeep(
                OVERLOAD_GUARD,
                create_engine(
                    settings.app_database_url or settings.database_url,
                    poolclass=NullPool,
                    hide_parameters=True,
                    connect_args={"connect_timeout": 3, "application_name": f"hocx-{settings.process_kind}-overload"},
                ),
                runtime_metrics.instance_name(settings.process_kind),
            )
        )
        yield
        overload_task.cancel()
        runtime_metrics_task.cancel()
        for task in loop_tasks:
            task.cancel()
        from app.api.routes.collaboration_ws import shutdown_collaboration
        from app.services.collaboration_fanout import get_collaboration_fanout

        # F-12: Sockets mit 1012 schliessen und Lebenszeichen löschen, bevor das Abo endet
        await shutdown_collaboration()
        await get_collaboration_fanout().close()
        await close_redis_pool()
    finally:
        shutdown_renderer()


app = FastAPI(
    title=settings.app_name,
    version="1.2.0",
    lifespan=lifespan,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/openapi.json",
)

# Ganz innen: optionale Parser-Aufrufe (pHash, Vorschau, Metadaten) einer Anfrage laufen mit kurzem
# Gesamtbudget statt minutenlang auf den Parser-Dienst zu warten (1.17, Security-Review M1).
from app.parser.client import InteractiveParserMiddleware
app.add_middleware(InteractiveParserMiddleware)

# Innerste Schicht: NUL-Zeichen in Pfad, Query und JSON-Body als Eingabefehler (422) statt
# DataError in der Datenbank (500/Fehlerprotokoll). Der Body ist dann schon durch
# RequestBodyLimitMiddleware (weiter aussen) begrenzt.
from app.nul_guard import NulGuardMiddleware
app.add_middleware(NulGuardMiddleware)

from app.upload_admission import UploadAdmissionMiddleware
from app.services.upload_pipeline import GALLERY_REQUEST_MAX_BYTES
app.add_middleware(
    UploadAdmissionMiddleware,
    path="/api/files/gallery-uploads",
    max_bytes=GALLERY_REQUEST_MAX_BYTES,
    storage_dir=settings.upload_root,
    max_active=settings.gallery_upload_concurrency,
    wait_seconds=settings.gallery_upload_slot_wait_seconds,
)
# Datei-Import: ZIP-Archive (bis 10 GiB) und Ordner-Dateien streamen wie die Galerie direkt auf
# den Upload-Datenträger (ImportUploadRoute) - eigene Annahme, gleiche Grenzen.
app.add_middleware(
    UploadAdmissionMiddleware,
    path="/api/cloud-import/uploads/",
    max_bytes=GALLERY_REQUEST_MAX_BYTES,
    storage_dir=settings.upload_root,
    max_active=settings.gallery_upload_concurrency,
    wait_seconds=settings.gallery_upload_slot_wait_seconds,
)

# Audit MAIN-SEC-004: Multipart nur mit signierter Session und mit Grössenlimit, bevor
# Starlette den Body auf die Platte spoolt (Galerie hat oben ihre eigene Admission).
from app.multipart_guard import MultipartGuardMiddleware
from app.services.upload_pipeline import MAX_UPLOAD_BYTES as _MAX_UPLOAD_BYTES
_MULTIPART_OVERHEAD_BYTES = 5 * 1024 * 1024
app.add_middleware(
    MultipartGuardMiddleware,
    default_max_bytes=_MAX_UPLOAD_BYTES + _MULTIPART_OVERHEAD_BYTES,
    path_limits=(
        ("/api/files/document-uploads", files.MAX_DOCUMENT_UPLOAD_BATCH_BYTES + _MULTIPART_OVERHEAD_BYTES),
        ("/api/admin/tenants/import", admin.MAX_TENANT_IMPORT_UPLOAD_BYTES + _MULTIPART_OVERHEAD_BYTES),
        (public_submission_access.UPLOAD_PATH, public_submission_access.MAX_UPLOAD_REQUEST_BYTES),
        (public_expense_link.SUBMIT_PATH, public_expense_link.MAX_SUBMIT_REQUEST_BYTES),
    ),
    skip_prefixes=("/api/files/gallery-uploads", "/api/cloud-import/uploads/"),
    token_paths=(
        (public_submission_access.UPLOAD_PATH, public_submission_access.TOKEN_HEADER, public_submission_access.upload_token_valid),
        (public_expense_link.SUBMIT_PATH, public_expense_link.TOKEN_HEADER, public_expense_link.submit_token_valid),
    ),
)

# MAIN-OPS-013: übrige Bodies (JSON etc.) begrenzen; Multipart deckt der Guard oben ab.
from app.request_body_limit import RequestBodyLimitMiddleware
app.add_middleware(
    RequestBodyLimitMiddleware,
    max_bytes=settings.max_request_body_bytes,
    skip_prefixes=("/api/files/gallery-uploads", "/api/cloud-import/uploads/"),
    # SEC-AUTH-002: Anmeldung (Mandant und Plattform) mit kleinem Body-Limit
    # Passkey-Registrierung: Attestation mit Zertifikatskette (x5c) braucht mehr Platz
    path_limits=(
        ("/api/auth/mfa/passkeys/setup/", settings.auth_passkey_max_request_body_bytes),
        # Admin-Login-Passkey (admin-isolation: Einrichtung beim ersten Login und Bestätigung)
        ("/api/admin/auth/mfa/passkey/", settings.auth_passkey_max_request_body_bytes),
        # CalDAV (Kalender-Apps): XML/ICS bleiben klein; die Routen begrenzen zusätzlich selbst
        ("/api/caldav", 256 * 1024),
        ("/api/public/caldav-profile", 4096),
        ("/api/auth/", settings.auth_max_request_body_bytes),
        ("/api/admin/auth/", settings.auth_max_request_body_bytes),
    ),
)

# Requests je Worker an den DB-Pool binden (Stau aus Threadpool und Pool unter Last) und bei
# Überlast nach Abo-Priorität annehmen, siehe db_admission.py. Innerhalb der Wartung/CORS-
# Schichten: auch die 503 trägt CORS-Header.
app.add_middleware(
    DbAdmissionMiddleware,
    guard=OVERLOAD_GUARD,
    max_active=settings.db_admission_limit or max(1, settings.db_pool_size + settings.db_max_overflow - settings.db_admission_reserve),
    wait_seconds=settings.db_admission_wait_seconds,
    skip_paths=("/api/health",),
    # Übersicht (1.12): gebündelte Zusammenfassungen, unter Last nach allen anderen Anfragen
    low_priority_paths=("/api/dashboard",),
    # Lange Upload-Bodies belegen sonst einen Platz ohne DB-Arbeit; die Galerie hat eine eigene Annahme.
    skip_prefixes=(
        "/api/files/gallery-uploads",
        "/api/cloud-import/uploads/",
        "/api/files/document-uploads",
        "/api/admin/tenants/import",
    ),
)

from app.core.maintenance_middleware import MaintenanceMiddleware
# Vor der Upload-Annahme (äussere Schicht): während einer Wartung wird ein grosser Upload sofort
# abgewiesen, statt erst gepuffert zu werden. CORS liegt noch weiter aussen, damit auch die
# 503-Antworten die CORS-Header tragen.
app.add_middleware(MaintenanceMiddleware)

_CORS_ORIGINS = [o for o in [
    *settings.local_dev_origins,
    f"https://{settings.traefik_domain}" if settings.traefik_domain else None,
] if o] + sorted(settings.extra_cors_origin_set)

from app.core.origin_guard import OriginGuardMiddleware
# Innerhalb von CORS: auch die 403-Antwort trägt CORS-Header (SEC-009, siehe origin_guard.py).
# Ausnahme: OAuth-Callback mit response_mode=form_post kommt cross-site vom Anbieter (Origin
# login.microsoftonline.com); Schutz dort über state + PKCE (routes/cloud_import_oauth.py).
app.add_middleware(OriginGuardMiddleware, allowed_origins=set(_CORS_ORIGINS), exempt_path_pattern=r"^/api/cloud-import/oauth/[a-z_]{1,40}/callback$")
# Quelladresse für das Audit-Log (gekürzt und gehasht, Datenschutz-Audit PRIV-013)
app.add_middleware(AuditContextMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Cookie", "Authorization", "X-Submission-Access-Token"],
)

# Äusserste Schicht (SEC-AUTH-001): /api/admin nur mit Gate-Header von Traefiks Admin-Entrypoint
# und auf der Admin-Domain, sonst 404 - vor CORS, Wartung, Rate-Limits und Datenbank.
app.add_middleware(AdminGateMiddleware)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Safety net for every exception a route didn't already catch itself - guarantees no
    raw error text (SQL, stack traces, internal paths) ever reaches a customer response.
    FastAPI's own HTTPException/RequestValidationError handlers are more specific and take
    precedence, so normal curated 4xx responses are unaffected by this."""
    reference = await record_request_error(request, exc, 500)
    content: dict[str, str] = {"detail": "Ein interner Fehler ist aufgetreten."}
    # Fehler-ID (X-02): verbindet die neutrale Meldung mit dem vollständigen Protokolleintrag, ohne
    # interne Einzelheiten preiszugeben. Fehlt sie (Protokoll überlastet), bleibt die Antwort neutral.
    if reference:
        content["error_id"] = reference
    return JSONResponse(status_code=500, content=content)


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 mit Typ, Ort und Meldung je Fehler, aber ohne die Eingabe (``input``/``ctx``): FastAPIs
    Standardantwort gab z. B. ein Passwort mit falschem Typ zurück, und bei tief verschachteltem JSON
    lief ``jsonable_encoder`` in einen RecursionError (500). app/core/validation_errors.py."""
    return validation_error_response(exc)


@app.exception_handler(RowGoneError)
async def row_gone_handler(request: Request, exc: RowGoneError) -> JSONResponse:
    """Eine parallele Anfrage hat die gesperrte Zeile (Vorlage, Brand, Komponente, Protokoll …)
    gelöscht, während diese auf die Sperre wartete: erwartet, wie eine unbekannte ID (404), kein
    Eintrag im Fehlerprotokoll."""
    return JSONResponse(status_code=404, content={"detail": "Nicht gefunden"})


@app.exception_handler(StorageWriteFenced)
async def storage_write_fenced_handler(request: Request, exc: StorageWriteFenced) -> JSONResponse:
    """Persistente Schreibvorgänge sind kurz gesperrt (Cutover/Wartung) - erwartet, kein Fehler
    für system_error_log. 503 + Retry-After, damit Clients später erneut versuchen."""
    return JSONResponse(
        status_code=503,
        content={"detail": "Speichern ist gerade kurz gesperrt (Wartung). Bitte in Kürze erneut versuchen.", "code": "storage_write_fenced"},
        headers={"Retry-After": str(exc.retry_after_seconds), "Cache-Control": "no-store"},
    )


def _db_busy_response() -> JSONResponse:
    """Pool erschöpft (Concurrency-Audit CONC-010): nach DB_POOL_TIMEOUT_SECONDS schnell 503 mit
    Retry-After statt langem Warten - Last, kein Programmfehler, deshalb kein Fehlerprotokoll
    (gezählt in den Laufzeitkennzahlen, /admin/system)."""
    runtime_metrics.count("pool_timeouts")
    return JSONResponse(
        status_code=503,
        content={"detail": "Der Server ist gerade ausgelastet. Bitte gleich erneut versuchen.", "code": "db_busy"},
        headers={"Retry-After": "5", "Cache-Control": "no-store"},
    )


# Nicht-Standard-Status «Client Closed Request» (nginx): der Browser hat die Anfrage abgebrochen
CLIENT_CLOSED_REQUEST = 499


def _client_gone_response() -> Response:
    """Browser hat die Anfrage während des Bodys abgebrochen (Netz weg, Fenster zu, Upload
    abgebrochen): kein Programmfehler, deshalb weder 500 noch Fehlerprotokoll - nur gezählt. Die
    Antwort erreicht niemanden mehr; 499 steht für das Zugriffslog. Teil-Dateien räumen der
    Multipart-Parser bzw. GalleryUploadRoute auf."""
    runtime_metrics.count("client_disconnects")
    return Response(status_code=CLIENT_CLOSED_REQUEST)


@app.exception_handler(ClientDisconnect)
async def client_disconnect_handler(request: Request, exc: ClientDisconnect) -> Response:
    return _client_gone_response()


@app.exception_handler(StarletteHTTPException)
async def starlette_http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Von FastAPI/Starlette selbst geworfene HTTPException (z. B. 400 «There was an error parsing
    the body», 404/405 des Routings): unverändert wie FastAPIs Standard, ausser der Browser hat beim
    Lesen des Bodys abgebrochen - dann 499 ohne Fehlerprotokoll wie ClientDisconnect."""
    if isinstance(exc.__cause__, ClientDisconnect):
        return _client_gone_response()
    return await http_exception_handler(request, exc)


@app.exception_handler(SQLAlchemyTimeoutError)
async def db_pool_timeout_handler(request: Request, exc: SQLAlchemyTimeoutError) -> JSONResponse:
    return _db_busy_response()


@app.exception_handler(ThumbnailBusy)
async def thumbnail_busy_handler(request: Request, exc: ThumbnailBusy) -> JSONResponse:
    """Zu viele Vorschaubilder gleichzeitig in Erzeugung (file_service, CONC-014) - erwartet,
    kein Eintrag im Fehlerprotokoll. Der Thumbnail-Backfill im job-worker holt sie nach."""
    return JSONResponse(
        status_code=503,
        content={"detail": "Vorschau wird erzeugt, bitte gleich erneut versuchen.", "code": "thumbnail_busy"},
        headers={"Retry-After": "5", "Cache-Control": "no-store"},
    )


@app.exception_handler(UploadLockBusy)
async def upload_lock_busy_handler(request: Request, exc: UploadLockBusy) -> JSONResponse:
    """Andere Uploads desselben Vereins laufen gerade (Upload-Lock, services/upload_lock.py) -
    erwartet, kein Eintrag im Fehlerprotokoll. Das Frontend wiederholt nach Retry-After."""
    return JSONResponse(
        status_code=503,
        content={"detail": "Gerade werden andere Dateien dieser Organisation verarbeitet. Bitte gleich erneut versuchen.", "code": "upload_busy"},
        headers={"Retry-After": str(exc.retry_after_seconds), "Cache-Control": "no-store"},
    )


@app.exception_handler(StorageUnavailable)
async def storage_unavailable_handler(request: Request, exc: StorageUnavailable) -> JSONResponse:
    """Objektspeicher nicht erreichbar: protokollieren (unerwarteter Betriebsfehler) und 503
    statt 500 - der Zustand ist vorübergehend, nichts wurde inkonsistent bestätigt."""
    reference = await record_request_error(request, exc, 503)
    content: dict[str, str] = {"detail": "Der Dateispeicher ist vorübergehend nicht erreichbar.", "code": "storage_unavailable"}
    if reference:
        content["error_id"] = reference
    return JSONResponse(
        status_code=503,
        content=content,
        headers={"Retry-After": "30", "Cache-Control": "no-store"},
    )


@app.exception_handler(HTTPException)
async def logged_http_exception_handler(request: Request, exc: HTTPException):
    """Every route in this codebase follows the same convention: catch an unexpected
    exception, `raise HTTPException(..., detail="<curated message>") from exc`. That already
    keeps raw error text out of the response - but none of those ~80 call sites persist the
    original exception anywhere. Rather than threading `record_system_error` through each of
    them individually, this hooks the one place they all funnel through: if an HTTPException
    carries a chained cause that isn't a ValueError (this codebase's convention for expected,
    already-safe-to-show validation messages), it's an unexpected error worth recording. The
    response itself is untouched - delegates to FastAPI's default handler unchanged."""
    if isinstance(exc.__cause__, SQLAlchemyTimeoutError):
        # Route hat den Pool-Timeout als SQLAlchemyError abgefangen und umgewandelt.
        return _db_busy_response()
    if isinstance(exc.__cause__, ClientDisconnect):
        # Route hat einen Abbruch beim Lesen des Bodys als HTTPException ... from exc weitergeworfen
        return _client_gone_response()
    if exc.status_code >= 400 and exc.__cause__ is not None and not isinstance(exc.__cause__, ValueError):
        reference = await record_request_error(request, exc.__cause__, exc.status_code)
        # Fehler-ID (X-02) auch, wenn eine Route einen internen Fehler als 5xx kuratiert weiterwirft:
        # die Meldung bleibt neutral, bekommt aber die Kennung zum Protokolleintrag. 4xx (kuratierte
        # Fach-/Validierungsmeldungen) bleiben unverändert.
        if reference and exc.status_code >= 500 and isinstance(exc.detail, str):
            await _note_denied_access(request, exc)
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail, "error_id": reference}, headers=getattr(exc, "headers", None))
    await _note_denied_access(request, exc)
    return await http_exception_handler(request, exc)


async def _note_denied_access(request: Request, exc: HTTPException) -> None:
    """403/404 an ein angemeldetes Mandantenkonto zählen (1.9.1, Audit D-01, Regeln authz_probe und
    - seit 1.17 - enumeration). Redis/DB im Threadpool, nie im Event-Loop; ein Fehler hier ändert die
    Antwort nicht. Der Pfad dient der Enumerations-Schätzung (verschiedene Ziele), landet aber nie in
    einem Ereignis - access_watch bildet daraus nur eine HLL-Schätzung und zählt die Ablehnung."""
    from starlette.concurrency import run_in_threadpool

    from app.auth_security import access_watch

    actor = access_watch.actor_of(request)
    if actor is None or not access_watch.counts_as_denied(exc.status_code, exc.detail):
        return
    try:
        await run_in_threadpool(access_watch.note_denied, actor, exc.status_code, request.url.path)
    except Exception as error:  # noqa: BLE001 - Erkennung darf die Antwort nie verhindern
        await record_request_error(request, error, exc.status_code)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": settings.app_name}


# Plattform-Admin (RBAC Phase 1, 1.20): jede Route unter /api/admin prüft vor allem anderen das Recht
# der Route aus core/platform_admin_catalog.py (Anmeldung admin_auth ausgenommen).
_PLATFORM_ADMIN_GUARD = [Depends(require_platform_route_permission)]
app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(admin_auth.router, prefix="/api/admin/auth", tags=["admin-auth"])
app.include_router(admin.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_identity_verification.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_nonprofit.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_document_templates.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
# Datei-Importe aller Mandanten (nur Zähler) und Notfall-Abbruch
app.include_router(admin_cloud_import.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(tenants.router, prefix="/api", tags=["tenants"])
app.include_router(organization_details.router, prefix="/api", tags=["tenants"])
# Vor users: /api/users/me/dashboard
app.include_router(dashboard.router, prefix="/api", tags=["dashboard"])
# Vor users: /api/users/me/ui-preferences
app.include_router(ui_preferences.router, prefix="/api", tags=["ui-preferences"])
app.include_router(users.router, prefix="/api/users", tags=["users"])
app.include_router(inbox.router, prefix="/api", tags=["inbox"])
app.include_router(roles.router, prefix="/api", tags=["roles"])
app.include_router(classification.router, prefix="/api", tags=["classification"])
app.include_router(protocol_close_check.router, prefix="/api", tags=["close-check"])
app.include_router(reading_circles.router, prefix="/api", tags=["reading-circles"])
app.include_router(event_attendance.router, prefix="/api", tags=["event-attendance"])
app.include_router(meeting_dispatch.router, prefix="/api", tags=["meeting-dispatch"])
app.include_router(todo_assign_groups.router, prefix="/api", tags=["todos"])
app.include_router(documents.router, prefix="/api", tags=["documents"])
app.include_router(document_studio.router, prefix="/api", tags=["document-studio"])
app.include_router(document_verification.router, prefix="/api", tags=["documents"])
app.include_router(nonprofit.router, prefix="/api", tags=["nonprofit"])
app.include_router(privacy_settings.router, prefix="/api", tags=["privacy"])
app.include_router(media_settings.router, prefix="/api", tags=["media"])
app.include_router(dpa.router, prefix="/api", tags=["privacy"])
app.include_router(admin_dpa.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_subprocessors.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_privacy_breaches.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_claude_access.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_assistant.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_package_requests.router, prefix="/api/admin", tags=["admin"], dependencies=_PLATFORM_ADMIN_GUARD)
# Claude-Zugriff (1.8): nur Einstellungen, Verbindungen und Zustimmung - OAuth/MCP im eigenen Container
app.include_router(claude_access.router, prefix="/api", tags=["claude-access"])
app.include_router(assistant.router, prefix="/api", tags=["assistant"])
app.include_router(member_import.router, prefix="/api", tags=["assistant"])
# Paket-Anfragen der Organisation (1.17 B2): Assistent- und Speicherpakete
app.include_router(package_requests.router, prefix="/api", tags=["package-requests"])
app.include_router(context_visibility.router, prefix="/api", tags=["context-visibility"])
app.include_router(finance_settings.router, prefix="/api", tags=["finance"])
app.include_router(activity.router, prefix="/api", tags=["privacy"])
app.include_router(tenant_data_export.router, prefix="/api", tags=["privacy"])
app.include_router(retention.router, prefix="/api", tags=["privacy"])
app.include_router(templates.router, prefix="/api", tags=["templates"])
app.include_router(cycle_configs.router, prefix="/api", tags=["cycle-configs"])
app.include_router(task_packages.router, prefix="/api", tags=["task-packages"])
app.include_router(table_snapshots.router, prefix="/api", tags=["table-snapshots"])
app.include_router(participants.router, prefix="/api", tags=["participants"])
app.include_router(person_contacts.router, prefix="/api", tags=["participants"])
app.include_router(list_profiles.router, prefix="/api", tags=["lists"])
app.include_router(events.router, prefix="/api", tags=["events"])
app.include_router(tag_config.router, prefix="/api", tags=["tag-config"])
app.include_router(event_field_config.router, prefix="/api", tags=["event-field-config"])
app.include_router(search_synonyms.router, prefix="/api", tags=["search-synonyms"])
app.include_router(lists.router, prefix="/api", tags=["lists"])
app.include_router(protocols.router, prefix="/api", tags=["protocols"])
app.include_router(protocol_elements.router, prefix="/api", tags=["protocol-elements"])
app.include_router(todo_takeover.router, prefix="/api", tags=["todos"])
app.include_router(todos.router, prefix="/api", tags=["todos"])
app.include_router(agenda_items.router, prefix="/api", tags=["agenda-items"])
app.include_router(files.router, prefix="/api", tags=["files"])
app.include_router(cloud_import.router, prefix="/api", tags=["cloud-import"])
app.include_router(external_sources.router, prefix="/api", tags=["external-sources"])
app.include_router(holiday_sources.router, prefix="/api", tags=["external-sources"])
app.include_router(hitobito_sources.router, prefix="/api", tags=["external-sources"])
app.include_router(hitobito_events.router, prefix="/api", tags=["external-sources"])
app.include_router(setup.router, prefix="/api", tags=["setup"])
app.include_router(time_markers.router, prefix="/api", tags=["time-markers"])
# Zentraler OAuth-Callback der Cloud-Quellen (ohne Sitzung, siehe Modul-Docstring)
app.include_router(cloud_import_oauth.router, prefix="/api", tags=["cloud-import"])
# Google Drive (Picker-Token) und Google Fotos (Picker-Sitzung)
app.include_router(cloud_import_google.router, prefix="/api", tags=["cloud-import"])
from app.services.cloud_import import providers as _cloud_import_providers  # noqa: E402
from app.core.lock_ids import RESERVED_LOCK_IDS

if _cloud_import_providers.fake_mode():
    # Nur Test-Stacks (CLOUD_IMPORT_FAKE_PROVIDERS mit HOCX_ENVIRONMENT=development)
    app.include_router(cloud_import_oauth.fake_router, prefix="/api", tags=["cloud-import"])
    app.include_router(cloud_import_google.fake_router, prefix="/api", tags=["cloud-import"])
app.include_router(upload_jobs.router, prefix="/api", tags=["upload-jobs"])
app.include_router(photo_places.router, prefix="/api", tags=["photo-places"])
app.include_router(public_links.router, prefix="/api", tags=["public-links"])
app.include_router(search.router, prefix="/api", tags=["search"])
# Logische Dokumente (Dateien-Tab, feature/document-management): GET /api/documents/{uuid}… -
# bewusst nach dem Router der Dokument-Engine, damit feste Pfade wie /documents/exports vorgehen.
app.include_router(managed_documents.router, prefix="/api", tags=["managed-documents"])
app.include_router(share_links.router, prefix="/api", tags=["share-links"])
app.include_router(public_share.router, prefix="/api", tags=["public-share"])
app.include_router(public_submission_access.router, prefix="/api", tags=["public-submission-access"])
app.include_router(public_event_rsvp.router, prefix="/api", tags=["public-event-rsvp"])
app.include_router(public_catalog.router, prefix="/api", tags=["public-catalog"])
app.include_router(calendar_feeds.router, prefix="/api", tags=["calendar-feeds"])
app.include_router(caldav_connections.router, prefix="/api", tags=["caldav"])
app.include_router(caldav.router, prefix="/api", tags=["caldav"])
app.include_router(storage.router, prefix="/api", tags=["storage"])
app.include_router(finance.router, prefix="/api", tags=["finance"])
app.include_router(finance_ledger.router, prefix="/api", tags=["finance"])
app.include_router(finance_accounting.router, prefix="/api", tags=["finance"])
app.include_router(finance_journal.router, prefix="/api", tags=["finance"])
app.include_router(finance_assets.router, prefix="/api", tags=["finance"])
app.include_router(finance_receipts.router, prefix="/api", tags=["finance"])
app.include_router(finance_book.router, prefix="/api", tags=["finance"])
app.include_router(finance_reports.router, prefix="/api", tags=["finance"])
app.include_router(finance_archive.router, prefix="/api", tags=["finance"])
app.include_router(finance_transfer.router, prefix="/api", tags=["finance"])
app.include_router(finance_handover.router, prefix="/api", tags=["finance"])
app.include_router(finance_budget.router, prefix="/api", tags=["finance"])
app.include_router(finance_project_budget.router, prefix="/api", tags=["finance"])
app.include_router(finance_task_package_budget.router, prefix="/api", tags=["finance"])
app.include_router(finance_project_finances.router, prefix="/api", tags=["finance"])
app.include_router(finance_decision.router, prefix="/api", tags=["finance"])
app.include_router(finance_invoices.router, prefix="/api", tags=["finance"])
app.include_router(finance_invoices.me_router, prefix="/api", tags=["finance"])
app.include_router(finance_payment_orders.router, prefix="/api", tags=["finance"])
app.include_router(finance_supplier_invoices.router, prefix="/api", tags=["finance"])
app.include_router(business_partners.router, prefix="/api", tags=["partners"])
app.include_router(finance_payers.router, prefix="/api", tags=["finance"])
app.include_router(projects.router, prefix="/api", tags=["projects"])
app.include_router(time_tracking.router, prefix="/api", tags=["time"])
app.include_router(approvals.router, prefix="/api", tags=["approvals"])
from app.services import approval_kinds  # noqa: E402,F401 - Arten der Anfragen (1.20 K12)
app.include_router(expenses.router, prefix="/api", tags=["expenses"])
app.include_router(public_expense_link.router, prefix="/api", tags=["public"])
app.include_router(project_billing.router, prefix="/api", tags=["billing"])
app.include_router(finance_dues.router, prefix="/api", tags=["finance"])
app.include_router(finance_bank.router, prefix="/api", tags=["finance"])
app.include_router(fines.router, prefix="/api", tags=["fines"])
app.include_router(todo_fines.router, prefix="/api", tags=["todo-fines"])
app.include_router(statistics.router, prefix="/api", tags=["statistics"])
app.include_router(finance_charts.router, prefix="/api", tags=["statistics"])
app.include_router(system_status.router, prefix="/api", tags=["system-status"])
app.include_router(submission_assignments.router, prefix="/api", tags=["submission-assignments"])
app.include_router(collaboration_ws.router, tags=["collaboration"])
app.include_router(maintenance_public.router, prefix="/api", tags=["maintenance"])
app.include_router(admin_storage.router, prefix="/api/admin", tags=["admin-storage"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_maintenance.router, prefix="/api/admin", tags=["admin-maintenance"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_backups.router, prefix="/api/admin", tags=["admin-backups"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_cashflow.router, prefix="/api/admin", tags=["admin-cashflow"], dependencies=_PLATFORM_ADMIN_GUARD)
# Handaktionen 1.10 (Sammelaktionen, Notizen, Fehlergruppen, Job ausführen, Domains prüfen)
app.include_router(admin_actions.router, prefix="/api/admin", tags=["admin-actions"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_auth_security.router, prefix="/api/admin", tags=["admin-auth-security"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_analytics.router, prefix="/api/admin", tags=["admin-analytics"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_overview.router, prefix="/api/admin", tags=["admin-overview"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(admin_console.router, prefix="/api/admin", tags=["admin-console"], dependencies=_PLATFORM_ADMIN_GUARD)
# Vier-Augen-Anträge (1.20, RBAC Phase 1 RB3)
app.include_router(admin_approvals.router, prefix="/api/admin", tags=["admin-approvals"], dependencies=_PLATFORM_ADMIN_GUARD)
app.include_router(auth_security.router, prefix="/api", tags=["auth-security"])
