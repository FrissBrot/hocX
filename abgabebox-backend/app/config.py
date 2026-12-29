import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _load_file_secrets() -> None:
    """Resolve Docker-style VAR_FILE inputs without exposing values in Config.Env."""
    for variable in (
        "ABGABEBOX_DATABASE_URL",
        "FRIENDLY_CAPTCHA_API_KEY",
        "ABGABEBOX_CAPTCHA_SESSION_SECRET",
        "STORAGE_CREDENTIALS_KEY", "STORAGE_CREDENTIALS_KEY_PREVIOUS",
    ):
        file_variable = f"{variable}_FILE"
        if variable not in os.environ and (path := os.environ.get(file_variable)):
            os.environ[variable] = Path(path).read_text(encoding="utf-8").rstrip("\r\n")


_load_file_secrets()


class Settings(BaseSettings):
    """Eigenstaendige Settings fuer den oeffentlichen abgabebox-backend-Service.

    Verbindet sich mit derselben Postgres-Instanz wie das Haupt-hocX, aber ueber die
    restricted Rolle 'hocx_abgabebox' (siehe backend/alembic/versions/0020_abgabebox.py) -
    NICHT ueber die normale DATABASE_URL des Haupt-Backends.
    """

    app_name: str = "hocX Abgabebox API"
    database_url: str = Field(
        default="postgresql+psycopg://hocx_abgabebox:hocx_abgabebox@db:5432/hocx",
        validation_alias="ABGABEBOX_DATABASE_URL",
    )
    storage_root: str = Field(default="/app/storage", validation_alias="ABGABEBOX_STORAGE_ROOT")
    # Entschlüsselt die (eingeschränkten) Zugangsdaten des aktiven Speicherprofils - derselbe
    # Wert wie im Backend (STORAGE_CREDENTIALS_KEY), siehe objstore_client.py.
    storage_credentials_key: str = Field(default="", validation_alias="STORAGE_CREDENTIALS_KEY")
    # Übergangsschlüssel einer Rotation (Register F-05): bisheriger Wert, solange umgeschlüsselt wird
    storage_credentials_key_previous: str = Field(default="", validation_alias="STORAGE_CREDENTIALS_KEY_PREVIOUS")
    maintenance_cache_seconds: float = Field(default=2.0, validation_alias="MAINTENANCE_CACHE_SECONDS")
    friendly_captcha_sitekey: str = Field(default="", validation_alias="FRIENDLY_CAPTCHA_SITEKEY")
    friendly_captcha_api_key: str = Field(default="", validation_alias="FRIENDLY_CAPTCHA_API_KEY")
    friendly_captcha_verify_url: str = Field(
        default="https://api.friendlycaptcha.com/api/v1/siteverify",
        validation_alias="FRIENDLY_CAPTCHA_VERIFY_URL",
    )
    # Signs the short-lived session token issued after a successful FriendlyCaptcha solve (see
    # captcha.py's mint_captcha_session_token) so a visitor only has to pass the actual bot-check
    # once per page visit instead of once per upload - a FriendlyCaptcha solution is single-use
    # against their siteverify endpoint (a second verify of the same solution fails), so this
    # token is what actually stays valid for repeat uploads, not the raw solution itself. Empty
    # default fails closed, same as friendly_captcha_api_key/sitekey above.
    captcha_session_secret: str = Field(default="", validation_alias="ABGABEBOX_CAPTCHA_SESSION_SECRET")
    # Datenschutzhinweise, wenn der Verein keinen eigenen Link gesetzt hat (Datenschutz-Audit E2)
    default_privacy_url: str = Field(default="", validation_alias="ABGABEBOX_DEFAULT_PRIVACY_URL")
    captcha_session_ttl_minutes: int = Field(default=120, validation_alias="ABGABEBOX_CAPTCHA_SESSION_TTL_MINUTES")
    cors_allow_origin: str = Field(default="https://abgabe.example.com", validation_alias="ABGABEBOX_CORS_ORIGIN")
    # Zentrale Prüfseite (wie DOCUMENT_VERIFY_BASE_URL im Backend). Leer = <ABGABEBOX_CORS_ORIGIN>/verify.
    document_verify_base_url: str = Field(default="", validation_alias="DOCUMENT_VERIFY_BASE_URL")
    clamav_host: str = Field(default="clamav", validation_alias="CLAMAV_HOST")
    clamav_port: int = Field(default=3310, validation_alias="CLAMAV_PORT")
    # Absolute ceiling on disk space (quarantine + accepted files combined) any single tenant's
    # abgabebox may consume, regardless of plan/packages - defense-in-depth for this public,
    # unauthenticated channel. The actual per-tenant limit enforced in routes/public.py is
    # min(this value, Tenant.storage_quota_bytes) (security fix, 2026-09-24: the tenant's real
    # plan+package quota used to not be checked here at all, only this global constant). Usage
    # itself is computed by walking the tenant's storage directory (tenant_storage_bytes), not a
    # DB-side SUM(file_size_bytes) - see that function's docstring.
    tenant_storage_quota_mb: int = Field(default=2048, validation_alias="ABGABEBOX_TENANT_STORAGE_QUOTA_MB")
    # A normal upload clears quarantine (scan + move-or-reject) within seconds - anything still
    # there after this long is debris from a crashed/interrupted request, never a real in-flight
    # upload. See storage.cleanup_stale_quarantine_files for why this is age-only, no DB check.
    quarantine_max_age_minutes: int = Field(default=60, validation_alias="ABGABEBOX_QUARANTINE_MAX_AGE_MINUTES")
    quarantine_cleanup_interval_minutes: int = Field(
        default=30, validation_alias="ABGABEBOX_QUARANTINE_CLEANUP_INTERVAL_MINUTES"
    )
    # Absolute, tenant-config-independent ceiling on how many files a single multipart upload
    # request may contain (audit finding, 2026-08-27). assignment.max_files_per_element is a
    # per-tenant/per-assignment setting that may legitimately be None ("unbegrenzt") - without a
    # separate hard cap, "unbegrenzt" also meant "no application-level limit on this request",
    # leaving only Starlette's own default (1000 files/request) standing between one request and
    # a sequential, per-file ClamAV scan (each up to a 30s socket timeout, see scanner.py) of up
    # to 1000 files. Enforced in routes/public.py's upload() before any file is read or scanned,
    # regardless of what max_files_per_element says.
    max_files_per_upload_request: int = Field(default=50, ge=1, le=50, validation_alias="ABGABEBOX_MAX_FILES_PER_UPLOAD_REQUEST")
    # Gleichzeitig verarbeitete Uploads je uvicorn-Worker (Concurrency-Audit CONC-007; seit 1.10 nur
    # die Verarbeitung nach dem Empfang, routes/public.py::upload). Seit 1.10 liegt
    # ein Upload Datei für Datei auf der Platte (/tmp-Volume); im Speicher höchstens ein Bild (bis
    # 100 MB) für Metadaten/GPS. 2 je Worker passen in das 1-GiB-Budget des Containers. Weitere
    # Uploads warten bis upload_slot_wait_seconds auf einen freien Platz, statt sofort 503 zu bekommen.
    upload_concurrency: int = Field(default=2, ge=1, le=8, validation_alias="ABGABEBOX_UPLOAD_CONCURRENCY")
    upload_slot_wait_seconds: float = Field(default=120.0, ge=0, le=600, validation_alias="ABGABEBOX_UPLOAD_SLOT_WAIT_SECONDS")
    # Abgabebox-Schutz (Security-Review 1.10): wartende oder laufende Uploads je Absender (IPv4 bzw.
    # IPv6-/64) über alle Worker; Gesamtfrist eines Uploads und Mindestrate nach einer Minute Anlauf
    # (32 KiB/s), sonst 408 - ein tröpfelnder Client hält keinen Platz und keine Platzreserve fest.
    # Standard 4: im Lager-WLAN laden viele Kinder hinter einer Adresse hoch (Entscheid 1.10)
    upload_slots_per_source: int = Field(default=4, ge=1, le=64, validation_alias="ABGABEBOX_UPLOAD_SLOTS_PER_SOURCE")
    # Gleichzeitige Empfänge je Abgabe-Link und plattformweit (Empfang belegt keinen der knappen
    # Verarbeitungsplätze mehr, nur Platzreserve auf der Platte)
    upload_slots_per_link: int = Field(default=8, ge=1, le=256, validation_alias="ABGABEBOX_UPLOAD_SLOTS_PER_LINK")
    upload_max_receiving: int = Field(default=32, ge=1, le=1024, validation_alias="ABGABEBOX_UPLOAD_MAX_RECEIVING")
    upload_max_seconds: float = Field(default=3600.0, ge=60, le=4 * 3600, validation_alias="ABGABEBOX_UPLOAD_MAX_SECONDS")
    upload_min_bytes_per_second: int = Field(default=32768, ge=0, le=10 * 1024**2, validation_alias="ABGABEBOX_UPLOAD_MIN_BYTES_PER_SECOND")
    # Betriebsschalter wie im Backend (VIDEO_UPLOADS_ENABLED, 1.8/1.10): aus = keine Videos (.mp4/.m4v/.mov)
    video_uploads_enabled: bool = Field(default=True, validation_alias="VIDEO_UPLOADS_ENABLED")
    # So lange wartet ein Upload auf den plattformweiten Slot für grosse Virenprüfungen (Videos über
    # 100 MB, scanner.scan_large_file); danach bleibt das Video in der Quarantäne (pending) und der
    # Nachscan des Backends (abgabebox_rescan) prüft es später.
    large_scan_wait_seconds: float = Field(default=60.0, ge=0, le=600, validation_alias="ABGABEBOX_LARGE_SCAN_WAIT_SECONDS")
    # Distinguishes genuine local dev/test stacks (where running without a FriendlyCaptcha
    # account is a deliberate, accepted choice - see captcha.py's captcha_enabled()) from a real
    # deployment (audit finding, 2026-08-27: production must fail CLOSED - reject uploads -
    # when captcha can't be verified, never fail open). No such flag existed anywhere in this
    # service before this fix (checked main.py's existing startup checks and this file - neither
    # had one), so this is new. Deliberately fails safe: unset/unrecognized values are treated as
    # production-like, not dev-like - an operator must opt IN to the permissive behavior by
    # explicitly setting one of the values in _DEV_LIKE_ENVIRONMENTS below, rather than an
    # operator who simply forgot to set this ending up with silently-disabled captcha in prod.
    environment: str = Field(default="production", validation_alias="ABGABEBOX_ENVIRONMENT")
    # Proxys, deren X-Forwarded-For ausgewertet wird (Traefik im Compose-Netz), wie im Backend;
    # app/client_source.py (Grenze des Seitenvergleichs je Besucher)
    trusted_proxy_cidrs: str = Field(
        default="10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8,::1/128,fc00::/7", validation_alias="TRUSTED_PROXY_CIDRS"
    )
    # Enger (M16/E-03): Namen der Proxys im Compose-Netz (Release: traefik); leer = Netzbereiche oben
    trusted_proxy_hosts: str = Field(default="", validation_alias="TRUSTED_PROXY_HOSTS")

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def central_verify_url(self) -> str:
        return (self.document_verify_base_url or f"{self.cors_allow_origin.rstrip('/')}/verify").rstrip("/")


settings = Settings()

# See Settings.environment's docstring above for the fail-safe-by-default rationale. Local dev
# (docker-compose.dev.yml) and the test stack (docker-compose.tests.yml) need to set
# ABGABEBOX_ENVIRONMENT to one of these to keep today's "no FriendlyCaptcha account needed
# locally" behavior - otherwise they now fail closed like production, since unset defaults to
# production-like.
# Alles andere - auch der Alias 'prod', den aeltere Prod-Hosts ueber HOCX_ENVIRONMENT
# weiterreichen (Audit MAIN-OPS-001) - gilt als Produktion.
_DEV_LIKE_ENVIRONMENTS = {"development", "dev", "test", "testing", "local"}


def is_dev_or_test_environment() -> bool:
    return settings.environment.strip().lower() in _DEV_LIKE_ENVIRONMENTS
