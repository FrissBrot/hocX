"""Lieferantenrechnungen (Kreditoren, 1.19 GP6)

Revision ID: 2090_supplier_invoice
Revises: 2080_invoice_rounding_all
Create Date: 2026-12-23

Bau-Prüfung ``release-1.19/geschaeftspartner-BAU-PRUEFUNG.md`` (Entscheid E5 c: volle Lieferantenrechnungen), Mockup-
Briefs Nr. 59-61. Reine Neuanlage plus leere Zusatzspalten an Bestandstabellen, **keine Datenänderung** (Qualitätsregel
Finanzen 10; der Deploy-Test vergleicht einen Fingerabdruck der berührten Bestandstabellen vorher/nachher):

* ``supplier_invoice`` (Kopf, ``tenant_id`` + ``book_id`` NOT NULL, RLS ``tenant_isolation``, REVOKE für die externen
  Rollen). Lieferant = Geschäftspartner (mandantengleicher FK ``(tenant_id, partner_id)``, ohne Löschaktion). Zahlungs-
  angaben (Name, Adresse, IBAN, Referenz) als **Schnappschuss** beim Erfassen; ``address_protected`` = Privatperson
  (Kontaktdaten-Recht, Entscheid E2 b). Beträge in Rappen, **brutto** erfasst (Summe der Zeilen = Rechnungsbetrag),
  Vorsteuer je Satz (``supplier_invoice_math``). Status ``draft`` → ``open`` → ``partially_paid``/``paid`` bzw.
  ``cancelled``; die CHECKs koppeln Status und bezahlten Betrag hart.
  - Interne Nummer ``LR{Jahr}-{laufend}`` beim Erfassen, je Mandant lückenlos (Trigger unter
    ``SUPPLIER_INVOICE_NUMBER_LOCK_NAMESPACE``).
  - **Dubletten-Schutz:** gleicher Lieferant + gleiche (normalisierte) Rechnungsnummer höchstens einmal unter den
    erfassten, nicht stornierten Rechnungen (Teil-Unique-Index).
  - Unveränderlich nach dem Erfassen (``hocx_supplier_invoice_guard``, HX006): Korrektur nur über Storno mit Grund.
* ``supplier_invoice_line`` (Aufwandkonto, Termin, Projekt, Satz; Netto + Vorsteuer = Brutto je Zeile), nach dem Erfassen
  eingefroren (ausser ``event_id`` → NULL beim Löschen eines Termins). Beim Erfassen prüft ein zurückgestellter
  Constraint-Trigger: Summe der Zeilen = Rechnungsbetrag, Summe Netto/Vorsteuer = Kopf.
* ``supplier_invoice_payment`` (nur anhängen: Zahlung, Rückbuchung mit Verweis; kein UPDATE/DELETE). Zurückgestellt
  geprüft: Summe der Zahlungen = ``paid_rappen`` des Kopfs, zwischen 0 und Rechnungsbetrag.
* ``payment_order_line.supplier_invoice_id`` (Übernahme in den Zahlungsauftrag, Brief Nr. 61): eine Rechnung steht in
  höchstens einer Zeile; Name/Adresse/IBAN/Betrag/Referenz einer solchen Zeile sind gesperrt (nur löschen), beim
  Anlegen müssen IBAN und Buch zur Rechnung passen und der Betrag darf den offenen Betrag nicht übersteigen.
* ``bank_statement_line.end_to_end_id`` (EndToEndId aus camt, Abgleich der Belastung mit der Auftragszeile) und
  ``.supplier_invoice_payment_id`` (gebuchte Lieferantenzahlung der Zeile, für «Rückgängig»).
* ``finance_book.supplier_four_eyes`` (Vier-Augen bei Lieferantenrechnungen, Standard aus): eingeschaltet gibt eine
  andere Person als die erfassende die Rechnung frei, bevor sie in einen Zahlungsauftrag darf.
* ``finance_receipt.supplier_invoice_id``: der Beleg hängt an der Lieferantenrechnung (Kontext «finanzen», wie Belege
  an Buchungen); genau ein Ziel je Beleg.

* Sicht ``v_assistant_finance_payables`` (Assistent, nur Aggregate je Buch: offene, überfällige, bald fällige
  Lieferantenrechnungen und zur Freigabe; Anzahl + Summe, keine Namen/IBAN/Nummern). Wie die Finanz-Sichten aus
  1780: mandantengebunden im Rumpf, Eigentümer ``hocx_app``, SELECT nur für ``hocx_assistant`` (nie die Basistabellen).

Kein neues Recht (``finances.read``/``finances.manage``), kein neues Abo-Feature (``finance`` + ``business_partners``).
Neue Funktionen sind nicht für PUBLIC ausführbar (REVOKE EXECUTE, Lehre #561).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2090_supplier_invoice"
down_revision = "2080_invoice_rounding_all"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Advisory-Lock-Namensraum (core/lock_ids.py SUPPLIER_INVOICE_NUMBER_LOCK_NAMESPACE); hier als Literal wie 1740.
SUPPLIER_INVOICE_NUMBER_LOCK = 909102090

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
TABLES = ("supplier_invoice", "supplier_invoice_line", "supplier_invoice_payment")
FUNCTIONS = (
    "hocx_supplier_invoice_number()",
    "hocx_supplier_invoice_guard()",
    "hocx_supplier_invoice_child_tenant()",
    "hocx_supplier_invoice_line_frozen()",
    "hocx_supplier_invoice_totals_check()",
    "hocx_supplier_invoice_payment_guard()",
    "hocx_supplier_invoice_paid_check()",
    "hocx_payment_order_line_supplier()",
)


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv, ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M1710 = _load("1710_ledger_journal.py")

# --- Trigger-Funktionen ------------------------------------------------------------------------

NUMBER_FN = f"""
CREATE OR REPLACE FUNCTION public.hocx_supplier_invoice_number() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_year integer;
    v_seq integer;
BEGIN
    IF NEW.status <> 'draft' AND NEW.number IS NULL THEN
        PERFORM pg_advisory_xact_lock({SUPPLIER_INVOICE_NUMBER_LOCK}, NEW.tenant_id::integer);
        v_year := EXTRACT(YEAR FROM COALESCE(NEW.invoice_date, CURRENT_DATE))::integer;
        SELECT COALESCE(max(number_seq), 0) + 1 INTO v_seq
          FROM supplier_invoice WHERE tenant_id = NEW.tenant_id AND number_year = v_year;
        NEW.number_year := v_year;
        NEW.number_seq := v_seq;
        NEW.number := 'LR' || v_year::text || '-' || lpad(v_seq::text, 4, '0');
    END IF;
    RETURN NEW;
END
$$
"""

# Unveränderlich nach dem Erfassen (HX006). Änderbar bleiben Status (Zahlungsstand/Storno), paid_rappen, Freigabe,
# Storno-Felder, Buchungsverweise beim ersten Setzen, Notiz-freie Verwaltungsfelder (updated_*, lock_version).
GUARD_FN = """
CREATE OR REPLACE FUNCTION public.hocx_supplier_invoice_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;  -- Mandant wird gelöscht (Kaskade)
        END IF;
        -- Finanz-Aufbewahrung (finance_retention_service, wie 1790): nach Ablauf der Frist löschbar, nur für diesen
        -- Mandanten und diese Transaktion freigeschaltet
        IF COALESCE(current_setting('app.finance_retention_tenant', true), '') = OLD.tenant_id::text THEN
            RETURN OLD;
        END IF;
        IF OLD.status <> 'draft' THEN
            RAISE EXCEPTION 'supplier_invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
        RETURN OLD;
    END IF;
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION 'supplier_invoice_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF OLD.status <> 'draft' THEN
        IF NEW.status = 'draft'
           OR OLD.status = 'cancelled'
           OR (NEW.status = 'cancelled' AND OLD.status <> 'open')
           OR NEW.book_id IS DISTINCT FROM OLD.book_id
           OR NEW.number IS DISTINCT FROM OLD.number
           OR NEW.partner_id IS DISTINCT FROM OLD.partner_id
           OR NEW.supplier_reference IS DISTINCT FROM OLD.supplier_reference
           OR NEW.supplier_reference_key IS DISTINCT FROM OLD.supplier_reference_key
           OR NEW.invoice_date IS DISTINCT FROM OLD.invoice_date
           OR NEW.due_date IS DISTINCT FROM OLD.due_date
           OR NEW.currency IS DISTINCT FROM OLD.currency
           OR NEW.total_rappen IS DISTINCT FROM OLD.total_rappen
           OR NEW.net_rappen IS DISTINCT FROM OLD.net_rappen
           OR NEW.vat_rappen IS DISTINCT FROM OLD.vat_rappen
           OR NEW.vat_breakdown IS DISTINCT FROM OLD.vat_breakdown
           OR NEW.input_vat_account_id IS DISTINCT FROM OLD.input_vat_account_id
           OR NEW.creditor_name IS DISTINCT FROM OLD.creditor_name
           OR NEW.creditor_street IS DISTINCT FROM OLD.creditor_street
           OR NEW.creditor_building IS DISTINCT FROM OLD.creditor_building
           OR NEW.creditor_postal_code IS DISTINCT FROM OLD.creditor_postal_code
           OR NEW.creditor_town IS DISTINCT FROM OLD.creditor_town
           OR NEW.creditor_country IS DISTINCT FROM OLD.creditor_country
           OR NEW.creditor_iban IS DISTINCT FROM OLD.creditor_iban
           OR NEW.address_protected IS DISTINCT FROM OLD.address_protected
           OR NEW.reference_type IS DISTINCT FROM OLD.reference_type
           OR NEW.reference IS DISTINCT FROM OLD.reference
           OR NEW.message IS DISTINCT FROM OLD.message
           OR NEW.captured_at IS DISTINCT FROM OLD.captured_at
           OR NEW.captured_by IS DISTINCT FROM OLD.captured_by
           OR (OLD.ledger_entry_id IS NOT NULL AND NEW.ledger_entry_id IS DISTINCT FROM OLD.ledger_entry_id)
           OR (OLD.cancel_entry_id IS NOT NULL AND NEW.cancel_entry_id IS DISTINCT FROM OLD.cancel_entry_id)
           OR (OLD.approved_at IS NOT NULL AND NEW.approved_at IS DISTINCT FROM OLD.approved_at) THEN
            RAISE EXCEPTION 'supplier_invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

CHILD_TENANT_FN = """
CREATE OR REPLACE FUNCTION public.hocx_supplier_invoice_child_tenant() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
BEGIN
    SELECT tenant_id INTO v_tenant FROM supplier_invoice WHERE id = NEW.invoice_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'supplier_invoice_child_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Zeilen nur im Entwurf änderbar; einzige Ausnahme: event_id fällt beim Löschen eines Termins weg (FK SET NULL).
LINE_FROZEN_FN = """
CREATE OR REPLACE FUNCTION public.hocx_supplier_invoice_line_frozen() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_status text;
BEGIN
    -- Eine Zeile wechselt nie die Rechnung (sonst liesse sie sich aus einer erfassten Rechnung «herausschieben»)
    IF TG_OP = 'UPDATE' AND NEW.invoice_id IS DISTINCT FROM OLD.invoice_id THEN
        RAISE EXCEPTION 'supplier_invoice_immutable' USING ERRCODE = 'HX006';
    END IF;
    -- Massgebend ist die Rechnung, zu der die Zeile gehört (INSERT: neue, UPDATE/DELETE: bisherige)
    IF TG_OP = 'INSERT' THEN
        SELECT status INTO v_status FROM supplier_invoice WHERE id = NEW.invoice_id;
    ELSE
        SELECT status INTO v_status FROM supplier_invoice WHERE id = OLD.invoice_id;
    END IF;
    IF v_status IS NULL OR v_status = 'draft' THEN
        RETURN COALESCE(NEW, OLD);  -- Entwurf bzw. Kopf wird gelöscht (Kaskade)
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.event_id IS NULL AND OLD.event_id IS NOT NULL
       AND (to_jsonb(NEW) - 'event_id') = (to_jsonb(OLD) - 'event_id') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'supplier_invoice_immutable' USING ERRCODE = 'HX006';
END
$$
"""

# Beim Erfassen (Ende der Transaktion): mindestens eine Zeile, Summe Brutto/Netto/Vorsteuer der Zeilen = Kopf,
# jede Zeile Netto + Vorsteuer = Brutto (CHECK), Aufwandkonto im Buch der Rechnung, keine Gruppe, kein Geldkonto.
TOTALS_CHECK_FN = """
CREATE OR REPLACE FUNCTION public.hocx_supplier_invoice_totals_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_gross bigint;
    v_net bigint;
    v_vat bigint;
    v_count integer;
    v_bad integer;
BEGIN
    IF NEW.status = 'draft' THEN
        RETURN NULL;
    END IF;
    SELECT COALESCE(sum(amount_rappen), 0), COALESCE(sum(net_rappen), 0), COALESCE(sum(vat_rappen), 0), count(*)
      INTO v_gross, v_net, v_vat, v_count
      FROM supplier_invoice_line WHERE invoice_id = NEW.id;
    IF v_count = 0 OR v_gross <> NEW.total_rappen OR v_net <> NEW.net_rappen OR v_vat <> NEW.vat_rappen THEN
        RAISE EXCEPTION 'supplier_invoice_totals_mismatch' USING ERRCODE = 'HX004';
    END IF;
    SELECT count(*) INTO v_bad
      FROM supplier_invoice_line l JOIN ledger_account a ON a.id = l.expense_account_id
     WHERE l.invoice_id = NEW.id
       AND (a.book_id <> NEW.book_id OR a.is_group OR a.finance_account_id IS NOT NULL);
    IF v_bad > 0 THEN
        RAISE EXCEPTION 'supplier_invoice_line_account_invalid' USING ERRCODE = 'HX003';
    END IF;
    RETURN NULL;
END
$$
"""

# Zahlungen sind nur anzuhängen (Rückbuchung = eigene Zeile mit Verweis), nie zu ändern oder zu löschen.
PAYMENT_GUARD_FN = """
CREATE OR REPLACE FUNCTION public.hocx_supplier_invoice_payment_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' AND (NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id)
        OR COALESCE(current_setting('app.finance_retention_tenant', true), '') = OLD.tenant_id::text) THEN
        RETURN OLD;  -- Mandant wird gelöscht (Kaskade) bzw. Finanz-Aufbewahrung abgelaufen
    END IF;
    RAISE EXCEPTION 'supplier_invoice_payment_immutable' USING ERRCODE = 'HX006';
END
$$
"""

# Ende der Transaktion: Summe der Zahlungen = paid_rappen des Kopfs (der CHECK hält 0..Total und den Status).
PAID_CHECK_FN = """
CREATE OR REPLACE FUNCTION public.hocx_supplier_invoice_paid_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_invoice bigint;
    v_paid bigint;
    v_sum bigint;
BEGIN
    IF TG_TABLE_NAME = 'supplier_invoice' THEN
        v_invoice := NEW.id;
    ELSE
        v_invoice := NEW.invoice_id;
    END IF;
    SELECT paid_rappen INTO v_paid FROM supplier_invoice WHERE id = v_invoice;
    IF v_paid IS NULL THEN
        RETURN NULL;
    END IF;
    SELECT COALESCE(sum(amount_rappen), 0) INTO v_sum FROM supplier_invoice_payment WHERE invoice_id = v_invoice;
    IF v_sum <> v_paid THEN
        RAISE EXCEPTION 'supplier_invoice_paid_mismatch' USING ERRCODE = 'HX004';
    END IF;
    RETURN NULL;
END
$$
"""

# Zahlungsauftrag-Zeile aus einer Lieferantenrechnung: Buch und IBAN wie die Rechnung, Betrag höchstens offen, Rechnung
# offen; danach sind Empfänger, Betrag und Referenz gesperrt (nur Löschen der Zeile).
PO_LINE_FN = """
CREATE OR REPLACE FUNCTION public.hocx_payment_order_line_supplier() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_inv supplier_invoice%ROWTYPE;
    v_book bigint;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.supplier_invoice_id IS NOT NULL THEN
        IF NEW.supplier_invoice_id IS DISTINCT FROM OLD.supplier_invoice_id
           OR NEW.order_id IS DISTINCT FROM OLD.order_id
           OR NEW.creditor_name IS DISTINCT FROM OLD.creditor_name
           OR NEW.creditor_street IS DISTINCT FROM OLD.creditor_street
           OR NEW.creditor_building IS DISTINCT FROM OLD.creditor_building
           OR NEW.creditor_postal_code IS DISTINCT FROM OLD.creditor_postal_code
           OR NEW.creditor_town IS DISTINCT FROM OLD.creditor_town
           OR NEW.creditor_country IS DISTINCT FROM OLD.creditor_country
           OR NEW.creditor_iban IS DISTINCT FROM OLD.creditor_iban
           OR NEW.amount_rappen IS DISTINCT FROM OLD.amount_rappen
           OR NEW.reference_type IS DISTINCT FROM OLD.reference_type
           OR NEW.reference IS DISTINCT FROM OLD.reference
           OR NEW.message IS DISTINCT FROM OLD.message THEN
            RAISE EXCEPTION 'payment_order_line_supplier_locked' USING ERRCODE = 'HX006';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.supplier_invoice_id IS NULL THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'payment_order_line_supplier_locked' USING ERRCODE = 'HX006';
    END IF;
    SELECT * INTO v_inv FROM supplier_invoice WHERE id = NEW.supplier_invoice_id;
    SELECT book_id INTO v_book FROM payment_order WHERE id = NEW.order_id;
    IF v_inv.id IS NULL OR v_inv.tenant_id IS DISTINCT FROM NEW.tenant_id OR v_inv.book_id IS DISTINCT FROM v_book
       OR v_inv.status NOT IN ('open', 'partially_paid')
       OR v_inv.creditor_iban IS DISTINCT FROM NEW.creditor_iban
       OR NEW.amount_rappen > v_inv.total_rappen - v_inv.paid_rappen THEN
        RAISE EXCEPTION 'payment_order_line_supplier_invalid' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Belege: Ziel zusätzlich die Lieferantenrechnung (Stand 1710 + supplier_invoice_id).
RECEIPT_TENANT_FN = """
CREATE OR REPLACE FUNCTION public.hocx_finance_receipt_tenant() RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
    -- Datei gehört zum Mandanten der Zeile; RLS des Schreibenden gilt (SECURITY INVOKER).
    IF NOT EXISTS (SELECT 1 FROM stored_file s WHERE s.id = NEW.stored_file_id AND s.tenant_id = NEW.tenant_id) THEN
        RAISE EXCEPTION 'finance_receipt: Buchung und Datei müssen zum Mandanten gehören' USING ERRCODE = '23514';
    END IF;
    -- Ziel ist eine Buchung (über ihr Konto), eine Journalbuchung oder eine Lieferantenrechnung - immer im Mandanten.
    IF NEW.transaction_id IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM finance_transaction t JOIN finance_account a ON a.id = t.account_id
             WHERE t.id = NEW.transaction_id AND a.tenant_id = NEW.tenant_id
        ) THEN
            RAISE EXCEPTION 'finance_receipt: Buchung und Datei müssen zum Mandanten gehören' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.ledger_entry_id IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM ledger_entry e WHERE e.id = NEW.ledger_entry_id AND e.tenant_id = NEW.tenant_id
        ) THEN
            RAISE EXCEPTION 'finance_receipt: Buchung und Datei müssen zum Mandanten gehören' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.supplier_invoice_id IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM supplier_invoice i WHERE i.id = NEW.supplier_invoice_id AND i.tenant_id = NEW.tenant_id
        ) THEN
            RAISE EXCEPTION 'finance_receipt: Buchung und Datei müssen zum Mandanten gehören' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$
"""

# Dateikontext: Beleg einer Lieferantenrechnung ist ebenfalls «finanzen» (nie in Ablage, Suche, Freigaben).
_FILE_CONTEXT_MARKER = """        SELECT 0, 'finanzen', NULL::bigint
          FROM finance_receipt r
         WHERE r.stored_file_id = p_file AND r.ledger_entry_id IS NOT NULL
"""
FILE_CONTEXT_FN = _M1710.FILE_CONTEXT_FN.replace(
    _FILE_CONTEXT_MARKER,
    _FILE_CONTEXT_MARKER + """        UNION ALL
        SELECT 0, 'finanzen', NULL::bigint
          FROM finance_receipt r
         WHERE r.stored_file_id = p_file AND r.supplier_invoice_id IS NOT NULL
""",
)
assert FILE_CONTEXT_FN != _M1710.FILE_CONTEXT_FN, "1710 hocx_file_context unerwartet"


# Assistent (Lese-Werkzeug finance_payables): Kennzahlen je Buch, Lang-Format wie v_assistant_finance_open.
PAYABLES_VIEW = """
CREATE VIEW public.v_assistant_finance_payables AS
SELECT fb.id AS book_id, fb.public_id AS book_public_id, fb.name AS book_name, fb.currency, m.metric,
       COUNT(si.id)::bigint AS item_count, COALESCE(SUM(si.total_rappen - si.paid_rappen), 0)::bigint AS sum_rappen
FROM public.finance_book fb
CROSS JOIN (VALUES ('payables_open'), ('payables_overdue'), ('payables_due_week'), ('payables_to_approve')) AS m(metric)
LEFT JOIN public.supplier_invoice si
    ON si.book_id = fb.id AND si.tenant_id = fb.tenant_id AND si.status IN ('open', 'partially_paid')
   AND (m.metric = 'payables_open'
        OR (m.metric = 'payables_overdue' AND si.due_date < CURRENT_DATE)
        OR (m.metric = 'payables_due_week' AND si.due_date BETWEEN CURRENT_DATE AND CURRENT_DATE + 6)
        OR (m.metric = 'payables_to_approve' AND si.approved_at IS NULL))
WHERE fb.tenant_id = public.hocx_rls_tenant() AND fb.is_archived = false
GROUP BY fb.id, fb.public_id, fb.name, fb.currency, m.metric
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

VIEW_GRANT = """
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_app') THEN
        ALTER VIEW public.v_assistant_finance_payables OWNER TO hocx_app;
    END IF;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_assistant') THEN
        GRANT SELECT ON public.v_assistant_finance_payables TO hocx_assistant;
    END IF;
END
$$;
"""


# --- Tabellen ----------------------------------------------------------------------------------

def _rls(table: str) -> None:
    op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy, feste Tabelle
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabelle
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def _supplier_invoice() -> None:
    op.execute(
        """
        CREATE TABLE public.supplier_invoice (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            number text,
            number_year integer,
            number_seq integer,
            status text NOT NULL DEFAULT 'draft',
            partner_id bigint NOT NULL,
            supplier_reference text,
            supplier_reference_key text,
            invoice_date date,
            due_date date,
            currency text NOT NULL DEFAULT 'CHF',
            total_rappen bigint NOT NULL DEFAULT 0,
            net_rappen bigint NOT NULL DEFAULT 0,
            vat_rappen bigint NOT NULL DEFAULT 0,
            paid_rappen bigint NOT NULL DEFAULT 0,
            vat_breakdown jsonb,
            input_vat_account_id bigint REFERENCES ledger_account(id),
            creditor_name text,
            creditor_street text,
            creditor_building text,
            creditor_postal_code text,
            creditor_town text,
            creditor_country text,
            creditor_iban text,
            address_protected boolean NOT NULL DEFAULT false,
            reference_type text NOT NULL DEFAULT 'NON',
            reference text,
            message text,
            note text,
            ledger_entry_id bigint REFERENCES ledger_entry(id),
            cancel_entry_id bigint REFERENCES ledger_entry(id),
            cancel_reason text,
            cancelled_on date,
            cancelled_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            captured_at timestamptz,
            captured_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            approved_at timestamptz,
            approved_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_supplier_invoice_public_id UNIQUE (public_id),
            CONSTRAINT uq_supplier_invoice_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT fk_supplier_invoice_partner FOREIGN KEY (tenant_id, partner_id)
                REFERENCES public.business_partner (tenant_id, id),
            CONSTRAINT ck_supplier_invoice_status CHECK (status IN ('draft','open','partially_paid','paid','cancelled')),
            CONSTRAINT ck_supplier_invoice_currency CHECK (currency = 'CHF'),
            CONSTRAINT ck_supplier_invoice_reference_type CHECK (reference_type IN ('QRR','SCOR','NON')),
            CONSTRAINT ck_supplier_invoice_amounts CHECK (
                total_rappen BETWEEN 0 AND 99999999999 AND net_rappen >= 0 AND vat_rappen >= 0
                AND total_rappen = net_rappen + vat_rappen AND paid_rappen BETWEEN 0 AND total_rappen),
            CONSTRAINT ck_supplier_invoice_paid_status CHECK (
                (status IN ('draft','open','cancelled') AND paid_rappen = 0)
                OR (status = 'partially_paid' AND paid_rappen > 0 AND paid_rappen < total_rappen)
                OR (status = 'paid' AND paid_rappen = total_rappen AND total_rappen > 0)),
            CONSTRAINT ck_supplier_invoice_captured CHECK (
                status = 'draft' OR (number IS NOT NULL AND invoice_date IS NOT NULL AND due_date IS NOT NULL
                AND total_rappen > 0 AND captured_at IS NOT NULL AND creditor_name IS NOT NULL)),
            CONSTRAINT ck_supplier_invoice_due CHECK (due_date IS NULL OR invoice_date IS NULL OR due_date >= invoice_date),
            CONSTRAINT ck_supplier_invoice_vat_account CHECK (status = 'draft' OR vat_rappen = 0 OR input_vat_account_id IS NOT NULL),
            CONSTRAINT ck_supplier_invoice_cancel CHECK (
                (status = 'cancelled') = (cancelled_on IS NOT NULL) AND (status <> 'cancelled' OR cancel_reason IS NOT NULL)),
            CONSTRAINT ck_supplier_invoice_approved CHECK (approved_at IS NULL OR status <> 'draft'),
            CONSTRAINT ck_supplier_invoice_texts CHECK (
                (supplier_reference IS NULL OR char_length(supplier_reference) <= 60)
                AND (creditor_name IS NULL OR char_length(creditor_name) BETWEEN 1 AND 70)
                AND (message IS NULL OR char_length(message) <= 140)
                AND (note IS NULL OR char_length(note) <= 2000)
                AND (cancel_reason IS NULL OR char_length(cancel_reason) <= 500))
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_supplier_invoice_number ON public.supplier_invoice (tenant_id, number) WHERE number IS NOT NULL")
    # Dubletten-Schutz: gleicher Lieferant + Rechnungsnummer höchstens einmal unter den erfassten, nicht stornierten
    op.execute(
        "CREATE UNIQUE INDEX uq_supplier_invoice_duplicate ON public.supplier_invoice (tenant_id, partner_id, supplier_reference_key) "
        "WHERE supplier_reference_key IS NOT NULL AND status NOT IN ('draft','cancelled')"
    )
    op.execute("CREATE INDEX idx_supplier_invoice_book ON public.supplier_invoice (book_id, status, due_date)")
    op.execute("CREATE INDEX idx_supplier_invoice_partner ON public.supplier_invoice (tenant_id, partner_id)")
    op.execute("CREATE INDEX idx_supplier_invoice_ledger_entry ON public.supplier_invoice (ledger_entry_id) WHERE ledger_entry_id IS NOT NULL")
    _rls("supplier_invoice")
    op.execute(GUARD_FN)
    op.execute(
        "CREATE TRIGGER trg_supplier_invoice_guard BEFORE UPDATE OR DELETE ON public.supplier_invoice "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_supplier_invoice_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_supplier_invoice_book_tenant BEFORE INSERT OR UPDATE OF tenant_id, book_id "
        "ON public.supplier_invoice FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_book_tenant_guard()"
    )
    op.execute(NUMBER_FN)
    op.execute(
        "CREATE TRIGGER trg_supplier_invoice_number BEFORE INSERT OR UPDATE OF status ON public.supplier_invoice "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_supplier_invoice_number()"
    )


def _lines_and_payments() -> None:
    op.execute(
        """
        CREATE TABLE public.supplier_invoice_line (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            invoice_id bigint NOT NULL REFERENCES supplier_invoice(id) ON DELETE CASCADE,
            position integer NOT NULL,
            description text NOT NULL,
            amount_rappen bigint NOT NULL,
            net_rappen bigint NOT NULL,
            vat_rappen bigint NOT NULL DEFAULT 0,
            vat_code text,
            vat_rate_bp integer,
            expense_account_id bigint NOT NULL REFERENCES ledger_account(id),
            event_id bigint REFERENCES event(id) ON DELETE SET NULL,
            project_id bigint,
            CONSTRAINT uq_supplier_invoice_line_public_id UNIQUE (public_id),
            CONSTRAINT uq_supplier_invoice_line_position UNIQUE (invoice_id, position),
            CONSTRAINT fk_supplier_invoice_line_project FOREIGN KEY (tenant_id, project_id) REFERENCES public.project (tenant_id, id),
            CONSTRAINT ck_supplier_invoice_line_amounts CHECK (
                amount_rappen BETWEEN 1 AND 99999999999 AND net_rappen >= 0 AND vat_rappen >= 0
                AND net_rappen + vat_rappen = amount_rappen),
            CONSTRAINT ck_supplier_invoice_line_rate CHECK (vat_rate_bp IS NULL OR vat_rate_bp BETWEEN 0 AND 10000),
            CONSTRAINT ck_supplier_invoice_line_vat_rate CHECK (vat_rappen = 0 OR vat_rate_bp IS NOT NULL),
            CONSTRAINT ck_supplier_invoice_line_description CHECK (char_length(description) BETWEEN 1 AND 200)
        )
        """
    )
    op.execute("CREATE INDEX idx_supplier_invoice_line_invoice ON public.supplier_invoice_line (invoice_id, position)")
    op.execute("CREATE INDEX idx_supplier_invoice_line_project ON public.supplier_invoice_line (project_id) WHERE project_id IS NOT NULL")
    op.execute("CREATE INDEX idx_supplier_invoice_line_event ON public.supplier_invoice_line (event_id) WHERE event_id IS NOT NULL")
    op.execute(
        """
        CREATE TABLE public.supplier_invoice_payment (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            invoice_id bigint NOT NULL REFERENCES supplier_invoice(id) ON DELETE CASCADE,
            amount_rappen bigint NOT NULL,
            paid_on date NOT NULL,
            source text NOT NULL,
            finance_account_id bigint REFERENCES finance_account(id),
            transaction_ids bigint[] NOT NULL DEFAULT '{}',
            booked_split jsonb,
            reversed_payment_id bigint REFERENCES supplier_invoice_payment(id),
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_supplier_invoice_payment_public_id UNIQUE (public_id),
            CONSTRAINT ck_supplier_invoice_payment_source CHECK (source IN ('manual','bank')),
            CONSTRAINT ck_supplier_invoice_payment_amount CHECK (amount_rappen <> 0 AND abs(amount_rappen) <= 99999999999),
            CONSTRAINT ck_supplier_invoice_payment_reversal CHECK ((amount_rappen < 0) = (reversed_payment_id IS NOT NULL)),
            CONSTRAINT ck_supplier_invoice_payment_note CHECK (note IS NULL OR char_length(note) <= 500)
        )
        """
    )
    op.execute("CREATE INDEX idx_supplier_invoice_payment_invoice ON public.supplier_invoice_payment (invoice_id, id)")
    op.execute(
        "CREATE UNIQUE INDEX uq_supplier_invoice_payment_reversal ON public.supplier_invoice_payment (reversed_payment_id) "
        "WHERE reversed_payment_id IS NOT NULL"
    )
    op.execute(CHILD_TENANT_FN)
    for table in ("supplier_invoice_line", "supplier_invoice_payment"):
        _rls(table)
        op.execute(
            f"CREATE TRIGGER trg_{table}_tenant BEFORE INSERT OR UPDATE OF tenant_id, invoice_id "  # sql-ok: feste Tabellennamen
            f"ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.hocx_supplier_invoice_child_tenant()"
        )
    op.execute(LINE_FROZEN_FN)
    op.execute(
        "CREATE TRIGGER trg_supplier_invoice_line_frozen BEFORE INSERT OR UPDATE OR DELETE ON public.supplier_invoice_line "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_supplier_invoice_line_frozen()"
    )
    op.execute(TOTALS_CHECK_FN)
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_supplier_invoice_totals AFTER INSERT OR UPDATE ON public.supplier_invoice "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_supplier_invoice_totals_check()"
    )
    op.execute(PAYMENT_GUARD_FN)
    op.execute(
        "CREATE TRIGGER trg_supplier_invoice_payment_guard BEFORE UPDATE OR DELETE ON public.supplier_invoice_payment "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_supplier_invoice_payment_guard()"
    )
    op.execute(PAID_CHECK_FN)
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_supplier_invoice_paid AFTER INSERT OR UPDATE OF paid_rappen ON public.supplier_invoice "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_supplier_invoice_paid_check()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_supplier_invoice_payment_paid AFTER INSERT ON public.supplier_invoice_payment "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_supplier_invoice_paid_check()"
    )


def _links() -> None:
    op.execute("ALTER TABLE public.finance_book ADD COLUMN supplier_four_eyes boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE public.payment_order_line ADD COLUMN supplier_invoice_id bigint")
    op.execute(
        "ALTER TABLE public.payment_order_line ADD CONSTRAINT fk_payment_order_line_supplier_invoice "
        "FOREIGN KEY (tenant_id, supplier_invoice_id) REFERENCES public.supplier_invoice (tenant_id, id)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_payment_order_line_supplier_invoice ON public.payment_order_line (supplier_invoice_id) "
        "WHERE supplier_invoice_id IS NOT NULL"
    )
    op.execute(PO_LINE_FN)
    op.execute(
        "CREATE TRIGGER trg_payment_order_line_supplier BEFORE INSERT OR UPDATE ON public.payment_order_line "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_payment_order_line_supplier()"
    )
    op.execute("ALTER TABLE public.bank_statement_line ADD COLUMN end_to_end_id text")
    op.execute(
        "ALTER TABLE public.bank_statement_line ADD COLUMN supplier_invoice_payment_id bigint "
        "REFERENCES public.supplier_invoice_payment(id) ON DELETE SET NULL"
    )
    op.execute(
        "ALTER TABLE public.finance_receipt ADD COLUMN supplier_invoice_id bigint "
        "REFERENCES public.supplier_invoice(id) ON DELETE CASCADE"
    )
    op.execute("ALTER TABLE public.finance_receipt DROP CONSTRAINT ck_finance_receipt_target")
    op.execute(
        "ALTER TABLE public.finance_receipt ADD CONSTRAINT ck_finance_receipt_target "
        "CHECK (num_nonnulls(transaction_id, ledger_entry_id, supplier_invoice_id) = 1)"
    )
    op.execute(
        "CREATE INDEX idx_finance_receipt_supplier_invoice ON public.finance_receipt (supplier_invoice_id, created_at) "
        "WHERE supplier_invoice_id IS NOT NULL"
    )
    op.execute(RECEIPT_TENANT_FN)
    op.execute(FILE_CONTEXT_FN)


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion (Lehre 1.13.1).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _supplier_invoice()
    _lines_and_payments()
    _links()
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen
    op.execute(PAYABLES_VIEW)
    op.execute(VIEW_GRANT)
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP VIEW IF EXISTS public.v_assistant_finance_payables")
    op.execute(_M1710.FILE_CONTEXT_FN)
    op.execute(_M1710.RECEIPT_TENANT_FN)
    op.execute("DELETE FROM public.finance_receipt WHERE supplier_invoice_id IS NOT NULL")
    op.execute("ALTER TABLE public.finance_receipt DROP CONSTRAINT ck_finance_receipt_target")
    op.execute(
        "ALTER TABLE public.finance_receipt ADD CONSTRAINT ck_finance_receipt_target "
        "CHECK (num_nonnulls(transaction_id, ledger_entry_id) = 1)"
    )
    op.execute("DROP INDEX IF EXISTS public.idx_finance_receipt_supplier_invoice")
    op.execute("ALTER TABLE public.finance_receipt DROP COLUMN IF EXISTS supplier_invoice_id")
    op.execute("ALTER TABLE public.bank_statement_line DROP COLUMN IF EXISTS supplier_invoice_payment_id")
    op.execute("ALTER TABLE public.bank_statement_line DROP COLUMN IF EXISTS end_to_end_id")
    op.execute("DROP TRIGGER IF EXISTS trg_payment_order_line_supplier ON public.payment_order_line")
    op.execute("DELETE FROM public.payment_order_line WHERE supplier_invoice_id IS NOT NULL")
    op.execute("ALTER TABLE public.payment_order_line DROP CONSTRAINT IF EXISTS fk_payment_order_line_supplier_invoice")
    op.execute("DROP INDEX IF EXISTS public.uq_payment_order_line_supplier_invoice")
    op.execute("ALTER TABLE public.payment_order_line DROP COLUMN IF EXISTS supplier_invoice_id")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS supplier_four_eyes")
    op.execute("DROP TABLE IF EXISTS public.supplier_invoice_payment")
    op.execute("DROP TABLE IF EXISTS public.supplier_invoice_line")
    op.execute("DROP TABLE IF EXISTS public.supplier_invoice")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")
