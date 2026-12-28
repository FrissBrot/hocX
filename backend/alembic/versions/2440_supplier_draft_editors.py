"""Lieferantenrechnungen: Bearbeitende des Entwurfs (Vier-Augen)

Revision ID: 2440_supplier_draft_editors
Revises: 2430_swiss_date_defaults
Create Date: 2026-12-28

Neue Spalte ``supplier_invoice.draft_editor_ids`` (BIGINT[], NOT NULL, leer): wer den Entwurf angelegt oder bearbeitet
hat. Die Freigabe (Vier-Augen) schliesst diese Personen aus. Bisher kam die Liste nur aus dem Audit-Protokoll, das der
Aufbewahrung unterliegt; die Spalte hält sie bei der Rechnung selbst (Audit bleibt zusätzliche Quelle).

* Backfill: angelegt (``created_by``) plus Bearbeitende aus dem Audit (``finance_supplier_invoice.created``/``.updated``).
* Nach dem Erfassen ist die Liste eingefroren (eigener Trigger, ``supplier_invoice_immutable`` wie der Kopf-Wächter).
* Keine personenbezogenen Inhalte, nur IDs (wie ``*_by``); RLS/Grants der Tabelle gelten unverändert.
"""

from alembic import op

revision = "2440_supplier_draft_editors"
down_revision = "2430_swiss_date_defaults"
branch_labels = None
depends_on = None

FROZEN_FN = """
CREATE OR REPLACE FUNCTION public.hocx_supplier_invoice_editors_frozen() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF OLD.status <> 'draft' AND NEW.draft_editor_ids IS DISTINCT FROM OLD.draft_editor_ids THEN
        RAISE EXCEPTION 'supplier_invoice_immutable' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$
"""

BACKFILL = """
UPDATE public.supplier_invoice si
   SET draft_editor_ids = ARRAY(
       SELECT DISTINCT u FROM (
           SELECT si.created_by AS u WHERE si.created_by IS NOT NULL
           UNION
           SELECT a.actor_user_id FROM public.audit_log a
            WHERE a.tenant_id = si.tenant_id AND a.entity_type = 'supplier_invoice' AND a.entity_id = si.id
              AND a.action IN ('finance_supplier_invoice.created', 'finance_supplier_invoice.updated')
              AND a.actor_user_id IS NOT NULL
       ) s ORDER BY u)
"""


def upgrade() -> None:
    op.execute("ALTER TABLE public.supplier_invoice ADD COLUMN draft_editor_ids BIGINT[] NOT NULL DEFAULT '{}'")
    # Der Kopf hat einen zurückgestellten Summen-Trigger: Ereignisse sofort ausführen, damit spätere ALTER TABLE
    # derselben Deploy-Transaktion nicht an «pending trigger events» scheitern
    op.execute("SET CONSTRAINTS trg_supplier_invoice_totals IMMEDIATE")
    op.execute(BACKFILL)
    op.execute("SET CONSTRAINTS trg_supplier_invoice_totals DEFERRED")
    op.execute(FROZEN_FN)
    op.execute("REVOKE EXECUTE ON FUNCTION public.hocx_supplier_invoice_editors_frozen() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_supplier_invoice_editors_frozen BEFORE UPDATE OF draft_editor_ids ON public.supplier_invoice "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_supplier_invoice_editors_frozen()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_supplier_invoice_editors_frozen ON public.supplier_invoice")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_supplier_invoice_editors_frozen()")
    op.execute("ALTER TABLE public.supplier_invoice DROP COLUMN IF EXISTS draft_editor_ids")
