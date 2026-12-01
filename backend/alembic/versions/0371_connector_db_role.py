"""Eigene Datenbankrolle ``hocx_connector`` für den Claude-Connector (hocX 1.9.1, Vorschlag aus
dem 1.8-Review, Security-Audit 2026-11-28 A-10).

Der Dienst ``claude-connector`` ist öffentlich erreichbar (OAuth, ``/mcp``) und liest nur. Bisher
verband er sich als ``hocx_app`` und hätte damit über einen Fehler in seinem Code jede Tabelle
ändern können. Die neue Rolle bekommt nur:

- ``SELECT`` auf die Tabellen, die Token-Prüfung, Rechte-/Feature-Prüfung und die Werkzeuge
  (Protokolle, Fotos, Übersicht) lesen (``READ_TABLES``); von ``user_mfa_factor`` nur ``id`` und
  ``user_id`` (keine Faktor-Geheimnisse),
- Schreibrechte nur auf ihre eigenen Tabellen: Tokens rotieren (``claude_connection_token``),
  Verbindung als benutzt bzw. widerrufen markieren (``claude_connection``), Zugriffsprotokoll
  (``claude_access_log``), Löschjournal beim Widerruf (``erasure_journal``, nur ``INSERT``) und das
  Fehlerprotokoll (``system_error_log``, nur ``INSERT``),
- ``EXECUTE`` auf ``storage_active_config(text)`` (Objektspeicher lesen) und auf die Funktionen,
  die die RLS-Policies selbst aufrufen.

Keine Default-Privilegien: eine neue Tabelle ist für den Connector erst lesbar, wenn eine Migration
sie ausdrücklich freigibt (``tests/test_connector_db_role.py`` prüft die Werkzeuge unter der Rolle).

RLS gilt wie für ``hocx_app`` (NOBYPASSRLS). Policies, die nur für bestimmte Rollen gelten
(``TO hocx_app, …``, z. B. der Papierkorb-Filter auf ``stored_file`` oder die offenen Policies
neben der Abgabebox), bekommen ``hocx_connector`` dazu - sonst sähe der Connector dort keine
Zeilen bzw. gelöschte Dateien. Der Test prüft, dass jede Policy für ``hocx_app`` auch
``hocx_connector`` nennt.

Passwort: ``CONNECTOR_DB_PASSWORD`` (Secret, ``deploy.sh``/``env_migrate.sh`` erzeugen es). Ohne
Passwort wird die Rolle ``NOLOGIN`` angelegt (Entwicklung, CI, Restore-Tests); der Dienst bleibt dann
bei ``APP_DATABASE_URL`` (Compose-Rückfall), bis ein Passwort gesetzt ist.

Revision ID: 0371_connector_db_role
Revises: 0370_security_log_append_only
Create Date: 2026-11-30
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op

revision = "0371_connector_db_role"
down_revision = "0370_security_log_append_only"
branch_labels = None
depends_on = None

ROLE = "hocx_connector"
APP_ROLE = "hocx_app"

READ_TABLES = (
    # Token, Verbindung, Freigaben (policy.resolve, oauth)
    "claude_access_platform", "claude_access_tenant", "claude_access_user", "claude_connection",
    "claude_connection_token", "claude_access_log",
    # Konto, Mandant, Rechte und Features (CurrentUser, require_permission, Feature-Prüfung)
    "app_user", "tenant", "tenant_feature", "tenant_role", "tenant_role_permission", "user_role",
    "user_protocol_access", "user_template_access",
    # Protokolle (Rendering über documents/providers/protocol.py: Vorlagenelemente, Bussen-,
    # Termin-, Formular- und Diagrammblöcke)
    "protocol", "protocol_element", "protocol_element_block", "protocol_text", "protocol_todo",
    "protocol_image", "agenda_item", "attendance_fine", "todo_status", "template", "template_element",
    "element_definition", "element_type", "cycle_config", "event", "event_cycle", "word_import_document",
    "finance_account", "list_definition", "list_entry", "list_column",
    # Fotos, Dateien, Dokumente
    "stored_file", "gallery_image", "photo_album", "photo_album_item", "document", "document_version",
    "document_file", "document_export",
    # Abgaben (Dateien eines Fotos können aus einer Abgabe stammen; eingeschränkte Leserechte)
    "submission_assignment", "submission_upload", "submission_upload_file", "submission_manual_element",
    "resource_assignment",
)
WRITE_GRANTS = (
    ("claude_connection_token", "INSERT, UPDATE, DELETE"),
    # Nur die Spalten, die Token-Austausch, Widerruf und Nutzung setzen - nie Mandant, Person,
    # Bereiche/Filter oder Ablauf (Security-Review)
    ("claude_connection", "UPDATE (status, authorized_at, pending_until, client_id, client_host, resource, revoked_at, "
                          "ended_at, revoked_by, revoke_reason, last_used_at)"),
    ("claude_access_log", "INSERT"),
    ("erasure_journal", "INSERT"),
    ("system_error_log", "INSERT"),
    # Sicherheitsereignisse des Connectors (Erkennung 42501/rls_violation, Redis-Ausfall), nur anhängen
    ("auth_event", "INSERT"),
)
# Nur schreibend genutzt, aber INSERT … RETURNING braucht SELECT auf die zurückgelesenen Spalten
RETURNING_TABLES = ("erasure_journal", "system_error_log")
FUNCTIONS = ("storage_active_config(text)",)
# Nur «hat einen zweiten Faktor» (policy.resolve, security.py) - keine Geheimnisse der Faktoren
COLUMN_READS = (("user_mfa_factor", "id, user_id"),)


def _read_password() -> str | None:
    # Wie 0260 (eigenständige Kopie: Revisionen importieren einander nicht)
    password = os.environ.get("CONNECTOR_DB_PASSWORD")
    if not password and (password_file := os.environ.get("CONNECTOR_DB_PASSWORD_FILE")):
        with open(password_file, encoding="utf-8") as secret_file:
            password = secret_file.read().rstrip("\r\n")
    return password or None


def _ensure_role() -> None:
    """Rolle anlegen bzw. bei vorhandener Rolle das Passwort nur setzen, wenn eines übergeben wird
    (Restore-Datenbanken des backup-workers laufen ohne Passwort)."""
    password = _read_password()
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                    NOREPLICATION NOBYPASSRLS NOINHERIT CONNECTION LIMIT 8;
            END IF;
        END
        $$;
        """  # sql-ok: fester Rollenname
    )
    # Wie hocx_abgabebox (öffentlicher Dienst): kurze Abfragen, keine hängenden Transaktionen
    op.execute(f"ALTER ROLE {ROLE} SET statement_timeout = '30s'")  # sql-ok: fester Rollenname
    op.execute(f"ALTER ROLE {ROLE} SET idle_in_transaction_session_timeout = '15min'")  # sql-ok: fester Rollenname
    if password:
        escaped = password.replace("'", "''")
        op.execute(f"ALTER ROLE {ROLE} LOGIN PASSWORD '{escaped}'")  # sql-ok: fester Rollenname, Passwort maskiert


def upgrade() -> None:
    _ensure_role()
    db_name = op.get_bind().execute(sa.text("SELECT current_database()")).scalar()
    op.execute(f'GRANT CONNECT ON DATABASE "{db_name}" TO {ROLE}')  # sql-ok: Datenbankname aus current_database()
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ROLE}")  # sql-ok: fester Rollenname
    op.execute(f"GRANT SELECT ON TABLE {', '.join('public.' + t for t in READ_TABLES)} TO {ROLE}")  # sql-ok: feste Namen
    for table, privileges in WRITE_GRANTS:
        op.execute(f"GRANT {privileges} ON TABLE public.{table} TO {ROLE}")  # sql-ok: feste Namen
        sequence = op.get_bind().execute(sa.text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": f"public.{table}"}).scalar()
        if sequence and privileges.startswith("INSERT"):
            op.execute(f"GRANT USAGE ON SEQUENCE {sequence} TO {ROLE}")  # sql-ok: Name aus pg_get_serial_sequence
    # INSERT … RETURNING (ORM) liest id und Server-Defaults zurück: nur diese Spalten lesbar machen
    for table in RETURNING_TABLES:
        columns = op.get_bind().execute(
            sa.text(
                "SELECT string_agg(quote_ident(column_name), ', ') FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :t AND (column_default IS NOT NULL OR is_identity = 'YES')"
            ),
            {"t": table},
        ).scalar()
        if columns:
            op.execute(f"GRANT SELECT ({columns}) ON TABLE public.{table} TO {ROLE}")  # sql-ok: Spalten aus dem Katalog
    for table, columns in COLUMN_READS:
        op.execute(f"GRANT SELECT ({columns}) ON TABLE public.{table} TO {ROLE}")  # sql-ok: feste Namen
    for signature in FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {ROLE}")  # sql-ok: feste Signaturen
    # Funktionen, die Policies aufrufen (hocx_rls_tenant() …): ohne EXECUTE schlüge jede Abfrage fehl
    op.execute(
        f"""
        DO $$
        DECLARE fn regprocedure;
        BEGIN
            FOR fn IN
                SELECT DISTINCT d.refobjid::regprocedure
                FROM pg_depend d
                WHERE d.classid = 'pg_policy'::regclass AND d.refclassid = 'pg_proc'::regclass
                  AND has_function_privilege('{APP_ROLE}', d.refobjid, 'EXECUTE')
            LOOP
                EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO {ROLE}', fn);
            END LOOP;
        END
        $$;
        """  # sql-ok: feste Rollennamen
    )
    op.execute(_policy_roles(add=True))


def _policy_roles(*, add: bool) -> str:
    """Policies mit Rollenliste, die hocx_app nennen: hocx_connector dazunehmen (Upgrade) bzw.
    wieder entfernen (Downgrade). Die Liste wird aus pg_roles neu zusammengesetzt (quote_ident)."""
    extra = f"\n        UNION SELECT quote_ident('{ROLE}')" if add else ""
    return f"""
    DO $$
    DECLARE
        pol record;
        roles text;
    BEGIN
        FOR pol IN
            SELECT p.polname, c.relname, p.polroles
            FROM pg_policy p
            JOIN pg_class c ON c.oid = p.polrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public'
              AND (SELECT oid FROM pg_roles WHERE rolname = '{APP_ROLE}') = ANY(p.polroles)
        LOOP
            SELECT string_agg(name, ', ' ORDER BY name) INTO roles FROM (
                SELECT quote_ident(r.rolname) AS name FROM pg_roles r
                WHERE r.oid = ANY(pol.polroles) AND r.rolname <> '{ROLE}'{extra}
            ) AS listed;
            EXECUTE format('ALTER POLICY %I ON public.%I TO ', pol.polname, pol.relname) || roles;
        END LOOP;
    END
    $$;
    """  # sql-ok: feste Rollennamen


def downgrade() -> None:
    op.execute(_policy_roles(add=False))
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                EXECUTE 'DROP OWNED BY {ROLE}';
                EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM {ROLE}', current_database());
                BEGIN
                    DROP ROLE {ROLE};
                EXCEPTION WHEN dependent_objects_still_exist THEN
                    RAISE NOTICE 'Rolle {ROLE} bleibt: Rechte in anderen Datenbanken';
                END;
            END IF;
        END
        $$;
        """  # sql-ok: fester Rollenname
    )
