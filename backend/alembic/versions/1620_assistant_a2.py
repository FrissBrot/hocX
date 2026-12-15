"""KI-Assistent A2 Kern: Datenfragen (hocX 1.17)

Plan: audit-reports/plans/release-1.17/ki-assistent-A2-B-PRUEFUNG.md (1.2-1.4, 2, 5, 8 «A2 Kern»,
Entscheide 14.12.2026, Grundsatz Anonymisierung).

1. **Freigaben** («aus» als Standard auf jeder Ebene):
   - ``assistant_platform.data_availability`` (``none``/``pilot``/``all``, Standard ``none``; dieselbe
     Pilot-Liste wie die Hilfe) und die schriftliche Bestätigung des Anbieters
     (``provider_confirmed_on``, ``provider_confirmed_ref``). Ein CHECK verlangt beides, bevor die
     Verfügbarkeit von ``none`` weggestellt werden kann.
   - ``assistant_tenant.data_enabled`` (zweites Opt-in der Organisation, Standard aus),
     ``data_areas`` (Bereiche einzeln abwählbar), ``data_confidential`` (vertrauliche Inhalte nur mit
     Bestätigung je Frage, Standard aus).
   - Recht ``assistant.data`` («Assistent: Fragen zu Daten»): beim Update jede Rolle, die
     ``assistant.use`` hat (Standard- und eigene Rollen; admin hat keine Zeilen = alle Rechte), dazu
     die Seed-Funktion der Standardrollen.
2. **Zählzeile** ``assistant_question``: Stufe der Frage (``S``/``M``/``L``), Anzahl Werkzeugaufrufe,
   ob vertrauliche Inhalte bestätigt wurden, Anzahl gesendeter Platzhalter je Typ (ANON ``counts()``,
   nur Zahlen) und die Ergebnisse ``data_off``, ``data_unfinished``, ``cancelled``. Weiterhin keine
   Inhalte.
3. **Eigene Datenbankrolle ``hocx_assistant``** (Offen aus T0, Grundsatz Anonymisierung): Die
   Werkzeug-Phase einer Datenfrage lief bisher per ``SET LOCAL ROLE hocx_connector`` (1590). Damit ein
   späteres Opt-in «vertraulich» des Connectors den Assistenten nie mitöffnet und der Assistent
   «vertraulich» nur nach Bestätigung je Frage sieht, bekommt er eine eigene, nur lesende Rolle:
   - dieselben Leserechte wie ``hocx_connector`` (Tabellen, Spalten, Funktionen; ohne dessen eigene
     Tabellen ``claude_*``), Schreiben nur ``INSERT`` ins Fehlerprotokoll;
   - jede Policy mit Rollenliste, die ``hocx_connector`` nennt, nennt auch ``hocx_assistant``
     (``tests/test_connector_db_role.py`` prüft das künftig für beide Rollen);
   - eigene RESTRICTIVE-Policies auf ``protocol``, ``event``, ``stored_file``, ``protocol_search_doc``
     und ``event_attendance``: höchstens die Stufe aus ``hocx_assistant_max_level()`` - «intern», nur
     wenn die Werkzeug-Session ``hocx.assistant_level = 2`` setzt (bestätigte Frage) «vertraulich»;
     nie darüber;
   - ``hocx_app`` wird Mitglied mit ``INHERIT FALSE, SET TRUE`` (wie 1590) und verliert die
     Mitgliedschaft in ``hocx_connector`` (nicht mehr gebraucht). Achtung: Rollen und Mitgliedschaften
     gelten clusterweit - eine zweite Datenbank im selben Cluster mit Code vor 1620 verliert damit
     die Werkzeug-Rolle (Datenfragen schlagen dort geschlossen fehl). Full-Restore in einen neuen
     Cluster legt die Rolle an (``backup/restore_core.ensure_app_roles``).
   Die Rolle ist ``NOLOGIN`` (``SET ROLE`` braucht kein Passwort, kein neues Secret).

Revision ID: 1620_assistant_a2
Revises: 1520_list_profile
Create Date: 2026-12-15
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "1620_assistant_a2"
down_revision = "1520_list_profile"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
CONNECTOR = "hocx_connector"
ROLE = "hocx_assistant"
PERMISSION = "assistant.data"
AREAS = ("protocols", "todos", "events", "files")
LEVEL_FUNCTION = "public.hocx_assistant_max_level()"
LEVEL = f"(SELECT {LEVEL_FUNCTION})"
# RESTRICTIVE-Policies der Rolle (Tabelle -> (Name, Bedingung)); dieselben Tabellen wie die
# Obergrenzen des Connectors (1220, 1240, 1610), aber mit der Stufe aus der Werkzeug-Session
LEVEL_POLICIES: dict[str, tuple[str, str]] = {
    # Protokolle: der Connector hat hier keine Datenbank-Grenze (nur im Code); der Assistent schon
    "protocol": ("protocol_classification_assistant", f"GREATEST(classification, classification_min) <= {LEVEL}"),
    "event": ("event_classification_assistant", f"GREATEST(classification, classification_min) <= {LEVEL}"),
    "stored_file": ("stored_file_classification_assistant", f"GREATEST(classification, classification_min) <= {LEVEL}"),
    "protocol_search_doc": (
        "protocol_search_doc_assistant_level",
        "EXISTS (SELECT 1 FROM public.protocol p WHERE p.id = protocol_search_doc.protocol_id "
        f"AND GREATEST(p.classification, p.classification_min) <= {LEVEL})",
    ),
    "event_attendance": (
        "event_attendance_assistant_level",
        "EXISTS (SELECT 1 FROM public.event e WHERE e.id = event_attendance.event_id AND e.tenant_id = event_attendance.tenant_id "
        f"AND GREATEST(e.classification, e.classification_min) <= {LEVEL})",
    ),
}
# RESTRICTIVE-Policies des Connectors, die der Assistent NICHT übernimmt (er hat eigene, oben)
CONNECTOR_LEVEL_POLICIES = (
    "event_classification_connector", "stored_file_classification_connector",
    "protocol_search_doc_connector_level", "event_attendance_connector_level",
)


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv, ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M1200 = _load("1200_event_attendance.py")
# Seed der Standardrollen: Stand 1200 plus assistant.data für jede Rolle mit assistant.use
PREVIOUS_SYSTEM_ROLES: dict[str, tuple[str, ...]] = dict(_M1200.SYSTEM_ROLES)
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    role: (*keys, PERMISSION) if "assistant.use" in keys else keys for role, keys in PREVIOUS_SYSTEM_ROLES.items()
}


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def _settings() -> None:
    op.execute(
        "ALTER TABLE assistant_platform "
        "ADD COLUMN data_availability text NOT NULL DEFAULT 'none', "
        "ADD COLUMN provider_confirmed_on date, "
        "ADD COLUMN provider_confirmed_ref text, "
        "ADD CONSTRAINT ck_assistant_platform_data_availability CHECK (data_availability IN ('none', 'pilot', 'all')), "
        "ADD CONSTRAINT ck_assistant_platform_provider_ref CHECK (provider_confirmed_ref IS NULL "
        "OR length(provider_confirmed_ref) BETWEEN 1 AND 200), "
        # Ohne schriftliche Bestätigung des Anbieters bleiben Datenfragen bei «niemand»
        "ADD CONSTRAINT ck_assistant_platform_data_confirmed CHECK (data_availability = 'none' "
        "OR (provider_confirmed_on IS NOT NULL AND provider_confirmed_ref IS NOT NULL))"
    )
    areas = ", ".join(f"'{area}'" for area in AREAS)
    op.execute(
        "ALTER TABLE assistant_tenant "
        "ADD COLUMN data_enabled boolean NOT NULL DEFAULT false, "
        f"ADD COLUMN data_areas text[] NOT NULL DEFAULT ARRAY[{areas}]::text[], "  # sql-ok: feste Bereiche aus dieser Migration
        "ADD COLUMN data_confidential boolean NOT NULL DEFAULT false, "
        f"ADD CONSTRAINT ck_assistant_tenant_data_areas CHECK (data_areas <@ ARRAY[{areas}]::text[]), "  # sql-ok: wie oben
        # Vertraulich nur zusammen mit Datenfragen
        "ADD CONSTRAINT ck_assistant_tenant_data_confidential CHECK (NOT data_confidential OR data_enabled)"
    )
    op.execute(
        "ALTER TABLE assistant_question "
        "ADD COLUMN stage text, "
        "ADD COLUMN tool_calls smallint NOT NULL DEFAULT 0, "
        "ADD COLUMN confidential boolean NOT NULL DEFAULT false, "
        "ADD COLUMN placeholders jsonb, "
        "ADD CONSTRAINT ck_assistant_question_stage CHECK (stage IS NULL OR stage IN ('S', 'M', 'L')), "
        "ADD CONSTRAINT ck_assistant_question_tool_calls CHECK (tool_calls BETWEEN 0 AND 100), "
        "ADD CONSTRAINT ck_assistant_question_placeholders CHECK (placeholders IS NULL OR jsonb_typeof(placeholders) = 'object')"
    )
    op.execute("ALTER TABLE assistant_question DROP CONSTRAINT ck_assistant_question_outcome")
    op.execute(
        "ALTER TABLE assistant_question ADD CONSTRAINT ck_assistant_question_outcome CHECK (outcome IN ("
        "'answered', 'no_source', 'refused', 'greeting', 'data_later', 'error', 'data_off', 'data_unfinished', 'cancelled'))"
    )


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _permission() -> None:
    op.execute(f"INSERT INTO permission (key) VALUES ({_quote(PERMISSION)}) ON CONFLICT DO NOTHING")  # sql-ok: Literal aus dieser Migration
    # Jede Rolle mit «Assistent nutzen» (Standard- und eigene Rollen) - Entscheid 14.12. Frage 6
    op.execute(
        "INSERT INTO public.tenant_role_permission (role_id, permission_key) "
        f"SELECT p.role_id, {_quote(PERMISSION)} FROM public.tenant_role_permission p "  # sql-ok: Literal aus dieser Migration
        "WHERE p.permission_key = 'assistant.use' ON CONFLICT DO NOTHING"
    )
    op.execute(_M1200._seed_function(SYSTEM_ROLES))


def _role() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
            END IF;
        END
        $$;
        """  # sql-ok: fester Rollenname
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ROLE}")  # sql-ok: fester Rollenname
    # Stufe der Werkzeug-Session: «vertraulich» (2) nur, wenn die bestätigte Frage es setzt; sonst und
    # bei jedem anderen Wert «intern» (1). Nie darüber.
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION {LEVEL_FUNCTION} RETURNS integer
            LANGUAGE sql STABLE PARALLEL SAFE
            SET search_path = pg_catalog
        AS $$
            SELECT CASE WHEN current_setting('hocx.assistant_level', true) = '2' THEN 2 ELSE 1 END
        $$
        """  # sql-ok: feste Bezeichner
    )
    # Leserechte wie der Connector (ohne dessen eigene Tabellen); nur wenn die Rolle existiert
    op.execute(
        f"""
        DO $$
        DECLARE r record;
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{CONNECTOR}') THEN
                RETURN;
            END IF;
            FOR r IN
                SELECT DISTINCT c.relname
                  FROM pg_class c
                  JOIN pg_namespace n ON n.oid = c.relnamespace,
                       aclexplode(c.relacl) a
                 WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v')
                   AND a.grantee = '{CONNECTOR}'::regrole AND a.privilege_type = 'SELECT'
                   AND c.relname NOT LIKE 'claude\\_%'
            LOOP
                EXECUTE format('GRANT SELECT ON TABLE public.%I TO {ROLE}', r.relname);
            END LOOP;
            FOR r IN
                SELECT c.relname, string_agg(DISTINCT quote_ident(att.attname), ', ') AS cols
                  FROM pg_attribute att
                  JOIN pg_class c ON c.oid = att.attrelid
                  JOIN pg_namespace n ON n.oid = c.relnamespace,
                       aclexplode(att.attacl) a
                 WHERE n.nspname = 'public' AND NOT att.attisdropped AND att.attnum > 0
                   AND a.grantee = '{CONNECTOR}'::regrole AND a.privilege_type = 'SELECT'
                   AND c.relname NOT LIKE 'claude\\_%'
                 GROUP BY c.relname
            LOOP
                EXECUTE format('GRANT SELECT (%s) ON TABLE public.%I TO {ROLE}', r.cols, r.relname);
            END LOOP;
            FOR r IN
                SELECT DISTINCT p.oid::regprocedure AS fn
                  FROM pg_proc p
                  JOIN pg_namespace n ON n.oid = p.pronamespace,
                       aclexplode(p.proacl) a
                 WHERE n.nspname = 'public' AND a.grantee = '{CONNECTOR}'::regrole AND a.privilege_type = 'EXECUTE'
            LOOP
                EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO {ROLE}', r.fn);
            END LOOP;
        END
        $$;
        """  # sql-ok: feste Rollennamen
    )
    # Schreiben nur ins Fehlerprotokoll (executor.run_tool -> record_system_error)
    op.execute(_if_role(ROLE, f"GRANT INSERT ON TABLE public.system_error_log TO {ROLE}"))
    op.execute(
        f"""
        DO $$
        DECLARE seq text := pg_get_serial_sequence('public.system_error_log', 'id');
        BEGIN
            IF seq IS NOT NULL THEN
                EXECUTE format('GRANT USAGE ON SEQUENCE %s TO {ROLE}', seq);
            END IF;
        END
        $$;
        """  # sql-ok: fester Rollenname
    )
    op.execute(_policy_roles(add=True))
    for table, (name, condition) in LEVEL_POLICIES.items():
        op.execute(f"CREATE POLICY {name} ON public.{table} AS RESTRICTIVE FOR SELECT TO {ROLE} USING ({condition})")  # sql-ok: feste Bezeichner
    # Wechsel nur nach unten, ohne Erben (wie 1590); die Connector-Rolle braucht die App nicht mehr
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                GRANT {ROLE} TO {APP_ROLE} WITH INHERIT FALSE, SET TRUE, ADMIN FALSE;
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{CONNECTOR}') THEN
                    REVOKE {CONNECTOR} FROM {APP_ROLE};
                END IF;
            END IF;
        END
        $$;
        """  # sql-ok: feste Rollennamen
    )


def _policy_roles(*, add: bool) -> str:
    """Policies mit Rollenliste, die hocx_connector nennen (ausser dessen Stufen-Policies):
    hocx_assistant dazunehmen bzw. wieder entfernen. Wie 0371 (Liste aus pg_roles, quote_ident)."""
    excluded = ", ".join(f"'{name}'" for name in CONNECTOR_LEVEL_POLICIES)
    extra = f"\n        UNION SELECT quote_ident('{ROLE}')" if add else ""
    return f"""
    DO $$
    DECLARE
        pol record;
        roles text;
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}')
           OR NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{CONNECTOR}') THEN
            RETURN;
        END IF;
        FOR pol IN
            SELECT p.polname, c.relname, p.polroles, p.polpermissive
            FROM pg_policy p
            JOIN pg_class c ON c.oid = p.polrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND (SELECT oid FROM pg_roles WHERE rolname = '{CONNECTOR}') = ANY(p.polroles)
              AND p.polname NOT IN ({excluded})
        LOOP
            IF NOT pol.polpermissive THEN
                -- Eine neue RESTRICTIVE-Policy des Connectors muss hier bewusst entschieden werden
                RAISE EXCEPTION 'RESTRICTIVE-Policy % auf % ohne Entscheid für hocx_assistant', pol.polname, pol.relname;
            END IF;
            SELECT string_agg(name, ', ' ORDER BY name) INTO roles FROM (
                SELECT quote_ident(r.rolname) AS name FROM pg_roles r
                WHERE r.oid = ANY(pol.polroles) AND r.rolname <> '{ROLE}'{extra}
            ) AS listed;
            EXECUTE format('ALTER POLICY %I ON public.%I TO ', pol.polname, pol.relname) || roles;
        END LOOP;
    END
    $$;
    """  # sql-ok: feste Rollen- und Policy-Namen


def upgrade() -> None:
    _settings()
    _permission()
    _role()


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{CONNECTOR}') THEN
                    GRANT {CONNECTOR} TO {APP_ROLE} WITH INHERIT FALSE, SET TRUE, ADMIN FALSE;
                END IF;
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                    REVOKE {ROLE} FROM {APP_ROLE};
                END IF;
            END IF;
        END
        $$;
        """  # sql-ok: feste Rollennamen
    )
    for table, (name, _condition) in LEVEL_POLICIES.items():
        op.execute(f"DROP POLICY IF EXISTS {name} ON public.{table}")  # sql-ok: feste Bezeichner
    op.execute(_policy_roles(add=False))
    # Rechte der Rolle in dieser Datenbank entfernen; die Rolle selbst bleibt (clusterweit, wie 0371)
    op.execute(_if_role(ROLE, f"DROP OWNED BY {ROLE}"))
    op.execute(f"DROP FUNCTION IF EXISTS {LEVEL_FUNCTION}")  # sql-ok: fester Funktionsname
    op.execute(_M1200._seed_function(PREVIOUS_SYSTEM_ROLES))
    op.execute(f"DELETE FROM tenant_role_permission WHERE permission_key = {_quote(PERMISSION)}")  # sql-ok: Literal aus dieser Migration
    op.execute(f"DELETE FROM permission WHERE key = {_quote(PERMISSION)}")  # sql-ok: Literal aus dieser Migration
    op.execute(
        "DELETE FROM assistant_question WHERE outcome IN ('data_off', 'data_unfinished', 'cancelled')"
    )
    op.execute("ALTER TABLE assistant_question DROP CONSTRAINT ck_assistant_question_outcome")
    op.execute(
        "ALTER TABLE assistant_question ADD CONSTRAINT ck_assistant_question_outcome CHECK (outcome IN ("
        "'answered', 'no_source', 'refused', 'greeting', 'data_later', 'error'))"
    )
    op.execute(
        "ALTER TABLE assistant_question DROP CONSTRAINT IF EXISTS ck_assistant_question_stage, "
        "DROP CONSTRAINT IF EXISTS ck_assistant_question_tool_calls, DROP CONSTRAINT IF EXISTS ck_assistant_question_placeholders, "
        "DROP COLUMN IF EXISTS stage, DROP COLUMN IF EXISTS tool_calls, DROP COLUMN IF EXISTS confidential, "
        "DROP COLUMN IF EXISTS placeholders"
    )
    op.execute(
        "ALTER TABLE assistant_tenant DROP CONSTRAINT IF EXISTS ck_assistant_tenant_data_areas, "
        "DROP CONSTRAINT IF EXISTS ck_assistant_tenant_data_confidential, "
        "DROP COLUMN IF EXISTS data_enabled, DROP COLUMN IF EXISTS data_areas, DROP COLUMN IF EXISTS data_confidential"
    )
    op.execute(
        "ALTER TABLE assistant_platform DROP CONSTRAINT IF EXISTS ck_assistant_platform_data_availability, "
        "DROP CONSTRAINT IF EXISTS ck_assistant_platform_provider_ref, DROP CONSTRAINT IF EXISTS ck_assistant_platform_data_confirmed, "
        "DROP COLUMN IF EXISTS data_availability, DROP COLUMN IF EXISTS provider_confirmed_on, "
        "DROP COLUMN IF EXISTS provider_confirmed_ref"
    )
