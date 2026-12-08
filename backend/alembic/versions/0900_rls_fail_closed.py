"""RLS fail-closed: kein Kontext = keine Zeilen (Security-Audit A-03, M15 Etappe c; hocX 1.14)

Bisher galt eine Session ohne gebundenen Mandanten als unbeschränkt: ``hocx_rls_tenant()`` gab
NULL zurück, und jede Policy ``(SELECT hocx_rls_tenant()) IS NULL OR tenant_id = …`` liess alle
Zeilen durch (0132). Ein Pfad, der vergass, seinen Kontext zu setzen, sah damit alle Mandanten.
Seit M8 erklären alle bewusst mandantenübergreifenden Pfade das ausdrücklich (``app.rls_system``,
app/core/tenant_scope.py), und die Messphase M15 (rls_unscoped_monitor) hat die übrigen gezeigt.
Jetzt entscheidet die Funktion:

1. ``app.tenant_id`` gesetzt → dieser Mandant (wie bisher).
2. Systemkontext ``app.rls_system`` gesetzt UND die angemeldete Rolle (``session_user``) ist
   ``hocx_app`` oder ``hocx_connector`` (bzw. ein Superuser, der per SET ROLE prüft - er umgeht
   RLS ohnehin) → NULL, also alle Mandanten. ``session_user`` statt ``current_user``: innerhalb von
   SECURITY-DEFINER-Funktionen ist ``current_user`` der Eigentümer, und ``session_user`` kann eine
   Laufzeitrolle nicht ändern (SET SESSION AUTHORIZATION nur als Superuser). Jede Rolle kann
   ``app.rls_system`` selbst setzen - ohne die Rollenbindung könnten sich hocx_photo_worker,
   hocx_abgabebox oder hocx_geo «System» geben.
3. Schalter ``rls_enforcement.mode = 'open'`` (Notfall-Rückfall) → NULL wie bisher.
4. Sonst ``-1``: eine ID, die kein Mandant hat (tenant.id ist eine positive Identity). Damit liefert
   ``tenant_id = -1`` keine Zeilen, Untertabellen per EXISTS auf die Eltern ebenfalls keine, und
   jede WITH-CHECK-Klausel ``… OR tenant_id = -1`` lehnt INSERT/UPDATE ab (42501). UPDATE/DELETE
   treffen keine Zeilen. Verborgene Zeilen werden nie geändert oder gelöscht.

Die Policies selbst bleiben unverändert (alle 0132-Muster rufen die Funktion als ``(SELECT …)``,
also einmal je Abfrage als InitPlan). Ausnahmen, die ohne Kontext weiter gelten (bewusst):
``tenant`` lesen (``tenant_read``: Album-Einladungen, Logos), ``audit_log`` anhängen
(``audit_insert``), Systemvorlagen (``document_template.tenant_id IS NULL``) und die Policies der
Abgabebox (eigener Link-Kontext ``app.abgabebox_link``, 0133/0183).

Schalter ``rls_enforcement`` (eine Zeile): nur die Eigentümerrolle schreibt
(``python -m app.admin_cli rls-mode`` über den Dienst ``migrate``, RUNBOOK 37); ``hocx_app`` liest
ihn für /admin/system. Fehlt die Zeile, gilt ``enforce``. Standard nach dieser Migration: ``enforce``.

Foto-Worker (hocx_photo_worker): bekommt keinen Systemzweig, sondern eigene Policies nur auf seinen
Tabellen (photo_analysis_job lesen/ändern, stored_file lesen/ändern; submission_upload_file liest
er seit 0142). Die Spaltenrechte begrenzen ihn wie bisher.

Sitzungsauflösung: ``hocx_auth_account_tenant(user_id)`` (SECURITY DEFINER, nur hocx_app) liefert
für das Konto aus dem signierten Sitzungs-Token nur dessen Mandanten. Die Anwendung bindet ihn,
bevor sie Konto, Sitzung, Rollen und Features liest - alles Weitere läuft unter der RLS dieses
Mandanten (app/core/security.py).

Foto-Standorte (0260): Der Trigger auf stored_file setzte den Ort über
``hocx_photo_location_refresh``, die nur Dateien des gebundenen Mandanten (bzw. ohne Bindung alle)
bearbeitet. Unter fail-closed bekäme eine Session ohne Kontext (Abgabebox: Upload mit GPS) dort -1
und der Ort entstünde erst im Job photo_places_resolve. Der Trigger ruft deshalb die neue, enge
``hocx_photo_location_refresh_rows`` (SECURITY DEFINER, fester search_path, von niemandem direkt
ausführbar - REVOKE FROM PUBLIC): gleiche Arbeit, aber nur für die IDs der Übergangstabelle - also
genau die Zeilen, die die schreibende Rolle unter ihrer RLS gerade schreiben durfte; der Ort landet
im Mandanten der Datei (photo_location.tenant_id kommt aus stored_file). Die direkt aufrufbare
``hocx_photo_location_refresh`` (hocx_app, Job) behält den Mandantenfilter.

Downgrade stellt die Funktion aus 0132 wieder her (fail-open) und entfernt Schalter, Policies und
Funktion.

Revision ID: 0900_rls_fail_closed
Revises: 0890_fine_account_currency
Create Date: 2026-12-08
"""

from alembic import op

revision = "0900_rls_fail_closed"
down_revision = "0890_fine_account_currency"
branch_labels = None
depends_on = None

# Rollen, die sich «System» geben dürfen (Entscheid 8.12.2026). Feste Namen, nur aus dem Code.
SYSTEM_ROLES = ("hocx_app", "hocx_connector")
RUNTIME_ROLES = ("hocx_app", "hocx_abgabebox", "hocx_photo_worker", "hocx_connector", "hocx_geo")
PHOTO_WORKER = "hocx_photo_worker"
# Tabelle -> Befehle, die der Foto-Worker braucht (photo-analysis-worker/app/db.py)
PHOTO_WORKER_TABLES = {
    "photo_analysis_job": ("SELECT", "UPDATE"),
    "stored_file": ("SELECT", "UPDATE"),
}
# Kein Mandant hat diese ID (tenant.id: Identity ab 1)
NO_TENANT = -1

FAIL_CLOSED_FUNCTION = f"""
CREATE OR REPLACE FUNCTION public.hocx_rls_tenant() RETURNS bigint
LANGUAGE sql STABLE PARALLEL SAFE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT CASE
        WHEN NULLIF(current_setting('app.tenant_id', true), '') IS NOT NULL
            THEN current_setting('app.tenant_id', true)::bigint
        WHEN NULLIF(current_setting('app.rls_system', true), '') IS NOT NULL
             AND (session_user::text IN ({", ".join(f"'{role}'" for role in SYSTEM_ROLES)})
                  OR COALESCE((SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = session_user), false))
            THEN NULL
        WHEN (SELECT e.mode FROM public.rls_enforcement e) = 'open'
            THEN NULL
        ELSE ({NO_TENANT})::bigint
    END
$$
"""  # sql-ok: nur feste Rollennamen und Konstanten aus diesem Modul

# Fassung aus 0132_tenant_rls (fail-open), für den Downgrade
OPEN_FUNCTION = """
CREATE OR REPLACE FUNCTION public.hocx_rls_tenant() RETURNS bigint
LANGUAGE sql STABLE PARALLEL SAFE SECURITY INVOKER
AS $$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::bigint $$
"""

AUTH_FUNCTION = """
CREATE FUNCTION public.hocx_auth_account_tenant(p_user_id bigint) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
    SELECT u.tenant_id FROM public.app_user u
     WHERE u.id = p_user_id AND u.is_active AND u.login_enabled
$$
"""


def _if_role(role: str, statement: str) -> str:
    return (
        f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "  # sql-ok: feste Rollennamen
        f"{statement}; END IF; END $$"
    )


REFRESH = "public.hocx_photo_location_refresh("
REFRESH_ROWS = "public.hocx_photo_location_refresh_rows("
_TENANT_FILTERS = tuple(
    f"(public.hocx_rls_tenant() IS NULL OR {alias}.tenant_id = public.hocx_rls_tenant())" for alias in ("sf", "m", "pl")
)


def _functiondef(signature: str) -> str:
    return op.get_bind().exec_driver_sql(
        f"SELECT pg_get_functiondef('public.{signature}'::regprocedure)"  # sql-ok: feste Signaturen aus diesem Modul
    ).scalar()


def _photo_location_rows_upgrade() -> None:
    """Trigger-Variante ohne Mandantenfilter für genau die gerade geschriebenen Zeilen (siehe oben)."""
    body = _functiondef("hocx_photo_location_refresh(bigint[])")
    assert "SECURITY DEFINER" in body and "search_path" in body
    rows = body.replace("FUNCTION public.hocx_photo_location_refresh(", "FUNCTION public.hocx_photo_location_refresh_rows(", 1)
    for condition in _TENANT_FILTERS:
        assert condition in rows, condition
        rows = rows.replace(condition, "true")
    assert "hocx_rls_tenant" not in rows
    op.execute(rows)
    op.execute("REVOKE ALL ON FUNCTION public.hocx_photo_location_refresh_rows(bigint[]) FROM PUBLIC")
    trigger = _functiondef("hocx_photo_location_touch_stored_file()")
    assert trigger.count(REFRESH) == 2, "Trigger-Funktion aus 0260 unerwartet"
    op.execute(trigger.replace(REFRESH, REFRESH_ROWS))


def _photo_location_rows_downgrade() -> None:
    trigger = _functiondef("hocx_photo_location_touch_stored_file()")
    op.execute(trigger.replace(REFRESH_ROWS, REFRESH))
    op.execute("DROP FUNCTION IF EXISTS public.hocx_photo_location_refresh_rows(bigint[])")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.rls_enforcement (
            id boolean PRIMARY KEY DEFAULT true CHECK (id),
            mode text NOT NULL CHECK (mode IN ('open', 'enforce')),
            changed_at timestamptz NOT NULL DEFAULT now(),
            changed_by text NOT NULL
        )
        """
    )
    op.execute("COMMENT ON TABLE public.rls_enforcement IS 'RLS-Schalter (0900): enforce = kein Kontext, keine Zeilen; open = Notfall-Rückfall. Nur Eigentümer schreibt (admin_cli rls-mode).'")
    op.execute("INSERT INTO public.rls_enforcement (id, mode, changed_by) VALUES (true, 'enforce', 'migration:0900_rls_fail_closed')")
    op.execute("REVOKE ALL ON public.rls_enforcement FROM PUBLIC")
    for role in RUNTIME_ROLES:
        op.execute(_if_role(role, f"REVOKE ALL ON public.rls_enforcement FROM {role}"))
    # Nur lesen: Anzeige auf /admin/system
    op.execute(_if_role("hocx_app", "GRANT SELECT ON public.rls_enforcement TO hocx_app"))

    op.execute(FAIL_CLOSED_FUNCTION)

    op.execute(AUTH_FUNCTION)
    op.execute("REVOKE ALL ON FUNCTION public.hocx_auth_account_tenant(bigint) FROM PUBLIC")
    op.execute(_if_role("hocx_app", "GRANT EXECUTE ON FUNCTION public.hocx_auth_account_tenant(bigint) TO hocx_app"))

    for table, commands in PHOTO_WORKER_TABLES.items():
        for command in commands:
            name = f"photo_worker_{command.lower()}"
            check = " WITH CHECK (true)" if command == "UPDATE" else ""
            op.execute(_if_role(
                PHOTO_WORKER,
                f"CREATE POLICY {name} ON public.{table} FOR {command} TO {PHOTO_WORKER} USING (true){check}",
            ))

    _photo_location_rows_upgrade()


def downgrade() -> None:
    _photo_location_rows_downgrade()
    for table, commands in PHOTO_WORKER_TABLES.items():
        for command in commands:
            op.execute(f"DROP POLICY IF EXISTS photo_worker_{command.lower()} ON public.{table}")  # sql-ok: feste Bezeichner
    op.execute("DROP FUNCTION IF EXISTS public.hocx_auth_account_tenant(bigint)")
    op.execute(OPEN_FUNCTION)
    op.execute("DROP TABLE IF EXISTS public.rls_enforcement")
