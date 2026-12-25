"""KI-Assistent: Projekte (hocX 1.19, Paket P9, Register PR-02)

Revision ID: 2190_assistant_projects
Revises: 2180_assistant_business_partners
Create Date: 2026-12-25

Werkzeuge ``projects_list``/``project_get`` (Kanal assistant). Die Werkzeug-Rolle ``hocx_assistant`` liest dafür:

* ``project`` und ``project_type`` - **nur Spaltenrechte** auf das, was die Werkzeuge zeigen bzw. die Sicht der App
  braucht (``project_service.ProjectScope``: Mandant, Kreis, Leitung/Stellvertretung, Stufe). Nie die Budget-Felder
  (``budget_rappen``, ``budget_minutes``, ``billing_mode``), nie die Begründungen von Abschluss/Wiederöffnung.
* eigene RESTRICTIVE-Policy ``project_classification_assistant`` (wie ``event_classification_assistant``, 1620):
  höchstens «intern», «vertraulich» nur, wenn die Werkzeug-Session ``hocx.assistant_level = 2`` setzt (bestätigte
  Frage); nie darüber.
* zwei Sichten für die Kostenstellen-Kennzahlen (Werkzeug ``project_get`` nur mit Leserecht Finanzen und
  eingeschalteten Finanzzahlen), Eigentümer ``hocx_app`` (DEFINER, wie 1780), mandantengebunden über
  ``hocx_rls_tenant()`` und zusätzlich auf die Stufe der Werkzeug-Session begrenzt - die Rolle bekommt **keine**
  Finanz-Basistabellen:
  - ``v_assistant_project_finance``: je (Projekt, Buch, Geschäftsjahr) Ertrag/Aufwand-Ist, Anzahl Buchungszeilen
    und Ertrags-/Aufwandbudget aus den Termin-Budgets der Termine des Projekts - dieselbe Rechnung wie
    ``project_finance_service.finances`` (Ist über ``COALESCE(ledger_line.project_id, finance_transaction.project_id)``,
    nur Ertrags-/Aufwand-Blätter des Buchs in der Buchwährung; Budget ohne subsumierte Zeilen, Ertrag = Art
    ``income``, alles andere Aufwand wie ``project_budget_service.comparison``).
  - ``v_assistant_project_cost_target``: direktes Kostenziel (``project.budget_rappen``) je Buch in der Währung der
    Organisation und der Aufwand aller Jahre dieses Buchs (wie ``ProjectFinances.direct_*``).

``hocx_connector`` bekommt nichts (Projekte gehen nicht über den Claude-Connector: er hat keinen Bereich und
keine Pseudonymisierung der Titel, Entscheid P9). Zeiterfassung (P6) bleibt ohne Zugriff (PR-03). Keine
Datenänderung, keine neue Tabelle, kein neues Recht.
"""

from alembic import op

revision = "2190_assistant_projects"
down_revision = "2180_assistant_business_partners"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
ROLE = "hocx_assistant"
LEVEL = "(SELECT public.hocx_assistant_max_level())"

# Spalten, die die Werkzeuge lesen (Reihenfolge egal); alles andere bleibt ohne Recht
PROJECT_COLUMNS = (
    "id", "public_id", "tenant_id", "number", "title", "project_type_id", "status", "start_date", "end_date",
    "leader_user_id", "deputy_user_id", "partner_id", "location", "description", "tags", "circle_id",
    "classification", "classification_min", "closed_at", "archived_at",
)
TYPE_COLUMNS = ("id", "public_id", "tenant_id", "system_key", "name", "term", "archived_at")
POLICY = "project_classification_assistant"
VIEWS = ("v_assistant_project_finance", "v_assistant_project_cost_target")

# Ist und Budget je (Projekt, Buch, Geschäftsjahr). Die Stufe des Projekts begrenzt die Sicht zusätzlich (die
# Sicht läuft als Eigentümer, die RESTRICTIVE-Policy der Werkzeug-Rolle greift dort nicht).
FINANCE_VIEW = f"""
CREATE VIEW public.{VIEWS[0]} AS
SELECT p.id              AS project_id,
       fb.id             AS book_id,
       fb.public_id      AS book_public_id,
       fb.name           AS book_name,
       fb.currency       AS currency,
       fb.is_default     AS book_is_default,
       fb.is_archived    AS book_is_archived,
       fy.id             AS fiscal_year_id,
       fy.public_id      AS fiscal_year_public_id,
       fy.label          AS fiscal_year_label,
       fy.start_date     AS year_start,
       fy.end_date       AS year_end,
       fy.status         AS year_status,
       act.income_actual_rappen,
       act.expense_actual_rappen,
       act.line_count,
       bud.income_budget_rappen,
       bud.expense_budget_rappen,
       bud.budget_count
  FROM public.project p
  JOIN public.finance_book fb ON fb.tenant_id = p.tenant_id
  JOIN public.fiscal_year fy ON fy.book_id = fb.id AND fy.tenant_id = p.tenant_id
  CROSS JOIN LATERAL (
        SELECT COALESCE(SUM(CASE WHEN la.kind = 'income' THEN ll.credit_rappen - ll.debit_rappen END), 0)::bigint AS income_actual_rappen,
               COALESCE(SUM(CASE WHEN la.kind = 'expense' THEN ll.debit_rappen - ll.credit_rappen END), 0)::bigint AS expense_actual_rappen,
               COUNT(ll.id)::bigint AS line_count
          FROM public.ledger_line ll
          JOIN public.ledger_entry le ON le.id = ll.entry_id AND le.tenant_id = p.tenant_id
          LEFT JOIN public.finance_transaction ft ON ft.id = le.finance_transaction_id
          JOIN public.ledger_account la
            ON la.id = ll.ledger_account_id AND la.tenant_id = p.tenant_id AND la.book_id = fb.id AND la.is_group = false AND la.kind IN ('income', 'expense')
         WHERE ll.book_id = fb.id AND ll.currency = fb.currency AND ll.tenant_id = p.tenant_id
           AND le.entry_date >= fy.start_date AND le.entry_date <= fy.end_date
           AND COALESCE(ll.project_id, ft.project_id) = p.id
  ) act
  CROSS JOIN LATERAL (
        SELECT COALESCE(SUM(CASE WHEN la.kind = 'income' THEN bl.amount_rappen END), 0)::bigint AS income_budget_rappen,
               COALESCE(SUM(CASE WHEN la.kind <> 'income' THEN bl.amount_rappen END), 0)::bigint AS expense_budget_rappen,
               (SELECT COUNT(*) FROM public.project_budget pc
                  JOIN public.event ec ON ec.id = pc.event_id AND ec.tenant_id = p.tenant_id AND ec.project_id = p.id
                 WHERE pc.tenant_id = p.tenant_id AND pc.book_id = fb.id AND pc.fiscal_year_id = fy.id)::bigint AS budget_count
          FROM public.project_budget pb
          JOIN public.event e ON e.id = pb.event_id AND e.tenant_id = p.tenant_id AND e.project_id = p.id
          JOIN public.project_budget_line bl ON bl.project_budget_id = pb.id AND bl.tenant_id = p.tenant_id
          JOIN public.ledger_account la ON la.id = bl.ledger_account_id AND la.tenant_id = p.tenant_id
         WHERE pb.tenant_id = p.tenant_id AND pb.book_id = fb.id AND pb.fiscal_year_id = fy.id
           -- «subsumiert»: ein übergeordnetes Konto ist im selben Budget ebenfalls budgetiert (zählt nicht)
           AND NOT EXISTS (
                WITH RECURSIVE ancestor(id) AS (
                    SELECT a0.parent_id FROM public.ledger_account a0 WHERE a0.id = la.id AND a0.parent_id IS NOT NULL
                    UNION
                    SELECT a1.parent_id FROM public.ledger_account a1 JOIN ancestor ON a1.id = ancestor.id
                     WHERE a1.parent_id IS NOT NULL AND a1.book_id = la.book_id AND a1.id <> la.id
                )
                SELECT 1 FROM ancestor
                  JOIN public.project_budget_line other ON other.project_budget_id = pb.id AND other.ledger_account_id = ancestor.id
                 WHERE ancestor.id <> la.id
           )
  ) bud
 WHERE p.tenant_id = public.hocx_rls_tenant()
   AND GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level()
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

# Direktes Kostenziel: gilt für die ganze Projektdauer, nur in Büchern in der Währung der Organisation, gegen den
# Aufwand aller Jahre dieses Buchs
TARGET_VIEW = f"""
CREATE VIEW public.{VIEWS[1]} AS
SELECT p.id              AS project_id,
       fb.id             AS book_id,
       fb.public_id      AS book_public_id,
       fb.name           AS book_name,
       fb.currency       AS currency,
       fb.is_default     AS book_is_default,
       fb.is_archived    AS book_is_archived,
       p.budget_rappen::bigint AS direct_budget_rappen,
       (SELECT COALESCE(SUM(ll.debit_rappen - ll.credit_rappen), 0)::bigint
          FROM public.ledger_line ll
          JOIN public.ledger_entry le ON le.id = ll.entry_id AND le.tenant_id = p.tenant_id
          LEFT JOIN public.finance_transaction ft ON ft.id = le.finance_transaction_id
          JOIN public.ledger_account la
            ON la.id = ll.ledger_account_id AND la.tenant_id = p.tenant_id AND la.book_id = fb.id AND la.is_group = false AND la.kind = 'expense'
         WHERE ll.book_id = fb.id AND ll.currency = fb.currency AND ll.tenant_id = p.tenant_id
           AND COALESCE(ll.project_id, ft.project_id) = p.id) AS direct_expense_actual_rappen
  FROM public.project p
  JOIN public.tenant t ON t.id = p.tenant_id
  JOIN public.finance_book fb ON fb.tenant_id = p.tenant_id AND fb.currency = t.finance_currency
 WHERE p.tenant_id = public.hocx_rls_tenant()
   AND p.budget_rappen IS NOT NULL
   AND GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level()
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute(_if_role(ROLE, f"GRANT SELECT ({', '.join(PROJECT_COLUMNS)}) ON TABLE public.project TO {ROLE}"))  # sql-ok: feste Spalten
    op.execute(_if_role(ROLE, f"GRANT SELECT ({', '.join(TYPE_COLUMNS)}) ON TABLE public.project_type TO {ROLE}"))  # sql-ok: feste Spalten
    op.execute(_if_role(
        ROLE, f"CREATE POLICY {POLICY} ON public.project AS RESTRICTIVE FOR SELECT TO {ROLE} "
              f"USING (GREATEST(classification, classification_min) <= {LEVEL})",
    ))  # sql-ok: feste Bezeichner
    op.execute(FINANCE_VIEW)
    op.execute(TARGET_VIEW)
    for view in VIEWS:
        op.execute(_if_role(APP_ROLE, f"ALTER VIEW public.{view} OWNER TO {APP_ROLE}"))  # sql-ok: feste Namen
        op.execute(_if_role(ROLE, f"GRANT SELECT ON public.{view} TO {ROLE}"))  # sql-ok: feste Namen


def downgrade() -> None:
    for view in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS public.{view}")  # sql-ok: feste Sichtnamen
    op.execute(f"DROP POLICY IF EXISTS {POLICY} ON public.project")  # sql-ok: feste Bezeichner
    op.execute(_if_role(ROLE, f"REVOKE ALL ON TABLE public.project FROM {ROLE}"))  # sql-ok: feste Bezeichner
    op.execute(_if_role(ROLE, f"REVOKE ALL ON TABLE public.project_type FROM {ROLE}"))  # sql-ok: feste Bezeichner
