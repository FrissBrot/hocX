"""Zeit: Text ist Pflicht, Wochen-Erinnerung, keine offene Zeit an abgeschlossenen Projekten

Revision ID: 2450_time_capture_rules
Revises: 2440_supplier_draft_editors
Create Date: 2026-12-28

Reste der Zeiterfassung aus 1.19 (Nutzer-Entscheid 28.12.2026, Brief 76 «Erfassung», 1.20-Entwurf E9):

* ``time_settings.text_required`` (Vorgabe aus): «Text ist Pflicht» je Organisation. Durchgesetzt im Dienst
  (``time_service``: Erfassen, Ändern, Korrigieren, Einreichen) - kein Datenbank-CHECK, weil Bestandseinträge ohne
  Text gültig bleiben, wenn die Organisation den Schalter später einschaltet.
* ``time_settings.week_reminder`` (Vorgabe an): Erinnerung am Montag 07:00 (Europe/Zurich) für die Vorwoche, wenn
  noch Einträge im Entwurf oder zurückgewiesen sind (Job ``time_week_reminders``). Organisationen ohne Zeile in
  ``time_settings`` haben die Vorgabe (``time_service.settings_for``).
* **Keine offene Zeit an einem abgeschlossenen Projekt** (Verdacht 28.12.: Abschliessen während jemand Zeit erfasst).
  ``project_service.close`` zählt offene Zeit, ``time_service`` prüft den Projektstatus - beides ohne Sperre gelesen,
  zwei gleichzeitige Transaktionen konnten so einen Entwurf an einem abgeschlossenen Projekt hinterlassen. Der Dienst
  sperrt jetzt (Projekt ``FOR SHARE`` beim Erfassen, ``FOR UPDATE`` beim Abschliessen); die Datenbank sichert es
  zusätzlich (HX006):
  - ``hocx_time_entry_project_open`` (``time_entry`` BEFORE INSERT / UPDATE OF project_id): ein Eintrag im Entwurf,
    eingereicht oder zurückgewiesen entsteht bzw. landet nie an einem abgeschlossenen Projekt. Die Zeile des Projekts
    wird dafür ``FOR SHARE`` gelesen: ein gleichzeitiges Abschliessen wartet bzw. wird gesehen. Abgebrochene Projekte
    dürfen offene Zeit behalten (Dienst: Abbrechen ohne Prüfung); Klon und Import übernehmen sie unverändert. Offene
    Zeit an abgeschlossenen Projekten (Altbestand vor dem Fix) lassen Klon und Import aus (Import mit Warnung). Neue Zeit
    an abgebrochenen, pausierten oder archivierten Projekten verhindert der Dienst.
  - ``hocx_project_close_time_check`` (``project`` BEFORE UPDATE OF status): «abgeschlossen» nur ohne offene Zeit
    (Abbrechen bleibt mit offener Zeit möglich, wie im Dienst). Die Zeile ist beim BEFORE-Trigger schon gesperrt.
  Übergänge innerhalb der offenen Stati (einreichen, zurückziehen, zurückweisen) ändern die Zahl offener Einträge
  nicht und bleiben unberührt; ebenso Personen-Löschungen (SET NULL).
* Sicht ``v_assistant_time_settings`` (Eigentümer ``hocx_app``, nur ``hocx_assistant``): die beiden Schalter und die
  Rundung des Mandanten für das Werkzeug ``time_mine`` - die Tabelle selbst bleibt für die Werkzeug-Rolle gesperrt.

Bestandsdaten: nur neue Spalten mit Vorgabe. Ein Bestand mit offener Zeit an abgeschlossenen Projekten (vor dem Fix
möglich) bleibt unverändert; die Trigger verhindern nur neue Fälle. Neue Funktionen nicht für PUBLIC ausführbar.
"""

from alembic import op

revision = "2450_time_capture_rules"
down_revision = "2440_supplier_draft_editors"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
ASSISTANT_ROLE = "hocx_assistant"
VIEW = "v_assistant_time_settings"
FUNCTIONS = ("hocx_time_entry_project_open()", "hocx_project_close_time_check()")

# Offene Stati = time_service.EDITABLE_STATUSES + eingereicht (project_service.OPEN_TIME_STATUSES)
ENTRY_PROJECT_OPEN = """
CREATE OR REPLACE FUNCTION public.hocx_time_entry_project_open() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_status text;
BEGIN
    IF NEW.status NOT IN ('draft', 'submitted', 'rejected') THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.project_id IS NOT DISTINCT FROM OLD.project_id THEN
        RETURN NEW;
    END IF;
    -- FOR SHARE: ein gleichzeitiges Abschliessen (UPDATE) wartet auf diese Transaktion bzw. wird hier gesehen
    SELECT p.status INTO v_status
      FROM project p WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id FOR SHARE;
    IF FOUND AND v_status = 'closed' THEN
        RAISE EXCEPTION 'time_project_ended' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$
"""

PROJECT_CLOSE_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_project_close_time_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.status = 'closed' AND OLD.status IS DISTINCT FROM 'closed' AND EXISTS (
            SELECT 1 FROM time_entry e
             WHERE e.tenant_id = NEW.tenant_id AND e.project_id = NEW.id
               AND e.status IN ('draft', 'submitted', 'rejected')) THEN
        RAISE EXCEPTION 'project_time_open' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$
"""

SETTINGS_VIEW = f"""
CREATE VIEW public.{VIEW} AS
SELECT s.tenant_id, s.rounding_unit, s.text_required, s.week_reminder
  FROM public.time_settings s
 WHERE s.tenant_id = public.hocx_rls_tenant()
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(
        "ALTER TABLE public.time_settings "
        "ADD COLUMN text_required boolean NOT NULL DEFAULT false, "
        "ADD COLUMN week_reminder boolean NOT NULL DEFAULT true"
    )
    op.execute(ENTRY_PROJECT_OPEN)
    op.execute(PROJECT_CLOSE_CHECK)
    op.execute(
        "CREATE TRIGGER trg_time_entry_project_open BEFORE INSERT OR UPDATE OF project_id ON public.time_entry "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_time_entry_project_open()"
    )
    op.execute(
        "CREATE TRIGGER trg_project_close_time_check BEFORE UPDATE OF status ON public.project "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_project_close_time_check()"
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen
    op.execute(SETTINGS_VIEW)
    op.execute(_if_role(APP_ROLE, f"ALTER VIEW public.{VIEW} OWNER TO {APP_ROLE}"))  # sql-ok: feste Namen
    op.execute(_if_role(ASSISTANT_ROLE, f"GRANT SELECT ON public.{VIEW} TO {ASSISTANT_ROLE}"))  # sql-ok: feste Namen
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: feste Sicht
    op.execute("DROP TRIGGER IF EXISTS trg_project_close_time_check ON public.project")
    op.execute("DROP TRIGGER IF EXISTS trg_time_entry_project_open ON public.time_entry")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("ALTER TABLE public.time_settings DROP COLUMN IF EXISTS week_reminder, DROP COLUMN IF EXISTS text_required")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
