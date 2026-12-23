"""Zahlbetrag aller Rechnungen auf 5 Rappen, fortlaufende Aufteilung im Kassenbuch (1.19 MW3)

Revision ID: 2080_invoice_rounding_all
Revises: 2070_document_text_trigram
Create Date: 2026-12-23

Entscheide Nutzer 23.12.2026:

* **Rundung auf 5 Rappen für ALLE Rechnungen** (auch ohne MWST): ``invoice.payable_rounding_rappen`` (−2…+2) und
  ``rounding_account_id`` sind jetzt auch bei Rechnungen ohne MWST erlaubt. ``ck_invoice_vat`` (Fassung 2060) wird so
  gefasst, dass die Rundung für beide Arten gilt (Total durch 5 teilbar, |Rundung| <= 2). Der Trigger
  ``hocx_invoice_rounding_check`` verlangt beim Ausstellen JEDER Rechnung die Rundung (bei ≠ 0 mit Konto) und prüft
  bei Rechnungen ohne MWST ``total = Summe der Positionen + Rundung``. Ausgestellte Rechnungen bleiben unverändert
  (Rundung NULL = Altbestand, ohne Rundung gültig).
* **Kassenbuch: fortlaufende Aufteilung** der Zahlungen auf Ertrag, Steuer und Rundung. Jede Zahlung speichert, was sie
  gebucht hat (``invoice_payment.booked_split`` jsonb ``{"income": [{"account_id", "rappen"}], "vat_rappen",
  "rounding_rappen"}`` und ``transaction_ids``). Wird eine frühere Bankzahlung rückgängig gemacht, bucht hocX die
  Differenz zur fortlaufenden Aufteilung als Neuaufteilung (Summe 0), so dass gebucht = Aufteilung des beglichenen
  Betrags gilt und nach voller Zahlung Ertrag, Steuer und Rundung genau der Rechnung entsprechen. Der Trigger
  ``hocx_invoice_payment_split_check`` (HX003/HX006): Summe der Aufteilung = Zahlbetrag, Konten im Buch der Rechnung,
  danach fest. Der Prüflauf ``finance_vat_consistency`` vergleicht Aufteilung, Buchungen und Sollwert.

Keine Datenänderung an Bestandsdaten (Qualitätsregel Finanzen 10): neue Spalten leer, kein Backfill.

Rückbau: setzt die Fassung 2060 von ``ck_invoice_vat`` NOT VALID wieder ein; gerundete Rechnungen ohne MWST verletzen sie
und lassen sich danach nicht mehr ändern (auch nicht bezahlen), ``booked_split``/``transaction_ids`` fallen weg. Ein
Rückbau ist darum nur als Notfall vor dem ersten produktiven Einsatz gedacht.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2080_invoice_rounding_all"
down_revision = "2070_document_text_trigram"
branch_labels = None
depends_on = None

FUNCTIONS = ("hocx_invoice_payment_split_check()",)


def _load(filename: str):
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M2060 = _load("2060_invoice_vat_followup.py")

# 2080: Rundung für Rechnungen mit UND ohne MWST.
_CK_INVOICE_VAT_2080 = (
    "((vat_number IS NULL AND vat_account_id IS NULL AND vat_rounding_rappen IS NULL AND net_rappen IS NULL "
    "  AND vat_rappen IS NULL AND vat_breakdown IS NULL) "
    " OR (vat_number IS NOT NULL AND vat_account_id IS NOT NULL AND vat_rounding_rappen IN (1, 5) "
    "  AND net_rappen >= 0 AND vat_rappen >= 0 AND vat_breakdown IS NOT NULL "
    "  AND total_rappen = net_rappen + vat_rappen + COALESCE(payable_rounding_rappen, 0))) "
    "AND (payable_rounding_rappen IS NULL OR (payable_rounding_rappen BETWEEN -2 AND 2 AND total_rappen % 5 = 0)) "
    "AND (rounding_account_id IS NULL OR payable_rounding_rappen IS NOT NULL)"
)

ROUNDING_CHECK_2080 = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_rounding_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_lines numeric;
BEGIN
    IF NEW.rounding_account_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM ledger_account a
         WHERE a.id = NEW.rounding_account_id AND a.book_id = NEW.book_id AND a.tenant_id = NEW.tenant_id
           AND a.kind = 'income' AND NOT a.is_group AND a.finance_account_id IS NULL
    ) THEN
        RAISE EXCEPTION 'invoice_rounding_account_invalid' USING ERRCODE = 'HX003';
    END IF;
    -- 2080: jede neu ausgestellte Rechnung trägt die Rundung des Zahlbetrags (bei <> 0 mit Konto)
    IF TG_OP = 'UPDATE' AND OLD.status = 'draft' AND NEW.status <> 'draft' THEN
        IF NEW.payable_rounding_rappen IS NULL
           OR (NEW.payable_rounding_rappen <> 0 AND NEW.rounding_account_id IS NULL) THEN
            RAISE EXCEPTION 'invoice_rounding_missing' USING ERRCODE = 'HX003';
        END IF;
        IF NEW.vat_number IS NULL THEN
            SELECT COALESCE(sum(l.amount_rappen), 0) INTO v_lines FROM invoice_line l WHERE l.invoice_id = NEW.id;
            IF v_lines + NEW.payable_rounding_rappen <> NEW.total_rappen THEN
                RAISE EXCEPTION 'invoice_rounding_lines_mismatch' USING ERRCODE = 'HX003';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# Aufteilung einer Kassenbuch-Zahlung: ganzzahlig, Konten im Buch der Rechnung, Summe = Zahlbetrag; danach fest.
PAYMENT_SPLIT_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_payment_split_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_elem jsonb;
    v_sum numeric := 0;
    v_book bigint;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.booked_split IS DISTINCT FROM OLD.booked_split
           OR NEW.transaction_ids IS DISTINCT FROM OLD.transaction_ids
           OR (OLD.booked_split IS NOT NULL AND NEW.amount_rappen IS DISTINCT FROM OLD.amount_rappen) THEN
            RAISE EXCEPTION 'invoice_payment_split_immutable' USING ERRCODE = 'HX006';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.booked_split IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT i.book_id INTO v_book FROM invoice i WHERE i.id = NEW.invoice_id AND i.tenant_id = NEW.tenant_id;
    IF v_book IS NULL OR NEW.source = 'credit' OR jsonb_typeof(NEW.booked_split) <> 'object'
       OR jsonb_typeof(NEW.booked_split -> 'income') IS DISTINCT FROM 'array'
       OR jsonb_typeof(NEW.booked_split -> 'vat_rappen') IS DISTINCT FROM 'number'
       OR jsonb_typeof(NEW.booked_split -> 'rounding_rappen') IS DISTINCT FROM 'number'
       OR (NEW.booked_split ->> 'vat_rappen')::numeric <> trunc((NEW.booked_split ->> 'vat_rappen')::numeric)
       OR (NEW.booked_split ->> 'rounding_rappen')::numeric <> trunc((NEW.booked_split ->> 'rounding_rappen')::numeric) THEN
        RAISE EXCEPTION 'invoice_payment_split_invalid' USING ERRCODE = 'HX003';
    END IF;
    FOR v_elem IN SELECT e FROM jsonb_array_elements(NEW.booked_split -> 'income') e LOOP
        IF jsonb_typeof(v_elem -> 'account_id') IS DISTINCT FROM 'number'
           OR jsonb_typeof(v_elem -> 'rappen') IS DISTINCT FROM 'number'
           OR (v_elem ->> 'rappen')::numeric <> trunc((v_elem ->> 'rappen')::numeric)
           OR NOT EXISTS (SELECT 1 FROM ledger_account a WHERE a.id = (v_elem ->> 'account_id')::bigint
                           AND a.book_id = v_book AND a.tenant_id = NEW.tenant_id) THEN
            RAISE EXCEPTION 'invoice_payment_split_invalid' USING ERRCODE = 'HX003';
        END IF;
        v_sum := v_sum + (v_elem ->> 'rappen')::numeric;
    END LOOP;
    v_sum := v_sum + (NEW.booked_split ->> 'vat_rappen')::numeric + (NEW.booked_split ->> 'rounding_rappen')::numeric;
    IF v_sum <> NEW.amount_rappen THEN
        RAISE EXCEPTION 'invoice_payment_split_invalid' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT ck_invoice_vat")
    op.execute(f"ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_vat CHECK ({_CK_INVOICE_VAT_2080})")  # sql-ok: fester Ausdruck
    op.execute(ROUNDING_CHECK_2080)

    op.execute("ALTER TABLE public.invoice_payment ADD COLUMN booked_split jsonb")
    op.execute("ALTER TABLE public.invoice_payment ADD COLUMN transaction_ids bigint[]")
    op.execute(
        "ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_split "
        "CHECK (booked_split IS NULL OR source <> 'credit')"
    )
    op.execute(PAYMENT_SPLIT_CHECK)
    op.execute(
        "CREATE TRIGGER trg_invoice_payment_split_check BEFORE INSERT OR UPDATE ON public.invoice_payment "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_payment_split_check()"
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP TRIGGER IF EXISTS trg_invoice_payment_split_check ON public.invoice_payment")
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT IF EXISTS ck_invoice_payment_split")
    op.execute("ALTER TABLE public.invoice_payment DROP COLUMN IF EXISTS transaction_ids")
    op.execute("ALTER TABLE public.invoice_payment DROP COLUMN IF EXISTS booked_split")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute(_M2060.ROUNDING_CHECK)
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT IF EXISTS ck_invoice_vat")
    # Fassung 2060 nur für neue Schreibvorgänge (NOT VALID): gerundete Rechnungen ohne MWST erfüllen sie nicht, ihre
    # Beträge bleiben unverändert (keine Datenänderung an Finanzdaten beim Rückbau).
    op.execute(f"ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_vat CHECK ({_M2060._CK_INVOICE_VAT_2060}) NOT VALID")  # sql-ok: fester Ausdruck
    op.execute("SET CONSTRAINTS ALL DEFERRED")
