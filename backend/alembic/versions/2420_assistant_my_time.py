"""KI-Assistent: eigene Zeiterfassung (hocX 1.19, Entscheid 28.12.2026 «nur eigene Zeit»)

Revision ID: 2420_assistant_my_time
Revises: 2410_billing_function_grants
Create Date: 2026-12-28

Werkzeug ``time_mine`` (Kanal assistant). Die Werkzeug-Rolle ``hocx_assistant`` bekommt **keinen** Zugriff auf
``time_entry`` selbst, sondern nur auf die Sicht ``v_assistant_time_entry`` (Eigentümer ``hocx_app``, DEFINER wie
``v_assistant_project_billing`` aus 2390): Mandant über ``hocx_rls_tenant()``, nur Spalten, die das Werkzeug zeigt -
nie Sätze (``rate_rappen``), Beschreibungen, Korrekturbegründungen, Personen-Snapshot oder Fremdschlüssel auf Dritte.
Welche Person gefragt ist, schränkt das Werkzeug ein (``person_user_id`` = fragende Person, Rechte ``time.track`` und
Abo-Funktion in der Werkzeug-Schicht); die Sicht liefert dafür ``person_user_id``.

Projekte oberhalb der Stufe der Werkzeug-Session («vertraulich» ohne bestätigte Frage) erscheinen mit ``level_hidden``
und ohne Projekt, Tätigkeit und Begründung - so kann das Werkzeug «x Stunden auf nicht angezeigten Projekten» melden,
statt die Summe stillschweigend zu kürzen. Keine Datenänderung, keine neue Tabelle, kein neues Recht.
"""

from alembic import op

revision = "2420_assistant_my_time"
down_revision = "2410_billing_function_grants"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
ROLE = "hocx_assistant"
VIEW = "v_assistant_time_entry"

TIME_VIEW = f"""
CREATE VIEW public.{VIEW} AS
SELECT e.id,
       e.public_id,
       e.tenant_id,
       e.person_user_id,
       e.work_date,
       e.minutes,
       e.rounded_minutes,
       e.billable,
       e.status,
       e.submitted_at,
       e.decided_at,
       (GREATEST(p.classification, p.classification_min) > public.hocx_assistant_max_level()) AS level_hidden,
       CASE WHEN GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level() THEN p.id END AS project_id,
       CASE WHEN GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level() THEN p.public_id END AS project_public_id,
       CASE WHEN GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level() THEN p.number END AS project_number,
       CASE WHEN GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level() THEN p.title END AS project_title,
       CASE WHEN GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level() THEN GREATEST(p.classification, p.classification_min) END AS project_level,
       CASE WHEN GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level() THEN a.name END AS activity_name,
       CASE WHEN GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level() AND e.status = 'rejected' THEN e.reject_reason END AS reject_reason
  FROM public.time_entry e
  JOIN public.project p ON p.id = e.project_id AND p.tenant_id = e.tenant_id
  LEFT JOIN public.activity_type a ON a.id = e.activity_type_id AND a.tenant_id = e.tenant_id
 WHERE e.tenant_id = public.hocx_rls_tenant()
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute(TIME_VIEW)
    op.execute(_if_role(APP_ROLE, f"ALTER VIEW public.{VIEW} OWNER TO {APP_ROLE}"))  # sql-ok: feste Namen
    op.execute(_if_role(ROLE, f"GRANT SELECT ON public.{VIEW} TO {ROLE}"))  # sql-ok: feste Namen


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: feste Sicht
