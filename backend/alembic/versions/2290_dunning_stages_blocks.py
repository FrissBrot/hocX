"""Mahnwesen: drei Stufen, neue Frist, Mahnsperre (1.19 M-a, Entscheide M1/M3/M6 vom 26.12.2026)

Revision ID: 2290_dunning_stages_blocks
Revises: 2280_assistant_finance_month
Create Date: 2026-12-26

* ``invoice_reminder.level`` 1-3 (bisher 1-2): je Buch 1 bis 3 Stufen (``finance_book.reminder_after_days``).
* ``invoice_reminder.due_on``: neue Zahlungsfrist, beim Versand gesetzt (Versandtag + Frist des Buchs); die nächste Stufe
  kommt erst nach Ablauf dieser Frist.
* ``finance_book.reminder_deadline_days`` (Standard 10, 5-60).
* Mahnsperre je Rechnung und je Geschäftspartner: ``reminder_block_reason`` (Pflicht für eine Sperre, höchstens 200
  Zeichen) und optional ``reminder_block_until`` (bis und mit; leer = unbefristet).

* Sicht ``v_assistant_finance_dunning`` (wie 1780): je Buch und Stufe die vorgeschlagenen und die versendeten Mahnungen mit
  laufender Frist sowie die gesperrten offenen Rechnungen (Anzahl, offener Betrag) - nur Aggregate für das Werkzeug
  ``finance_numbers``; SELECT nur ``hocx_assistant``.

Datenänderung nur im Bestand ``invoice_reminder``: versendete Erinnerungen ohne Frist bekommen ``due_on`` = Versandtag + Frist
(10 Tage), damit sie weiter eskalieren. Keine Buchung betroffen. Der Rückbau löscht Stufe-3-Erinnerungen (ihre Geschichte
geht dabei verloren) und kürzt die Stufen auf zwei.
"""

from alembic import op

revision = "2290_dunning_stages_blocks"
down_revision = "2280_assistant_finance_month"
branch_labels = None
depends_on = None


VIEW = "v_assistant_finance_dunning"
_VIEW_SQL = f"""
CREATE VIEW public.{VIEW} AS
SELECT fb.id AS book_id, fb.public_id AS book_public_id, fb.name AS book_name, fb.currency,
       ('reminders_' || r.status)::text AS metric, r.level::integer AS level,
       COUNT(*)::bigint AS item_count, COALESCE(SUM(i.total_rappen - i.paid_rappen), 0)::bigint AS sum_rappen
  FROM public.invoice_reminder r
  JOIN public.invoice i ON i.id = r.invoice_id AND i.tenant_id = r.tenant_id AND i.status IN ('issued', 'partially_paid')
  JOIN public.finance_book fb ON fb.id = i.book_id AND fb.tenant_id = i.tenant_id
 WHERE r.tenant_id = public.hocx_rls_tenant()
   AND (r.status = 'proposed' OR (r.status = 'sent' AND r.due_on >= (now() AT TIME ZONE 'Europe/Zurich')::date))
 GROUP BY fb.id, fb.public_id, fb.name, fb.currency, r.status, r.level
UNION ALL
SELECT fb.id, fb.public_id, fb.name, fb.currency, 'blocked', NULL::integer,
       COUNT(*)::bigint, COALESCE(SUM(i.total_rappen - i.paid_rappen), 0)::bigint
  FROM public.invoice i
  JOIN public.finance_book fb ON fb.id = i.book_id AND fb.tenant_id = i.tenant_id
  LEFT JOIN public.business_partner bp ON bp.id = i.partner_id AND bp.tenant_id = i.tenant_id
 WHERE i.tenant_id = public.hocx_rls_tenant() AND i.status IN ('issued', 'partially_paid')
   AND ((i.reminder_block_reason IS NOT NULL AND (i.reminder_block_until IS NULL
         OR i.reminder_block_until >= (now() AT TIME ZONE 'Europe/Zurich')::date))
     OR (bp.reminder_block_reason IS NOT NULL AND (bp.reminder_block_until IS NULL
         OR bp.reminder_block_until >= (now() AT TIME ZONE 'Europe/Zurich')::date)))
 GROUP BY fb.id, fb.public_id, fb.name, fb.currency
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _own_and_grant() -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_app') THEN ALTER VIEW public.{VIEW} OWNER TO hocx_app; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_assistant') THEN GRANT SELECT ON public.{VIEW} TO hocx_assistant; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    op.execute("ALTER TABLE public.invoice_reminder DROP CONSTRAINT ck_invoice_reminder_level")
    op.execute("ALTER TABLE public.invoice_reminder ADD CONSTRAINT ck_invoice_reminder_level CHECK (level BETWEEN 1 AND 3)")
    op.execute("ALTER TABLE public.invoice_reminder ADD COLUMN due_on date")
    # Bestand: schon versendete Erinnerungen bekommen die Frist ab ihrem Versandtag (sonst eskalierten sie nie weiter)
    op.execute("ALTER TABLE public.finance_book ADD COLUMN reminder_deadline_days smallint NOT NULL DEFAULT 10")
    op.execute("ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_reminder_deadline "
               "CHECK (reminder_deadline_days BETWEEN 5 AND 60)")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT ck_finance_book_reminder_days")
    op.execute("ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_reminder_days "
               "CHECK (reminder_after_days IS NULL OR array_length(reminder_after_days, 1) BETWEEN 1 AND 3)")
    for table in ("invoice", "business_partner"):
        op.execute(f"ALTER TABLE public.{table} ADD COLUMN reminder_block_reason text")  # sql-ok: feste Tabellennamen
        op.execute(f"ALTER TABLE public.{table} ADD COLUMN reminder_block_until date")  # sql-ok: feste Tabellennamen
        op.execute(
            f"ALTER TABLE public.{table} ADD CONSTRAINT ck_{table}_reminder_block CHECK ("  # sql-ok: feste Tabellennamen
            "(reminder_block_reason IS NULL AND reminder_block_until IS NULL) OR "
            "(reminder_block_reason IS NOT NULL AND char_length(reminder_block_reason) BETWEEN 1 AND 200))"
        )
    op.execute(
        "UPDATE public.invoice_reminder r SET due_on = (r.sent_at AT TIME ZONE 'Europe/Zurich')::date + fb.reminder_deadline_days "
        "FROM public.invoice i JOIN public.finance_book fb ON fb.id = i.book_id AND fb.tenant_id = i.tenant_id "
        "WHERE i.id = r.invoice_id AND i.tenant_id = r.tenant_id AND r.status = 'sent' AND r.due_on IS NULL "
        "AND r.sent_at IS NOT NULL"
    )
    op.execute(_VIEW_SQL)
    op.execute(_own_and_grant())


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: fester Sichtname
    for table in ("invoice", "business_partner"):
        op.execute(f"ALTER TABLE public.{table} DROP CONSTRAINT IF EXISTS ck_{table}_reminder_block")  # sql-ok: feste Namen
        op.execute(f"ALTER TABLE public.{table} DROP COLUMN IF EXISTS reminder_block_until")  # sql-ok: feste Namen
        op.execute(f"ALTER TABLE public.{table} DROP COLUMN IF EXISTS reminder_block_reason")  # sql-ok: feste Namen
    op.execute("UPDATE public.finance_book SET reminder_after_days = reminder_after_days[1:2] "
               "WHERE array_length(reminder_after_days, 1) > 2")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT ck_finance_book_reminder_days")
    op.execute("ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_reminder_days "
               "CHECK (reminder_after_days IS NULL OR array_length(reminder_after_days, 1) BETWEEN 1 AND 2)")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_reminder_deadline")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS reminder_deadline_days")
    op.execute("ALTER TABLE public.invoice_reminder DROP COLUMN IF EXISTS due_on")
    op.execute("DELETE FROM public.invoice_reminder WHERE level = 3")
    op.execute("ALTER TABLE public.invoice_reminder DROP CONSTRAINT ck_invoice_reminder_level")
    op.execute("ALTER TABLE public.invoice_reminder ADD CONSTRAINT ck_invoice_reminder_level CHECK (level BETWEEN 1 AND 2)")
