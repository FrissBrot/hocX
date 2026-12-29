"""Start-Check der Datenbankrolle (Security-Audit 2026-11-28, A-02).

Die Row-Level-Security (Migration 0132_tenant_rls) wirkt nur, wenn die Laufzeit als eingeschränkte
Rolle ``hocx_app`` verbunden ist: ein Superuser oder eine Rolle mit BYPASSRLS umgeht jede Policy,
ohne Fehlermeldung. ``app/core/db.py`` fällt ohne ``APP_DATABASE_URL`` bewusst auf die Owner-URL
zurück (lokale Setups, CI, Migration und CLIs) - in Produktion darf das Backend so nicht starten.

Die Prüfung läuft im Lifespan des Backends und nicht in ``Settings.validate_for_production``:
dieselbe Prozessart «backend» nutzen auch ``admin_cli``, ``maintenance_cli`` und ausserhalb des
Release-Stacks ``alembic``, die ohne ``APP_DATABASE_URL`` laufen dürfen. Für die Worker, deren
Prozessart eindeutig ist, prüft ``validate_for_production`` die Variable schon beim Import.

Seit 1.9.1 (Security-Audit M1, A-01/F-01) migriert im Release-Stack der Einmal-Dienst ``migrate``;
das laufende Backend bekommt weder die Owner-URL noch Rollenpasswörter. Sieht der Start in
Produktion trotzdem eine Owner-URL (z. B. über ein lokales Compose-Override), bricht er ab, sofern
er im Release-Stack läuft (dort in jeder Umgebung, auch auf dem Test-Host) (``HOCX_RELEASE_STACK=true``, nur in ``docker-compose.release.yml`` gesetzt;
seit 1.9.1). Die Quellcode-Instanz (``docker-compose.yml`` mit ``env_file: .env``, darf als
Produktion laufen), CI und Tests setzen die Kennung nicht und bekommen nur eine Warnung.
"""
from __future__ import annotations

import logging
import os
import sys

from sqlalchemy import text

from app.core.config import settings

logger = logging.getLogger(__name__)

# Eine Tabelle mit Mandanten-Policy (0132_tenant_rls) als Stichprobe: row_security_active ist für
# Superuser, BYPASSRLS-Rollen und die Eigentümerin der Tabelle false (RLS ist nur ENABLE, nicht
# FORCE) - die Rollenattribute allein erkennen die Eigentümerin nicht (Security-Review 1.6.2 N1).
RLS_PROBE_TABLE = "public.stored_file"
_ROLE_SQL = text(
    "SELECT r.rolname, r.rolsuper, r.rolbypassrls, row_security_active(to_regclass(:probe)) AS rls_active "
    "FROM pg_roles r WHERE r.rolname = current_user"
)


def role_problems(connection) -> tuple[str, list[str]]:
    """Name der verbundenen Rolle und was an ihr die RLS aushebelt (leer = in Ordnung)."""
    row = connection.execute(_ROLE_SQL, {"probe": RLS_PROBE_TABLE}).one()
    problems = []
    if row.rolsuper:
        problems.append("SUPERUSER")
    if row.rolbypassrls:
        problems.append("BYPASSRLS")
    # None: Tabelle fehlt (leere Datenbank vor der Migration) - dann gibt es nichts zu umgehen.
    if row.rls_active is False and not problems:
        problems.append(f"no active row-level security on {RLS_PROBE_TABLE} (table owner or RLS disabled)")
    return row.rolname, problems


def _fatal(message: str) -> None:
    # Wie die Konfigurationsprüfungen: eine Zeile «FATAL: …» auf stderr. Die Ausnahme bricht den
    # Start ab (uvicorn beendet den Worker mit Exit-Code ≠ 0, der Deploy scheitert am Smoke-Check).
    print(f"FATAL: {message}", file=sys.stderr)
    raise RuntimeError(f"FATAL: {message}")


# Werte, die nur der Migrationsdienst braucht (docker-compose.release.yml, Dienst migrate).
MIGRATION_ONLY_VARIABLES = (
    "DATABASE_URL", "APP_DB_PASSWORD", "ABGABEBOX_DB_PASSWORD", "PHOTO_WORKER_DB_PASSWORD", "GEO_DB_PASSWORD",
    "CONNECTOR_DB_PASSWORD", "PLATFORM_ADMIN_DB_PASSWORD",
    "POSTGRES_PASSWORD",
)
SECRETS_DIR = "/run/secrets"


def exposed_migration_secrets(environ=None, secrets_dir: str | None = None) -> list[str]:
    """Namen der Migrations-Secrets, die dieser Prozess sieht (Wert, ``*_FILE`` oder eingebundene
    Secret-Datei), ohne Werte."""
    environ = os.environ if environ is None else environ
    secrets_dir = SECRETS_DIR if secrets_dir is None else secrets_dir
    return [
        name for name in MIGRATION_ONLY_VARIABLES
        if environ.get(name) or environ.get(f"{name}_FILE") or os.path.exists(os.path.join(secrets_dir, name.lower()))
    ]


# Kennung des Release-Stacks (docker-compose.release.yml, Dienst backend). Bewusst eine Umgebungs-
# variable der Compose-Datei und nicht im Image: dasselbe Image läuft auch in der Quellcode-Instanz.
RELEASE_STACK_VARIABLE = "HOCX_RELEASE_STACK"


def is_release_stack(environ=None) -> bool:
    environ = os.environ if environ is None else environ
    return (environ.get(RELEASE_STACK_VARIABLE) or "").strip().lower() in {"1", "true", "yes"}


def validate_startup(engine=None) -> None:
    if settings.is_production and not (settings.app_database_url or "").strip():
        _fatal(
            "APP_DATABASE_URL is not set - the backend would connect with the owner role and "
            "row-level security would be ineffective. Run scripts/deploy.sh (creates the role hocx_app)."
        )
    # Plattform-Konsole (1.20, A-10): eigener Pool Pflicht - ohne ihn arbeitete sie mit der Owner-URL
    if settings.is_production and not (settings.platform_admin_database_url or "").strip():
        _fatal(
            "PLATFORM_ADMIN_DATABASE_URL is not set - the admin console needs its own database role "
            "hocx_platform_admin (Migration 3080). Run scripts/deploy.sh (creates the role password and URL)."
        )
    # Im Release-Stack in jeder Umgebung hart (auch Test-Host, HOCX_ENVIRONMENT=test), sonst nur in
    # Produktion als Warnung.
    exposed = exposed_migration_secrets() if (settings.is_production or is_release_stack()) else []
    if exposed:
        if is_release_stack():
            _fatal(
                f"The backend sees migration-only secrets ({', '.join(exposed)}): the owner URL and role "
                "passwords belong only to the one-shot service migrate (RUNBOOK «Migrationsdienst»). "
                "Remove them from docker-compose.local.yml or other overrides."
            )
        # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure -- loggt nur Variablennamen, keine Werte
        logger.warning(
            "Das laufende Backend sieht Migrations-Secrets (%s): Owner-URL und Rollenpasswörter gehören nur "
            "in den Einmal-Dienst migrate (RUNBOOK «Migrationsdienst»). Compose-Overrides prüfen.",
            ", ".join(exposed),
        )
    if engine is None:
        from app.core.db import admin_engine, engine as default_engine

        engine = default_engine
        # Pool der Plattform-Konsole (1.20, A-10): dieselbe Prüfung, eigene Rolle hocx_platform_admin
        if admin_engine is not default_engine:
            with admin_engine.connect() as connection:
                admin_role, admin_problems = role_problems(connection)
            if admin_problems or admin_role != "hocx_platform_admin":
                message = (f"The admin console database role '{admin_role}' must be hocx_platform_admin without "
                           f"{' and '.join(admin_problems) or 'other privileges'} (PLATFORM_ADMIN_DATABASE_URL).")
                if settings.is_production or is_release_stack():
                    _fatal(message)
                logger.warning(message)
    with engine.connect() as connection:
        role, problems = role_problems(connection)
    if not problems:
        return
    detail = f"database role '{role}' has {' and '.join(problems)}"
    if settings.is_production:
        _fatal(
            f"The runtime {detail} - row-level security would be ineffective. "
            "APP_DATABASE_URL must point to the restricted role hocx_app."
        )
    logger.warning(
        "Laufzeit-Datenbankrolle '%s' hat %s: Row-Level-Security ist wirkungslos (ausserhalb der Produktion nur Warnung).",
        role,
        " und ".join(problems),
    )
