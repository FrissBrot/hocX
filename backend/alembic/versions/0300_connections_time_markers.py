"""Externe Quellen und Zeitmarker (Plan «Connections, externe Zeitmarker, eCamp3», hocX 1.7).

- ``integration_connection``: Verbindung **eines Vereins** zu einem Anbieter (zuerst eCamp3).
  ``auth_mode``: ``once`` (Passwort nur für einen Abruf, nie gespeichert), ``stored`` (Passwort und
  Sitzung verschlüsselt mit ``CONNECTIONS_SECRET_KEY``, automatischer Abgleich, nur mit
  ausdrücklicher Zustimmung ``consent_at``) oder ``file`` (nur Programmdatei hochladen). CHECKs
  erzwingen: Geheimnisse nur bei ``stored``, gespeichertes Passwort nur mit Zustimmung.
  Wird das Konto der einrichtenden Person gelöscht (``created_by`` → NULL), löscht ein Trigger
  Passwort, Sitzung und die eCamp-Anmeldeadresse (``account_label``) und pausiert die Verbindung - das Passwort gehört zu ihrem eCamp-Konto.
- ``integration_source``: ein Teil einer Verbindung (z. B. ein eCamp-Lager).
- ``time_marker``: Zeitraum mit Titel (Lager, Aktivität …), extern, manuell oder per CSV.
  Zeiten als Wanduhrzeit im UTC-Feld wie ``stored_file.exif_taken_at`` («floating»), ``tz`` nennt
  die gemeinte Zone.
- ``photo_time_marker_link``: Foto ↔ Zeitmarker (n:m), Status ``auto``/``confirmed``/``rejected``.
- Alle Tabellen: ``tenant_id`` NOT NULL, RLS ``tenant_isolation`` (wie 0281), zusammengesetzte FKs.
- Fotosuche: ``hocx_photo_search_refresh`` nimmt die Titel der zugeordneten Aktivitäten in die
  starken Begriffe auf (Gewicht wie Termin), aufbauend auf dem Stand 0260 (Keywords, Orte);
  Trigger auf Links und Markertitel.
- Neue Berechtigung ``integrations.manage`` (Standard nur Rolle «admin» über ``all_permissions``,
  ``hocx_seed_tenant_roles`` bleibt unverändert wie 0230).

Revision ID: 0300_connections_time_markers
Revises: 0293_import_google_export_format
Create Date: 2026-11-27
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "0300_connections_time_markers"
down_revision = "0293_import_google_export_format"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
TABLES = ("integration_connection", "integration_source", "time_marker", "photo_time_marker_link")

# Anker in hocx_photo_search_refresh (Stand 0260); die Migration prüft, dass beide genau einmal vorkommen.
_CTX_OLD = "concat_ws(' ', g.txt, pr.txt, wi.txt, su.txt, ex.txt, al.txt) AS ctx_text"
_CTX_NEW = "concat_ws(' ', g.txt, pr.txt, wi.txt, su.txt, ex.txt, al.txt, tm.txt) AS ctx_text"
_WHERE_OLD = "             WHERE sf.id = ANY(p_ids)"
_WHERE_NEW = """              LEFT JOIN LATERAL (
                  -- Aktivitäten (Zeitmarker, 0300): automatisch oder bestätigt, nicht abgelehnt/gelöscht
                  SELECT string_agg(m.title, ' ') AS txt
                    FROM photo_time_marker_link l
                    JOIN time_marker m ON m.id = l.marker_id AND m.tenant_id = l.tenant_id
                   WHERE l.stored_file_id = sf.id AND l.tenant_id = sf.tenant_id
                     AND l.state <> 'rejected' AND m.deleted_at IS NULL
              ) tm ON true
             WHERE sf.id = ANY(p_ids)"""

# Zuordnung Foto ↔ Zeitmarker (services/connections/matching.py erklärt die Regeln). Einzige
# Stelle der Regel: beide Funktionen werden vom Backend aufgerufen und von Triggern auf stored_file
# (jede Änderung der Aufnahmezeit, egal aus welchem Weg: Upload, Abgabebox, Import, Korrektur,
# Rückgängig, Backfill) - so bleibt die Zuordnung ohne Aufruf an jeder Stelle aktuell.
_MOMENT = (
    "(CASE WHEN sf.capture_corrected_at IS NOT NULL "
    "THEN CASE WHEN sf.capture_corrected_has_time THEN sf.capture_corrected_at END "
    "ELSE sf.exif_taken_at END)"
)
_DAY = "((coalesce(sf.capture_corrected_at, sf.exif_taken_at) AT TIME ZONE 'UTC')::date)"
_MATCH = (
    "m.deleted_at IS NULL AND m.tenant_id = sf.tenant_id AND ("
    f"(NOT m.all_day AND {_MOMENT} >= m.starts_at AND {_MOMENT} < m.ends_at) OR "
    f"(m.all_day AND {_DAY} >= (m.starts_at AT TIME ZONE 'UTC')::date AND {_DAY} < (m.ends_at AT TIME ZONE 'UTC')::date))"
)
_ELIGIBLE = "sf.deleted_at IS NULL AND sf.mime_type LIKE 'image/%'"
MATCH_FUNCTIONS_SQL = f"""
CREATE OR REPLACE FUNCTION public.hocx_time_marker_relink_files(p_ids bigint[]) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        removed integer;
        added integer;
    BEGIN
        IF p_ids IS NULL OR cardinality(p_ids) = 0 THEN
            RETURN 0;
        END IF;
        -- Schnellweg: Mandanten ohne Zeitmarker (die meisten Uploads)
        IF NOT EXISTS (SELECT 1 FROM stored_file sf JOIN time_marker m ON m.tenant_id = sf.tenant_id WHERE sf.id = ANY(p_ids))
           AND NOT EXISTS (SELECT 1 FROM photo_time_marker_link l WHERE l.stored_file_id = ANY(p_ids)) THEN
            RETURN 0;
        END IF;
        DELETE FROM photo_time_marker_link l
         WHERE l.state = 'auto' AND l.stored_file_id = ANY(p_ids)
           AND NOT EXISTS (SELECT 1 FROM stored_file sf JOIN time_marker m ON m.id = l.marker_id
                            WHERE sf.id = l.stored_file_id AND sf.tenant_id = l.tenant_id AND {_ELIGIBLE} AND {_MATCH});
        GET DIAGNOSTICS removed = ROW_COUNT;
        INSERT INTO photo_time_marker_link (tenant_id, stored_file_id, marker_id, state)
        SELECT sf.tenant_id, sf.id, m.id, 'auto'
          FROM stored_file sf JOIN time_marker m ON m.tenant_id = sf.tenant_id
         WHERE sf.id = ANY(p_ids) AND {_ELIGIBLE} AND {_MATCH}
        ON CONFLICT DO NOTHING;
        GET DIAGNOSTICS added = ROW_COUNT;
        RETURN removed + added;
    END;
    $$;

CREATE OR REPLACE FUNCTION public.hocx_time_marker_relink_markers(p_ids uuid[]) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        removed integer;
        added integer;
    BEGIN
        IF p_ids IS NULL OR cardinality(p_ids) = 0 THEN
            RETURN 0;
        END IF;
        DELETE FROM photo_time_marker_link l
         WHERE l.state = 'auto' AND l.marker_id = ANY(p_ids)
           AND NOT EXISTS (SELECT 1 FROM stored_file sf JOIN time_marker m ON m.id = l.marker_id
                            WHERE sf.id = l.stored_file_id AND sf.tenant_id = l.tenant_id AND {_ELIGIBLE} AND {_MATCH});
        GET DIAGNOSTICS removed = ROW_COUNT;
        -- Vorfilter auf das Zeitfenster (ein Tag Rand für ganztägige Marker), keine Vollneuberechnung
        INSERT INTO photo_time_marker_link (tenant_id, stored_file_id, marker_id, state)
        SELECT sf.tenant_id, sf.id, m.id, 'auto'
          FROM time_marker m
          JOIN stored_file sf ON sf.tenant_id = m.tenant_id
           AND coalesce(sf.capture_corrected_at, sf.exif_taken_at) >= m.starts_at - interval '1 day'
           AND coalesce(sf.capture_corrected_at, sf.exif_taken_at) < m.ends_at + interval '1 day'
         WHERE m.id = ANY(p_ids) AND {_ELIGIBLE} AND {_MATCH}
        ON CONFLICT DO NOTHING;
        GET DIAGNOSTICS added = ROW_COUNT;
        RETURN removed + added;
    END;
    $$;

CREATE OR REPLACE FUNCTION public.hocx_time_marker_touch_stored_file() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $$
    BEGIN
        IF TG_OP = 'INSERT' THEN
            PERFORM public.hocx_time_marker_relink_files(ARRAY(
                SELECT n.id FROM nt n WHERE coalesce(n.capture_corrected_at, n.exif_taken_at) IS NOT NULL));
        ELSE
            PERFORM public.hocx_time_marker_relink_files(ARRAY(
                SELECT n.id FROM nt n JOIN ot o ON o.id = n.id
                 WHERE (n.capture_corrected_at, n.capture_corrected_has_time, n.exif_taken_at, n.deleted_at, n.mime_type)
                       IS DISTINCT FROM (o.capture_corrected_at, o.capture_corrected_has_time, o.exif_taken_at, o.deleted_at, o.mime_type)));
        END IF;
        RETURN NULL;
    END;
    $$;
"""  # sql-ok: nur feste SQL-Bausteine dieses Moduls

# Statement-Trigger wie 0204: welche stored_file-IDs eine Änderung betrifft (nur feste Bausteine)
# Alle SECURITY-DEFINER-Funktionen dieser Migration (EXECUTE wird PUBLIC entzogen, siehe upgrade)
DEFINER_FUNCTIONS = (
    "hocx_time_marker_relink_files(bigint[])",
    "hocx_time_marker_relink_markers(uuid[])",
    "hocx_time_marker_touch_stored_file()",
    "hocx_photo_time_marker_link_tenant_check()",
    "hocx_photo_search_touch_photo_time_marker_link()",
    "hocx_photo_search_touch_time_marker()",
)

SEARCH_TRIGGERS: dict[str, dict[str, str]] = {
    "photo_time_marker_link": {
        "INSERT": "SELECT stored_file_id FROM nt",
        "UPDATE": "SELECT stored_file_id FROM nt UNION SELECT stored_file_id FROM ot",
        "DELETE": "SELECT stored_file_id FROM ot",
    },
    "time_marker": {
        "UPDATE": (
            "SELECT l.stored_file_id FROM nt n JOIN ot o ON o.id = n.id "
            "AND (n.title, n.deleted_at) IS DISTINCT FROM (o.title, o.deleted_at) "
            "JOIN photo_time_marker_link l ON l.marker_id = n.id"
        ),
    },
}
_REFERENCING = {
    "INSERT": "REFERENCING NEW TABLE AS nt",
    "UPDATE": "REFERENCING OLD TABLE AS ot NEW TABLE AS nt",
    "DELETE": "REFERENCING OLD TABLE AS ot",
}


def _load_migration(filename: str):
    """Frühere Migration als Modul laden (Dateiname beginnt mit einer Ziffer). Die geladenen
    Migrationen liefen produktiv und ändern sich nicht mehr (SECURITY-RULES 2.5)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _refresh_function_sql() -> str:
    """hocx_photo_search_refresh im Stand vor dieser Migration: 0204 mit den Keywords aus 0217 und
    den Ortsnamen aus 0260 (letzte Migration, die die Funktion ersetzt hat). Vom rohen 0204-Text
    auszugehen würde Keywords und Orte wieder aus dem Suchdokument entfernen."""
    functions = _load_migration("0260_photo_places.py")._search_functions_with_places()
    start = functions.index("CREATE OR REPLACE FUNCTION public.hocx_photo_search_refresh")
    end = functions.index("$$;", functions.index("END;", start)) + 3
    return functions[start:end]


def _patched_refresh_sql() -> str:
    original = _refresh_function_sql()
    if original.count(_CTX_OLD) != 1 or original.count(_WHERE_OLD) != 1 or "kw_text" not in original or "place_text" not in original:
        raise RuntimeError("Suchfunktion unerwartet: Anker, Keywords (0217) oder Orte (0260) fehlen")
    return original.replace(_CTX_OLD, _CTX_NEW).replace(_WHERE_OLD, _WHERE_NEW)


def _search_trigger_sql(table: str, events: dict[str, str]) -> list[str]:
    function = f"hocx_photo_search_touch_{table}"
    branches = "\n".join(
        f"""        {'IF' if index == 0 else 'ELSIF'} TG_OP = '{event}' THEN
            PERFORM public.hocx_photo_search_refresh(ARRAY(SELECT DISTINCT x.id FROM ({query}) AS x(id) WHERE x.id IS NOT NULL));"""
        for index, (event, query) in enumerate(events.items())
    )
    statements = [
        f"""
CREATE OR REPLACE FUNCTION public.{function}() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
    AS $$
    BEGIN
{branches}
        END IF;
        RETURN NULL;
    END;
    $$;
"""  # sql-ok: nur feste Tabellennamen und SQL-Bausteine aus diesem Modul
    ]
    for event in events:
        statements.append(
            f"CREATE TRIGGER trg_photo_search_{event.lower()} AFTER {event} ON public.{table} "
            f"{_REFERENCING[event]} FOR EACH STATEMENT EXECUTE FUNCTION public.{function}()"  # sql-ok: feste Bezeichner
        )
    return statements


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE integration_connection (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            provider text NOT NULL,
            display_name text NOT NULL,
            status text NOT NULL DEFAULT 'active',
            auth_mode text NOT NULL,
            instance_host text NOT NULL,
            account_label text,
            secret_encrypted text,
            session_encrypted text,
            session_expires_at timestamptz,
            consent_at timestamptz,
            consent_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            sync_interval_minutes integer NOT NULL DEFAULT 180,
            next_sync_at timestamptz,
            failure_count integer NOT NULL DEFAULT 0,
            last_attempt_at timestamptz,
            last_success_at timestamptz,
            last_error_code text,
            last_error_at timestamptz,
            paused_at timestamptz,
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_integration_connection_provider CHECK (provider IN ('ecamp3')),
            CONSTRAINT ck_integration_connection_status CHECK (status IN ('active', 'paused', 'needs_reauth', 'error', 'disabled')),
            CONSTRAINT ck_integration_connection_auth_mode CHECK (auth_mode IN ('once', 'stored', 'file')),
            CONSTRAINT ck_integration_connection_secret_mode CHECK (
                auth_mode = 'stored' OR (secret_encrypted IS NULL AND session_encrypted IS NULL)
            ),
            CONSTRAINT ck_integration_connection_secret_consent CHECK (secret_encrypted IS NULL OR consent_at IS NOT NULL),
            CONSTRAINT ck_integration_connection_interval CHECK (sync_interval_minutes BETWEEN 60 AND 1440),
            CONSTRAINT ck_integration_connection_name CHECK (char_length(display_name) BETWEEN 1 AND 200),
            CONSTRAINT uq_integration_connection_tenant_id UNIQUE (tenant_id, id)
        )
        """
    )
    op.execute("CREATE INDEX idx_integration_connection_tenant ON integration_connection (tenant_id, created_at)")
    op.execute(
        "CREATE INDEX idx_integration_connection_due ON integration_connection (next_sync_at) "
        "WHERE auth_mode = 'stored' AND status = 'active'"
    )
    # Konto der einrichtenden Person gelöscht: ihr (eCamp-)Passwort gehört nicht dem Verein
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_integration_connection_creator_gone() RETURNS trigger
            LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
            BEGIN
                IF NEW.created_by IS NULL AND OLD.created_by IS NOT NULL THEN
                    NEW.secret_encrypted := NULL;
                    NEW.session_encrypted := NULL;
                    NEW.session_expires_at := NULL;
                    -- Anmeldeadresse des gelöschten Kontos (Personenbezug) nicht beim Verein belassen
                    NEW.account_label := NULL;
                    IF NEW.auth_mode = 'stored' THEN
                        NEW.status := 'paused';
                        NEW.paused_at := now();
                        NEW.last_error_code := 'creator_removed';
                        NEW.last_error_at := now();
                    END IF;
                END IF;
                RETURN NEW;
            END;
            $$;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_integration_connection_creator_gone BEFORE UPDATE OF created_by ON integration_connection "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_integration_connection_creator_gone()"
    )

    op.execute(
        """
        CREATE TABLE integration_source (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id uuid NOT NULL,
            external_id text NOT NULL,
            title text NOT NULL,
            url text,
            mode text NOT NULL DEFAULT 'markers',
            enabled boolean NOT NULL DEFAULT true,
            marker_count integer NOT NULL DEFAULT 0,
            content_hash text,
            missing_counts jsonb NOT NULL DEFAULT '{}'::jsonb,
            last_attempt_at timestamptz,
            last_success_at timestamptz,
            last_error_code text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_integration_source_connection FOREIGN KEY (tenant_id, connection_id)
                REFERENCES integration_connection (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_integration_source_mode CHECK (mode IN ('markers', 'projected', 'copied')),
            CONSTRAINT uq_integration_source_external UNIQUE (tenant_id, connection_id, external_id),
            CONSTRAINT uq_integration_source_tenant_id UNIQUE (tenant_id, id)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE time_marker (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            source_id uuid,
            origin text NOT NULL,
            external_id text,
            parent_id uuid,
            kind text NOT NULL DEFAULT 'activity',
            title text NOT NULL,
            description text,
            location text,
            url text,
            starts_at timestamptz NOT NULL,
            ends_at timestamptz NOT NULL,
            tz text NOT NULL DEFAULT 'Europe/Zurich',
            all_day boolean NOT NULL DEFAULT false,
            metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
            content_hash text,
            external_updated_at timestamptz,
            last_synced_at timestamptz,
            deleted_at timestamptz,
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_time_marker_source FOREIGN KEY (tenant_id, source_id)
                REFERENCES integration_source (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_time_marker_parent FOREIGN KEY (tenant_id, parent_id)
                REFERENCES time_marker (tenant_id, id) ON DELETE SET NULL (parent_id),
            CONSTRAINT ck_time_marker_origin CHECK (origin IN ('external', 'manual', 'csv')),
            CONSTRAINT ck_time_marker_kind CHECK (kind IN ('period', 'day', 'activity', 'event', 'other')),
            CONSTRAINT ck_time_marker_external CHECK (origin <> 'external' OR (source_id IS NOT NULL AND external_id IS NOT NULL)),
            CONSTRAINT ck_time_marker_range CHECK (ends_at > starts_at),
            CONSTRAINT ck_time_marker_title CHECK (char_length(title) BETWEEN 1 AND 300),
            CONSTRAINT uq_time_marker_tenant_id UNIQUE (tenant_id, id)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_time_marker_external ON time_marker (tenant_id, source_id, external_id) "
        "WHERE external_id IS NOT NULL"
    )
    op.execute("CREATE INDEX idx_time_marker_range ON time_marker (tenant_id, starts_at, ends_at) WHERE deleted_at IS NULL")
    op.execute("CREATE INDEX idx_time_marker_source ON time_marker (source_id) WHERE source_id IS NOT NULL")

    op.execute(
        """
        CREATE TABLE photo_time_marker_link (
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            stored_file_id bigint NOT NULL REFERENCES stored_file(id) ON DELETE CASCADE,
            marker_id uuid NOT NULL,
            state text NOT NULL DEFAULT 'auto',
            decided_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, stored_file_id, marker_id),
            CONSTRAINT fk_photo_time_marker_link_marker FOREIGN KEY (tenant_id, marker_id)
                REFERENCES time_marker (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_photo_time_marker_link_state CHECK (state IN ('auto', 'confirmed', 'rejected'))
        )
        """
    )
    op.execute("CREATE INDEX idx_photo_time_marker_link_marker ON photo_time_marker_link (tenant_id, marker_id) WHERE state <> 'rejected'")
    op.execute("CREATE INDEX idx_photo_time_marker_link_file ON photo_time_marker_link (stored_file_id)")
    # Foto und Zeitmarker immer im selben Mandanten (stored_file hat kein UNIQUE (tenant_id, id))
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_photo_time_marker_link_tenant_check() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM stored_file sf WHERE sf.id = NEW.stored_file_id AND sf.tenant_id = NEW.tenant_id) THEN
                    RAISE EXCEPTION 'photo_time_marker_link: Datei gehört nicht zum Mandanten' USING ERRCODE = '23503';
                END IF;
                RETURN NEW;
            END;
            $$;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_photo_time_marker_link_tenant BEFORE INSERT OR UPDATE OF stored_file_id, tenant_id "
        "ON photo_time_marker_link FOR EACH ROW EXECUTE FUNCTION public.hocx_photo_time_marker_link_tenant_check()"
    )

    for table in TABLES:
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy und Tabellennamen
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname

    op.execute(MATCH_FUNCTIONS_SQL)
    op.execute(
        "CREATE TRIGGER trg_time_marker_relink_insert AFTER INSERT ON public.stored_file "
        "REFERENCING NEW TABLE AS nt FOR EACH STATEMENT EXECUTE FUNCTION public.hocx_time_marker_touch_stored_file()"
    )
    op.execute(
        "CREATE TRIGGER trg_time_marker_relink_update AFTER UPDATE ON public.stored_file "
        "REFERENCING OLD TABLE AS ot NEW TABLE AS nt FOR EACH STATEMENT EXECUTE FUNCTION public.hocx_time_marker_touch_stored_file()"
    )

    # Fotosuche: Aktivitätstitel als starke Begriffe
    op.execute(_patched_refresh_sql())
    for table, events in SEARCH_TRIGGERS.items():
        for statement in _search_trigger_sql(table, events):
            op.execute(statement)

    # SECURITY-DEFINER-Funktionen nie für PUBLIC (SECURITY-RULES 2.4): sonst dürfte jede Rolle der
    # Datenbank (z. B. hocx_geo, hocx_abgabebox) sie ausführen. Trigger feuern ohne EXECUTE-Recht
    # der auslösenden Rolle; direkt ruft nur das Backend (hocx_app) die beiden Relink-Funktionen
    # auf (services/connections/matching.py).
    for function in DEFINER_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION public.{function} FROM PUBLIC")  # sql-ok: feste Signaturen
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_app') THEN
                GRANT EXECUTE ON FUNCTION public.hocx_time_marker_relink_files(bigint[]) TO hocx_app;
                GRANT EXECUTE ON FUNCTION public.hocx_time_marker_relink_markers(uuid[]) TO hocx_app;
            END IF;
        END
        $$
        """
    )

    op.execute("INSERT INTO permission (key) VALUES ('integrations.manage') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM tenant_role_permission WHERE permission_key = 'integrations.manage'")
    op.execute("DELETE FROM permission WHERE key = 'integrations.manage'")
    for table in SEARCH_TRIGGERS:
        op.execute(f"DROP FUNCTION IF EXISTS public.hocx_photo_search_touch_{table}() CASCADE")  # sql-ok: feste Namen
    op.execute(_refresh_function_sql())
    op.execute("DROP TRIGGER IF EXISTS trg_time_marker_relink_insert ON public.stored_file")
    op.execute("DROP TRIGGER IF EXISTS trg_time_marker_relink_update ON public.stored_file")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_time_marker_touch_stored_file()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_time_marker_relink_files(bigint[])")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_time_marker_relink_markers(uuid[])")
    op.execute("DROP TABLE IF EXISTS photo_time_marker_link")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_photo_time_marker_link_tenant_check()")
    op.execute("DROP TABLE IF EXISTS time_marker")
    op.execute("DROP TABLE IF EXISTS integration_source")
    op.execute("DROP TABLE IF EXISTS integration_connection")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_integration_connection_creator_gone()")
