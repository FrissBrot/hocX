"""MWST-Nachgang (1.19 MW2): Leistungsdatum, Zahlbetrag auf 5 Rappen, MWST-Auswertung

Revision ID: 2060_invoice_vat_followup
Revises: 2050_invoice_vat
Create Date: 2026-12-23

Entscheide Nutzer 23.12.2026 zum MWST-Ausweis (2050):

* ``invoice.service_date`` (Leistungsdatum, optional): der Steuersatz richtet sich nach dem Zeitpunkt der Leistung
  (Art. 115 MWSTG); ohne Angabe gilt wie bisher das Rechnungsdatum. Nach dem Ausstellen eingefroren (HX006).
* ``invoice.payable_rounding_rappen`` (−2…+2) und ``invoice.rounding_account_id``: der Zahlbetrag einer MWST-Rechnung
  wird kaufmännisch auf 5 Rappen gerundet (Rechenkern ``invoice_math.payable_rounding_rappen``), die Differenz steht
  als eigene Zeile auf Editor und PDF und wird auf das Konto «Rundungsdifferenzen» (Ertragskonto des Buchs, Vorlagen-
  Schlüssel ``rounding_difference``) gebucht. ``ck_invoice_vat`` wird zu ``total = netto + steuer + rundung`` mit
  Total durch 5 teilbar (NULL = Altbestand vor 2060: ohne Rundung). Die Steuer je Satz bleibt unverändert (2050).
  Trigger ``hocx_invoice_rounding_check`` (HX003): Rundungskonto = Ertragskonto desselben Buchs/Mandanten, keine
  Gruppe, kein Geldkonto; beim Ausstellen einer MWST-Rechnung ist die Rundung gesetzt und bei Rundung ≠ 0 das Konto.
* ``invoice.cancelled_on``: Datum des Stornos (für die Auswertung im Zeitraum); einmal gesetzt eingefroren.
* ``invoice_payment.vat_breakdown`` / ``payable_rounding_rappen``: Aufteilung einer Gutschrift auf die Sätze
  (kumuliert, ``invoice_math.split_credit_by_rate``), nur bei Gutschriften auf MWST-Rechnungen. Trigger
  ``hocx_invoice_payment_vat_check`` (HX003/HX006): Summe = Gutschriftbetrag, nur Sätze der Rechnung, danach fest.
* Sicht ``v_assistant_finance_vat`` (wie 1780): MWST je Buch, Monat und Satz (in Rechnung gestellt, Gutschriften/
  Storno) nur als Aggregat für das Werkzeug ``finance_vat`` des KI-Assistenten; SELECT nur ``hocx_assistant``.

Keine Datenänderung an Bestandsdaten (Qualitätsregel Finanzen 10): neue Spalten leer, kein Backfill; der Deploy-Test
vergleicht einen Fingerabdruck über Rechnungen, Positionen, Zahlungen und Buchungen vorher/nachher. Neue Funktionen
sind nicht für PUBLIC ausführbar (REVOKE EXECUTE, Lehre #561).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2060_invoice_vat_followup"
down_revision = "2050_invoice_vat"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
TOOL_ROLE = "hocx_assistant"
VIEW = "v_assistant_finance_vat"
FUNCTIONS = ("hocx_invoice_rounding_check()", "hocx_invoice_payment_vat_check()")


def _load(filename: str):
    """Frühere Migration als Modul laden (ändert sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M2050 = _load("2050_invoice_vat.py")
INVOICE_GUARD_2050 = _M2050._guard_with_vat()
_GUARD_MARKER = "           OR NEW.vat_breakdown IS DISTINCT FROM OLD.vat_breakdown THEN"
_GUARD_2060 = """           OR NEW.vat_breakdown IS DISTINCT FROM OLD.vat_breakdown
           -- 2060: Leistungsdatum, Rundung des Zahlbetrags und Rundungskonto eingefroren
           OR NEW.service_date IS DISTINCT FROM OLD.service_date
           OR NEW.payable_rounding_rappen IS DISTINCT FROM OLD.payable_rounding_rappen
           OR NEW.rounding_account_id IS DISTINCT FROM OLD.rounding_account_id
           -- Stornodatum: nur einmal, beim Storno selbst
           OR (NEW.cancelled_on IS DISTINCT FROM OLD.cancelled_on
               AND NOT (OLD.cancelled_on IS NULL AND OLD.status <> 'cancelled' AND NEW.status = 'cancelled')) THEN"""

_CK_INVOICE_VAT_2050 = (
    "(vat_number IS NULL AND vat_account_id IS NULL AND vat_rounding_rappen IS NULL AND net_rappen IS NULL "
    " AND vat_rappen IS NULL AND vat_breakdown IS NULL) "
    "OR (vat_number IS NOT NULL AND vat_account_id IS NOT NULL AND vat_rounding_rappen IN (1, 5) "
    " AND net_rappen >= 0 AND vat_rappen >= 0 AND vat_breakdown IS NOT NULL "
    " AND total_rappen = net_rappen + vat_rappen)"
)
# 2060: Zahlbetrag = Netto + Steuer + Rundung; mit Rundung (MWST-Rechnung ab 2060) durch 5 teilbar und |Rundung| <= 2.
_CK_INVOICE_VAT_2060 = (
    "(vat_number IS NULL AND vat_account_id IS NULL AND vat_rounding_rappen IS NULL AND net_rappen IS NULL "
    " AND vat_rappen IS NULL AND vat_breakdown IS NULL AND payable_rounding_rappen IS NULL AND rounding_account_id IS NULL) "
    "OR (vat_number IS NOT NULL AND vat_account_id IS NOT NULL AND vat_rounding_rappen IN (1, 5) "
    " AND net_rappen >= 0 AND vat_rappen >= 0 AND vat_breakdown IS NOT NULL "
    " AND total_rappen = net_rappen + vat_rappen + COALESCE(payable_rounding_rappen, 0) "
    " AND (payable_rounding_rappen IS NULL OR (payable_rounding_rappen BETWEEN -2 AND 2 AND total_rappen % 5 = 0)) "
    " AND (rounding_account_id IS NULL OR payable_rounding_rappen IS NOT NULL))"
)


def _guard_2060() -> str:
    assert INVOICE_GUARD_2050.count(_GUARD_MARKER) == 1, "2050 hocx_invoice_guard unerwartet"
    return INVOICE_GUARD_2050.replace(_GUARD_MARKER, _GUARD_2060)


# Rundungskonto: Ertragskonto desselben Buchs/Mandanten, keine Gruppe, kein Geldkonto. Beim Ausstellen einer
# MWST-Rechnung (ab 2060) ist die Rundung gesetzt, bei Rundung <> 0 auch das Konto.
ROUNDING_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_rounding_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.rounding_account_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM ledger_account a
         WHERE a.id = NEW.rounding_account_id AND a.book_id = NEW.book_id AND a.tenant_id = NEW.tenant_id
           AND a.kind = 'income' AND NOT a.is_group AND a.finance_account_id IS NULL
    ) THEN
        RAISE EXCEPTION 'invoice_rounding_account_invalid' USING ERRCODE = 'HX003';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.status = 'draft' AND NEW.status <> 'draft' AND NEW.vat_number IS NOT NULL THEN
        IF NEW.payable_rounding_rappen IS NULL
           OR (NEW.payable_rounding_rappen <> 0 AND NEW.rounding_account_id IS NULL) THEN
            RAISE EXCEPTION 'invoice_rounding_missing' USING ERRCODE = 'HX003';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# Aufteilung einer Gutschrift auf die Sätze: nur Gutschriften auf MWST-Rechnungen, ganzzahlige Elemente, nur Sätze der
# Rechnungs-Aufstellung, je Satz höchstens ein Element, Summe (Netto + Steuer) + Rundung = Gutschriftbetrag. Danach fest.
PAYMENT_VAT_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_payment_vat_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_elem jsonb;
    v_sum numeric := 0;
    v_count integer := 0;
    v_distinct integer := 0;
    v_invoice_breakdown jsonb;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.vat_breakdown IS DISTINCT FROM OLD.vat_breakdown
           OR NEW.payable_rounding_rappen IS DISTINCT FROM OLD.payable_rounding_rappen
           OR (OLD.vat_breakdown IS NOT NULL AND NEW.amount_rappen IS DISTINCT FROM OLD.amount_rappen) THEN
            RAISE EXCEPTION 'invoice_payment_vat_immutable' USING ERRCODE = 'HX006';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.vat_breakdown IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT i.vat_breakdown INTO v_invoice_breakdown FROM invoice i
     WHERE i.id = NEW.invoice_id AND i.tenant_id = NEW.tenant_id AND i.vat_number IS NOT NULL;
    IF v_invoice_breakdown IS NULL OR NEW.source <> 'credit' OR jsonb_typeof(NEW.vat_breakdown) <> 'array' THEN
        RAISE EXCEPTION 'invoice_payment_vat_invalid' USING ERRCODE = 'HX003';
    END IF;
    FOR v_elem IN SELECT e FROM jsonb_array_elements(NEW.vat_breakdown) e LOOP
        IF jsonb_typeof(v_elem) <> 'object' OR NOT (v_elem ? 'rate_bp')
           OR jsonb_typeof(v_elem -> 'net_rappen') IS DISTINCT FROM 'number'
           OR jsonb_typeof(v_elem -> 'vat_rappen') IS DISTINCT FROM 'number'
           OR (v_elem ->> 'net_rappen')::numeric <> trunc((v_elem ->> 'net_rappen')::numeric)
           OR (v_elem ->> 'vat_rappen')::numeric <> trunc((v_elem ->> 'vat_rappen')::numeric)
           OR NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v_invoice_breakdown) g
                           WHERE (g -> 'rate_bp') = (v_elem -> 'rate_bp')) THEN
            RAISE EXCEPTION 'invoice_payment_vat_invalid' USING ERRCODE = 'HX003';
        END IF;
        v_sum := v_sum + (v_elem ->> 'net_rappen')::numeric + (v_elem ->> 'vat_rappen')::numeric;
        v_count := v_count + 1;
    END LOOP;
    SELECT count(DISTINCT e -> 'rate_bp') INTO v_distinct FROM jsonb_array_elements(NEW.vat_breakdown) e;
    IF v_distinct <> v_count OR v_sum + COALESCE(NEW.payable_rounding_rappen, 0) <> NEW.amount_rappen THEN
        RAISE EXCEPTION 'invoice_payment_vat_invalid' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# MWST je (Buch, Monat, Satz) nur als Aggregat (wie 1780: DEFINER-Sicht, Eigentümer hocx_app, Mandant im Rumpf).
# In Rechnung gestellt: ausgestellte MWST-Rechnungen nach Rechnungsdatum (Art. 40 MWSTG, auch später stornierte);
# Minderungen: Gutschriften nach Gutschriftsdatum (Aufteilung je Satz aus invoice_payment.vat_breakdown) und Storno nach
# Stornodatum (volle Aufstellung; Storno nur ohne Zahlung/Gutschrift). Satz NULL = Positionen ohne MWST.
_VIEW_SQL = f"""
CREATE VIEW public.{VIEW} AS
WITH movements AS (
    SELECT i.tenant_id, i.book_id, i.currency, i.issue_date AS tax_date, i.id AS invoice_id, 'invoice'::text AS kind,
           CASE WHEN jsonb_typeof(e -> 'rate_bp') = 'null' THEN NULL ELSE (e ->> 'rate_bp')::integer END AS rate_bp,
           (e ->> 'net_rappen')::bigint AS net_rappen, (e ->> 'vat_rappen')::bigint AS vat_rappen
      FROM public.invoice i CROSS JOIN LATERAL jsonb_array_elements(i.vat_breakdown) e
     WHERE i.vat_number IS NOT NULL AND i.status <> 'draft' AND i.issue_date IS NOT NULL
    UNION ALL
    SELECT p.tenant_id, i.book_id, i.currency, p.paid_on, i.id, 'credit',
           CASE WHEN jsonb_typeof(e -> 'rate_bp') = 'null' THEN NULL ELSE (e ->> 'rate_bp')::integer END,
           (e ->> 'net_rappen')::bigint, (e ->> 'vat_rappen')::bigint
      FROM public.invoice_payment p
      JOIN public.invoice i ON i.id = p.invoice_id AND i.tenant_id = p.tenant_id
      CROSS JOIN LATERAL jsonb_array_elements(p.vat_breakdown) e
     WHERE p.source = 'credit' AND p.vat_breakdown IS NOT NULL
    UNION ALL
    SELECT i.tenant_id, i.book_id, i.currency, COALESCE(i.cancelled_on, i.updated_at::date), i.id, 'credit',
           CASE WHEN jsonb_typeof(e -> 'rate_bp') = 'null' THEN NULL ELSE (e ->> 'rate_bp')::integer END,
           (e ->> 'net_rappen')::bigint, (e ->> 'vat_rappen')::bigint
      FROM public.invoice i CROSS JOIN LATERAL jsonb_array_elements(i.vat_breakdown) e
     WHERE i.vat_number IS NOT NULL AND i.status = 'cancelled'
)
SELECT fb.id AS book_id, fb.public_id AS book_public_id, fb.name AS book_name, fb.currency,
       date_trunc('month', m.tax_date)::date AS month, m.rate_bp,
       COALESCE(SUM(m.net_rappen) FILTER (WHERE m.kind = 'invoice'), 0)::bigint AS invoiced_net_rappen,
       COALESCE(SUM(m.vat_rappen) FILTER (WHERE m.kind = 'invoice'), 0)::bigint AS invoiced_vat_rappen,
       COALESCE(SUM(m.net_rappen) FILTER (WHERE m.kind = 'credit'), 0)::bigint AS credited_net_rappen,
       COALESCE(SUM(m.vat_rappen) FILTER (WHERE m.kind = 'credit'), 0)::bigint AS credited_vat_rappen,
       COUNT(DISTINCT m.invoice_id) FILTER (WHERE m.kind = 'invoice')::integer AS invoice_count
  FROM movements m
  JOIN public.finance_book fb ON fb.id = m.book_id AND fb.tenant_id = m.tenant_id AND fb.currency = m.currency
 WHERE m.tenant_id = public.hocx_rls_tenant()
 GROUP BY fb.id, fb.public_id, fb.name, fb.currency, date_trunc('month', m.tax_date), m.rate_bp
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _own_and_grant() -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN ALTER VIEW public.{VIEW} OWNER TO {APP_ROLE}; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{TOOL_ROLE}') THEN GRANT SELECT ON public.{VIEW} TO {TOOL_ROLE}; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion (Lehre 1.13.1).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")

    op.execute("ALTER TABLE public.invoice ADD COLUMN service_date date")
    op.execute("ALTER TABLE public.invoice ADD COLUMN payable_rounding_rappen smallint")
    op.execute("ALTER TABLE public.invoice ADD COLUMN rounding_account_id bigint REFERENCES public.ledger_account(id)")
    op.execute("ALTER TABLE public.invoice ADD COLUMN cancelled_on date")
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_service_date "
        "CHECK (service_date IS NULL OR service_date >= DATE '2000-01-01')"
    )
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_cancelled_on CHECK (cancelled_on IS NULL OR status = 'cancelled')"
    )
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT ck_invoice_vat")
    op.execute(f"ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_vat CHECK ({_CK_INVOICE_VAT_2060})")  # sql-ok: fester Ausdruck
    op.execute(
        "CREATE INDEX idx_invoice_rounding_account ON public.invoice (rounding_account_id) WHERE rounding_account_id IS NOT NULL"
    )
    op.execute(ROUNDING_CHECK)
    op.execute(
        "CREATE TRIGGER trg_invoice_rounding_check BEFORE INSERT OR UPDATE ON public.invoice "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_rounding_check()"
    )
    op.execute(_guard_2060())

    op.execute("ALTER TABLE public.invoice_payment ADD COLUMN vat_breakdown jsonb")
    op.execute("ALTER TABLE public.invoice_payment ADD COLUMN payable_rounding_rappen smallint")
    op.execute(
        "ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_vat CHECK ("
        "(vat_breakdown IS NULL AND payable_rounding_rappen IS NULL) "
        "OR (vat_breakdown IS NOT NULL AND source = 'credit' AND payable_rounding_rappen BETWEEN -2 AND 2))"
    )
    op.execute(PAYMENT_VAT_CHECK)
    op.execute(
        "CREATE TRIGGER trg_invoice_payment_vat_check BEFORE INSERT OR UPDATE ON public.invoice_payment "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_payment_vat_check()"
    )

    op.execute(_VIEW_SQL)
    op.execute(_own_and_grant())

    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: fester Sichtname
    op.execute("DROP TRIGGER IF EXISTS trg_invoice_payment_vat_check ON public.invoice_payment")
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT IF EXISTS ck_invoice_payment_vat")
    op.execute("ALTER TABLE public.invoice_payment DROP COLUMN IF EXISTS payable_rounding_rappen")
    op.execute("ALTER TABLE public.invoice_payment DROP COLUMN IF EXISTS vat_breakdown")
    op.execute(INVOICE_GUARD_2050)
    op.execute("DROP TRIGGER IF EXISTS trg_invoice_rounding_check ON public.invoice")
    op.execute("DROP INDEX IF EXISTS public.idx_invoice_rounding_account")
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT IF EXISTS ck_invoice_vat")
    for constraint in ("ck_invoice_cancelled_on", "ck_invoice_service_date"):
        op.execute(f"ALTER TABLE public.invoice DROP CONSTRAINT IF EXISTS {constraint}")  # sql-ok: feste Namen
    for column in ("cancelled_on", "rounding_account_id", "payable_rounding_rappen", "service_date"):
        op.execute(f"ALTER TABLE public.invoice DROP COLUMN IF EXISTS {column}")  # sql-ok: feste Spaltennamen
    # Alte Regel total = netto + steuer wieder für neue Schreibvorgänge; NOT VALID, weil gerundete Rechnungen (ab 2060)
    # sie nicht erfüllen - ihre Beträge bleiben unverändert (keine Datenänderung an Finanzdaten beim Rückbau).
    op.execute(f"ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_vat CHECK ({_CK_INVOICE_VAT_2050}) NOT VALID")  # sql-ok: fester Ausdruck
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")
