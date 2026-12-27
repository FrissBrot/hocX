"""Rückweg doppelte Buchhaltung -> Kassenbuch (1.19)

Revision ID: 2370_finance_method_back
Revises: 2360_assistant_import_ai
Create Date: 2026-12-27

Ein doppisch geführtes Buch kann auf einen Jahresbeginn zum Kassenbuch zurück (services/finance_method_back_service.py,
Mockup Nr. 91 Fassung 2). Nichts wird umgebucht:

* ``finance_book.cashbook_since`` - erster Tag im Kassenbuch nach einer Umstellung (frühere Jahre bleiben doppelt);
* ``hocx_finance_book_guard`` (1730) lässt den Rückweg doppelt -> Kassenbuch jetzt zu, wenn ``cashbook_since`` der Beginn
  eines Geschäftsjahrs des Buchs ist, alle früheren Jahre abgeschlossen sind, ab dort keine Buchung der doppelten
  Buchhaltung besteht und alle Bilanzkonten ausser Geldkonten und Eigenkapital ausgeglichen sind (ohne Stichtag bleibt
  die bisherige Sperre); ``cashbook_since`` eines Kassenbuchs ist danach fest;
* Trigger ``hocx_ledger_entry_cashbook_guard`` (HX030): in einem Kassenbuch mit ``cashbook_since`` keine neue oder
  verschobene Buchung der doppelten Buchhaltung (Hauptbuch-Buchung ohne einfache Kassenbuch-Buchung), an keinem Datum
  (auch nicht in einem wiedereröffneten Vorjahr).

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
    book_method text;
BEGIN
    IF NEW.finance_transaction_id IS NOT NULL THEN
        RETURN NEW;  -- einfache Kassenbuch-Buchung: in beiden Methoden gleich
    END IF;
    -- FOR SHARE ohne Methodenfilter: wartet auf eine laufende Umstellung (FOR UPDATE der Buchzeile) und liest danach
    -- deren Stand (sonst rutschte eine Buchung zwischen Prüfung und Umstellung durch)
    SELECT method, cashbook_since INTO book_method, since FROM public.finance_book WHERE id = NEW.book_id FOR SHARE;
    -- An jedem Datum: auch ein wiedereröffnetes Vorjahr bekommt im umgestellten Buch keine doppische Buchung mehr (sonst
    -- entstünden dort neue Bilanzsalden, die das Kassenbuch nicht kennt; Finanz-Review N1). Vor dem Stichtag sind beim
    -- Umstellen alle Jahre abgeschlossen, es fällt also nichts Legitimes weg.
    IF book_method = 'cashbook' AND since IS NOT NULL THEN
        RAISE EXCEPTION 'HX030: Das Buch führt seit % ein Kassenbuch (keine Buchung der doppelten Buchhaltung)', since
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
    LANGUAGE plpgsql SET search_path = public, pg_temp
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        -- Mandant wird gerade gelöscht (Kaskade): erlaubt.
        IF NOT EXISTS (SELECT 1 FROM public.tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;
        END IF;
        IF OLD.is_default THEN
            RAISE EXCEPTION 'finance_book_default_locked' USING ERRCODE = 'HX006';
        END IF;
        IF EXISTS (SELECT 1 FROM public.fiscal_year WHERE book_id = OLD.id AND status = 'closed') THEN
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
               SELECT 1 FROM public.finance_book WHERE tenant_id = OLD.tenant_id AND id <> OLD.id AND NOT is_archived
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
        IF OLD.method = 'cashbook' AND NEW.method = 'cashbook' AND NEW.cashbook_since IS DISTINCT FROM OLD.cashbook_since THEN
            RAISE EXCEPTION 'finance_book_method_locked' USING ERRCODE = 'HX006';  -- Stichtag eines Kassenbuchs ist fest
        END IF;
        IF OLD.method = 'double' AND NEW.method = 'cashbook' AND NEW.cashbook_since IS NOT NULL THEN
            IF NOT EXISTS (SELECT 1 FROM public.fiscal_year WHERE book_id = OLD.id AND start_date = NEW.cashbook_since)
               OR EXISTS (SELECT 1 FROM public.fiscal_year WHERE book_id = OLD.id AND start_date < NEW.cashbook_since
                                                             AND status <> 'closed')
               OR EXISTS (SELECT 1 FROM public.ledger_entry WHERE book_id = OLD.id AND entry_date >= NEW.cashbook_since
                                                   AND finance_transaction_id IS NULL)
               OR EXISTS (
                    SELECT 1 FROM public.ledger_line l JOIN public.ledger_account a ON a.id = l.ledger_account_id
                     WHERE l.book_id = OLD.id AND a.finance_account_id IS NULL AND a.is_group = false
                       AND a.kind IN ('asset', 'liability')
                     GROUP BY l.ledger_account_id, l.currency HAVING SUM(l.debit_rappen - l.credit_rappen) <> 0
                ) THEN
                RAISE EXCEPTION 'finance_book_method_locked' USING ERRCODE = 'HX006';
            END IF;
        ELSIF OLD.method = 'double' AND NEW.method = 'cashbook'
           AND (EXISTS (SELECT 1 FROM public.ledger_entry WHERE book_id = OLD.id AND source = 'journal')
                OR EXISTS (
                    SELECT 1 FROM public.ledger_line l JOIN public.ledger_account a ON a.id = l.ledger_account_id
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
    op.execute(GUARD)
    op.execute(BOOK_GUARD_NEW)
    op.execute("CREATE TRIGGER trg_ledger_entry_cashbook_guard BEFORE INSERT OR UPDATE OF entry_date, book_id, finance_transaction_id "
               "ON public.ledger_entry FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_entry_cashbook_guard()")


def downgrade() -> None:
    op.execute(BOOK_GUARD_OLD)
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_entry_cashbook_guard ON public.ledger_entry")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_ledger_entry_cashbook_guard()")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS cashbook_since")
