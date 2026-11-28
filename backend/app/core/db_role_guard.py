"""Start-Check der Datenbankrolle (Security-Audit 2026-11-28, A-02).

Die Row-Level-Security (Migration 0132_tenant_rls) wirkt nur, wenn die Laufzeit als eingeschränkte
Rolle ``hocx_app`` verbunden ist: ein Superuser oder eine Rolle mit BYPASSRLS umgeht jede Policy,
ohne Fehlermeldung. ``app/core/db.py`` fällt ohne ``APP_DATABASE_URL`` bewusst auf die Owner-URL
zurück (lokale Setups, CI, Migration und CLIs) - in Produktion darf das Backend so nicht starten.

Die Prüfung läuft im Lifespan des Backends und nicht in ``Settings.validate_for_production``:
dieselbe Prozessart «backend» nutzen auch ``alembic``, ``admin_cli`` und ``maintenance_cli``, die
ohne ``APP_DATABASE_URL`` laufen dürfen. Für die Worker, deren Prozessart eindeutig ist, prüft
``validate_for_production`` die Variable schon beim Import.
"""
from __future__ import annotations

import logging
import sys

from sqlalchemy import text

from app.core.config import settings

logger = logging.getLogger(__name__)

_ROLE_SQL = text("SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")


def role_problems(connection) -> tuple[str, list[str]]:
    """Name der verbundenen Rolle und was an ihr die RLS aushebelt (leer = in Ordnung)."""
    row = connection.execute(_ROLE_SQL).one()
    problems = []
    if row.rolsuper:
        problems.append("SUPERUSER")
    if row.rolbypassrls:
        problems.append("BYPASSRLS")
    return row.rolname, problems


def _fatal(message: str) -> None:
    # Wie die Konfigurationsprüfungen: eine Zeile «FATAL: …» auf stderr. Die Ausnahme bricht den
    # Start ab (uvicorn beendet den Worker mit Exit-Code ≠ 0, der Deploy scheitert am Smoke-Check).
    print(f"FATAL: {message}", file=sys.stderr)
    raise RuntimeError(f"FATAL: {message}")


def validate_startup(engine=None) -> None:
    if settings.is_production and not (settings.app_database_url or "").strip():
        _fatal(
            "APP_DATABASE_URL is not set - the backend would connect with the owner role and "
            "row-level security would be ineffective. Run scripts/deploy.sh (creates the role hocx_app)."
        )
    if engine is None:
        from app.core.db import engine as default_engine

        engine = default_engine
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
