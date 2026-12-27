"""Rückweg doppelte Buchhaltung -> Kassenbuch (1.19)

Revision ID: 2370_finance_method_back
Revises: 2360_assistant_import_ai
Create Date: 2026-12-27

Ein doppisch geführtes Buch kann auf einen Jahresbeginn zum Kassenbuch zurück (services/finance_method_back_service.py,
Mockup Nr. 91 Fassung 2). Nichts wird umgebucht:

* ``finance_book.cashbook_since`` - erster Tag im Kassenbuch nach einer Umstellung (frühere Jahre bleiben doppelt);
* ``finance_book.cashbook_planned_from/_by/_at`` - geplante Umstellung auf den Beginn des nächsten Geschäftsjahrs (Job
  ``finance_method_switch``); nur für doppisch geführte Bücher (``ck_finance_book_cashbook_plan``);
* ``hocx_finance_book_guard`` (1730) lässt den Rückweg doppelt -> Kassenbuch jetzt zu, wenn ``cashbook_since`` gesetzt ist,
  ab dort keine Buchung der doppelten Buchhaltung besteht und alle Bilanzkonten ausser Geldkonten und Eigenkapital
  ausgeglichen sind (ohne Stichtag bleibt die bisherige Sperre);
* Trigger ``hocx_ledger_entry_cashbook_guard`` (HX030): in einem Kassenbuch mit ``cashbook_since`` keine Buchung der
  doppelten Buchhaltung (Hauptbuch-Buchung ohne einfache Kassenbuch-Buchung) ab diesem Tag - weder neu noch verschoben.

Bestand: alle neuen Spalten leer, keine Datenänderung (Qualitätsregel Finanzen 10).
"""

from alembic import op

revision = "2370_finance_method_back"
down_revision = "2360_assistant_import_ai"
branch_labels = None
depends_on = None

GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_entry_cashbook_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
    since date;
BEGIN
    IF NEW.finance_transaction_id IS NOT NULL THEN
        RETURN NEW;  -- einfache Kassenbuch-Buchung: in beiden Methoden gleich
    END IF;
    SELECT cashbook_since INTO since FROM public.finance_book
     WHERE id = NEW.book_id AND method = 'cashbook' AND cashbook_since IS NOT NULL;
    IF since IS NOT NULL AND NEW.entry_date >= since THEN
        RAISE EXCEPTION 'HX030: Das Buch führt ab % ein Kassenbuch (keine Buchung der doppelten Buchhaltung)', since
            USING ERRCODE = 'P0001';
    END IF;
    RETURN NEW;
END
$$;
"""  # sql-ok: feste Bezeichner


# Bisheriger Schutz (1730) als Rückbau; der neue lässt den geprüften Rückweg mit Stichtag zu.
BOOK_GUARD_OLD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_book_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        -- Mandant wird gerade gelöscht (Kaskade): erlaubt.
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;
        END IF;
        IF OLD.is_default THEN
            RAISE EXCEPTION 'finance_book_default_locked' USING ERRCODE = 'HX006';
        END IF;
        IF EXISTS (SELECT 1 FROM fiscal_year WHERE book_id = OLD.id AND status = 'closed') THEN
            RAISE EXCEPTION 'finance_book_has_closed_years' USING ERRCODE = 'HX006';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
            RAISE EXCEPTION 'finance_book_tenant_mismatch' USING ERRCODE = 'HX003';
        END IF;
        -- Standard nicht wegschaltbar, solange es das einzige (nicht archivierte) Buch ist.
        IF OLD.is_default AND NOT NEW.is_default
           AND NOT EXISTS (
               SELECT 1 FROM finance_book WHERE tenant_id = OLD.tenant_id AND id <> OLD.id AND NOT is_archived
           ) THEN
            RAISE EXCEPTION 'finance_book_default_required' USING ERRCODE = 'HX006';
        END IF;
        -- Standard-Buch nie archivieren (es muss ein aktives Standard-Buch geben).
        IF NEW.is_default AND NEW.is_archived THEN
            RAISE EXCEPTION 'finance_book_default_archived' USING ERRCODE = 'HX006';
        END IF;
        -- Methode nicht von doppelt auf einfach zurückdrehen, solange Journalsätze oder Bilanzkonten
        -- mit Zeilen bestehen (sonst gingen Buchungen verloren).
        IF OLD.method = 'double' AND NEW.method = 'cashbook'
           AND (EXISTS (SELECT 1 FROM ledger_entry WHERE book_id = OLD.id AND source = 'journal')
                OR EXISTS (
                    SELECT 1 FROM ledger_line l JOIN ledger_account a ON a.id = l.ledger_account_id
                     WHERE l.book_id = OLD.id AND a.finance_account_id IS NULL
                       AND a.kind IN ('asset', 'liability', 'equity')
                )) THEN
            RAISE EXCEPTION 'finance_book_method_locked' USING ERRCODE = 'HX006';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""  # sql-ok: feste Bezeichner

BOOK_GUARD_NEW = """
CREATE OR REPLACE FUNCTION public.hocx_finance_book_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        -- Mandant wird gerade gelöscht (Kaskade): erlaubt.
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;
        END IF;
        IF OLD.is_default THEN
            RAISE EXCEPTION 'finance_book_default_locked' USING ERRCODE = 'HX006';
        END IF;
        IF EXISTS (SELECT 1 FROM fiscal_year WHERE book_id = OLD.id AND status = 'closed') THEN
            RAISE EXCEPTION 'finance_book_has_closed_years' USING ERRCODE = 'HX006';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
            RAISE EXCEPTION 'finance_book_tenant_mismatch' USING ERRCODE = 'HX003';
        END IF;
        -- Standard nicht wegschaltbar, solange es das einzige (nicht archivierte) Buch ist.
        IF OLD.is_default AND NOT NEW.is_default
           AND NOT EXISTS (
               SELECT 1 FROM finance_book WHERE tenant_id = OLD.tenant_id AND id <> OLD.id AND NOT is_archived
           ) THEN
            RAISE EXCEPTION 'finance_book_default_required' USING ERRCODE = 'HX006';
        END IF;
        -- Standard-Buch nie archivieren (es muss ein aktives Standard-Buch geben).
        IF NEW.is_default AND NEW.is_archived THEN
            RAISE EXCEPTION 'finance_book_default_archived' USING ERRCODE = 'HX006';
        END IF;
        -- Methode nicht von doppelt auf einfach zurückdrehen, solange Journalsätze oder Bilanzkonten
        -- mit Zeilen bestehen (sonst gingen Buchungen verloren).
        -- Rückweg auf das Kassenbuch (1.19, finance_method_back_service): nur mit Stichtag cashbook_since, ohne Buchung der
        -- doppelten Buchhaltung ab dem Stichtag und mit ausgeglichenen Bilanzkonten (ohne Geldkonten, Eigenkapital) -
        -- dann geht nichts verloren, frühere Jahre bleiben doppelt.
        IF OLD.method = 'double' AND NEW.method = 'cashbook' AND NEW.cashbook_since IS NOT NULL THEN
            IF EXISTS (SELECT 1 FROM ledger_entry WHERE book_id = OLD.id AND entry_date >= NEW.cashbook_since
                                                   AND finance_transaction_id IS NULL)
               OR EXISTS (
                    SELECT 1 FROM ledger_line l JOIN ledger_account a ON a.id = l.ledger_account_id
                     WHERE l.book_id = OLD.id AND a.finance_account_id IS NULL AND a.is_group = false
                       AND a.kind IN ('asset', 'liability')
                     GROUP BY l.ledger_account_id, l.currency HAVING SUM(l.debit_rappen - l.credit_rappen) <> 0
                ) THEN
                RAISE EXCEPTION 'finance_book_method_locked' USING ERRCODE = 'HX006';
            END IF;
        ELSIF OLD.method = 'double' AND NEW.method = 'cashbook'
           AND (EXISTS (SELECT 1 FROM ledger_entry WHERE book_id = OLD.id AND source = 'journal')
                OR EXISTS (
                    SELECT 1 FROM ledger_line l JOIN ledger_account a ON a.id = l.ledger_account_id
                     WHERE l.book_id = OLD.id AND a.finance_account_id IS NULL
                       AND a.kind IN ('asset', 'liability', 'equity')
                )) THEN
            RAISE EXCEPTION 'finance_book_method_locked' USING ERRCODE = 'HX006';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute("ALTER TABLE public.finance_book ADD COLUMN cashbook_since date")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN cashbook_planned_from date")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN cashbook_planned_by bigint REFERENCES app_user(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN cashbook_planned_at timestamptz")
    op.execute("ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_cashbook_plan "
               "CHECK (cashbook_planned_from IS NULL OR method = 'double')")
    op.execute("CREATE INDEX idx_finance_book_cashbook_plan ON public.finance_book (cashbook_planned_from) "
               "WHERE cashbook_planned_from IS NOT NULL")
    op.execute(GUARD)
    op.execute(BOOK_GUARD_NEW)
    op.execute("CREATE TRIGGER trg_ledger_entry_cashbook_guard BEFORE INSERT OR UPDATE OF entry_date, book_id, finance_transaction_id "
               "ON public.ledger_entry FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_entry_cashbook_guard()")


def downgrade() -> None:
    op.execute(BOOK_GUARD_OLD)
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_entry_cashbook_guard ON public.ledger_entry")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_ledger_entry_cashbook_guard()")
    op.execute("DROP INDEX IF EXISTS public.idx_finance_book_cashbook_plan")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_cashbook_plan")
    for column in ("cashbook_planned_at", "cashbook_planned_by", "cashbook_planned_from", "cashbook_since"):
        op.execute(f"ALTER TABLE public.finance_book DROP COLUMN IF EXISTS {column}")  # sql-ok: feste Spaltennamen
