"""Eigene Datenbankrolle der Plattform-Konsole (RBAC Phase 1 Paket RB4, 1.20, Register A-10, Entscheid R6)

Bisher verbanden sich Mandanten-API und Plattform-Konsole beide als ``hocx_app``; ein SQL- oder
Logikfehler in einer Mandanten-Route erreichte damit auch die Konten der Plattform-Admins (inkl.
Passwort-Hash), ihre Rollen und die Vier-Augen-Anträge. Neu:

- Login-Rolle ``hocx_platform_admin`` (Passwort ``PLATFORM_ADMIN_DB_PASSWORD``, von ``deploy.sh`` bzw.
  ``env_migrate.sh`` erzeugt und mit ``app.db_role_passwords`` abgeglichen; ohne Passwort NOLOGIN wie
  0371). Das Backend nutzt sie über einen eigenen Pool nur für ``/api/admin/*``, die Admin-CLI und den
  Start-Admin (``app/core/db.py``: ``admin_engine``).
- Dieselben Rechte wie ``hocx_app`` auf allen bestehenden Objekten (Tabellen, Spalten, Sequenzen,
  Funktionen; aus den ACLs übernommen) und für neue Tabellen (Default-Privilegien). Policies mit
  Rollenliste, die ``hocx_app`` nennen, nennen auch ``hocx_platform_admin``; ``hocx_rls_tenant()`` erkennt
  ihren Systemkontext und Mandanten wie für ``hocx_app`` (0900). Test ``tests/test_platform_admin_db_role.py``
  hält beides gleich.
- ``hocx_app`` verliert auf den Admin-Tabellen das Schreiben: ``platform_admin`` nur noch lesen (ohne
  ``password_hash``) und ``breach_check_due_at`` setzen (Nachtjob), ``platform_admin_role_assignment`` nur
  lesen (Alarm-Empfänger), ``platform_admin_approval`` lesen und nur ``status`` auf «abgelaufen» setzen
  (Ablauf-Job; Trigger ``hocx_approval_app_guard``); Passkeys der Admins in ``user_mfa_factor`` weder
  anlegen noch ändern noch löschen (Trigger ``hocx_admin_factor_guard``).
- Der Schutz der Vorfall-Zeitstempel (0370) gilt auch für die Admin-Rolle; jede Rollen-Abfrage in einem
  Funktionsrumpf, die ``hocx_app`` nennt, nennt auch sie (Test).

Ehrliche Grenze: beide Passwörter liegen im selben Backend-Prozess. Geschützt wird gegen SQL- und
Logikfehler in Mandanten-Routen, nicht gegen die Übernahme des ganzen Backend-Containers.

Revision ID: 3080_platform_admin_db_role
Revises: 3070_platform_admin_approval
Create Date: 2026-12-29
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

import sqlalchemy as sa
from alembic import op

revision = "3080_platform_admin_db_role"
down_revision = "3070_platform_admin_approval"
branch_labels = None
depends_on = None

ROLE = "hocx_platform_admin"
APP_ROLE = "hocx_app"

# 0900: Rollen, deren Systemkontext bzw. Mandant die Datenbank glaubt - hier um ROLE ergänzt
SYSTEM_ROLES = ("hocx_app", "hocx_connector", ROLE)
TENANT_ROLES = ("hocx_app", "hocx_connector", "hocx_photo_worker", ROLE)
OLD_SYSTEM_ROLES = ("hocx_app", "hocx_connector")
OLD_TENANT_ROLES = ("hocx_app", "hocx_connector", "hocx_photo_worker")
NO_TENANT = -1
_SUPERUSER = "COALESCE((SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = session_user), false)"

# Spalten von platform_admin, die hocx_app (Jobs: Alarm-Empfänger, Passkey-Prüfung, Vorfälle) lesen darf
PLATFORM_ADMIN_PUBLIC_COLUMNS = (
    "id", "public_id", "email", "display_name", "is_active", "session_revoke_at", "role", "password_breached_at",
    "last_breach_check_at", "breach_check_due_at", "passkey_setup_until", "created_at", "updated_at",
)


def _role_list(roles: tuple[str, ...]) -> str:
    return ", ".join(f"'{role}'" for role in roles)


def _rls_function(system_roles: tuple[str, ...], tenant_roles: tuple[str, ...]) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.hocx_rls_tenant() RETURNS bigint
LANGUAGE sql STABLE PARALLEL SAFE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT CASE
        WHEN NULLIF(current_setting('app.tenant_id', true), '') IS NOT NULL
             AND (session_user::text IN ({_role_list(tenant_roles)}) OR {_SUPERUSER})
            THEN current_setting('app.tenant_id', true)::bigint
        WHEN NULLIF(current_setting('app.rls_system', true), '') IS NOT NULL
             AND (session_user::text IN ({_role_list(system_roles)}) OR {_SUPERUSER})
            THEN NULL
        WHEN (SELECT e.mode FROM public.rls_enforcement e) = 'open'
            THEN NULL
        ELSE ({NO_TENANT})::bigint
    END
$$
"""  # sql-ok: nur feste Rollennamen und Konstanten aus diesem Modul


def _read_password() -> str | None:
    # Wie 0371 (eigenständige Kopie: Revisionen importieren einander nicht)
    password = os.environ.get("PLATFORM_ADMIN_DB_PASSWORD")
    if not password and (password_file := os.environ.get("PLATFORM_ADMIN_DB_PASSWORD_FILE")):
        with open(password_file, encoding="utf-8") as secret_file:
            password = secret_file.read().rstrip("\r\n")
    return password or None


def _scram_verifier(password: str, iterations: int = 4096) -> str:
    """SCRAM-SHA-256-Verifier (wie app/db_role_passwords.py): das Passwort geht nie im Klartext an den
    Server (log_statement, Fehlermeldungen). Eigenständige Kopie: Revisionen importieren keine App-Module."""
    salt = secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    b64 = lambda raw: base64.b64encode(raw).decode("ascii")  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


# Vorfall-Zeitstempel (0370): der Schutz galt nur für hocx_app - die Konsole arbeitet jetzt unter ROLE
INCIDENT_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_security_incident_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog', 'public' AS $function$
BEGIN
    IF current_user NOT IN ({roles}) THEN
        RETURN NEW;
    END IF;
    NEW.first_seen_at := OLD.first_seen_at;
    NEW.updated_at := GREATEST(NEW.updated_at, OLD.updated_at);
    NEW.last_triggered_at := GREATEST(NEW.last_triggered_at, OLD.last_triggered_at);
    IF NEW.privacy_breach IS DISTINCT FROM OLD.privacy_breach THEN
        NEW.updated_at := GREATEST(now(), OLD.updated_at);
    END IF;
    IF OLD.privacy_breach_marked_at IS NOT NULL AND NEW.privacy_breach_marked_at IS NOT NULL THEN
        NEW.privacy_breach_marked_at := GREATEST(NEW.privacy_breach_marked_at, OLD.privacy_breach_marked_at);
    END IF;
    RETURN NEW;
END
$function$
"""  # sql-ok: feste Rollennamen

# Passkeys der Plattform-Admins liegen in user_mfa_factor (platform_admin_id): hocx_app legt sie weder an,
# noch ändert oder löscht sie (Security-Review RB4) - nur die Konsole unter ROLE.
ADMIN_FACTOR_GUARD = f"""
CREATE OR REPLACE FUNCTION public.hocx_admin_factor_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog', 'public' AS $function$
BEGIN
    IF current_user = '{APP_ROLE}' AND (
        (TG_OP <> 'DELETE' AND NEW.platform_admin_id IS NOT NULL)
        OR (TG_OP <> 'INSERT' AND OLD.platform_admin_id IS NOT NULL)
    ) THEN
        RAISE EXCEPTION 'passkeys of platform admins are managed by the admin console only' USING ERRCODE = '42501';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END
$function$
"""  # sql-ok: feste Rollennamen

# Vier-Augen-Anträge: hocx_app (Ablauf-Job) darf nur offene oder freigegebene Anträge ablaufen lassen -
# nie einen ausgeführten/abgelaufenen wieder gültig machen (Security-Review RB4)
APPROVAL_GUARD = f"""
CREATE OR REPLACE FUNCTION public.hocx_approval_app_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path TO 'pg_catalog', 'public' AS $function$
BEGIN
    IF current_user = '{APP_ROLE}' AND NOT (NEW.status = 'expired' AND OLD.status IN ('pending', 'approved')) THEN
        RAISE EXCEPTION 'approval status change not permitted for %', current_user USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END
$function$
"""  # sql-ok: feste Rollennamen


COPY_PRIVILEGES = f"""
DO $$
DECLARE
    app oid := (SELECT oid FROM pg_roles WHERE rolname = '{APP_ROLE}');
    item record;
BEGIN
    -- Tabellen, Sichten, Sequenzen: jedes Recht, das hocx_app ausdrücklich hat
    FOR item IN
        SELECT c.oid::regclass AS rel, c.relkind, a.privilege_type
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
          CROSS JOIN LATERAL aclexplode(c.relacl) a
         WHERE c.relacl IS NOT NULL AND a.grantee = app AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
    LOOP
        IF item.relkind = 'S' THEN
            EXECUTE format('GRANT %s ON SEQUENCE %s TO {ROLE}', item.privilege_type, item.rel);
        ELSE
            EXECUTE format('GRANT %s ON TABLE %s TO {ROLE}', item.privilege_type, item.rel);
        END IF;
    END LOOP;
    -- Spaltenrechte
    FOR item IN
        SELECT c.oid::regclass AS rel, quote_ident(att.attname) AS col, a.privilege_type
          FROM pg_attribute att
          JOIN pg_class c ON c.oid = att.attrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
          CROSS JOIN LATERAL aclexplode(att.attacl) a
         WHERE att.attacl IS NOT NULL AND a.grantee = app AND NOT att.attisdropped
    LOOP
        EXECUTE format('GRANT %s (%s) ON TABLE %s TO {ROLE}', item.privilege_type, item.col, item.rel);
    END LOOP;
    -- Funktionen mit ausdrücklichem EXECUTE (Funktionen ohne ACL darf PUBLIC ohnehin)
    FOR item IN
        SELECT p.oid::regprocedure AS fn
          FROM pg_proc p
          JOIN pg_namespace n ON n.oid = p.pronamespace AND n.nspname = 'public'
          CROSS JOIN LATERAL aclexplode(p.proacl) a
         WHERE p.proacl IS NOT NULL AND a.grantee = app AND a.privilege_type = 'EXECUTE'
    LOOP
        EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO {ROLE}', item.fn);
    END LOOP;
END
$$;
"""  # sql-ok: feste Rollennamen, Objektnamen aus dem Katalog (regclass/regprocedure, format %s)

# Standardrechte für neue Tabellen/Sequenzen wie für hocx_app (Baseline: Eigentümerrolle der Migrationen)
DEFAULT_PRIVILEGES = f"""
DO $$
BEGIN
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {ROLE}', current_user);
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, USAGE ON SEQUENCES TO {ROLE}', current_user);
END
$$;
"""  # sql-ok: feste Rollennamen


def _policy_roles(*, add: bool) -> str:
    """Policies mit Rollenliste, die hocx_app nennen: ROLE dazunehmen bzw. entfernen (wie 0371)."""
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


def upgrade() -> None:
    password = _read_password()
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN
                CREATE ROLE {ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT
                    CONNECTION LIMIT 20;
            END IF;
        END
        $$;
        """  # sql-ok: fester Rollenname
    )
    op.execute(f"ALTER ROLE {ROLE} SET idle_in_transaction_session_timeout = '15min'")  # sql-ok: fester Rollenname
    if password:
        # SCRAM-Verifier statt Klartext; app.db_role_passwords gleicht ihn bei jedem Deploy ab
        # exec_driver_sql: «:» im Verifier wäre für text() ein Platzhalter
        op.get_bind().exec_driver_sql(f"ALTER ROLE {ROLE} LOGIN PASSWORD '{_scram_verifier(password)}'")  # sql-ok: fester Rollenname, Verifier ohne Anführungszeichen
    db_name = op.get_bind().execute(sa.text("SELECT current_database()")).scalar()
    op.execute(f'GRANT CONNECT ON DATABASE "{db_name}" TO {ROLE}')  # sql-ok: Datenbankname aus current_database()
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ROLE}")  # sql-ok: fester Rollenname
    op.execute(COPY_PRIVILEGES)
    op.execute(DEFAULT_PRIVILEGES)
    op.execute(_policy_roles(add=True))
    op.execute(_rls_function(SYSTEM_ROLES, TENANT_ROLES))
    op.execute(INCIDENT_GUARD.format(roles=_role_list((APP_ROLE, ROLE))))
    op.execute(ADMIN_FACTOR_GUARD)
    op.execute("REVOKE ALL ON FUNCTION public.hocx_admin_factor_guard() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_user_mfa_factor_admin_guard BEFORE INSERT OR UPDATE OR DELETE ON public.user_mfa_factor "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_admin_factor_guard()"
    )
    op.execute(APPROVAL_GUARD)
    op.execute("REVOKE ALL ON FUNCTION public.hocx_approval_app_guard() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_platform_admin_approval_app_guard BEFORE UPDATE ON public.platform_admin_approval "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_approval_app_guard()"
    )
    # Admin-Tabellen: volle Rechte nur für die Admin-Rolle, hocx_app eng
    op.execute(
        f"""
        DO $$
        BEGIN
            GRANT SELECT, INSERT, UPDATE, DELETE ON public.platform_admin, public.platform_admin_role_assignment,
                public.platform_admin_approval TO {ROLE};
            REVOKE DELETE ON public.platform_admin_approval FROM {ROLE};
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                REVOKE ALL ON public.platform_admin FROM {APP_ROLE};
                GRANT SELECT ({", ".join(PLATFORM_ADMIN_PUBLIC_COLUMNS)}) ON public.platform_admin TO {APP_ROLE};
                GRANT UPDATE (breach_check_due_at) ON public.platform_admin TO {APP_ROLE};
                REVOKE ALL ON public.platform_admin_role_assignment FROM {APP_ROLE};
                GRANT SELECT ON public.platform_admin_role_assignment TO {APP_ROLE};
                REVOKE ALL ON public.platform_admin_approval FROM {APP_ROLE};
                GRANT SELECT ON public.platform_admin_approval TO {APP_ROLE};
                GRANT UPDATE (status) ON public.platform_admin_approval TO {APP_ROLE};
            END IF;
        END
        $$;
        """  # sql-ok: feste Rollen-, Tabellen- und Spaltennamen
    )


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON public.platform_admin, public.platform_admin_role_assignment TO {APP_ROLE};
                GRANT SELECT, INSERT, UPDATE ON public.platform_admin_approval TO {APP_ROLE};
            END IF;
        END
        $$;
        """  # sql-ok: feste Namen
    )
    op.execute("DROP TRIGGER IF EXISTS trg_platform_admin_approval_app_guard ON public.platform_admin_approval")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_approval_app_guard()")
    op.execute("DROP TRIGGER IF EXISTS trg_user_mfa_factor_admin_guard ON public.user_mfa_factor")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_admin_factor_guard()")
    op.execute(INCIDENT_GUARD.format(roles=_role_list((APP_ROLE,))))
    op.execute(_rls_function(OLD_SYSTEM_ROLES, OLD_TENANT_ROLES))
    op.execute(_policy_roles(add=False))
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
                EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public REVOKE ALL ON TABLES FROM {ROLE}', current_user);
                EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public REVOKE ALL ON SEQUENCES FROM {ROLE}', current_user);
                EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {ROLE}';
                EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {ROLE}';
                EXECUTE 'REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM {ROLE}';
                EXECUTE 'REVOKE ALL ON SCHEMA public FROM {ROLE}';
                EXECUTE format('REVOKE ALL ON DATABASE %I FROM {ROLE}', current_database());
            END IF;
        END
        $$;
        """  # sql-ok: feste Rollennamen
    )
    # Die Rolle selbst bleibt (Rollen gelten clusterweit, vgl. 0371); NOLOGIN macht sie unbrauchbar
    op.execute(f"ALTER ROLE {ROLE} NOLOGIN")  # sql-ok: fester Rollenname
