"""Einfacher MWST-Ausweis auf Kundenrechnungen (1.19 MW)

Revision ID: 2050_invoice_vat
Revises: 2040_project_cost_center
Create Date: 2026-12-22

Entscheid Nutzer 22.12.2026 (Projekt-Modul, Entscheid 1 a): Satz je Position, Total, MWST-Nummer, Buchung auf
EIN Steuerkonto je Buch; **keine** MWST-Abrechnung. Preise netto erfasst, Steuer je Satz auf das Netto-Total
gerechnet und gerundet (Rechenkern ``services/invoice_math.vat_amount_rappen``, Schritt je Buch 1 oder 5 Rappen).

* ``finance_book``: ``vat_enabled`` (MWST-pflichtig), ``vat_number`` (``CHE-123.456.789 MWST``, Format per CHECK,
  Prüfziffer im Dienst), ``vat_account_id`` (Steuerkonto: Passivkonto desselben Buchs, keine Gruppe, kein
  Geldkonto - Trigger ``hocx_finance_book_vat_check``, HX003) und ``vat_rounding_rappen`` (1 | 5, Standard 1).
  Eingeschaltet nur mit Nummer und Konto (``ck_finance_book_vat``).
* ``finance_vat_rate``: Steuersätze je Buch mit «gültig ab» (Satzwechsel ohne Altlasten), Satz in Basispunkten
  (8.1 % = 810). Vorschläge (CH-Normal/reduziert/Beherbergung) liefert der Dienst, keine festen Sätze im Schema.
  ``tenant_id`` + RLS ``tenant_isolation``; Buch im selben Mandanten (Trigger, HX003). Externe Rollen ohne Rechte.
* ``invoice_line``: ``vat_code`` (gewählter Satz im Entwurf) und ``vat_rate_bp`` (Satz-Schnappschuss, beim
  Ausstellen mit dem Rechnungsdatum festgelegt). ``amount_rappen`` bleibt der NETTO-Betrag der Position.
  Nach dem Ausstellen eingefroren über den bestehenden ``hocx_invoice_line_frozen`` (HX006, alle Spalten).
* ``invoice``: ``vat_number``, ``vat_account_id``, ``vat_rounding_rappen``, ``net_rappen``, ``vat_rappen``,
  ``vat_breakdown`` (jsonb ``[{rate_bp, net_rappen, vat_rappen}]``). Alle leer = Rechnung ohne MWST (Altbestand,
  nicht MWST-pflichtige Bücher: Verhalten und Beträge unverändert). Gesetzt = MWST-Rechnung mit
  ``total_rappen = net_rappen + vat_rappen`` (``ck_invoice_vat``). Der Trigger ``hocx_invoice_vat_check`` (HX003)
  rechnet die Aufstellung unabhängig nach (Summen, Steuer je Satz mit ``round()`` in numeric, je Satz eine Zeile)
  und prüft beim Ausstellen die Positionen gegen die Aufstellung. ``hocx_invoice_guard`` (HX006, Stand 1990)
  friert die MWST-Spalten nach dem Ausstellen zusätzlich ein.

Keine Datenänderung an Bestandsdaten: neue Spalten leer bzw. mit Standard, kein Backfill (Qualitätsregel
Finanzen 10; der Deploy-Test vergleicht einen Fingerabdruck über Rechnungen, Positionen und Buchungen
vorher/nachher). Neue Funktionen sind nicht für PUBLIC ausführbar (REVOKE EXECUTE, Lehre #561).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2050_invoice_vat"
down_revision = "2040_project_cost_center"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
FUNCTIONS = ("hocx_finance_book_vat_check()", "hocx_finance_vat_rate_check()", "hocx_invoice_vat_check()")


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv bzw. ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# Stand 1990 (letzte Fassung von hocx_invoice_guard; 2040 liess ihn unverändert).
INVOICE_GUARD_1990 = _load("1990_invoice_partner.py").INVOICE_GUARD
_GUARD_MARKER = "           OR NEW.project_id IS DISTINCT FROM OLD.project_id THEN"
_GUARD_VAT = """           OR NEW.project_id IS DISTINCT FROM OLD.project_id
           -- 2050: MWST-Ausweis (Nummer, Steuerkonto, Rundung, Netto, Steuer, Aufstellung) eingefroren
           OR NEW.vat_number IS DISTINCT FROM OLD.vat_number
           OR NEW.vat_account_id IS DISTINCT FROM OLD.vat_account_id
           OR NEW.vat_rounding_rappen IS DISTINCT FROM OLD.vat_rounding_rappen
           OR NEW.net_rappen IS DISTINCT FROM OLD.net_rappen
           OR NEW.vat_rappen IS DISTINCT FROM OLD.vat_rappen
           OR NEW.vat_breakdown IS DISTINCT FROM OLD.vat_breakdown THEN"""


def _guard_with_vat() -> str:
    assert INVOICE_GUARD_1990.count(_GUARD_MARKER) == 1, "1990 hocx_invoice_guard unerwartet"
    return INVOICE_GUARD_1990.replace(_GUARD_MARKER, _GUARD_VAT)


# Steuerkonto eines Buchs: Passivkonto desselben Buchs/Mandanten, keine Gruppe, kein Geldkonto.
BOOK_VAT_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_finance_book_vat_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.vat_account_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM ledger_account a
         WHERE a.id = NEW.vat_account_id AND a.book_id = NEW.id AND a.tenant_id = NEW.tenant_id
           AND a.kind = 'liability' AND NOT a.is_group AND a.finance_account_id IS NULL
    ) THEN
        RAISE EXCEPTION 'finance_book_vat_account_invalid' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Steuersatz: Buch im selben Mandanten.
VAT_RATE_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_finance_vat_rate_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM finance_book b WHERE b.id = NEW.book_id AND b.tenant_id = NEW.tenant_id) THEN
        RAISE EXCEPTION 'finance_vat_rate_book_tenant' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Unabhängige Nachrechnung der MWST-Aufstellung in der Datenbank (Qualitätsregel Finanzen 2): je Element
# Netto >= 0 ganzzahlig, Satz 0..10000 Basispunkte ganzzahlig oder null (ohne MWST, Steuer 0), Steuer =
# round(Netto × Satz / (10000 × Schritt)) × Schritt (numeric, Hälfte weg von null - wie invoice_math), je Satz
# genau ein Element, Summen = net_rappen/vat_rappen. Beim Ausstellen zusätzlich: Positionen je Satz = Aufstellung,
# jede Position mit gewähltem Satz trägt den Satz-Schnappschuss, Steuerkonto im Buch. Rechnung ohne MWST: keine
# Position mit Satz.
INVOICE_VAT_CHECK = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_vat_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_elem jsonb;
    v_net numeric := 0;
    v_vat numeric := 0;
    v_rates integer := 0;
    v_distinct integer := 0;
    v_mismatch integer;
BEGIN
    IF NEW.vat_number IS NOT NULL THEN
        IF jsonb_typeof(NEW.vat_breakdown) IS DISTINCT FROM 'array' OR jsonb_array_length(NEW.vat_breakdown) = 0 THEN
            RAISE EXCEPTION 'invoice_vat_breakdown_invalid' USING ERRCODE = 'HX003';
        END IF;
        FOR v_elem IN SELECT e FROM jsonb_array_elements(NEW.vat_breakdown) e LOOP
            IF jsonb_typeof(v_elem) <> 'object' OR NOT (v_elem ? 'rate_bp')
               OR jsonb_typeof(v_elem -> 'net_rappen') IS DISTINCT FROM 'number'
               OR jsonb_typeof(v_elem -> 'vat_rappen') IS DISTINCT FROM 'number'
               OR (v_elem ->> 'net_rappen')::numeric < 0
               OR (v_elem ->> 'net_rappen')::numeric <> trunc((v_elem ->> 'net_rappen')::numeric)
               OR (v_elem ->> 'vat_rappen')::numeric <> trunc((v_elem ->> 'vat_rappen')::numeric) THEN
                RAISE EXCEPTION 'invoice_vat_breakdown_invalid' USING ERRCODE = 'HX003';
            END IF;
            IF jsonb_typeof(v_elem -> 'rate_bp') = 'null' THEN
                IF (v_elem ->> 'vat_rappen')::numeric <> 0 THEN
                    RAISE EXCEPTION 'invoice_vat_breakdown_invalid' USING ERRCODE = 'HX003';
                END IF;
            ELSIF jsonb_typeof(v_elem -> 'rate_bp') <> 'number'
               OR (v_elem ->> 'rate_bp')::numeric NOT BETWEEN 0 AND 10000
               OR (v_elem ->> 'rate_bp')::numeric <> trunc((v_elem ->> 'rate_bp')::numeric)
               OR (v_elem ->> 'vat_rappen')::numeric <> round(
                      (v_elem ->> 'net_rappen')::numeric * (v_elem ->> 'rate_bp')::numeric / (10000 * NEW.vat_rounding_rappen)
                  ) * NEW.vat_rounding_rappen THEN
                RAISE EXCEPTION 'invoice_vat_breakdown_invalid' USING ERRCODE = 'HX003';
            END IF;
            v_net := v_net + (v_elem ->> 'net_rappen')::numeric;
            v_vat := v_vat + (v_elem ->> 'vat_rappen')::numeric;
            v_rates := v_rates + 1;
        END LOOP;
        SELECT count(DISTINCT e -> 'rate_bp') INTO v_distinct FROM jsonb_array_elements(NEW.vat_breakdown) e;
        IF v_net <> NEW.net_rappen OR v_vat <> NEW.vat_rappen OR v_distinct <> v_rates THEN
            RAISE EXCEPTION 'invoice_vat_breakdown_invalid' USING ERRCODE = 'HX003';
        END IF;
    END IF;
    -- Steuerkonto immer (auch im Entwurf): Passivkonto des Buchs und Mandanten der Rechnung
    IF NEW.vat_account_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM ledger_account a
         WHERE a.id = NEW.vat_account_id AND a.book_id = NEW.book_id AND a.tenant_id = NEW.tenant_id
           AND a.kind = 'liability' AND NOT a.is_group AND a.finance_account_id IS NULL
    ) THEN
        RAISE EXCEPTION 'invoice_vat_account_invalid' USING ERRCODE = 'HX003';
    END IF;
    -- Ausstellen: Positionen gegen den Rechnungskopf prüfen (danach sind beide eingefroren, HX006)
    IF TG_OP = 'UPDATE' AND OLD.status = 'draft' AND NEW.status <> 'draft' THEN
        IF NEW.vat_number IS NULL THEN
            IF EXISTS (SELECT 1 FROM invoice_line l WHERE l.invoice_id = NEW.id
                        AND (l.vat_code IS NOT NULL OR l.vat_rate_bp IS NOT NULL)) THEN
                RAISE EXCEPTION 'invoice_vat_lines_mismatch' USING ERRCODE = 'HX003';
            END IF;
        ELSE
            IF EXISTS (SELECT 1 FROM invoice_line l WHERE l.invoice_id = NEW.id
                        AND (l.vat_code IS NULL) <> (l.vat_rate_bp IS NULL)) THEN
                RAISE EXCEPTION 'invoice_vat_lines_mismatch' USING ERRCODE = 'HX003';
            END IF;
            -- Netto je Satz aus den Positionen = Aufstellung (beide Richtungen)
            SELECT count(*) INTO v_mismatch FROM (
                SELECT l.vat_rate_bp AS rate, sum(l.amount_rappen)::numeric AS net
                  FROM invoice_line l WHERE l.invoice_id = NEW.id GROUP BY l.vat_rate_bp
            ) p FULL JOIN (
                SELECT CASE WHEN jsonb_typeof(e -> 'rate_bp') = 'null' THEN NULL ELSE (e ->> 'rate_bp')::integer END AS rate,
                       (e ->> 'net_rappen')::numeric AS net
                  FROM jsonb_array_elements(NEW.vat_breakdown) e
            ) b ON COALESCE(p.rate, -1) = COALESCE(b.rate, -1)  -- ohne MWST (NULL) als -1, Sätze sind 0..10000
             WHERE p.net IS DISTINCT FROM b.net;
            IF v_mismatch > 0 THEN
                RAISE EXCEPTION 'invoice_vat_lines_mismatch' USING ERRCODE = 'HX003';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM ledger_account a
                 WHERE a.id = NEW.vat_account_id AND a.book_id = NEW.book_id AND a.tenant_id = NEW.tenant_id
                   AND a.kind = 'liability' AND NOT a.is_group AND a.finance_account_id IS NULL
            ) THEN
                RAISE EXCEPTION 'invoice_vat_account_invalid' USING ERRCODE = 'HX003';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

_VAT_NUMBER_RE = r"^CHE-[0-9]{3}\.[0-9]{3}\.[0-9]{3} MWST$"


def _revoke_external(table: str) -> None:
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion: ausstehende Ereignisse des
    # verzögerten Soll=Haben-Triggers vor dem ALTER TABLE ausführen (Lehre 1.13.1).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")

    # --- Buch: MWST-pflichtig, Nummer, Steuerkonto, Rundung --------------------------------------------
    op.execute("ALTER TABLE public.finance_book ADD COLUMN vat_enabled boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN vat_number text")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN vat_account_id bigint REFERENCES public.ledger_account(id)")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN vat_rounding_rappen smallint NOT NULL DEFAULT 1")
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_vat_rounding CHECK (vat_rounding_rappen IN (1, 5))"
    )
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_vat_number "
        f"CHECK (vat_number IS NULL OR vat_number ~ '{_VAT_NUMBER_RE}')"  # sql-ok: festes Muster
    )
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_vat "
        "CHECK (NOT vat_enabled OR (vat_number IS NOT NULL AND vat_account_id IS NOT NULL))"
    )
    op.execute(BOOK_VAT_CHECK)
    op.execute(
        "CREATE TRIGGER trg_finance_book_vat_check BEFORE INSERT OR UPDATE OF vat_account_id, vat_enabled "
        "ON public.finance_book FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_book_vat_check()"
    )

    # --- Steuersätze je Buch ---------------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE public.finance_vat_rate (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES public.tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES public.finance_book(id) ON DELETE CASCADE,
            code text NOT NULL,
            label text NOT NULL,
            rate_bp integer NOT NULL,
            valid_from date NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES public.app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_finance_vat_rate_public_id UNIQUE (public_id),
            CONSTRAINT uq_finance_vat_rate_valid UNIQUE (book_id, code, valid_from),
            CONSTRAINT ck_finance_vat_rate_code CHECK (code ~ '^[a-z0-9_]{1,32}$'),
            CONSTRAINT ck_finance_vat_rate_label CHECK (char_length(label) BETWEEN 1 AND 60),
            CONSTRAINT ck_finance_vat_rate_bp CHECK (rate_bp BETWEEN 0 AND 10000)
        )
        """
    )
    op.execute("CREATE INDEX idx_finance_vat_rate_book ON public.finance_vat_rate (book_id, code, valid_from)")
    op.execute("CREATE INDEX idx_finance_vat_rate_tenant ON public.finance_vat_rate (tenant_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.finance_vat_rate FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.finance_vat_rate ENABLE ROW LEVEL SECURITY")
    _revoke_external("finance_vat_rate")
    op.execute(VAT_RATE_CHECK)
    op.execute(
        "CREATE TRIGGER trg_finance_vat_rate_check BEFORE INSERT OR UPDATE OF tenant_id, book_id "
        "ON public.finance_vat_rate FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_vat_rate_check()"
    )

    # --- Position: gewählter Satz + Satz-Schnappschuss --------------------------------------------------
    op.execute("ALTER TABLE public.invoice_line ADD COLUMN vat_code text")
    op.execute("ALTER TABLE public.invoice_line ADD COLUMN vat_rate_bp integer")
    op.execute(
        "ALTER TABLE public.invoice_line ADD CONSTRAINT ck_invoice_line_vat "
        "CHECK ((vat_rate_bp IS NULL OR (vat_rate_bp BETWEEN 0 AND 10000 AND vat_code IS NOT NULL)) "
        "AND (vat_code IS NULL OR vat_code ~ '^[a-z0-9_]{1,32}$'))"
    )

    # --- Rechnung: MWST-Kopf ---------------------------------------------------------------------------
    op.execute("ALTER TABLE public.invoice ADD COLUMN vat_number text")
    op.execute("ALTER TABLE public.invoice ADD COLUMN vat_account_id bigint REFERENCES public.ledger_account(id)")
    op.execute("ALTER TABLE public.invoice ADD COLUMN vat_rounding_rappen smallint")
    op.execute("ALTER TABLE public.invoice ADD COLUMN net_rappen bigint")
    op.execute("ALTER TABLE public.invoice ADD COLUMN vat_rappen bigint")
    op.execute("ALTER TABLE public.invoice ADD COLUMN vat_breakdown jsonb")
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_vat CHECK ("
        "(vat_number IS NULL AND vat_account_id IS NULL AND vat_rounding_rappen IS NULL AND net_rappen IS NULL "
        " AND vat_rappen IS NULL AND vat_breakdown IS NULL) "
        "OR (vat_number IS NOT NULL AND vat_account_id IS NOT NULL AND vat_rounding_rappen IN (1, 5) "
        " AND net_rappen >= 0 AND vat_rappen >= 0 AND vat_breakdown IS NOT NULL "
        " AND total_rappen = net_rappen + vat_rappen))"
    )
    op.execute(
        "CREATE INDEX idx_invoice_vat_account ON public.invoice (vat_account_id) WHERE vat_account_id IS NOT NULL"
    )
    op.execute(INVOICE_VAT_CHECK)
    op.execute(
        "CREATE TRIGGER trg_invoice_vat_check BEFORE INSERT OR UPDATE ON public.invoice "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_vat_check()"
    )
    op.execute(_guard_with_vat())

    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(INVOICE_GUARD_1990)
    op.execute("DROP TRIGGER IF EXISTS trg_invoice_vat_check ON public.invoice")
    op.execute("DROP INDEX IF EXISTS public.idx_invoice_vat_account")
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT IF EXISTS ck_invoice_vat")
    for column in ("vat_breakdown", "vat_rappen", "net_rappen", "vat_rounding_rappen", "vat_account_id", "vat_number"):
        op.execute(f"ALTER TABLE public.invoice DROP COLUMN IF EXISTS {column}")  # sql-ok: feste Spaltennamen
    op.execute("ALTER TABLE public.invoice_line DROP CONSTRAINT IF EXISTS ck_invoice_line_vat")
    op.execute("ALTER TABLE public.invoice_line DROP COLUMN IF EXISTS vat_rate_bp")
    op.execute("ALTER TABLE public.invoice_line DROP COLUMN IF EXISTS vat_code")
    op.execute("DROP TABLE IF EXISTS public.finance_vat_rate")
    op.execute("DROP TRIGGER IF EXISTS trg_finance_book_vat_check ON public.finance_book")
    for constraint in ("ck_finance_book_vat", "ck_finance_book_vat_number", "ck_finance_book_vat_rounding"):
        op.execute(f"ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS {constraint}")  # sql-ok: feste Namen
    for column in ("vat_rounding_rappen", "vat_account_id", "vat_number", "vat_enabled"):
        op.execute(f"ALTER TABLE public.finance_book DROP COLUMN IF EXISTS {column}")  # sql-ok: feste Spaltennamen
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")
