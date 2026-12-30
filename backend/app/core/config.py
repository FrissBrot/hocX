import os
import secrets
import sys
from pathlib import Path
from typing import Literal

from pydantic import Field, PrivateAttr
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_DEFAULTS = {
    "hocx-local-dev-secret",
    "hocx-local-dev-admin-secret",
    "change-me-to-a-random-32-plus-char-value",
    "change-me-to-a-different-random-32-plus-char-value",
    "changeme",
    "secret",
    "",
}


def _load_file_secrets() -> None:
    """Resolve Docker-style VAR_FILE inputs without exposing values in Config.Env."""
    for variable in (
        "DATABASE_URL", "APP_DATABASE_URL", "PLATFORM_ADMIN_DATABASE_URL", "AUTH_SECRET", "AUTH_SECRET_PREVIOUS", "ADMIN_AUTH_SECRET", "INITIAL_ADMIN_PASSWORD",
        "STORAGE_CREDENTIALS_KEY", "STORAGE_CREDENTIALS_KEY_PREVIOUS", "LOCAL_S3_SECRET_KEY", "LOCAL_S3_ABGABEBOX_SECRET_KEY", "LOCAL_S3_PHOTO_WORKER_SECRET_KEY", "REDIS_PASSWORD",
        "EXPORT_ENCRYPTION_KEY", "EXPORT_ENCRYPTION_KEY_PREVIOUS", "ADMIN_GATE_SECRET", "GEO_DATABASE_URL",
        # Offsite-Kopie der Siegel (1.20, TM-06): Zugang zum Ziel und Signaturschlüssel, nur job-worker
        "LOG_OFFSITE_SECRET_KEY", "LOG_SIGNING_KEY",
        # Datei-Import aus der Cloud (services/cloud_import, Plan 2026-11-21 §12.1)
        "CLOUD_IMPORT_TOKEN_KEY", "CLOUD_IMPORT_TOKEN_KEY_PREVIOUS", "CLOUD_IMPORT_MS_CLIENT_SECRET",
        "CLOUD_IMPORT_GOOGLE_CLIENT_SECRET",
        "CLOUD_IMPORT_DROPBOX_APP_SECRET",
        # Externe Quellen (services/connections, 1.7): gespeicherte eCamp-Zugänge
        "CONNECTIONS_SECRET_KEY", "CONNECTIONS_SECRET_KEY_PREVIOUS",
        # Getrennt von ADMIN_AUTH_SECRET (Security-Audit 2026-11-28, M5/F-03): Datenschlüssel für
        # secret_crypto, Schlüssel der Kamera-Kürzel und Übergangswert einer Admin-Secret-Rotation
        "DATA_ENCRYPTION_KEY", "DATA_ENCRYPTION_KEY_PREVIOUS", "CAMERA_SERIAL_KEY", "ADMIN_AUTH_SECRET_PREVIOUS",
        # Signierte Client-Adresse aus dem SSR des Frontends (1.13, app/core/client_ip.py)
        "CLIENT_IP_SIGNING_SECRET",
        # KI-Assistent (1.16, app/assistant): Schlüssel des europäischen Anbieters, nur im Backend
        "ASSISTANT_API_KEY",
    ):
        file_variable = f"{variable}_FILE"
        if variable not in os.environ and (path := os.environ.get(file_variable)):
            os.environ[variable] = Path(path).read_text(encoding="utf-8").rstrip("\r\n")


_load_file_secrets()


# Werte von HOCX_ENVIRONMENT, die als Produktion gelten (kanonisch: 'production').
PRODUCTION_ENVIRONMENT_NAMES = frozenset({"production", "prod"})

# Prozessarten ohne Anmelde-/Admin-Sitzungen (HOCX_PROCESS_KIND). Sie bekommen AUTH_SECRET und
# ADMIN_AUTH_SECRET nicht (Least Privilege: der document-worker verarbeitet nicht
# vertrauenswürdige Dateien) und erhalten stattdessen zufällige Werte je Prozess - damit lässt
# sich nichts signieren, was das Backend anerkennt, und ein versehentliches Entschlüsseln mit
# secret_crypto schlägt sichtbar fehl.
# storage-worker (Security-Audit 2026-11-28, F-02): spricht frei konfigurierbare S3-Endpunkte an;
# seine Module nutzen weder Sitzungen noch secret_crypto - Zugangsdaten der Storage-Profile
# verschlüsselt STORAGE_CREDENTIALS_KEY (objstore_client), nicht ADMIN_AUTH_SECRET.
# migrate (Security-Audit 2026-11-28, M1): der kurzlebige Migrationsdienst braucht die Owner-URL und
# die Rollenpasswörter, aber weder Sitzungen noch ADMIN_AUTH_SECRET (keine Migration verschlüsselt
# damit; Storage-Profile in 0168 verschlüsselt STORAGE_CREDENTIALS_KEY).
# claude-connector (1.8): Connector-Dienst für Claude, liest Vereinsdaten nur über eigene Tokens -
# signiert keine Sessions und braucht kein secret_crypto.
# job-worker, backup-worker (1.9.1, M5/F-03): secret_crypto nutzt DATA_ENCRYPTION_KEY statt
# ADMIN_AUTH_SECRET, die Kamera-Kürzel CAMERA_SERIAL_KEY - ADMIN_AUTH_SECRET signiert nur noch
# Admin-Sitzungen und gehört allein ins Backend.
# parser-worker (1.14, C-06): dekodiert nicht vertrauenswürdige Dateien, ohne Netz, DB und Secrets.
SECRETLESS_PROCESS_KINDS = frozenset({"document-worker", "storage-worker", "media-worker", "claude-connector", "migrate", "job-worker", "backup-worker", "parser-worker"})
# Prozesse ohne Anmeldesitzungen, die aber ADMIN_AUTH_SECRET bräuchten: seit 1.9.1 keine mehr
# (job-worker und backup-worker sind jetzt SECRETLESS, siehe oben). Mechanismus bleibt für Neues.
SESSIONLESS_PROCESS_KINDS: frozenset[str] = frozenset()
# Prozessarten ohne ADMIN_AUTH_SECRET, die trotzdem gespeicherte Geheimnisse ent- und verschlüsseln
# (secret_crypto: SMTP-Passwort, ntfy-Token, Export-Passwörter, TOTP bei der
# Mandanten-Wiederherstellung) bzw. Kamera-Kürzel rechnen: sie behalten DATA_ENCRYPTION_KEY[_PREVIOUS]
# und CAMERA_SERIAL_KEY. migrate nur für die Umschlüsselung (secret_rotation_cli rekey-data).
DATA_KEY_PROCESS_KINDS = frozenset({"job-worker", "backup-worker", "migrate"})
# Worker, die über app/core/db.py als eingeschränkte Rolle hocx_app arbeiten und deren Prozessart
# nur der jeweilige Dienst setzt: in Produktion ist APP_DATABASE_URL für sie Pflicht (Security-Audit
# 2026-11-28, A-02 - sonst fiele db.py still auf die Owner-URL zurück und die Row-Level-Security
# wäre wirkungslos). Nicht dabei: «backend» (dieselbe Prozessart haben admin_cli, maintenance_cli
# und ausserhalb des Release-Stacks alembic, die ohne die Variable laufen dürfen - das Backend prüft
# beim Start in app/core/db_role_guard.py), «migrate» (Migrationsdienst, nur Owner-URL) und
# «backup-worker» (braucht die Owner-Rolle für Dump und Restore).
APP_ROLE_WORKER_KINDS = frozenset({"storage-worker", "document-worker", "job-worker", "media-worker", "claude-connector"})


class Settings(BaseSettings):
    app_name: str = "hocX API"
    # docker-compose.yml/docker-compose.release.yml set HOCX_ENVIRONMENT (matching the
    # HOCX_* naming every other operator-facing variable uses, see scripts/lib/env.sh's
    # allowlist) - without this alias pydantic-settings looks for a bare ENVIRONMENT, which
    # nothing ever sets, so this silently stayed on the "production" default in every
    # environment including local dev. Harmless before the demo-data production guard below
    # existed; now it makes that guard fire in dev too, since INITIAL_ADMIN_EMAIL there is
    # an @hocx.local address. Mirrors abgabebox-backend/app/config.py's Settings.environment.
    environment: str = Field(default="production", validation_alias="HOCX_ENVIRONMENT")
    # Art des Prozesses (backend, document-worker, ...), siehe SECRETLESS_PROCESS_KINDS.
    process_kind: str = Field(default="backend", validation_alias="HOCX_PROCESS_KIND")
    # Admin/migration connection (superuser role) - used by alembic (see alembic/env.py). Im
    # Release-Stack hat sie nur der Einmal-Dienst migrate (und der backup-worker für Dump/Restore),
    # nie das laufende Backend (Security-Audit 2026-11-28, M1).
    database_url: str = "postgresql+psycopg://hocx:hocx@db:5432/hocx"
    # Runtime connection for the FastAPI app itself, using the least-privilege
    # 'hocx_app' role (see alembic/versions/0070_restrict_app_db_role.py) instead of the
    # superuser role above - audit finding, 2026-08-26: previously the app served every
    # request as Postgres superuser, so a SQL-injection bug or a compromised backend
    # process would have had full control over the whole Postgres server (all databases,
    # CREATE ROLE, RLS bypass, ...), not just this app's tables. Falls back to
    # database_url when unset so existing local/CI setups that only define DATABASE_URL
    # keep working unchanged.
    app_database_url: str = ""
    # Plattform-Konsole (1.20, RBAC Phase 1 RB4, A-10): eigene Login-Rolle hocx_platform_admin, eigener Pool
    # nur für /api/admin/*, admin_cli und den Start-Admin (app/core/db.py::admin_engine). Leer: wie bisher
    # APP_DATABASE_URL (Entwicklung, Tests); in der Produktion Pflicht für das Backend.
    platform_admin_database_url: str = ""
    storage_root: str = "/app/storage"
    export_root: str = "/app/storage/exports"
    upload_root: str = "/app/storage/uploads"
    thumbnail_root: str = "/app/storage-local/thumbnails"
    abgabebox_storage_root: str = "/app/abgabebox-storage"
    # Kapazität des lokalen S3 (Platte unter dem Garage-Datenpfad) für die Speicher-Übersicht im
    # Adminportal (1.11). Garage meldet sie nur über seine interne Admin-API, darum vom Betreiber
    # gesetzt; 0 = «nicht konfiguriert» (Hinweis statt Schätzung). Bei externem S3 ungenutzt.
    storage_capacity_bytes: int = Field(default=0, ge=0)
    abgabebox_base_url: str = "https://upload.example.com"
    traefik_domain: str | None = None
    traefik_abgabebox_domain: str | None = None
    # Domain des Plattform-Admin-Panels: erwarteter WebAuthn-Origin der Admin-Passkeys (SEC-021).
    traefik_admin_domain: str | None = None
    # Docs- und Website-Domain: nur, damit sie nie als Mandanten-Domain eingetragen werden können.
    traefik_docs_domain: str | None = None
    traefik_website_domain: str | None = None
    # Extra Origins for CORS (main.py) and the protocol-collaboration WebSocket
    # (collaboration_ws.py's _static_allowed_origins) beyond localhost/127.0.0.1:3000 and
    # traefik_domain - needed whenever a deployment's published port differs from the
    # container-internal port 3000 (e.g. docker-compose.e2e.yml maps the frontend to host
    # port 13000, so the browser's Origin header is "http://127.0.0.1:13000", which the
    # static 3000-only list never matched - this silently 403'd every WS handshake).
    # Comma-separated, e.g. "http://127.0.0.1:13000,https://staging.example.com".
    extra_cors_origins: str = ""
    router_prefix: str = "hocx"
    traefik_middleware_prefix: str = ""
    traefik_dynamic_config_dir: str = "/app/traefik_dynamic"
    # Host-eigene Dateien im Dateiprovider-Verzeichnis, die der Betreiber freigegeben hat (wie
    # scripts/lib/traefik_checks.sh); für die Prüfung traefik_files in /admin/system (E-06).
    traefik_host_dynamic_files: str = ""
    domain_health_check_interval_minutes: int = 30
    abgabebox_rescan_interval_minutes: int = 15
    # Shared by the three internal upload paths (protocol image, gallery upload, word
    # import) - one consolidated rescan loop instead of the three that previously existed
    # separately (word_import_rescan_interval_minutes/gallery_upload_rescan_interval_minutes,
    # with protocol images reusing the word-import setting for lack of their own). See
    # FileService.rescan_pending_internal_files / app.core.background_loops.
    upload_pipeline_rescan_interval_minutes: int = 15
    export_cleanup_interval_minutes: int = 1440
    export_retention_days: int = 30
    # Retention sweep for audit_log/system_error_log (audit finding, 2026-08-26: neither
    # table had any cleanup, both grow unbounded forever). audit_log default is
    # deliberately long (~2 years) since it's the compliance/security trail - review
    # against your own legal retention duty before relying on this default.
    log_cleanup_interval_minutes: int = 1440
    audit_log_retention_days: int = 730
    error_log_retention_days: int = 90
    # Verlauf der Job-Läufe für /admin/jobs (system_job_run, siehe job_registry.py) - der aktuelle
    # Stand pro Job in system_job_status bleibt unabhängig davon erhalten.
    job_run_retention_days: int = 30
    # Hash-Kette der Sicherheitsprotokolle (1.14, TM-06, services/log_chain_service.py): Versiegeln,
    # Prüfen (neue Abschnitte fortlaufend, alles wöchentlich), täglicher Anker an die Plattform-Owner,
    # Warnung im Systemstatus, wenn unversiegelte Einträge älter sind als die Schwelle.
    log_chain_seal_interval_minutes: int = 5
    log_chain_verify_interval_minutes: int = 15
    log_chain_full_verify_days: int = 7
    log_chain_anchor_hours: int = 24
    log_chain_unsealed_warning_minutes: int = 30
    # Laufende, signierte Kopie der Siegel ausserhalb des Servers (1.20, Register TM-06,
    # services/log_offsite_service.py): S3-kompatibles Ziel, das der Betreiber einrichtet (am besten
    # mit Object Lock bzw. Zugang ohne Löschrecht). Leer = keine Kopie (Systemstatus «nicht eingerichtet»).
    # LOG_SIGNING_KEY: Ed25519-Seed (64 Hex), erzeugt deploy.sh (env_migrate); signiert jedes Objekt.
    log_offsite_endpoint: str = ""
    log_offsite_region: str = "us-east-1"
    log_offsite_bucket: str = ""
    log_offsite_prefix: str = "hocx-log-seals"
    log_offsite_addressing_style: Literal["path", "virtual", "auto"] = "path"
    log_offsite_access_key: str = ""
    log_offsite_secret_key: str = ""
    log_signing_key: str = ""
    log_offsite_interval_minutes: int = 15
    log_offsite_compare_hours: int = 24
    # Warnung, wenn das älteste noch nicht kopierte Siegel älter ist als die Schwelle
    log_offsite_warning_minutes: int = 120
    # Wiederherstellungsziele (1.20, Register H-01, services/recovery_time_service.py): RTO für den
    # Neuaufbau (RUNBOOK «Wiederherstellungsziele», vom Betreiber festgelegt) und Takt der Notfallübung
    backup_rto_hours: float = 8
    backup_drill_interval_days: int = 365
    # Systemmonitoring (/admin/system, ntfy-Alarme). docker_api_url zeigt auf den
    # docker-socket-proxy (nur Container-Lesezugriff, eigenes internes Netz - siehe Compose);
    # leer = keine Container-Übersicht, die übrigen Prüfungen laufen trotzdem.
    docker_api_url: str | None = None
    # Schreibgeschützter Mount von /sys/fs/cgroup des Hosts (Compose): daraus liest die Prüfung
    # «Container wegen Speichermangel beendet» den OOM-Zähler je Container (cgroup v2).
    host_cgroup_root: str = "/host-cgroup"
    system_monitor_interval_seconds: int = 30
    health_event_retention_days: int = 90
    # Fristen für Job-/Ereignistabellen (app/services/retention_service.py, Datenschutz-Audit
    # PRIV-011). 0 schaltet eine Regel ab.
    upload_job_retention_days: int = 30
    submission_upload_log_retention_days: int = 90
    operations_event_retention_days: int = 730
    identity_request_retention_days: int = 365
    inactive_share_link_retention_days: int = 90
    # Löschjournal: Mindestfrist (Migration 0144 erzwingt >= 400). Wirksam ist das Maximum aus diesem
    # Wert und dem Alter des ältesten vorhandenen Sicherungspunkts (erasure_journal.retention_days).
    erasure_journal_retention_days: int = 400
    # Offboarding (Datenschutz-Audit G): Tage nach Vertragsende, bis /admin/system die Löschung des
    # Mandanten anmahnt (Exportfenster für den Verein)
    tenant_offboarding_grace_days: int = 90
    # Datenstandort der Speicherprofile (Datenschutz-Audit E3): Standort dieses Servers für das
    # lokale Profil, und optional erlaubte Standorte (z. B. "ch,eu_eea"; leer = alle)
    hocx_server_location: str = "ch"
    # Gleicher Wert wie in der Abgabebox (dort wird geprüft); hier nur für den Hinweis in
    # /admin/system, ob der EU-Endpunkt von Friendly Captcha aktiv ist (Datenschutz-Audit E2)
    friendly_captcha_verify_url: str = "https://api.friendlycaptcha.com/api/v1/siteverify"
    storage_allowed_locations: str = ""
    # Sicherheitsalarme aus dem Audit-Log (system_health_service._check_security, PRIV-022)
    security_failed_logins_warning: int = 50
    security_failed_logins_critical: int = 200
    security_failed_logins_per_account: int = 20
    security_exports_per_hour: int = 3
    # Auth-Audit 2026-11-20 (Abschnitt 12): Plattform-Anmeldungen sind selten, jede wird gemeldet.
    security_alert_admin_logins: bool = True
    # How often the cycle-snapshot loop checks whether any CycleConfig's reset boundary
    # was crossed since the last snapshot (see main.py's cycle_snapshot_loop and
    # table_snapshot_service.run_due_cycle_snapshots). Daily is enough - a cycle boundary
    # is crossed at most once a year per config, and the loop self-heals a missed day.
    cycle_snapshot_check_interval_minutes: int = 1440
    # Aufgabenpakete: Aufgaben des laufenden Zyklus anlegen/nachführen (siehe main.py's
    # task_package_rollover_loop). Täglich reicht - beim Zuweisen, bei Paket-, Listen- und
    # Terminänderungen wird zusätzlich sofort nachgeführt.
    task_package_rollover_interval_minutes: int = 1440
    # Abgabe-Pendenzen periodisch abgleichen (submission_todo_sync_loop). Termin-, Listen- und
    # Abgabeänderungen gleichen sofort ab; der Job fängt Zykluswechsel und verknüpfte Dateien.
    submission_todo_sync_interval_minutes: int = 15
    # Photo-culling Phase 3 auto-queue (main.py's photo_analysis_auto_queue_loop): how
    # often to check for unanalyzed images, and the UTC hour window it's allowed to queue
    # them in. Default 0/24 = rund um die Uhr - die Analyse läuft automatisch, es gibt keinen
    # manuellen "Analyse starten"-Button mehr; der Last-Check unten bleibt die Bremse.
    # Ein engeres Fenster ist weiterhin möglich (start > end wraps past midnight, e.g.
    # 22/5 means 22:00-05:00 UTC).
    photo_analysis_auto_queue_interval_minutes: int = 5
    photo_analysis_auto_queue_start_hour: int = 0
    photo_analysis_auto_queue_end_hour: int = 24
    # Additional safety gate independent of the time window: skip this run if the host's
    # 1-minute load average is already above cpu_count * this factor. os.getloadavg()
    # reads /proc/loadavg, which reflects the whole Docker host, not just this container -
    # exactly the shared-host signal this needs, not a container-local one.
    photo_analysis_auto_queue_max_load_factor: float = 0.7
    # Photo-culling Phase 1 backfill (main.py's photo_quality_backfill_loop): sharpness/
    # exposure scores are computed inline for protocol-image/gallery uploads, but the
    # abgabebox-backend submission-upload path runs as a separate, minimally-privileged
    # process (see sql/baseline_schema.sql's hocx_abgabebox grants) that never computes
    # them - this loop fills them in afterwards from the trusted backend instead. Cheap
    # per-image (see photo_quality.py's module docstring), so unlike Phase 3 this doesn't
    # need an off-peak time window.
    photo_quality_backfill_interval_minutes: int = 15
    # Vorschaubilder für Abgabebox-Uploads nachziehen (job-worker, CONC-014)
    thumbnail_backfill_interval_minutes: int = 5
    # Parser-Dienst (1.14, C-06, app/parser/): Unix-Socket des parser-worker. Nicht vertrauenswürdige
    # Bilder und Dokumente werden nur dort dekodiert. «inline» (im eigenen Prozess, ohne Sandbox) nur
    # für Test-Suiten - der Release-Stack setzt PARSER_MODE nie (scripts/tests/test_release_config.sh).
    parser_mode: str = Field(default="socket", validation_alias="PARSER_MODE")
    parser_socket_path: str = Field(default="/run/hocx-parser/parser.sock", validation_alias="PARSER_SOCKET_PATH")
    # Kamera-Kürzel für Altfotos nachtragen (services/camera_serial_backfill.py, Migration 0253):
    # Takt und höchstens so viele Dateien je Tick (alle Mandanten zusammen, reihum).
    camera_serial_backfill_interval_minutes: int = 2
    camera_serial_backfill_files_per_tick: int = 200
    # Auto-album sync (main.py's photo_album_sync_loop): folds newly-submitted (and newly
    # removed) abgabebox submission files into their Zyklus/Abgabe/Abgabe-Element albums -
    # same reason as the backfill above, this can't happen inline in the restricted
    # abgabebox-backend request path.
    photo_album_sync_interval_minutes: int = 15
    # Duplikate/Ähnliche vorberechnen (job-worker, FileService.refresh_similarity_results) - neue
    # Fotos erscheinen in den Tabs spätestens nach diesem Takt.
    photo_similarity_refresh_interval_minutes: float = 2
    # Mirrors the abgabebox subapp's ABGABEBOX_TENANT_STORAGE_QUOTA_MB - protocol-image
    # uploads had only a per-file limit (MAX_UPLOAD_BYTES), no per-tenant total at all
    # (audit finding, 2026-08-25), a real risk given this app's two prior disk-full
    # outages. Same 2 GB default.
    protocol_image_storage_quota_mb: int = 2048
    auth_secret: str = "hocx-local-dev-secret"
    auth_session_cookie: str = "hocx_session"
    auth_session_ttl_hours: int = 72
    auth_secure_cookies: bool = True
    # Schlüsselrotation der Sessions (SEC-AUTH-011): der bisherige AUTH_SECRET. Tokens und
    # Geräte-Cookies, die damit signiert sind, gelten bis zu ihrem Ablauf weiter; neue werden nur
    # mit AUTH_SECRET signiert. Leer = keine Rotation im Gang.
    auth_secret_previous: str = ""
    # Übergang auf den Cookie-Namen mit __Host- (SEC-AUTH-018): bis wann der bisherige Name noch
    # gelesen wird (ISO-Datum). Leer = Prozessstart + auth_session_ttl_hours (≈ Deploy + 72 h).
    auth_legacy_cookie_until: str = ""

    # --- Login-Härtung (Auth-Audit 2026-11-20, docs: RUNBOOK «Anmeldeschutz») ----------------
    # Body-Limit für /api/auth/* und /api/admin/auth/* (SEC-AUTH-002); Rest: max_request_body_bytes.
    auth_max_request_body_bytes: int = 16 * 1024
    auth_passkey_max_request_body_bytes: int = 64 * 1024
    # Session-Register (SEC-AUTH-011): Inaktivität und absolute Lebensdauer einer Session;
    # last_seen_at wird höchstens alle auth_session_touch_seconds geschrieben.
    auth_session_idle_minutes: int = 8 * 60
    auth_session_absolute_hours: int = 14 * 24
    auth_session_touch_seconds: int = 300
    # Bekannte Geräte (SEC-AUTH-006): signiertes Cookie nach erfolgreicher Anmeldung.
    auth_device_cookie: str = "hocx_device"
    auth_device_ttl_days: int = 90
    # Schichten des Anmeldeschutzes (Audit Abschnitt 6.3). Fenster 15 min, sofern nicht anders genannt.
    auth_ip_failures_soft: int = 20          # L1 IP exakt: ab hier Prüfung für unbekannte Geräte
    auth_ip_failures_hard: int = 60          # L1: ab hier 429 für unbekannte Geräte dieser IP
    auth_net_failures_soft: int = 60         # L2 /24 bzw. /64 (15 min)
    auth_net_failures_hard_hour: int = 300   # L2 je Stunde: 429 für unbekannte Geräte
    auth_wide_failures_alert_hour: int = 1000  # L3 IPv6 /48 je Stunde: nur Alarm
    auth_account_ip_failures: int = 10       # L4 Konto + IP: 429 für diese Quelle
    auth_account_failures_challenge: int = 30   # L5 Konto: unbekannte Geräte zusätzlich prüfen
    auth_account_failures_known_only: int = 100  # L5 Konto: nur noch bekannte Geräte
    auth_totp_account_limit: int = 10        # L6 TOTP je Konto (atomar)
    auth_totp_drip_seconds: int = 60         # danach ein Versuch je Minute
    auth_passkey_account_limit: int = 30     # L6 Passkey je Konto
    auth_global_attack_min: int = 100        # L7 Angriffsmodus: mindestens so viele Fehlversuche
    auth_global_attack_factor: float = 5.0   # ... und so viel mal die gewohnte Rate
    auth_tenant_accounts_alert: int = 20     # L8 verschiedene Konten eines Mandanten mit Fehlversuchen
    # Versuche je Quelle (unabhängig vom Ergebnis), GCRA in der App - gilt auch auf Mandanten-Domains.
    auth_ip_attempts_per_minute: int = 30
    auth_ip_attempts_burst: int = 15
    auth_net_attempts_per_minute: int = 120
    auth_net_attempts_burst: int = 60
    # IPv6: L2 zählt je /48 (mit Faktor auf die Grenzen), Versuchsrate zusätzlich je /32
    auth_net6_factor: int = 4
    auth_wide_attempts_per_minute: int = 600
    auth_wide_attempts_burst: int = 300
    # Optional eigenes Redis nur für Zähler (z. B. mit maxmemory-policy volatile-lru): unter einem
    # Angriff werden dort Zähler verdrängt statt dass das Haupt-Redis (Tickets, noeviction) volläuft.
    # Leer = Haupt-Redis (REDIS_URL).
    ratelimit_redis_url: str = ""
    # Temporäre IP-Sperre (Stufe 4): nach so vielen Prüfstufen in 24 h, Dauer je Wiederholung.
    auth_block_strikes: int = 3
    auth_block_minutes: str = "60,360,1440"
    # Risk Engine (Abschnitt 7): "enforce" setzt Massnahmen durch, "monitor" protokolliert nur.
    auth_risk_mode: str = "enforce"
    auth_risk_moderate: int = 30
    auth_risk_high: int = 60
    auth_risk_critical: int = 80
    auth_critical_deny_minutes: int = 30
    # Bestätigungscode per E-Mail für Konten ohne zweiten Faktor (moderates/hohes Risiko)
    auth_email_code_ttl_minutes: int = 10
    # Notbetrieb ohne Redis (Abschnitt 11): lokale Grenze je Worker
    auth_emergency_ip_per_minute: int = 5
    auth_emergency_account_per_minute: int = 20
    # Step-up (SEC-AUTH-010): Höchstalter der letzten starken Anmeldung
    auth_step_up_mfa_minutes: int = 10
    auth_step_up_admin_minutes: int = 15
    # 1.13 (Bedrohungsmodell TM-02/TM-03): Faktor-Bestätigung im Vorgang gilt so viele Sekunden
    # (einmalig, an Methode/Pfad/Body gebunden, app/auth_security/action_confirm.py)
    auth_action_confirm_ttl_seconds: int = 120
    # Neue Login-Adresse eines Kontos ohne zweiten Faktor wird erst nach dieser Haltefrist wirksam
    auth_email_change_hold_hours: int = 24
    # Nach «Passwort vergessen» ohne zweiten Faktor: Sperrfrist für sensible Aktionen (0 = aus)
    auth_reset_cooldown_hours: int = 48
    # Übergangsfrist der Passkey-Pflicht für bestehende Konten (app/core/passkey_policy.py)
    auth_passkey_grace_days: int = 3
    # Neuer Faktor aus neuer Sitzung/unbekanntem Gerät (Konto hatte schon einen): so lange keine
    # anderen Faktoren entfernen, keine Login-Adresse ändern (1.13, TM-14; 0 = aus)
    auth_new_factor_cooldown_hours: int = 24
    # Sicherheitsereignisse (auth_event): Aufbewahrung
    auth_event_retention_days: int = 90
    # Vorfälle des Anmeldeschutzes samt Notizen (1.6, Migration 0282): ab letzter Aktivität
    security_incident_retention_days: int = 365
    # Änderungsverlauf der Protokolle (Collaboration 1.7, Migration 0284): wer/wann/welcher Block
    protocol_change_log_retention_days: int = 365
    # Als «Datenschutzverletzung» gekennzeichnete Vorfälle (0334): DSV Art. 15 Abs. 4 verlangt
    # mindestens zwei Jahre; kleinere Werte hebt incidents.privacy_breach_retention_days auf 730 an.
    security_incident_privacy_breach_retention_days: int = 730
    # Alarmregeln (Abschnitt 10.3)
    auth_alert_stuffing_min: int = 100
    auth_alert_stuffing_networks: int = 20
    auth_alert_spraying_accounts: int = 10
    auth_alert_account_failures: int = 30
    auth_alert_account_networks: int = 3
    auth_alert_admin_mfa_failures: int = 3
    auth_alert_blocks_per_hour: int = 10
    auth_alert_cross_tenant: int = 3
    auth_alert_redis_memory_ratio: float = 0.7
    # Container-Speicher (Systemstatus/ntfy, 1.10.2): Anteil des mem_limit ohne Page-Cache, ab dem
    # «Speicher fast voll» warnt bzw. kritisch meldet - vor dem cgroup-OOM-Kill (Prod-Vorfall 2.12.2026)
    container_memory_warning_ratio: float = Field(default=0.85, ge=0.5, le=0.99, validation_alias="CONTAINER_MEMORY_WARNING_RATIO")
    container_memory_critical_ratio: float = Field(default=0.95, ge=0.5, le=1.0, validation_alias="CONTAINER_MEMORY_CRITICAL_RATIO")
    # Erkennung nach der Anmeldung (1.9.1, Audit D-01/D-05): abgelehnte Zugriffe (403/404) eines
    # angemeldeten Kontos in 10 min bzw. fehlgeschlagene Step-up-Bestätigungen eines Kontos in 15 min
    auth_alert_authz_denials: int = 30
    # D-01 (1.17): verschiedene erfolglos angefragte Objekte (403/404) eines angemeldeten Kontos in
    # 10 min - systematisches Durchprobieren von IDs (Enumeration), unabhängig von der reinen Anzahl
    auth_alert_enum_distinct: int = 20
    auth_alert_stepup_failures: int = 5
    # Plattform-Admin ohne Passkey (1.9.1, Audit B-02): so lange nach Anlage bzw. Freigabe darf das
    # Konto den ersten Passkey im Login selbst einrichten; danach nur nach neuer Freigabe (admin_cli)
    admin_passkey_setup_hours: int = 72
    # Alarmkanal (1.9.1, Audit D-02): Lebenszeichen per ntfy, wenn so viele Tage nichts gesendet
    # wurde (0 = aus); Warnung, wenn ein Status-Token gesetzt ist, aber so lange nicht abgefragt wurde
    alert_heartbeat_days: int = 7
    alert_status_poll_max_minutes: int = 15
    # Prüfung neuer Passwörter auf bekannte Leaks (SEC-AUTH-015, app/core/password_leak.py):
    # "on" = HIBP-Range-API (k-Anonymität, nur 5 Hex-Zeichen des SHA-1 gehen raus), Rückfall auf die
    # lokale Liste; "local-only" = nur die lokale Liste im Image; "off" = keine Leak-Prüfung.
    password_leak_check: str = "on"
    # Ab so vielen Vorkommen in HIBP gilt ein Passwort als geleakt (lokale Liste: immer Treffer).
    password_leak_min_count: int = 1
    password_leak_timeout_seconds: float = 2.0
    # Höchstens so viele Abfragen an HIBP je Minute (alle Prozesse); darüber lokale Liste.
    password_leak_fetch_per_minute: int = 600
    # Leak-Prüfung bestehender Passwörter beim Login (1.5.2, app/auth_security/breach.py): der
    # Nachtjob password_breach_recheck markiert Konten, deren letzte Prüfung älter ist, damit die
    # nächste Anmeldung ohne Präfix-Cache prüft.
    password_breach_recheck_days: int = 30
    # Länder-Geolocation als Risikosignal (app/core/geoip.py): DB-IP «IP to Country Lite» (CC BY 4.0),
    # lokal als MMDB, vom Job geoip_update (job-worker) monatlich geladen. Fehlt die Datei, entfällt
    # das Signal still. GEOIP_AUTO_UPDATE=false: kein Download (Datei bei Bedarf selbst ablegen).
    geoip_db_path: str = "/var/lib/hocx/geoip/dbip-country-lite.mmdb"
    # Optional (1.12.1): Netzbetreiber (ASN) als MMDB, z. B. DB-IP «IP to ASN Lite» oder GeoLite2-ASN,
    # vom Betreiber abgelegt (kein automatischer Download). Fehlt die Datei, vergleicht die
    # Sitzungsüberwachung nur das Land.
    geoip_asn_db_path: str = "/var/lib/hocx/geoip/dbip-asn-lite.mmdb"
    # Sitzungsnutzung überwachen (1.12.1, Cookie-Diebstahl): wird eine Sitzung plötzlich aus einem
    # anderen Land bzw. Netz (ASN) genutzt als bei Anmeldung/letzter Bestätigung, entsteht das
    # Sicherheitsereignis session.location_changed. step_up: zusätzlich erneute Bestätigung
    # verlangen; monitor: nur Ereignis; off: aus. Vergleich: asn (mit ASN-Datei, sonst Land) oder country.
    auth_session_location_check: Literal["off", "monitor", "step_up"] = "step_up"
    auth_session_location_compare: Literal["asn", "country"] = "asn"
    # Gerätegebundene Sitzungen (DBSC, 1.14, TM-17, app/auth_security/dbsc.py): off = nichts anbieten;
    # monitor = registrieren, erneuern und messen, nie abmelden; enforce = eine gebundene Sitzung gilt nur
    # mit gültigem Kurzzeit-Cookie derselben Sitzung. Lebensdauer des Kurzzeit-Cookies in Sekunden.
    auth_dbsc: Literal["off", "monitor", "enforce"] = "monitor"
    auth_dbsc_cookie_seconds: int = Field(default=600, ge=60, le=3600)
    # Messphase M15 (app/core/rls_unscoped_monitor.py): Abfragen ohne Mandanten-/Systemkontext zählen.
    rls_unscoped_monitor: bool = True
    # Organisation löschen (1.13, TM-05): Frist zwischen Vormerkung und endgültiger Löschung durch
    # den Job tenant_deletion_purge (services/tenant_deletion_service.py). Mindestens 1 Tag.
    tenant_deletion_grace_days: int = Field(default=7, ge=1)
    geoip_auto_update: bool = True
    # Mailversand (1.15, notifications/email_transport.py): Antwortadresse aller hocX-Mails statt der
    # noreply-Absenderadresse. Leer = WEBSITE_CONTACT_EMAIL (Kontaktadresse des Betreibers); beide
    # leer = ohne Reply-To. Nur eine syntaktisch geprüfte Adresse wird gesetzt (reply_to_address).
    email_reply_to: str | None = None
    website_contact_email: str | None = None
    # Prüfung «Mail-Domain» (1.15, services/mail_domain_check.py, RUNBOOK 40): öffentliche DNS-Einträge
    # der Absender-Domain. Leer = Domain der Absenderadresse aus /admin/notifications. DKIM-Selektor des
    # Versanddienstes (leer = DKIM nicht prüfen) und optional ein Pflicht-include im SPF-Eintrag.
    mail_domain_check_domain: str | None = None
    mail_dkim_selector: str | None = None
    mail_spf_include: str | None = None
    # Foto-Standorte (app/services/geo_places.py): Ortsdaten aus GeoNames (CC BY 4.0) und swisstopo
    # swissNAMES3D, vom Job geo_places_update (job-worker) monatlich in Postgres geladen. Nur dieser
    # Job lädt herunter, nie mit Koordinaten von Fotos. GEO_PLACES_AUTO_UPDATE=false: kein Download
    # (Import dann mit scripts/import_geo_places.py aus lokalen Dateien).
    geo_places_auto_update: bool = True
    # Länderdateien mit Gipfeln, Hütten, Seen und Weilern (Kürzel GeoNames); weltweit sonst cities500.
    geo_places_countries: str = "CH,LI,AT,DE,FR,IT"
    geo_places_max_age_days: int = 30
    # Eigene DB-Rolle hocx_geo nur für den Import (Migration 0260, GEO_DATABASE_URL[_FILE] im
    # job-worker). Leer: ausserhalb der Produktion die Owner-URL (DATABASE_URL), in der Produktion
    # bricht der job-worker ab, solange der automatische Import an ist.
    geo_database_url: str = ""

    admin_auth_secret: str = "hocx-local-dev-admin-secret"
    # Plattform-Admin-Rollen (1.20, RBAC Phase 1): Rechte aus den Rollenzuweisungen. false = Rückweg für
    # eine Version auf das Modell bis 1.19 (owner = alles, sonst nur lesen), core/platform_authz.py.
    platform_rbac_enforce: bool = True
    # Rotation (RUNBOOK «Secrets rotieren»): bisheriger Wert, Admin-Sitzungen damit bleiben bis
    # ADMIN_SESSION_TTL_HOURS gültig. Leer = keine Rotation im Gang.
    admin_auth_secret_previous: str = ""
    # Schlüssel für gespeicherte Geheimnisse (app/core/secret_crypto.py, Security-Audit M5/F-03):
    # Fernet-Schlüssel (urlsafe-Base64, 32 Byte). Unabhängig von ADMIN_AUTH_SECRET rotierbar
    # (_PREVIOUS + secret_rotation_cli rekey-data). Leer: aus ADMIN_AUTH_SECRET abgeleitet wie bis
    # 1.9.0 (nur wo dieser Wert echt vorliegt; env_migrate.sh schreibt beim Update genau diesen
    # abgeleiteten Wert in die .env, damit nichts umgeschlüsselt werden muss).
    data_encryption_key: str = ""
    data_encryption_key_previous: str = ""
    # Schlüssel der Kamera-Kürzel (services/camera_serial.py): 64 Hex-Zeichen (HKDF-PRK). Leer: aus
    # ADMIN_AUTH_SECRET abgeleitet wie bis 1.9.0 (gleiche Kürzel).
    camera_serial_key: str = ""
    admin_session_cookie: str = "hocx_admin_session"
    admin_session_ttl_hours: int = 12
    # Nachweis «kam über den Admin-Entrypoint» (SEC-AUTH-001, app/core/admin_gate.py): Traefik setzt
    # diesen Wert an jedem Admin-Router als Header X-Hocx-Admin-Gate. Ohne Wert ist die Admin-API
    # ausserhalb der Entwicklung gesperrt (fail closed).
    admin_gate_secret: str | None = None
    initial_admin_email: str | None = None
    initial_admin_password: str | None = None
    clamav_host: str = "clamav"
    clamav_port: int = 3310
    redis_url: str = "redis://redis:6379/0"
    # Dokument-Engine (app/documents): Grenzen für den Typst-Worker-Pool. Der Timeout gilt
    # pro Compile (Wall-Clock); bei Überschreitung wird nur dieser Worker-Prozess beendet.
    # Pro Uvicorn-Worker (Dockerfile: 2) und im job-worker je ein eigener Pool.
    # Speicherlimit (RLIMIT_AS) je Typst-Prozess: eine Galerie mit 60 Fotos braucht gemessen
    # rund 1,7 GB RSS, kleiner geht nicht. Überbucht der Container trotzdem, beendet der
    # OOM-Killer nur den grössten Typst-Prozess; das trifft nur dessen Compile (CONC-004).
    document_render_concurrency: int = 2
    document_render_timeout_seconds: int = 60
    document_render_memory_limit_mb: int = 3072
    # Höchstens so lange auf einen freien Compile-Platz warten, sonst HTTP 503 (error.busy)
    document_render_queue_timeout_seconds: int = 20
    document_preview_max_pages: int = 4
    # Öffentliche Prüfseite (Abgabebox /verify), steht in jedem PDF (Fusszeile, QR-Code, XMP).
    # Bewusst die Plattform-Domain, nicht eine Mandanten-Domain: gedruckte Links bleiben stabil.
    # Leer = ABGABEBOX_BASE_URL + "/verify".
    document_verify_base_url: str | None = None
    # Interner Prüf-Endpoint der Abgabebox für den Systemcheck document_verification.
    abgabebox_internal_url: str = "http://abgabebox-backend:8000"
    # Obergrenze für Request-Bodies ausser Multipart (JSON etc.), MAIN-OPS-013.
    max_request_body_bytes: int = 10 * 1024 * 1024
    # Gleichzeitige Galerie-Uploads je uvicorn-Worker (CONC-007) und Wartezeit auf einen Platz.
    gallery_upload_concurrency: int = Field(default=2, ge=1, le=8, validation_alias="GALLERY_UPLOAD_CONCURRENCY")
    gallery_upload_slot_wait_seconds: float = Field(default=60.0, ge=0, le=600, validation_alias="GALLERY_UPLOAD_SLOT_WAIT_SECONDS")
    # Datei-Import (services/cloud_import, Plan 2026-11-21 E-5): Obergrenzen je Import-Auftrag.
    # Einzeldateien behalten die normalen Upload-Grenzen (20 MB Dokument, 100 MB Bild).
    cloud_import_max_job_files: int = Field(default=50_000, ge=1, le=50_000, validation_alias="CLOUD_IMPORT_MAX_JOB_FILES")
    cloud_import_max_job_bytes: int = Field(
        default=100 * 1024**3, ge=1024**2, le=100 * 1024**3, validation_alias="CLOUD_IMPORT_MAX_JOB_BYTES"
    )
    # Plattenreserve beim Stagen von ZIP-Archiven (cloud_import/jobs._check_quota_and_disk): Anteil des
    # Datenträgers, der frei bleiben muss. Nur Test-Stacks setzen weniger (E2E-Speicher liegt auf der
    # gemeinsam genutzten Host-Platte, docker-compose.e2e.yml); produktiv bleibt der Standard.
    cloud_import_staging_min_free_ratio: float = Field(default=0.10, ge=0.0, le=0.5, validation_alias="CLOUD_IMPORT_STAGING_MIN_FREE_RATIO")
    # Datei-Import aus Cloud-Diensten (services/cloud_import/providers, RUNBOOK «Cloud-Import
    # einrichten»). Globaler Schalter für alle API-Anbieter; ein Anbieter ohne Konfiguration wird
    # ohnehin nicht angeboten.
    cloud_import_enabled: bool = Field(default=True, validation_alias="CLOUD_IMPORT_ENABLED")
    # Videos in der Galerie (1.8.0): Betriebsschalter für den Direkt-Upload (kein Abo-Feature).
    # Aus = neue Videos werden mit Code videos_disabled abgewiesen; vorhandene bleiben abspielbar.
    video_uploads_enabled: bool = Field(default=True, validation_alias="VIDEO_UPLOADS_ENABLED")
    # Lokaler Cache (nicht persistent, kein Backup, kein Kontingent) der bereinigten Fassungen ohne
    # Telemetriespuren; Einträge verfallen 14 Tage nach dem letzten Abruf (media-worker).
    video_cache_root: str = Field(default="/app/storage-local/video-cache", validation_alias="VIDEO_CACHE_ROOT")
    video_clean_cache_days: int = Field(default=14, ge=1, le=365, validation_alias="VIDEO_CLEAN_CACHE_DAYS")
    video_clean_cache_max_bytes_per_tenant: int = Field(
        default=20 * 1024**3, ge=1024**3, validation_alias="VIDEO_CLEAN_CACHE_MAX_BYTES_PER_TENANT"
    )
    # Ansichtsstufe der Galerie (1.12, services/photo_display_cache.py): verkleinerte Fassungen ohne
    # Metadaten als lokaler LRU-Cache mit fester Obergrenze (regenerierbar, kein Backup, kein Kontingent).
    photo_display_cache_root: str = Field(default="/app/storage-local/photo-display", validation_alias="PHOTO_DISPLAY_CACHE_ROOT")
    photo_display_cache_max_mb: int = Field(default=2048, ge=64, le=1024 * 1024, validation_alias="PHOTO_DISPLAY_CACHE_MAX_MB")
    media_job_lease_seconds: int = Field(default=900, ge=60, validation_alias="MEDIA_JOB_LEASE_SECONDS")
    media_worker_poll_seconds: float = Field(default=5.0, gt=0, validation_alias="MEDIA_WORKER_POLL_SECONDS")
    # Schlüssel für die OAuth-Tokens in import_connection (MultiFernet, token_crypto.py). Nur backend
    # und job-worker. _PREVIOUS = bisheriger Schlüssel während einer Rotation (nur entschlüsseln).
    cloud_import_token_key: str = Field(default="", validation_alias="CLOUD_IMPORT_TOKEN_KEY")
    cloud_import_token_key_previous: str = Field(default="", validation_alias="CLOUD_IMPORT_TOKEN_KEY_PREVIOUS")
    # Basis der fest registrierten Redirect-URI (…/api/cloud-import/oauth/<anbieter>/callback).
    # Leer = https://TRAEFIK_DOMAIN (zentrale Domain; Rücksprung danach auf die Vereinsdomain).
    cloud_import_redirect_base_url: str = Field(default="", validation_alias="CLOUD_IMPORT_REDIRECT_BASE_URL")
    # Microsoft Entra App (OneDrive privat/Business, SharePoint). Ohne Client-ID/Secret: nicht angeboten.
    cloud_import_ms_client_id: str = Field(default="", validation_alias="CLOUD_IMPORT_MS_CLIENT_ID")
    cloud_import_ms_client_secret: str = Field(default="", validation_alias="CLOUD_IMPORT_MS_CLIENT_SECRET")
    # Ablaufdatum des Client-Secrets (JJJJ-MM-TT) für den Monitoring-Check «Cloud-Import».
    cloud_import_ms_client_secret_expires: str = Field(default="", validation_alias="CLOUD_IMPORT_MS_CLIENT_SECRET_EXPIRES")
    # Autorität: "common" (Arbeits-/Schulkonten und persönliche Konten), sonst Tenant-ID.
    cloud_import_ms_authority: str = Field(default="common", validation_alias="CLOUD_IMPORT_MS_AUTHORITY")
    # Download aus OneDrive for Business/SharePoint: "auto" (vorauthentifizierte URL, bei 401 bzw. ab
    # 1.4.2027 Bearer-Token), "tempauth" oder "bearer" (nur noch Bearer).
    cloud_import_ms_download_mode: str = Field(default="auto", pattern="^(auto|tempauth|bearer)$", validation_alias="CLOUD_IMPORT_MS_DOWNLOAD_MODE")
    # Google-Cloud-Projekt (Google Drive mit drive.file + Picker, Google Fotos über die Photos
    # Picker API; Plan §3, E-3 a). Ohne Client-ID/Secret werden beide nicht angeboten, Google Drive
    # zusätzlich nicht ohne API-Key und App-ID (der Picker braucht beides).
    cloud_import_google_client_id: str = Field(default="", validation_alias="CLOUD_IMPORT_GOOGLE_CLIENT_ID")
    cloud_import_google_client_secret: str = Field(default="", validation_alias="CLOUD_IMPORT_GOOGLE_CLIENT_SECRET")
    # Optional: Ablaufdatum (JJJJ-MM-TT), falls das Secret ablaufen soll (Google: unbegrenzt, sonst leer)
    cloud_import_google_client_secret_expires: str = Field(default="", validation_alias="CLOUD_IMPORT_GOOGLE_CLIENT_SECRET_EXPIRES")
    # Browser-Schlüssel für den Google Picker - öffentlich, in der Google-Cloud-Konsole auf die
    # HTTP-Referrer der hocX-Domains und die Picker API beschränken (kein Secret).
    cloud_import_google_api_key: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9_-]*$", validation_alias="CLOUD_IMPORT_GOOGLE_API_KEY")
    # Projektnummer des Google-Cloud-Projekts (PickerBuilder.setAppId; ohne sie gibt drive.file keinen Zugriff)
    cloud_import_google_app_id: str = Field(default="", max_length=30, pattern=r"^[0-9]*$", validation_alias="CLOUD_IMPORT_GOOGLE_APP_ID")
    # Eigene Origin der Google-Picker-Seite (Security-Review 1.6, N3): Subdomain ohne hocX-Sitzung,
    # z. B. picker.hocx.ch (Traefik-Router, Zertifikat). Ohne sie wird Google Drive nicht angeboten.
    # Port nur im E2E-Stack (picker.localhost:13000).
    cloud_import_picker_domain: str = Field(
        default="", max_length=260,
        pattern=r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*(:[0-9]{1,5})?)?$",
        validation_alias="CLOUD_IMPORT_PICKER_DOMAIN",
    )
    # Dropbox-App (Scoped access, files.metadata.read + files.content.read). Ohne App-Key/Secret wird
    # Dropbox nicht angeboten. Produktionsfreigabe bei Dropbox ab 50 verknüpften Konten (RUNBOOK).
    cloud_import_dropbox_app_key: str = Field(default="", validation_alias="CLOUD_IMPORT_DROPBOX_APP_KEY")
    cloud_import_dropbox_app_secret: str = Field(default="", validation_alias="CLOUD_IMPORT_DROPBOX_APP_SECRET")
    # WebDAV (kDrive, Nextcloud, SwissDisk …): braucht keine Registrierung beim Anbieter, nur diesen
    # Schalter. Adresse, Benutzer und App-Passwort gibt der Verein ein (SSRF-Schutz in dav_http.py).
    cloud_import_webdav_enabled: bool = Field(default=True, validation_alias="CLOUD_IMPORT_WEBDAV_ENABLED")
    # Nachgebaute Anbieter für E2E/Tests (services/cloud_import/fake_*.py). Wirkt nur mit
    # HOCX_ENVIRONMENT=development; in jeder anderen Umgebung bricht der Start ab. Nie in .env*/deploy.
    cloud_import_fake_providers: bool = Field(default=False, validation_alias="CLOUD_IMPORT_FAKE_PROVIDERS")
    # Externe Quellen / Zeitmarker (services/connections, Plan 2026-11-27, hocX 1.7).
    # Schlüssel für gespeicherte Zugänge (eCamp-Passwort und -Sitzung bei «Passwort in hocX merken»),
    # MultiFernet wie CLOUD_IMPORT_TOKEN_KEY, aber eigene Zuständigkeit und Rotation (Re-Encrypt im
    # Job connection_sync). Nur backend und job-worker. Leer = «Passwort merken» wird nicht angeboten.
    connections_secret_key: str = Field(default="", validation_alias="CONNECTIONS_SECRET_KEY")
    connections_secret_key_previous: str = Field(default="", validation_alias="CONNECTIONS_SECRET_KEY_PREVIOUS")
    # eCamp-Instanz (Host-Allowlist, SSRF-Schutz). Standard app.ecamp3.ch; Self-Hosting über diese
    # Variable (nur Hostname, https:443). Lager-URLs anderer Hosts werden abgelehnt.
    ecamp3_host: str = Field(
        default="app.ecamp3.ch", max_length=253,
        pattern=r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$",
        validation_alias="ECAMP3_HOST",
    )
    # Schalter für eCamp im Vereinsbereich (z. B. bei Problemen mit eCamp vorübergehend aus)
    ecamp3_enabled: bool = Field(default=True, validation_alias="ECAMP3_ENABLED")
    # Feiertage und Schulferien (OpenHolidays API, services/connections/holidays, hocX 1.9): öffentliche
    # API ohne Token. Host-Allowlist wie eCamp (nur Hostname, https:443); Schalter zum Abschalten.
    openholidays_host: str = Field(
        default="openholidaysapi.org", max_length=253,
        pattern=r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$",
        validation_alias="OPENHOLIDAYS_HOST",
    )
    openholidays_enabled: bool = Field(default=True, validation_alias="OPENHOLIDAYS_ENABLED")
    # Mitglieder aus hitobito (services/connections/hitobito, hocX 1.11): feste Instanzen MiData
    # (db.scout.ch), Jubla (db.jubla.ch), Cevi (db.cevi.ch). Weitere Hosts nur durch den Betreiber,
    # kommagetrennt, nur Hostnamen (https:443), z. B. eine Testumgebung - nie frei durch Vereine.
    hitobito_enabled: bool = Field(default=True, validation_alias="HITOBITO_ENABLED")
    hitobito_extra_hosts: str = Field(
        default="", max_length=2000,
        pattern=r"^\s*([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+\s*(,\s*|$))*$",
        validation_alias="HITOBITO_EXTRA_HOSTS",
    )
    # Nachgebaute eCamp-API (services/connections/fake_ecamp3.py) nur für Test-Stacks; wie
    # CLOUD_IMPORT_FAKE_PROVIDERS nur mit HOCX_ENVIRONMENT=development, sonst bricht der Start ab.
    connections_fake_providers: bool = Field(default=False, validation_alias="CONNECTIONS_FAKE_PROVIDERS")
    # Gleichzeitige Downloads je Import-Auftrag im job-worker (Plan §8.3). Konservativ: Anbieter
    # drosseln je App und Konto; mehr bringt selten mehr Durchsatz, aber schneller 429.
    cloud_import_max_parallel_downloads: int = Field(default=2, ge=1, le=8, validation_alias="CLOUD_IMPORT_MAX_PARALLEL_DOWNLOADS")
    # SQLAlchemy-Pool je Prozess (Concurrency-Audit CONC-010). pool_timeout kurz: bei erschöpftem
    # Pool lieber nach wenigen Sekunden 503 mit Retry-After (main.py) als 30 s Warten mit
    # gehaltenem Thread. Worker-Container setzen kleine Werte (docker-compose*.yml).
    db_pool_size: int = Field(default=12, ge=1, le=50, validation_alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=8, ge=0, le=50, validation_alias="DB_MAX_OVERFLOW")
    db_pool_timeout_seconds: float = Field(default=5.0, ge=0.5, le=60, validation_alias="DB_POOL_TIMEOUT_SECONDS")
    # Gleichzeitige HTTP-Requests je uvicorn-Worker (app/core/db_admission.py). Leer = Pool minus
    # DB_ADMISSION_RESERVE (WebSockets, Hintergrund-Loops, Fehlerprotokoll). Wer keinen Platz bekommt,
    # wartet ohne Thread und Verbindung bis DB_ADMISSION_WAIT_SECONDS, dann 503 db_busy.
    db_admission_limit: int | None = Field(default=None, ge=1, le=100, validation_alias="DB_ADMISSION_LIMIT")
    db_admission_reserve: int = Field(default=4, ge=0, le=50, validation_alias="DB_ADMISSION_RESERVE")
    db_admission_wait_seconds: float = Field(default=20.0, ge=0.5, le=120, validation_alias="DB_ADMISSION_WAIT_SECONDS")
    # Überlast-Schutz je Abo-Priorität (plan.load_priority, db_admission.py): Ab dieser Auslastung
    # (Requests in Arbeit + wartend je Platz, geglättet über ~10 s) sehen neue Nutzer von Mandanten
    # mit niedriger bzw. normaler Priorität die Überlast-Seite. Hohe Priorität wird nie vorab
    # abgewiesen. Wer in den letzten OVERLOAD_ACTIVE_MINUTES gearbeitet hat, bleibt drin.
    overload_threshold_low: float = Field(default=0.75, ge=0.1, le=10, validation_alias="OVERLOAD_THRESHOLD_LOW")
    overload_threshold_normal: float = Field(default=1.0, ge=0.1, le=10, validation_alias="OVERLOAD_THRESHOLD_NORMAL")
    overload_active_minutes: int = Field(default=15, ge=1, le=240, validation_alias="OVERLOAD_ACTIVE_MINUTES")
    # requirepass im Release-Stack (REDIS_PASSWORD_FILE, MAIN-OPS-005); leer = ohne Passwort.
    redis_password: str | None = None
    # Proxys, deren X-Forwarded-For ausgewertet wird (Traefik im Compose-Netz), siehe
    # app/core/client_ip.py.
    trusted_proxy_cidrs: str = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8,::1/128,fc00::/7"
    # Enger als die Netzbereiche (M16/E-03): Namen der Proxys im Compose-Netz (Release: traefik).
    # Gesetzt, zählen nur deren aufgelöste Adressen; leer = trusted_proxy_cidrs (Entwicklung, E2E).
    trusted_proxy_hosts: str = ""
    # Admin-Gate (app/core/admin_gate.py): Namen der Admin-Frontends im Compose-Netz (Release:
    # admin-frontend). Ihr X-Forwarded-Host gilt für die Admin-Domain-Prüfung der Admin-API - nur
    # zusammen mit dem Gate-Secret und NICHT für X-Forwarded-For (Client-IP bleibt bei
    # trusted_proxy_hosts). Leer = nur die Proxys aus trusted_proxy_hosts/trusted_proxy_cidrs.
    admin_frontend_hosts: str = ""
    # Signierte Client-Adresse aus dem SSR (1.13, RUNBOOK §38, app/core/client_ip.py): der
    # Next.js-Server reicht bei serverseitigen Aufrufen die X-Forwarded-For-Kette seines Requests
    # mit HMAC-SHA256 signiert weiter. Leer (oder kürzer als 32 Zeichen) = aus, wie bis 1.12.
    client_ip_signing_secret: str = ""
    # Namen der signierenden Frontends im Compose-Netz (Release: frontend); nur von deren Adressen
    # zählt eine Signatur. Leer = die Proxys aus trusted_proxy_hosts/trusted_proxy_cidrs
    # (Entwicklung, E2E: private Netze).
    client_ip_signer_hosts: str = ""
    # Netz parser-egress im Release-Stack intern (Standard): Dokument-, Foto- und Video-Worker ohne
    # Internet. Nur für die Prüfung parser_network (externes S3-Profil braucht eine Route).
    parser_network_internal: bool = True

    # --- Objektspeicher (docs-site/docs/technik/storage/architektur.md) ---------------------------------------
    # Schlüssel für die Verschlüsselung der S3-Zugangsdaten in storage_profile. Gemeinsam mit
    # abgabebox-backend, photo-analysis-worker und storage-worker; nie im Frontend/Log.
    storage_credentials_key: str = ""
    # Übergangsschlüssel einer Rotation (Register F-05, RUNBOOK «Secrets rotieren»): bisheriger Wert;
    # gelesen wird mit beiden, geschrieben mit dem neuen, rekey-storage schlüsselt den Bestand um
    storage_credentials_key_previous: str = ""
    # X25519-Schlüssel des Servers (64 Hex-Zeichen) für die Verschlüsselung der Mandanten-Exporte
    # (app/services/export_crypto.py). deploy.sh erzeugt ihn einmalig (scripts/lib/env_migrate.sh);
    # zusammen mit .env sichern, sonst sind ohne Passwort erstellte Exporte nicht mehr lesbar.
    # Ausserhalb der Produktion darf er fehlen (Ableitung aus AUTH_SECRET); in Produktion verweigert
    # export_crypto ohne ihn jeden Export/Import (deploy.sh prüft ihn vor dem Start).
    export_encryption_key: str = ""
    # Übergangsschlüssel (F-05): bisheriger X25519-Schlüssel, öffnet ältere Exporte ohne Passwort
    export_encryption_key_previous: str = ""
    # Lokales Garage-S3 aus docker-compose (Profil "Lokales S3" wird beim Start angelegt bzw.
    # aktualisiert, solange die Variablen gesetzt sind). Leer = kein lokales S3 bereitgestellt.
    local_s3_endpoint: str = ""
    local_s3_region: str = "garage"
    local_s3_bucket: str = ""
    local_s3_abgabebox_bucket: str = ""
    local_s3_access_key: str = ""
    local_s3_secret_key: str = ""
    local_s3_abgabebox_access_key: str = ""
    local_s3_abgabebox_secret_key: str = ""
    # Nur-Lese-Schlüssel des Foto-Workers auf den Haupt-Bucket (Security-Audit M21/F-04). Leer =
    # der Foto-Worker nutzt wie bisher den Hauptschlüssel (Warnung im Adminportal).
    local_s3_photo_worker_access_key: str = ""
    local_s3_photo_worker_secret_key: str = ""
    # Wie lange eine abgelöste Speichergeneration nach einem Cutover garantiert erhalten bleibt.
    storage_fallback_days: int = 14
    # Lokaler Arbeitsbereich für materialisierte Vorlagen-Snapshots und temporäre Kopien.
    storage_work_root: str = "/app/storage-local/work"
    storage_journal_retention_days: int = 30

    # --- Dokumentverarbeitung (docs-site/docs/technik/dokumente.md) -------------------------
    # Grösste Originaldatei, die konvertiert/extrahiert wird; grössere bleiben nur als Original.
    document_max_input_mb: int = 50
    document_convert_timeout_seconds: int = 120
    document_extract_timeout_seconds: int = 90
    document_ocr_timeout_seconds: int = 300
    # Adressraum-Limits der Kindprozesse (LibreOffice reserviert viel virtuellen Speicher).
    document_convert_memory_mb: int = 3072
    document_extract_memory_mb: int = 1024
    document_ocr_max_pages: int = 50
    # Texterkennung in Bildern aus Dateien/Abgaben (1.19, Paket B): grössere Bilder werden übersprungen.
    document_ocr_image_max_mb: int = 25
    document_ocr_image_timeout_seconds: int = 120
    # Bestand (Backfill in document_sync): höchstens so viele Bild-Aufträge gleichzeitig in der
    # Warteschlange - drosselt die Massen-OCR, neue Uploads haben ohnehin Vorrang (priority 0).
    document_ocr_backfill_max_queued: int = 40
    # Vektoren für vorhandene Texte (Volltextsuche) je Durchlauf von document_sync
    document_search_backfill_batch_size: int = 100
    document_max_text_chars: int = 5_000_000
    document_job_max_attempts: int = 5
    document_job_lease_seconds: int = 600
    document_worker_poll_seconds: float = 5.0
    # Backend-Loop document_sync: Anlage für Abgabebox-Uploads und Bestand, Aufräumen.
    document_sync_interval_minutes: float = 2
    document_sync_batch_size: int = 200
    document_backfill_enabled: bool = True

    # --- Wartungsmodus -----------------------------------------------------------------------
    # Wie lange ein Prozess den Wartungszustand zwischenspeichert (Middleware). Kurz halten: der
    # Initial-Migrations-Worker wartet vor dem Fencen mindestens zweimal so lange.
    maintenance_cache_seconds: float = 2.0
    maintenance_supervisor_interval_seconds: int = 15
    # MaintenanceEstimator (app/services/maintenance_estimator.py): bewusst vorsichtige
    # Annahmen, solange keine Messwerte/Historie vorliegen. Raten in Bytes pro Sekunde.
    estimator_default_rate_local_bps: int = 25 * 1024 * 1024
    estimator_default_rate_external_bps: int = 6 * 1024 * 1024
    estimator_per_object_seconds_local: float = 0.03
    estimator_per_object_seconds_external: float = 0.15
    estimator_rate_derating: float = 0.75
    estimator_safety_factor: float = 0.5
    estimator_min_reserve_seconds: int = 300
    estimator_cutover_min_reserve_seconds: int = 60
    estimator_init_seconds: int = 60
    estimator_cutover_seconds: int = 60
    estimator_healthcheck_seconds: int = 60

    # ── Claude-Zugriff (MCP-Connector, nur lesend, 1.8.0; app/claude_access) ──────────────────
    # Host des Connector-Dienstes (eigener Container claude-connector, eigener Traefik-Router),
    # z. B. connect.example.ch. Leer: Funktion nicht eingerichtet (Seiten zeigen einen Hinweis).
    claude_connector_domain: str = ""
    # Nur für Test-Stacks ohne TLS (E2E): Basis-URL statt https://<domain>
    claude_connector_base_url_override: str = ""
    # Zustimmungsseite in der Haupt-App (zentrale Domain); leer = https://<TRAEFIK_DOMAIN>/claude-connect
    claude_connector_consent_url: str = ""
    # Zulässige Client-ID-Metadaten-Dokumente (CIMD), kommagetrennt: nur Claude. Die genaue URL der
    # gehosteten Claude-Apps ist beim ersten echten Verbindungsversuch zu bestätigen (Log
    # «claude-connector: unbekannte client_id»).
    claude_allowed_client_ids: str = "https://claude.ai/oauth/mcp-oauth-client-metadata"
    # Exakte Redirect-URIs (Claude Web/Desktop/Mobile). Claude Code (Loopback) bewusst nicht.
    claude_allowed_redirect_uris: str = "https://claude.ai/api/mcp/auth_callback"
    # Nur Test-Stacks (HOCX_ENVIRONMENT=development): fester CIMD-Inhalt für einen Schein-Client
    # (JSON mit client_id, client_name, redirect_uris) statt eines Abrufs übers Netz.
    claude_test_client_metadata: str = ""
    # Mengenlimits je Verbindung (Plan 5)
    claude_limit_calls_per_minute: int = 60
    claude_limit_calls_per_day: int = 1000
    claude_limit_images_per_day: int = 300
    claude_limit_originals_per_day: int = 30
    claude_limit_text_chars_per_day: int = 20_000_000
    # Originaldatei per Download-Link (1.11, photo_get_original_file): grösste ausgelieferte Datei in MB
    claude_original_file_max_mb: int = 100
    # Interne Adresse des Connector-Dienstes für den Systemcheck (ohne Traefik)
    claude_connector_internal_url: str = "http://claude-connector:8000"
    # Takt des Aufräumjobs claude_access_cleanup (Minuten)
    claude_access_cleanup_interval_minutes: int = 60

    # ── KI-Assistent (1.16, A1 Hilfe; app/assistant) ───────────────────────────────────────────
    # Nur europäische Anbieter (Plan 2026-12-10, Entscheide 10.12.): heute nur «infomaniak».
    # Leer = Assistent nicht eingerichtet (aus). Anbieter, Endpunkt und Schlüssel kommen nur aus
    # der Server-Konfiguration, nie aus der Konsole (sonst liesse sich der Schlüssel über einen
    # umgebogenen Endpunkt abziehen). Der Endpunkt muss https sein und auf einen Host des
    # Anbieters zeigen (app/assistant/provider.py, PROVIDER_HOSTS).
    assistant_provider: str = ""
    # OpenAI-kompatible Basis, z. B. https://api.infomaniak.com/2/ai/<product_id>/openai/v1
    assistant_base_url: str = ""
    # Secret (ASSISTANT_API_KEY[_FILE]); nur der Prozess «backend» behält ihn (apply_process_kind)
    assistant_api_key: str = ""
    # Zeitlimits der Anfragen an den Anbieter (Verbindung, Lesen) in Sekunden
    assistant_connect_timeout_seconds: float = 5.0
    assistant_read_timeout_seconds: float = 45.0
    # Gemeinsame Obergrenze aller Mandanten (Infomaniak: 50 LLM-Anfragen/Min. je Produkt)
    assistant_global_requests_per_minute: int = 40
    # Gleichzeitige Datenfragen über alle Backend-Prozesse (B2, Redis-Lease); je Prozess zusätzlich
    # data_service.MAX_CONCURRENT. Jede Datenfrage hält bis zu drei DB-Verbindungen.
    assistant_global_data_concurrency: int = 6

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    # True, wenn DATA_ENCRYPTION_KEY aus ADMIN_AUTH_SECRET abgeleitet wurde (_resolve_data_keys)
    _data_key_derived: bool = PrivateAttr(default=False)

    @property
    def extra_cors_origin_set(self) -> set[str]:
        return {o.strip() for o in self.extra_cors_origins.split(",") if o.strip()}

    @property
    def is_secretless_process(self) -> bool:
        return self.process_kind.strip().lower() in SECRETLESS_PROCESS_KINDS

    @property
    def is_sessionless_process(self) -> bool:
        return self.is_secretless_process or self.process_kind.strip().lower() in SESSIONLESS_PROCESS_KINDS

    @property
    def normalized_process_kind(self) -> str:
        return self.process_kind.strip().lower()

    @property
    def uses_data_keys(self) -> bool:
        """Prozess darf gespeicherte Geheimnisse ent-/verschlüsseln (Backend und DATA_KEY_PROCESS_KINDS)."""
        return not self.is_secretless_process or self.normalized_process_kind in DATA_KEY_PROCESS_KINDS

    def _admin_secret_is_genuine(self) -> bool:
        return self.admin_auth_secret not in _INSECURE_DEFAULTS and len(self.admin_auth_secret) >= 32

    def _resolve_data_keys(self) -> None:
        """Rückfall ohne DATA_ENCRYPTION_KEY/CAMERA_SERIAL_KEY (Quellcode-Instanz, Tests, .env vor
        1.9.1): dieselben Schlüssel wie bis 1.9.0 aus ADMIN_AUTH_SECRET ableiten - nur, wenn der Wert
        echt ist (nie aus dem Entwicklungs-Default) und nicht im Migrationsdienst, dem deploy.sh für
        alte Images Wegwerfwerte durchreicht."""
        if self.normalized_process_kind == "migrate" or not self._admin_secret_is_genuine():
            return
        from app.core.data_keys import legacy_camera_serial_key, legacy_data_encryption_key

        if not self.data_encryption_key.strip():
            self.data_encryption_key = legacy_data_encryption_key(self.admin_auth_secret)
            self._data_key_derived = True
        if not self.camera_serial_key.strip():
            self.camera_serial_key = legacy_camera_serial_key(self.admin_auth_secret)

    def apply_process_kind(self) -> None:
        self._resolve_data_keys()
        if self.is_sessionless_process:
            self.auth_secret = secrets.token_hex(32)
            self.auth_secret_previous = ""
            if self.process_kind.strip().lower() == "claude-connector" and self.app_database_url.strip():
                # Der Connector signiert nichts; auth_secret keyt bei ihm nur die Pseudonyme der
                # Redis-Zähler (Tageslimits je Verbindung, Rate-Limits je IP). Ein Zufallswert je
                # Prozess setzte sie bei jedem Neustart zurück und vervielfachte sie bei mehreren
                # Workern (Security-Review 1.8, N3) - darum stabil aus dem vorhandenen Secret abgeleitet.
                import hashlib
                import hmac

                self.auth_secret = hmac.new(
                    self.app_database_url.strip().encode(), b"hocx-claude-connector-counter-pseudonym", hashlib.sha256
                ).hexdigest()
        if self.is_secretless_process:
            self.admin_auth_secret = secrets.token_hex(32)
            self.admin_auth_secret_previous = ""
        if self.normalized_process_kind != "backend":
            # Least Privilege: den Schlüssel des KI-Anbieters braucht nur das Backend
            self.assistant_api_key = ""
        if self.normalized_process_kind != "job-worker":
            # Least Privilege (1.20, TM-06): Signaturschlüssel und Zugang zum Offsite-Ziel nur im job-worker
            self.log_signing_key = ""
            self.log_offsite_secret_key = ""
        if not self.uses_data_keys:
            # Least Privilege: auch wenn die Umgebung sie enthält (Quellcode-Instanz mit env_file)
            self.data_encryption_key = ""
            self.data_encryption_key_previous = ""
            self.camera_serial_key = ""

    def validate_for_production(self) -> None:
        # Prozesse ohne Sitzungen bekommen ihre Werte aus apply_process_kind, nicht aus der Konfiguration.
        if not self.is_sessionless_process and (self.auth_secret in _INSECURE_DEFAULTS or len(self.auth_secret) < 32):
            print(
                "FATAL: AUTH_SECRET is insecure or not set. "
                "Set a random value of at least 32 characters in .env.",
                file=sys.stderr,
            )
            sys.exit(1)
        if self.auth_secret_previous and (self.auth_secret_previous in _INSECURE_DEFAULTS or len(self.auth_secret_previous) < 32):
            print("FATAL: AUTH_SECRET_PREVIOUS must be empty or a random value of at least 32 characters.", file=sys.stderr)
            sys.exit(1)
        if not self.is_secretless_process and (
            self.admin_auth_secret in _INSECURE_DEFAULTS or len(self.admin_auth_secret) < 32
        ):
            print(
                "FATAL: ADMIN_AUTH_SECRET is insecure or not set. "
                "Set a random value of at least 32 characters in .env.",
                file=sys.stderr,
            )
            sys.exit(1)
        if self.admin_auth_secret_previous and (
            self.admin_auth_secret_previous in _INSECURE_DEFAULTS or len(self.admin_auth_secret_previous) < 32
        ):
            print("FATAL: ADMIN_AUTH_SECRET_PREVIOUS must be empty or a random value of at least 32 characters.", file=sys.stderr)
            sys.exit(1)
        if self.uses_data_keys:
            from app.core.data_keys import valid_camera_serial_key, valid_data_encryption_key

            if not self.data_encryption_key.strip() and self.normalized_process_kind != "migrate":
                print(
                    "FATAL: DATA_ENCRYPTION_KEY is not set (key for stored secrets, app/core/secret_crypto.py). "
                    "Run scripts/deploy.sh (scripts/lib/env_migrate.sh creates it).",
                    file=sys.stderr,
                )
                sys.exit(1)
            for name, value in (
                ("DATA_ENCRYPTION_KEY", self.data_encryption_key),
                ("DATA_ENCRYPTION_KEY_PREVIOUS", self.data_encryption_key_previous),
            ):
                if value.strip() and not valid_data_encryption_key(value.strip()):
                    print(f"FATAL: {name} must be a Fernet key (urlsafe base64, 32 bytes).", file=sys.stderr)
                    sys.exit(1)
            if self.camera_serial_key.strip() and not valid_camera_serial_key(self.camera_serial_key.strip()):
                print("FATAL: CAMERA_SERIAL_KEY must be 64 hex characters.", file=sys.stderr)
                sys.exit(1)
            if self.is_production and self._data_key_derived and not self.is_secretless_process:
                print(
                    "WARNING: DATA_ENCRYPTION_KEY is not set and was derived from ADMIN_AUTH_SECRET - rotating "
                    "ADMIN_AUTH_SECRET would make stored secrets unreadable. Run scripts/deploy.sh "
                    "(scripts/lib/env_migrate.sh writes the key to .env).",
                    file=sys.stderr,
                )
        if self.local_s3_access_key and (
            self.storage_credentials_key in _INSECURE_DEFAULTS or len(self.storage_credentials_key) < 32
        ):
            print(
                "FATAL: STORAGE_CREDENTIALS_KEY is insecure or not set although LOCAL_S3_* is configured. "
                "Set a random value of at least 32 characters in .env.",
                file=sys.stderr,
            )
            sys.exit(1)
        if self.cloud_import_fake_providers and self.environment.strip().lower() != "development":
            print("FATAL: CLOUD_IMPORT_FAKE_PROVIDERS is only allowed in test stacks (HOCX_ENVIRONMENT=development).", file=sys.stderr)
            sys.exit(1)
        if self.connections_fake_providers and self.environment.strip().lower() != "development":
            print("FATAL: CONNECTIONS_FAKE_PROVIDERS is only allowed in test stacks (HOCX_ENVIRONMENT=development).", file=sys.stderr)
            sys.exit(1)
        prev_storage = self.storage_credentials_key_previous
        if prev_storage and (prev_storage in _INSECURE_DEFAULTS or len(prev_storage) < 32 or prev_storage == self.storage_credentials_key):
            print("FATAL: STORAGE_CREDENTIALS_KEY_PREVIOUS must be empty or the previous value (at least 32 characters).", file=sys.stderr)
            sys.exit(1)
        prev_export = self.export_encryption_key_previous.strip()
        if prev_export and (len(prev_export) != 64 or any(c not in "0123456789abcdefABCDEF" for c in prev_export)
                            or prev_export.lower() == self.export_encryption_key.strip().lower()):
            print("FATAL: EXPORT_ENCRYPTION_KEY_PREVIOUS must be empty or the previous value (64 hex characters).", file=sys.stderr)
            sys.exit(1)
        for name, value in (
            ("CONNECTIONS_SECRET_KEY", self.connections_secret_key),
            ("CONNECTIONS_SECRET_KEY_PREVIOUS", self.connections_secret_key_previous),
        ):
            if value and (value in _INSECURE_DEFAULTS or len(value) < 32):
                print(f"FATAL: {name} must be empty or a random value of at least 32 characters.", file=sys.stderr)
                sys.exit(1)
        for name, value in (("CLOUD_IMPORT_TOKEN_KEY", self.cloud_import_token_key), ("CLOUD_IMPORT_TOKEN_KEY_PREVIOUS", self.cloud_import_token_key_previous)):
            if value and (value in _INSECURE_DEFAULTS or len(value) < 32):
                print(f"FATAL: {name} must be empty or a random value of at least 32 characters.", file=sys.stderr)
                sys.exit(1)
        picker_host = self.cloud_import_picker_domain.strip().lower()
        system_hosts = {
            d.strip().lower().split(":")[0]
            for d in (self.traefik_domain, self.traefik_admin_domain, self.traefik_abgabebox_domain, self.traefik_docs_domain, self.traefik_website_domain)
            if d
        }
        if picker_host and (picker_host.split(":")[0] in system_hosts or (self.is_production and ":" in picker_host)):
            print("FATAL: CLOUD_IMPORT_PICKER_DOMAIN must be its own host (not an app, admin, abgabebox, docs or website domain; no port in production).", file=sys.stderr)
            sys.exit(1)
        if self.is_production and self.cloud_import_redirect_base_url and not self.cloud_import_redirect_base_url.startswith("https://"):
            print("FATAL: CLOUD_IMPORT_REDIRECT_BASE_URL must use https:// in production.", file=sys.stderr)
            sys.exit(1)
        if self.is_production and (
            self.cloud_import_ms_client_id
            or self.cloud_import_google_client_id
            or self.cloud_import_dropbox_app_key
        ) and not self.cloud_import_token_key:
            print(
                "FATAL: CLOUD_IMPORT_TOKEN_KEY is not set although a cloud import provider is configured. "
                "Run scripts/deploy.sh (scripts/lib/env_migrate.sh creates it).",
                file=sys.stderr,
            )
            sys.exit(1)
        if self.is_production:
            if self.process_kind.strip().lower() in APP_ROLE_WORKER_KINDS and not self.app_database_url.strip():
                print(
                    "FATAL: APP_DATABASE_URL is not set (runtime DB role hocx_app) - the worker would connect "
                    "with the owner role and row-level security would be ineffective. Run scripts/deploy.sh.",
                    file=sys.stderr,
                )
                sys.exit(1)
            if self.process_kind == "job-worker" and self.geo_places_auto_update and not self.geo_database_url:
                print(
                    "FATAL: GEO_DATABASE_URL is not set (DB role hocx_geo for the place data import, "
                    "Migration 0260). Run scripts/deploy.sh or set GEO_PLACES_AUTO_UPDATE=false.",
                    file=sys.stderr,
                )
                sys.exit(1)
            if self.claude_connector_base_url_override.strip() or self.claude_test_client_metadata.strip():
                print("FATAL: CLAUDE_CONNECTOR_BASE_URL_OVERRIDE/CLAUDE_TEST_CLIENT_METADATA are only allowed in test stacks.", file=sys.stderr)
                sys.exit(1)
            if not self.auth_secure_cookies:
                print("FATAL: AUTH_SECURE_COOKIES must be true in production.", file=sys.stderr)
                sys.exit(1)
            if self.initial_admin_email and self.initial_admin_email.lower().endswith("@hocx.local"):
                print("FATAL: A local development admin identity is forbidden in production.", file=sys.stderr)
                sys.exit(1)
            if self.initial_admin_password == "ChangeMe123!":
                print("FATAL: The known development admin password is forbidden in production.", file=sys.stderr)
                sys.exit(1)

    @property
    def claude_connector_base_url(self) -> str:
        """Basis-URL des Connector-Dienstes ohne Schrägstrich am Ende ('' = nicht eingerichtet)."""
        if self.claude_connector_base_url_override.strip():
            return self.claude_connector_base_url_override.strip().rstrip("/")
        domain = self.claude_connector_domain.strip().lower()
        return f"https://{domain}" if domain else ""

    @property
    def claude_resource_url(self) -> str:
        """RFC 9728 ``resource``: exakt die URL, die die Person in Claude einträgt."""
        base = self.claude_connector_base_url
        return f"{base}/mcp" if base else ""

    @property
    def claude_consent_url(self) -> str:
        if self.claude_connector_consent_url.strip():
            return self.claude_connector_consent_url.strip()
        return f"https://{self.traefik_domain}/claude-connect" if self.traefik_domain else ""

    @property
    def assistant_configured(self) -> bool:
        """Anbieter, Endpunkt und Schlüssel gesetzt (ob der Endpunkt zulässig ist, prüft
        app/assistant/provider.py bei jedem Aufruf)."""
        return bool(self.assistant_provider.strip() and self.assistant_base_url.strip() and self.assistant_api_key.strip())

    @property
    def claude_allowed_client_id_set(self) -> frozenset[str]:
        return frozenset(item.strip() for item in self.claude_allowed_client_ids.split(",") if item.strip())

    @property
    def claude_allowed_redirect_uri_set(self) -> frozenset[str]:
        return frozenset(item.strip() for item in self.claude_allowed_redirect_uris.split(",") if item.strip())

    @property
    def verify_base_url(self) -> str:
        return (self.document_verify_base_url or f"{self.abgabebox_base_url.rstrip('/')}/verify").rstrip("/")

    @property
    def is_production(self) -> bool:
        # 'prod' ist ein Alias: scripts/deploy.sh schrieb bis zum Audit MAIN-OPS-001 den
        # Host-Namen 'prod' in die .env, solche Hosts muessen weiter als Produktion gelten.
        return self.environment.strip().lower() in PRODUCTION_ENVIRONMENT_NAMES

    @property
    def local_dev_origins(self) -> tuple[str, ...]:
        """Lokaler Next-Dev-Server als CORS-/WebSocket-Origin - nur ausserhalb der Produktion
        (Audit MAIN-SEC-009: sonst durfte jede lokal auf Port 3000 laufende Seite
        credentialed Requests an die Produktions-API stellen)."""
        if self.is_production:
            return ()
        return ("http://localhost:3000", "http://127.0.0.1:3000")


settings = Settings()
settings.apply_process_kind()
settings.validate_for_production()
