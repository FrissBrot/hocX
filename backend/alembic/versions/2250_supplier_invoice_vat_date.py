"""MWST-Datum der Lieferantenrechnung

Revision ID: 2250_supplier_invoice_vat_date
Revises: 2240_event_rsvp_token
Create Date: 2026-12-26

Entscheid Nutzer 26.12.2026: eine Lieferantenrechnung, deren Rechnungsdatum in einer gesperrten Periode liegt
(Jahresabschluss oder «MWST abgerechnet bis», ``fiscal_year_service.locked_until``), wird trotzdem erfasst. Das
Rechnungsdatum bleibt (Beleg, Fälligkeit, Anzeige); neu ist ``supplier_invoice.vat_date`` (MWST-Datum): der erste offene
Tag danach, sonst das Rechnungsdatum. Danach richten sich Aufwand-/Vorsteuerbuchung, Vorsteuer-Auswertung
(``supplier_invoice_service.input_vat_report``) und die Sichten des Assistenten.

* Spalte ``vat_date`` (NULL nur im Entwurf), Bestand: ``vat_date = invoice_date`` für alle erfassten Rechnungen (so wie
  bisher gebucht und ausgewertet - keine Zahl ändert sich), CHECK MWST-Datum ≥ Rechnungsdatum.
* ``hocx_vat_settled_guard`` (aus 2230): beim Erfassen zählt das MWST-Datum (muss nach der Sperre liegen, HX015); das
  MWST-Datum ist nach dem Erfassen unveränderlich (HX006).
* Sichten ``v_assistant_finance_input_vat`` (Vorsteuer nach MWST-Datum) und ``v_assistant_supplier_invoice``
  (zusätzlich ``vat_date``) neu.

Rückbau verliert die Information bewusst: danach zählt die Auswertung verschobene Rechnungen wieder nach Rechnungsdatum,
während ihre Buchungen am MWST-Datum stehen (nur für einen Notfall-Rückbau vor dem ersten produktiven Einsatz).
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "2250_supplier_invoice_vat_date"
down_revision = "2240_event_rsvp_token"
branch_labels = None
depends_on = None

FISCAL_YEAR_LOCK = 909100074  # FISCAL_YEAR_LOCK_NAMESPACE (core/lock_ids.py), zweiter Schlüssel = Buch


def _load(filename: str):
    """Frühere Migration als Modul laden (ändert sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_GUARD = f"""
CREATE OR REPLACE FUNCTION public.hocx_vat_settled_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
    v_until date;
    v_book bigint;
    v_days date[] := ARRAY[]::date[];
    v_day date;
    v_vat_row boolean;
BEGIN
    -- MWST-Datum der Lieferantenrechnung (2250): nach dem Erfassen unveränderlich (wie die übrigen Belegfelder, HX006)
    IF TG_TABLE_NAME = 'supplier_invoice' THEN
        IF TG_OP = 'UPDATE' AND OLD.status <> 'draft' AND NEW.vat_date IS DISTINCT FROM OLD.vat_date THEN
            RAISE EXCEPTION 'supplier_invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
        -- Erfassen ohne MWST-Datum (Wege ausserhalb des Dienstes): Rechnungsdatum; liegt es in der Sperre, lehnt die
        -- Prüfung unten ab (der Dienst setzt das MWST-Datum selbst, ggf. auf den Tag nach der Sperre)
        IF NEW.status <> 'draft' AND NEW.vat_date IS NULL AND (TG_OP = 'INSERT' OR OLD.status = 'draft') THEN
            NEW.vat_date := NEW.invoice_date;
        END IF;
    END IF;
    IF TG_TABLE_NAME = 'invoice' OR TG_TABLE_NAME = 'supplier_invoice' THEN
        v_book := NEW.book_id;
    ELSIF TG_TABLE_NAME = 'invoice_payment' THEN
        SELECT i.book_id INTO v_book FROM invoice i WHERE i.id = NEW.invoice_id;
    ELSE
        SELECT i.book_id INTO v_book FROM supplier_invoice i WHERE i.id = NEW.invoice_id;
    END IF;
    IF v_book IS NULL THEN
        RETURN NEW;
    END IF;
    PERFORM pg_advisory_xact_lock_shared({FISCAL_YEAR_LOCK}, v_book::integer);
    SELECT b.vat_settled_until INTO v_until FROM finance_book b WHERE b.id = v_book;
    IF v_until IS NULL THEN
        RETURN NEW;
    END IF;
    IF TG_TABLE_NAME = 'invoice' OR TG_TABLE_NAME = 'supplier_invoice' THEN
        IF NEW.status <> 'draft' AND (TG_OP = 'INSERT' OR OLD.status = 'draft') THEN
            IF TG_TABLE_NAME = 'invoice' THEN
                v_days := v_days || NEW.issue_date;
            ELSE
                -- Lieferant: massgebend ist das MWST-Datum (liegt das Rechnungsdatum in der Sperre, der Tag danach)
                v_days := v_days || COALESCE(NEW.vat_date, NEW.invoice_date);
            END IF;
        END IF;
        IF NEW.status = 'cancelled' AND (TG_OP = 'INSERT' OR OLD.status <> 'cancelled') THEN
            v_days := v_days || NEW.cancelled_on;
        END IF;
    ELSE
        -- MWST-Beleg: Gutschrift (invoice_payment.source = 'credit') bzw. Minderung (supplier_invoice_payment.kind <>
        -- 'payment'); getrennt abgefragt, weil PL/pgSQL beide Seiten eines OR auswertet (Spalte fehlt je Tabelle)
        IF TG_TABLE_NAME = 'invoice_payment' THEN
            v_vat_row := NEW.source = 'credit';
        ELSE
            v_vat_row := NEW.kind <> 'payment';
        END IF;
        IF v_vat_row AND TG_OP = 'INSERT' THEN
            v_days := v_days || NEW.paid_on;
        ELSIF v_vat_row AND NEW.paid_on IS DISTINCT FROM OLD.paid_on THEN
            v_days := v_days || NEW.paid_on || OLD.paid_on;
        END IF;
    END IF;
    FOREACH v_day IN ARRAY v_days LOOP
        IF v_day IS NOT NULL AND v_day <= v_until THEN
            RAISE EXCEPTION 'vat_period_settled' USING ERRCODE = 'HX015';
        END IF;
    END LOOP;
    RETURN NEW;
END
$$
"""  # sql-ok: feste Lock-ID


def _views_2250(m2170) -> tuple[str, str]:
    invoice_view = m2170.INVOICE_VIEW.replace("CREATE VIEW", "CREATE OR REPLACE VIEW").replace(
        "       EXISTS (SELECT 1 FROM public.payment_order_line pol\n"
        "                WHERE pol.supplier_invoice_id = si.id AND pol.tenant_id = si.tenant_id) AS in_payment_order\n",
        "       EXISTS (SELECT 1 FROM public.payment_order_line pol\n"
        "                WHERE pol.supplier_invoice_id = si.id AND pol.tenant_id = si.tenant_id) AS in_payment_order,\n"
        "       si.vat_date\n",
    )
    input_view = m2170.INPUT_VAT_VIEW.replace("CREATE VIEW", "CREATE OR REPLACE VIEW").replace(
        "SELECT si.tenant_id, si.book_id, si.invoice_date AS tax_date, 'captured'::text AS kind,",
        "SELECT si.tenant_id, si.book_id, COALESCE(si.vat_date, si.invoice_date) AS tax_date, 'captured'::text AS kind,",
    ).replace(
        "WHERE si.status <> 'draft' AND si.invoice_date IS NOT NULL",
        "WHERE si.status <> 'draft' AND COALESCE(si.vat_date, si.invoice_date) IS NOT NULL",
    )
    assert "si.vat_date" in invoice_view and "COALESCE(si.vat_date" in input_view
    return invoice_view, input_view


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion (Lehre 1.13.1).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.supplier_invoice ADD COLUMN vat_date date")
    # Bestand: so wie bisher gebucht/ausgewertet (Rechnungsdatum). Der Belegschutz (hocx_supplier_invoice_guard) kennt
    # die neue Spalte noch nicht, der Statusschutz (hocx_vat_settled_guard aus 2230) prüft nur Statuswechsel.
    op.execute("UPDATE public.supplier_invoice SET vat_date = invoice_date WHERE status <> 'draft' AND vat_date IS NULL")
    op.execute(
        "ALTER TABLE public.supplier_invoice ADD CONSTRAINT ck_supplier_invoice_vat_date CHECK ("
        "(status = 'draft' OR vat_date IS NOT NULL OR invoice_date IS NULL) "
        "AND (vat_date IS NULL OR invoice_date IS NULL OR vat_date >= invoice_date))"
    )
    op.execute(_GUARD)
    m2170 = _load("2170_assistant_supplier_invoices.py")
    for sql in _views_2250(m2170):
        op.execute(sql)
    op.execute(m2170._own_and_grant("v_assistant_supplier_invoice"))
    op.execute(m2170._own_and_grant("v_assistant_finance_input_vat"))


def downgrade() -> None:
    m2170 = _load("2170_assistant_supplier_invoices.py")
    m2230 = _load("2230_vat_settled_until.py")
    # Sichten auf den Stand 2170 (die Spalte vat_date muss zuerst aus der Sicht verschwinden)
    op.execute("DROP VIEW IF EXISTS public.v_assistant_finance_input_vat")
    op.execute("DROP VIEW IF EXISTS public.v_assistant_supplier_invoice")
    op.execute(m2170.INVOICE_VIEW)
    op.execute(m2170.INPUT_VAT_VIEW)
    op.execute(m2170._own_and_grant("v_assistant_supplier_invoice"))
    op.execute(m2170._own_and_grant("v_assistant_finance_input_vat"))
    op.execute(m2230._GUARD)
    op.execute("ALTER TABLE public.supplier_invoice DROP CONSTRAINT IF EXISTS ck_supplier_invoice_vat_date")
    op.execute("ALTER TABLE public.supplier_invoice DROP COLUMN IF EXISTS vat_date")
