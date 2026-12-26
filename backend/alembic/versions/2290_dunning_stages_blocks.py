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

Keine Datenänderung an Bestandszeilen (neue Spalten leer bzw. mit Standard); keine neue Tabelle.
"""

from alembic import op

revision = "2290_dunning_stages_blocks"
down_revision = "2280_assistant_finance_month"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.invoice_reminder DROP CONSTRAINT ck_invoice_reminder_level")
    op.execute("ALTER TABLE public.invoice_reminder ADD CONSTRAINT ck_invoice_reminder_level CHECK (level BETWEEN 1 AND 3)")
    op.execute("ALTER TABLE public.invoice_reminder ADD COLUMN due_on date")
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


def downgrade() -> None:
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
