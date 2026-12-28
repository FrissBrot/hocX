"""Ertragskonto je Tätigkeit, Nachkalkulation nach Aufbewahrungs-Löschung

Revision ID: 2450_activity_income_account
Revises: 2440_time_capture_rules
Create Date: 2026-12-28

Reste aus 1.19 (Nutzer-Entscheide 28.12.2026, 1.20-Entwurf E9 und E13), volle Qualitätsregel Finanzen:

* ``activity_type.income_account_id`` (NULL = Vorgabe «Konto der Verrechnung», also das bisherige Verhalten): die
  Rechnungszeile einer Tätigkeit bucht auf dieses Ertragskonto, sofern es zum Buch der Verrechnung gehört; sonst auf
  das in der Verrechnung gewählte Konto (``project_billing_service.build``). Fremdschlüssel mandantenscharf über
  ``(tenant_id, income_account_id)`` auf das neue ``uq_ledger_account_tenant_id`` (``ON DELETE SET NULL`` nur der
  Konto-Spalte). Guard ``hocx_activity_income_account_guard`` (HX006): nur Ertrags- oder Durchlaufkonten, keine
  Gruppe, nicht die festen Konten «Rundungsdifferenzen»/«Mahngebühren» - dieselben Regeln wie
  ``invoice_service._resolve_income_account`` beim Speichern einer Position. Ein später archiviertes Konto bleibt
  gespeichert; die Verrechnung lehnt es dann ab (``income_account_invalid``), statt still umzubuchen.
* **Nachkalkulation nach Aufbewahrungs-Löschung (E13)**: die Aufbewahrung (``finance_retention_service``, 10 Jahre)
  löscht ausgestellte Rechnungen samt Zeilen; ``billing_item.invoice_id`` fällt auf NULL, die Leistung bleibt
  verrechnet. Bisher summierte die Nachkalkulation nur Rechnungszeilen und zeigte «verrechnet» mit 0 CHF. Neu kommt
  der Betrag solcher Zeilen aus ``billing_item`` (je Rechnungszeile ``line_key``: Menge × Satz, gleiche Rundung wie
  die Zeile und der Invarianten-Trigger HX016). Die Sicht ``v_assistant_project_billing`` rechnet gleich
  (``billed_rappen`` enthält den Anteil, neue Spalte ``billed_retained_rappen`` am Ende).

Keine Datenänderung an Bestandsdaten (neue Spalte NULL, neuer eindeutiger Index auf einer ohnehin eindeutigen
Spaltenkombination). Neue Funktion nicht für PUBLIC ausführbar.
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "2450_activity_income_account"
down_revision = "2440_time_capture_rules"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
ASSISTANT_ROLE = "hocx_assistant"
VIEW = "v_assistant_project_billing"
FUNCTIONS = ("hocx_activity_income_account_guard()",)


def _load(filename: str):
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M2390 = _load("2390_project_billing.py")

ACCOUNT_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_activity_income_account_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    a record;
BEGIN
    IF NEW.income_account_id IS NULL THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.income_account_id IS NOT DISTINCT FROM OLD.income_account_id THEN
        RETURN NEW;
    END IF;
    SELECT kind, is_group, is_archived, template_key INTO a
      FROM ledger_account WHERE tenant_id = NEW.tenant_id AND id = NEW.income_account_id;
    IF NOT FOUND OR a.kind NOT IN ('income', 'clearing') OR a.is_group OR a.is_archived
       OR a.template_key IN ('rounding_difference', 'dunning_fees') THEN
        RAISE EXCEPTION 'activity_income_account_invalid' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$
"""

# Wie 2390, ``billed_rappen`` zusätzlich mit den Zeilen gelöschter Rechnungen (r) und neue Spalte am Ende
BILLING_VIEW = f"""
CREATE OR REPLACE VIEW public.{VIEW} AS
SELECT p.id AS project_id,
       p.budget_minutes,
       t.minutes_recorded, t.minutes_waiting, t.minutes_open, t.minutes_not_billable, t.minutes_zero,
       COALESCE(b.minutes_in_draft, 0)::bigint AS minutes_in_draft,
       COALESCE(b.minutes_billed, 0)::bigint AS minutes_billed,
       COALESCE(o.open_rappen, 0)::bigint AS open_time_rappen,
       COALESCE(c.charges_open, 0)::bigint AS charges_open,
       COALESCE(c.charges_open_rappen, 0)::bigint AS charges_open_rappen,
       COALESCE(l.in_draft_rappen, 0)::bigint AS in_draft_rappen,
       (COALESCE(l.billed_rappen, 0) + COALESCE(r.retained_rappen, 0))::bigint AS billed_rappen,
       COALESCE(r.retained_rappen, 0)::bigint AS billed_retained_rappen
  FROM public.project p
  CROSS JOIN LATERAL (
        SELECT COALESCE(sum(e.minutes) FILTER (WHERE e.status <> 'rejected'), 0)::bigint AS minutes_recorded,
               COALESCE(sum(e.rounded_minutes) FILTER (WHERE e.billable AND e.status IN ('draft', 'submitted')), 0)::bigint AS minutes_waiting,
               COALESCE(sum(e.rounded_minutes) FILTER (WHERE e.billable AND e.status = 'approved'), 0)::bigint AS minutes_open,
               COALESCE(sum(e.minutes) FILTER (WHERE NOT e.billable AND e.status <> 'rejected'), 0)::bigint AS minutes_not_billable,
               count(*) FILTER (WHERE e.billable AND e.status = 'approved' AND e.rounded_minutes = 0)::bigint AS minutes_zero
          FROM public.time_entry e WHERE e.tenant_id = p.tenant_id AND e.project_id = p.id
  ) t
  LEFT JOIN LATERAL (
        SELECT sum((g.m * g.rate_rappen + 30) / 60) AS open_rappen
          FROM (SELECT e.activity_type_id, e.rate_rappen, sum(e.rounded_minutes)::bigint AS m
                  FROM public.time_entry e
                 WHERE e.tenant_id = p.tenant_id AND e.project_id = p.id AND e.billable AND e.status = 'approved'
                 GROUP BY e.activity_type_id, e.rate_rappen) g
  ) o ON true
  LEFT JOIN LATERAL (
        SELECT sum(bi.minutes) FILTER (WHERE i.status = 'draft') AS minutes_in_draft,
               sum(bi.minutes) FILTER (WHERE i.id IS NULL OR i.status <> 'draft') AS minutes_billed
          FROM public.billing_item bi LEFT JOIN public.invoice i ON i.id = bi.invoice_id
         WHERE bi.tenant_id = p.tenant_id AND bi.project_id = p.id AND bi.released_at IS NULL AND bi.source = 'time'
  ) b ON true
  LEFT JOIN LATERAL (
        SELECT count(*) AS charges_open, sum(pc.amount_rappen) AS charges_open_rappen
          FROM public.project_charge pc
         WHERE pc.tenant_id = p.tenant_id AND pc.project_id = p.id AND pc.billable AND pc.billed_at IS NULL
  ) c ON true
  LEFT JOIN LATERAL (
        SELECT sum(il.amount_rappen) FILTER (WHERE i.status = 'draft') AS in_draft_rappen,
               sum(il.amount_rappen) FILTER (WHERE i.status NOT IN ('draft', 'cancelled')) AS billed_rappen
          FROM public.invoice i JOIN public.invoice_line il ON il.invoice_id = i.id AND il.billing_key IS NOT NULL
         WHERE i.tenant_id = p.tenant_id AND i.project_id = p.id
  ) l ON true
  LEFT JOIN LATERAL (
        SELECT sum((g.q * g.unit_rappen + 50) / 100) AS retained_rappen
          FROM (SELECT bi.line_key, bi.unit_rappen, sum(bi.quantity_hundredths)::bigint AS q
                  FROM public.billing_item bi
                 WHERE bi.tenant_id = p.tenant_id AND bi.project_id = p.id AND bi.invoice_id IS NULL AND bi.released_at IS NULL
                 GROUP BY bi.line_key, bi.unit_rappen) g
  ) r ON true
 WHERE p.tenant_id = public.hocx_rls_tenant()
   AND GREATEST(p.classification, p.classification_min) <= public.hocx_assistant_max_level()
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.ledger_account ADD CONSTRAINT uq_ledger_account_tenant_id UNIQUE (tenant_id, id)")
    op.execute("ALTER TABLE public.activity_type ADD COLUMN income_account_id bigint")
    op.execute(
        "ALTER TABLE public.activity_type ADD CONSTRAINT fk_activity_type_income_account FOREIGN KEY (tenant_id, income_account_id) "
        "REFERENCES public.ledger_account (tenant_id, id) ON DELETE SET NULL (income_account_id)"
    )
    op.execute("CREATE INDEX idx_activity_type_income_account ON public.activity_type (income_account_id) WHERE income_account_id IS NOT NULL")
    op.execute(ACCOUNT_GUARD)
    op.execute(
        "CREATE TRIGGER trg_activity_income_account_guard BEFORE INSERT OR UPDATE OF income_account_id ON public.activity_type "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_activity_income_account_guard()"
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen
    op.execute(BILLING_VIEW)
    op.execute(_if_role(APP_ROLE, f"ALTER VIEW public.{VIEW} OWNER TO {APP_ROLE}"))  # sql-ok: feste Namen
    op.execute(_if_role(ASSISTANT_ROLE, f"GRANT SELECT ON public.{VIEW} TO {ASSISTANT_ROLE}"))  # sql-ok: feste Namen
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # Sicht wie 2390 (Spalte am Ende entfällt: neu anlegen)
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: feste Sicht
    _M2390._view()
    op.execute("DROP TRIGGER IF EXISTS trg_activity_income_account_guard ON public.activity_type")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("ALTER TABLE public.activity_type DROP CONSTRAINT IF EXISTS fk_activity_type_income_account")
    op.execute("DROP INDEX IF EXISTS public.idx_activity_type_income_account")
    op.execute("ALTER TABLE public.activity_type DROP COLUMN IF EXISTS income_account_id")
    op.execute("ALTER TABLE public.ledger_account DROP CONSTRAINT IF EXISTS uq_ledger_account_tenant_id")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
