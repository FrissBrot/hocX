"""Parallele Testläufe (pytest-xdist): jeder Worker bekommt seine eigene Umgebung.

Wird von tests/conftest.py importiert, BEVOR irgendein Modul aus `app` geladen ist - die
Einstellungen (app.core.config.settings) und die Engine (app.core.db.engine) lesen die
Umgebung beim ersten Import. Ohne xdist (PYTEST_XDIST_WORKER nicht gesetzt) passiert nichts:
ein serieller Lauf arbeitet wie bisher direkt auf der migrierten Test-Datenbank.

Je Worker (gw0, gw1, ...):
- Datenbank `<test-db>_<worker>`, frisch geklont aus der einmal migrierten Test-Datenbank
  (CREATE DATABASE ... TEMPLATE). Rollen, Policies und Demo-Daten sind damit identisch; die
  Datenbank-Rechte (GRANT CONNECT ...) kopiert Postgres nicht mit - sie werden übertragen.
  Advisory Locks gelten je Datenbank, die Hintergrund-Loops der Worker stören sich also nicht.
- Redis-Datenbank `<n + 1>` statt 0: die Fixtures leeren Rate-Limit-Zähler mit SCAN/DELETE, das
  darf nie die Zähler eines anderen Workers treffen.
- S3-Präfix des eingebauten lokalen Speicherprofils `<präfix>-<worker>`: alle Klone haben dieselbe
  Generation und dieselben Mandanten-IDs - ohne eigenes Präfix räumte z.B. die Verwaisten-Suche
  eines Workers die Objekte eines anderen ab.
- Eigene Arbeitsordner (Speicher, Exporte, Thumbnails, Arbeitskopien, Video-Cache, Traefik):
  Dateinamen enthalten Datenbank-IDs, und die sind in allen Klonen gleich.

Rollen sind clusterweit - Tests, die Rollen anlegen oder die Datenbank selbst austauschen,
gehören in die serielle Gruppe (Marker `serial`, siehe scripts/pytest-parallel.sh).
"""

from __future__ import annotations

import os
import re
import tempfile

WORKER = os.environ.get("PYTEST_XDIST_WORKER", "")

_DB_URL_VARS = ("DATABASE_URL", "APP_DATABASE_URL", "PLATFORM_ADMIN_DATABASE_URL", "GEO_DATABASE_URL")
_REDIS_URL_VARS = ("REDIS_URL", "RATELIMIT_REDIS_URL")
# Umgebungsvariable -> Standardwert aus app/core/config.py (für nicht gesetzte Variablen)
_PATH_VARS = {
    "STORAGE_ROOT": "/app/storage",
    "EXPORT_ROOT": "/app/storage/exports",
    "UPLOAD_ROOT": "/app/storage/uploads",
    "THUMBNAIL_ROOT": "/app/storage-local/thumbnails",
    "ABGABEBOX_STORAGE_ROOT": "/app/abgabebox-storage",
    "STORAGE_WORK_ROOT": "/app/storage-local/work",
    "VIDEO_CACHE_ROOT": "/app/storage-local/video-cache",
    "PHOTO_DISPLAY_CACHE_ROOT": "/app/storage-local/photo-display",
    "TRAEFIK_DYNAMIC_CONFIG_DIR": "/app/traefik_dynamic",
}


def _worker_number() -> int:
    match = re.fullmatch(r"gw(\d+)", WORKER)
    if not match:
        raise RuntimeError(f"Unerwartete xdist-Worker-ID: {WORKER!r}")
    return int(match.group(1))


def _clone_database() -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from sqlalchemy.pool import NullPool

    url = make_url(os.environ["DATABASE_URL"])
    template = url.database
    clone = f"{template}_{WORKER}"
    admin = create_engine(url.set(database="postgres"), poolclass=NullPool, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            quoted_clone = conn.dialect.identifier_preparer.quote(clone)
            quoted_template = conn.dialect.identifier_preparer.quote(template)
            conn.execute(text(f"DROP DATABASE IF EXISTS {quoted_clone} WITH (FORCE)"))  # sql-ok: Name aus DATABASE_URL + Worker-ID, quotiert
            conn.execute(text(f"CREATE DATABASE {quoted_clone} TEMPLATE {quoted_template}"))  # sql-ok: wie oben
            # Datenbank-Rechte (datacl) gehören zur Datenbank, nicht zum Inhalt - übertragen.
            has_acl = conn.execute(text("SELECT datacl IS NOT NULL FROM pg_database WHERE datname = :t"), {"t": template}).scalar()
            if has_acl:
                conn.execute(text(f"REVOKE ALL ON DATABASE {quoted_clone} FROM PUBLIC"))  # sql-ok: wie oben
                grants = conn.execute(
                    text(
                        "SELECT a.privilege_type, COALESCE(r.rolname, 'PUBLIC') "
                        "FROM pg_database d CROSS JOIN LATERAL aclexplode(d.datacl) a "
                        "LEFT JOIN pg_roles r ON r.oid = a.grantee WHERE d.datname = :t"
                    ),
                    {"t": template},
                ).all()
                for privilege, role in grants:
                    grantee = "PUBLIC" if role == "PUBLIC" else conn.dialect.identifier_preparer.quote(role)
                    conn.execute(text(f"GRANT {privilege} ON DATABASE {quoted_clone} TO {grantee}"))  # sql-ok: Werte aus pg_database/pg_roles
    finally:
        admin.dispose()

    worker_engine = create_engine(url.set(database=clone), poolclass=NullPool)
    try:
        with worker_engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE storage_profile SET prefix = CASE WHEN COALESCE(prefix, '') = '' THEN :w "
                    "ELSE rtrim(prefix, '/') || '-' || :w END WHERE is_builtin"
                ),
                {"w": WORKER},
            )
    finally:
        worker_engine.dispose()

    for name in _DB_URL_VARS:
        value = os.environ.get(name)
        if value and make_url(value).database == template:
            os.environ[name] = make_url(value).set(database=clone).render_as_string(hide_password=False)


def _separate_redis(number: int) -> None:
    index = number + 1  # 0 bleibt seriellen Läufen
    if index > 15:
        raise RuntimeError("Mehr als 15 xdist-Worker: Redis hat nur 16 Datenbanken")
    for name in _REDIS_URL_VARS:
        value = os.environ.get(name)
        if value:
            os.environ[name] = re.sub(r"(redis[s]?://[^/]+)(/\d+)?(\?.*)?$", lambda m: f"{m.group(1)}/{index}{m.group(3) or ''}", value)


def _separate_paths() -> None:
    # Ganzen Pfad unter einen Worker-Ordner hängen statt den Worker anzuhängen: die Ordner liegen
    # teils ineinander (UPLOAD_ROOT unter STORAGE_ROOT, upload_pipeline rechnet relativ) - die
    # Verschachtelung bleibt so erhalten.
    root = os.path.join(tempfile.gettempdir(), f"hocx-xdist-{WORKER}")
    for name, default in _PATH_VARS.items():
        os.environ[name] = root + os.path.abspath(os.environ.get(name) or default)


def isolate_worker() -> None:
    if not WORKER:
        return
    number = _worker_number()
    _clone_database()
    _separate_redis(number)
    _separate_paths()
