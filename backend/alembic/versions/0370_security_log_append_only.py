"""Sicherheitsprotokolle gegen Löschen schützen (Security-Audit 2026-11-28, M18 / D-03, A-10).

Die Laufzeitrolle ``hocx_app`` darf Anmeldeereignisse und Vorfälle des Anmeldeschutzes nur noch
anlegen und lesen. Löschen und Anonymisieren laufen über schmale SECURITY-DEFINER-Funktionen mit
fester Untergrenze - wie ``audit_log`` seit 0143:

- ``auth_event``: kein ``UPDATE``/``DELETE``/``TRUNCATE``. Aufbewahrung
  ``hocx_auth_event_purge(tage)`` (mindestens 30 Tage), Personenbezug gelöschter Konten
  ``hocx_auth_event_forget_users(ids)`` (nur Konto/Pseudonyme leeren, Ereignis bleibt; nur für
  bereits gelöschte Konten),
  Ereignisse eines Mandanten ``hocx_auth_event_forget_tenant(id)`` nur, wenn der Mandant bereits
  gelöscht ist (in derselben Transaktion nach dem ``DELETE`` auf ``tenant``).
- ``security_incident``: kein ``DELETE``/``TRUNCATE`` (Status, Zuweisung und Notizen bleiben
  änderbar - das ist die Bearbeitung im Admin-Panel). Ein Trigger hält für ``hocx_app`` die
  Zeitstempel monoton, damit die Frist nicht per ``UPDATE`` zurückdatiert werden kann. Aufbewahrung
  ``hocx_security_incident_purge(tage, tage_verletzung)`` (mindestens 90 Tage, gekennzeichnete
  Datenschutzverletzungen fest mindestens 730 Tage, DSV Art. 15 Abs. 4),
  ``hocx_security_incident_forget_tenant(id)`` nur für gelöschte Mandanten.
- ``security_incident_activity`` (Zeitleiste und Notizen): nur ``INSERT``/``SELECT``; die
  Zeilen verschwinden mit ihrem Vorfall (ON DELETE CASCADE in der Purge-Funktion).
- ``audit_log_purge``: Untergrenze 365 statt 30 Tage (D-03 Empfehlung 3). Die Anwendung hebt eine
  kürzer konfigurierte Frist auf 365 Tage an (``AuditService.cleanup_old_entries``).

Die Funktionen gehören der Migrationsrolle und umgehen damit die RLS (ENABLE ohne FORCE) - sie
löschen nur nach festen Regeln, nie nach freier Bedingung. Kaskaden über Fremdschlüssel
(Mandant gelöscht) laufen in PostgreSQL mit den Rechten der Tabelleneigentümerin und brauchen
kein ``DELETE``-Recht der Laufzeitrolle.

Revision ID: 0370_security_log_append_only
Revises: 0360_openholidays
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0370_security_log_append_only"
down_revision = "0360_openholidays"
branch_labels = None
depends_on = None

AUTH_EVENT_MIN_DAYS = 30
INCIDENT_MIN_DAYS = 90
BREACH_MIN_DAYS = 730
AUDIT_LOG_MIN_DAYS = 365

FUNCTIONS = (
    f"""
    CREATE OR REPLACE FUNCTION public.hocx_auth_event_purge(p_retention_days integer)
    RETURNS bigint
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $$
    DECLARE
        deleted bigint;
    BEGIN
        IF p_retention_days IS NULL OR p_retention_days < {AUTH_EVENT_MIN_DAYS} THEN
            RAISE EXCEPTION 'hocx_auth_event_purge: Frist muss mindestens {AUTH_EVENT_MIN_DAYS} Tage betragen'
                USING ERRCODE = '22023';
        END IF;
        DELETE FROM public.auth_event WHERE ts < now() - make_interval(days => p_retention_days);
        GET DIAGNOSTICS deleted = ROW_COUNT;
        RETURN deleted;
    END
    $$
    """,
    """
    CREATE OR REPLACE FUNCTION public.hocx_auth_event_forget_users(p_user_ids bigint[])
    RETURNS bigint
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $$
    DECLARE
        changed bigint;
    BEGIN
        -- Nur für gelöschte Konten (gleiche Transaktion nach dem DELETE): sonst könnte eine
        -- übernommene Anwendung die Zuordnung lebender Konten tilgen (Security-Review)
        IF p_user_ids IS NULL OR EXISTS (SELECT 1 FROM public.app_user WHERE id = ANY(p_user_ids)) THEN
            RAISE EXCEPTION 'hocx_auth_event_forget_users: nur für gelöschte Konten' USING ERRCODE = '42501';
        END IF;
        UPDATE public.auth_event SET actor_user_id = NULL, subject_hash = NULL, device_hash = NULL
        WHERE actor_user_id = ANY(p_user_ids);
        GET DIAGNOSTICS changed = ROW_COUNT;
        RETURN changed;
    END
    $$
    """,
    """
    CREATE OR REPLACE FUNCTION public.hocx_auth_event_forget_tenant(p_tenant_id bigint)
    RETURNS bigint
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $$
    DECLARE
        deleted bigint;
    BEGIN
        IF p_tenant_id IS NULL OR EXISTS (SELECT 1 FROM public.tenant WHERE id = p_tenant_id) THEN
            RAISE EXCEPTION 'hocx_auth_event_forget_tenant: nur für gelöschte Mandanten' USING ERRCODE = '42501';
        END IF;
        DELETE FROM public.auth_event WHERE tenant_id = p_tenant_id;
        GET DIAGNOSTICS deleted = ROW_COUNT;
        RETURN deleted;
    END
    $$
    """,
    f"""
    CREATE OR REPLACE FUNCTION public.hocx_security_incident_purge(p_retention_days integer, p_breach_retention_days integer)
    RETURNS bigint
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $$
    DECLARE
        deleted bigint;
        breach_days integer := GREATEST({BREACH_MIN_DAYS}, COALESCE(p_breach_retention_days, {BREACH_MIN_DAYS}));
    BEGIN
        IF p_retention_days IS NULL OR p_retention_days < {INCIDENT_MIN_DAYS} THEN
            RAISE EXCEPTION 'hocx_security_incident_purge: Frist muss mindestens {INCIDENT_MIN_DAYS} Tage betragen'
                USING ERRCODE = '22023';
        END IF;
        DELETE FROM public.security_incident
        WHERE updated_at < now() - make_interval(days => CASE WHEN privacy_breach THEN breach_days ELSE p_retention_days END)
          AND last_triggered_at < now() - make_interval(days => CASE WHEN privacy_breach THEN breach_days ELSE p_retention_days END)
          AND (NOT privacy_breach OR privacy_breach_marked_at < now() - make_interval(days => breach_days));
        GET DIAGNOSTICS deleted = ROW_COUNT;
        RETURN deleted;
    END
    $$
    """,
    """
    CREATE OR REPLACE FUNCTION public.hocx_security_incident_forget_tenant(p_tenant_id bigint)
    RETURNS bigint
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $$
    DECLARE
        deleted bigint;
    BEGIN
        IF p_tenant_id IS NULL OR EXISTS (SELECT 1 FROM public.tenant WHERE id = p_tenant_id) THEN
            RAISE EXCEPTION 'hocx_security_incident_forget_tenant: nur für gelöschte Mandanten' USING ERRCODE = '42501';
        END IF;
        DELETE FROM public.security_incident
        WHERE rule = 'tenant' AND (subject = p_tenant_id::text OR tenant_id = p_tenant_id);
        GET DIAGNOSTICS deleted = ROW_COUNT;
        RETURN deleted;
    END
    $$
    """,
)

# Vorfälle bleiben für die Bearbeitung änderbar. Damit die Löschfrist nicht über ein UPDATE
# ausgehebelt wird (Zeitstempel zurückdatieren, Kennzeichnung entfernen, dann purgen), hält ein
# Trigger für die Laufzeitrolle die Zeitstempel monoton; eine geänderte Kennzeichnung als
# Datenschutzverletzung startet die Frist neu (Security-Review).
GUARD_FUNCTION = """
CREATE OR REPLACE FUNCTION public.hocx_security_incident_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF current_user <> 'hocx_app' THEN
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
$$
"""

SIGNATURES = (
    "hocx_auth_event_purge(integer)",
    "hocx_auth_event_forget_users(bigint[])",
    "hocx_auth_event_forget_tenant(bigint)",
    "hocx_security_incident_purge(integer, integer)",
    "hocx_security_incident_forget_tenant(bigint)",
)


def _audit_log_purge(min_days: int) -> str:
    # Gleicher Rumpf wie 0143, nur die Untergrenze ist neu.
    return f"""
    CREATE OR REPLACE FUNCTION public.audit_log_purge(p_retention_days integer)
    RETURNS bigint
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $$
    DECLARE
        deleted bigint;
    BEGIN
        IF p_retention_days IS NULL OR p_retention_days < {min_days} THEN
            RAISE EXCEPTION 'audit_log_purge: Frist muss mindestens {min_days} Tage betragen';
        END IF;
        DELETE FROM public.audit_log WHERE created_at < now() - make_interval(days => p_retention_days);
        GET DIAGNOSTICS deleted = ROW_COUNT;
        RETURN deleted;
    END
    $$
    """


def upgrade() -> None:
    for statement in FUNCTIONS:
        op.execute(statement)
    for signature in SIGNATURES:
        op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Signaturen
        op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO hocx_app")  # sql-ok: feste Signaturen
    op.execute(_audit_log_purge(AUDIT_LOG_MIN_DAYS))
    op.execute(GUARD_FUNCTION)
    op.execute("REVOKE ALL ON FUNCTION public.hocx_security_incident_guard() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_security_incident_guard BEFORE UPDATE ON public.security_incident "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_security_incident_guard()"
    )
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON auth_event FROM hocx_app")
    op.execute("REVOKE DELETE, TRUNCATE ON security_incident FROM hocx_app")
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON security_incident_activity FROM hocx_app")


def downgrade() -> None:
    op.execute("GRANT UPDATE, DELETE ON security_incident_activity TO hocx_app")
    op.execute("GRANT DELETE ON security_incident TO hocx_app")
    op.execute("GRANT UPDATE, DELETE ON auth_event TO hocx_app")
    op.execute(_audit_log_purge(30))
    op.execute("DROP TRIGGER IF EXISTS trg_security_incident_guard ON public.security_incident")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_security_incident_guard()")
    for signature in SIGNATURES:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Signaturen
