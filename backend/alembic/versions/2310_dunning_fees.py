"""Mahngebühren je Stufe (1.19 M2, Entscheid Nutzer 26.12.2026)

Revision ID: 2310_dunning_fees
Revises: 2300_dunning_stages_blocks
Create Date: 2026-12-26

Optionale feste Gebühr je Mahnstufe (Standard aus, keine MWST, kein Verzugszins) als **Nachtrag auf die Rechnung**: der
offene Betrag steigt, das Mahnschreiben trägt einen QR-Teil über den neuen Betrag. Zahlungen tilgen zuerst die Gebühren
(OR 85 Abs. 1), dann die Rechnung.

* ``finance_book.reminder_fees_rappen`` (Gebühr je Stufe in Rappen, Index 1 = Stufe 1; leer = keine Gebühr, je 0-100000).
* ``invoice_fee``: Belastung (``charge``, je Mahnung höchstens einmal) bzw. Erlass (``waiver``, mit Grund, negativ). Mandant
  ``tenant_id NOT NULL`` + RLS ``tenant_isolation``; unveränderlich (``hocx_invoice_fee_check``, HX006); Konto
  «Mahngebühren» (Vorlagen-Schlüssel ``dunning_fees``, Ertrag) im Buch der Rechnung. Doppelt: Buchung «Debitoren an
  Mahngebühren» (``ledger_entry_id``); Kassenbuch: keine Buchung (Einnahme erst bei Zahlung).
* ``invoice.fees_rappen`` / ``invoice.fees_paid_rappen`` (``ck_invoice_fees``: 0 ≤ bezahlt ≤ Gebühren); offener Betrag =
  total − paid + fees − fees_paid. ``invoice_payment.fee_rappen``: Gebührenanteil einer Zahlung (``amount_rappen`` bleibt
  der Rechnungsanteil), Rückbuchung als Spiegelbild, danach fest (``hocx_invoice_payment_fee_guard``).
* Sichten des Assistenten (``v_assistant_finance_open``, ``v_assistant_partner_receivable``, ``v_assistant_finance_dunning``):
  offener Betrag inkl. offener Gebühren; Mahnwesen-Sicht zusätzlich ``fees_open`` (Anzahl, Summe), Partner-Sicht
  ``fees_open_rappen``.

Keine Datenänderung am Bestand: neue Spalten mit 0 bzw. leer (Qualitätsregel Finanzen 10: Summen vorher = nachher).
Rückbau: Sichten wie 2300/2180/1780, Tabelle und Spalten fallen weg (nur möglich, solange keine Gebühr gebucht ist - die
Rückbau-Prüfung verweigert sonst, damit keine Buchung ihren Beleg verliert).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2310_dunning_fees"
down_revision = "2300_dunning_stages_blocks"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
FEE_TEMPLATE_KEY = "dunning_fees"


def _load(filename: str):
    """Frühere Migration als Modul laden (ändert sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M1780 = _load("1780_assistant_finance.py")
_M2180 = _load("2180_assistant_business_partners.py")
_M2300 = _load("2300_dunning_stages_blocks.py")

_OPEN_OLD = "i.total_rappen - i.paid_rappen"
_OPEN_NEW = "i.total_rappen - i.paid_rappen + i.fees_rappen - i.fees_paid_rappen"

OPEN_VIEW_OLD = _M1780._OPEN_VIEW
assert OPEN_VIEW_OLD.count(_OPEN_OLD) == 2, "1780 v_assistant_finance_open unerwartet"
OPEN_VIEW = OPEN_VIEW_OLD.replace(_OPEN_OLD, _OPEN_NEW)

RECEIVABLE_VIEW_OLD = _M2180.RECEIVABLE_VIEW
_RECV_MARKER = "(i.total_rappen - i.paid_rappen)::bigint AS open_rappen"
assert RECEIVABLE_VIEW_OLD.count(_RECV_MARKER) == 1, "2180 v_assistant_partner_receivable unerwartet"
RECEIVABLE_VIEW = RECEIVABLE_VIEW_OLD.replace(
    _RECV_MARKER,
    f"({_OPEN_NEW})::bigint AS open_rappen, (i.fees_rappen - i.fees_paid_rappen)::bigint AS fees_open_rappen",
)

DUNNING_VIEW_OLD = _M2300._VIEW_SQL
assert DUNNING_VIEW_OLD.count(_OPEN_OLD) == 2, "2300 v_assistant_finance_dunning unerwartet"
DUNNING_VIEW = DUNNING_VIEW_OLD.replace(_OPEN_OLD, _OPEN_NEW).rstrip() + """
UNION ALL
SELECT fb.id, fb.public_id, fb.name, fb.currency, 'fees_open', NULL::integer,
       COUNT(*)::bigint, COALESCE(SUM(i.fees_rappen - i.fees_paid_rappen), 0)::bigint
  FROM public.invoice i
  JOIN public.finance_book fb ON fb.id = i.book_id AND fb.tenant_id = i.tenant_id
 WHERE i.tenant_id = public.hocx_rls_tenant() AND i.status IN ('issued', 'partially_paid')
   AND i.fees_rappen > i.fees_paid_rappen
 GROUP BY fb.id, fb.public_id, fb.name, fb.currency
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

VIEWS = (
    ("v_assistant_finance_open", OPEN_VIEW, OPEN_VIEW_OLD),
    ("v_assistant_partner_receivable", RECEIVABLE_VIEW, RECEIVABLE_VIEW_OLD),
    ("v_assistant_finance_dunning", DUNNING_VIEW, DUNNING_VIEW_OLD),
)


def _own_and_grant(view: str) -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_app') THEN ALTER VIEW public.{view} OWNER TO hocx_app; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_assistant') THEN GRANT SELECT ON public.{view} TO hocx_assistant; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


# Belastung/Erlass: Rechnung im selben Mandanten und ausgestellt, Konto «Mahngebühren» (Ertrag, keine Gruppe, kein Geldkonto)
# im Buch der Rechnung; danach unveränderlich (Korrektur nur über einen Erlass).
FEE_CHECK = f"""
CREATE OR REPLACE FUNCTION public.hocx_invoice_fee_check() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_book bigint;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        -- Unveränderlich; nur die FK-Aktionen ON DELETE SET NULL (gelöschtes Konto, Mahnung, Buchung) dürfen einen Verweis
        -- leeren, und nur wenn der Zielsatz nicht mehr existiert
        IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.invoice_id IS DISTINCT FROM OLD.invoice_id
           OR NEW.kind IS DISTINCT FROM OLD.kind OR NEW.amount_rappen IS DISTINCT FROM OLD.amount_rappen
           OR NEW.fee_on IS DISTINCT FROM OLD.fee_on OR NEW.ledger_account_id IS DISTINCT FROM OLD.ledger_account_id
           OR NEW.reason IS DISTINCT FROM OLD.reason OR NEW.public_id IS DISTINCT FROM OLD.public_id
           OR NEW.created_at IS DISTINCT FROM OLD.created_at
           OR (NEW.created_by IS DISTINCT FROM OLD.created_by
               AND NOT (NEW.created_by IS NULL AND NOT EXISTS (SELECT 1 FROM app_user WHERE id = OLD.created_by)))
           OR (NEW.reminder_id IS DISTINCT FROM OLD.reminder_id
               AND NOT (NEW.reminder_id IS NULL AND NOT EXISTS (SELECT 1 FROM invoice_reminder WHERE id = OLD.reminder_id)))
           OR (NEW.ledger_entry_id IS DISTINCT FROM OLD.ledger_entry_id
               AND NOT (NEW.ledger_entry_id IS NULL AND NOT EXISTS (SELECT 1 FROM ledger_entry WHERE id = OLD.ledger_entry_id))) THEN
            RAISE EXCEPTION 'invoice_fee_immutable' USING ERRCODE = 'HX006';
        END IF;
        RETURN NEW;
    END IF;
    SELECT i.book_id INTO v_book FROM invoice i
     WHERE i.id = NEW.invoice_id AND i.tenant_id = NEW.tenant_id AND i.status NOT IN ('draft', 'cancelled');
    IF v_book IS NULL THEN
        RAISE EXCEPTION 'invoice_fee_invoice_invalid' USING ERRCODE = 'HX003';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM ledger_account a
         WHERE a.id = NEW.ledger_account_id AND a.book_id = v_book AND a.tenant_id = NEW.tenant_id
           AND a.kind = 'income' AND NOT a.is_group AND a.finance_account_id IS NULL AND a.template_key = '{FEE_TEMPLATE_KEY}'
    ) THEN
        RAISE EXCEPTION 'invoice_fee_account_invalid' USING ERRCODE = 'HX003';
    END IF;
    -- Mahnung und Buchung gehören zur selben Rechnung bzw. zum selben Buch und Mandanten
    IF NEW.reminder_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM invoice_reminder r WHERE r.id = NEW.reminder_id AND r.invoice_id = NEW.invoice_id AND r.tenant_id = NEW.tenant_id
    ) THEN
        RAISE EXCEPTION 'invoice_fee_reminder_invalid' USING ERRCODE = 'HX003';
    END IF;
    IF NEW.ledger_entry_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM ledger_entry e WHERE e.id = NEW.ledger_entry_id AND e.book_id = v_book AND e.tenant_id = NEW.tenant_id
    ) THEN
        RAISE EXCEPTION 'invoice_fee_entry_invalid' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$;
"""  # sql-ok: fester Vorlagen-Schlüssel

PAYMENT_FEE_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_payment_fee_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.fee_rappen IS DISTINCT FROM OLD.fee_rappen THEN
        RAISE EXCEPTION 'invoice_payment_fee_immutable' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$;
"""


def upgrade() -> None:
    op.execute("ALTER TABLE public.finance_book ADD COLUMN reminder_fees_rappen integer[] NOT NULL DEFAULT '{}'")
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_reminder_fees CHECK ("
        "cardinality(reminder_fees_rappen) <= 3 AND array_position(reminder_fees_rappen, NULL) IS NULL "
        "AND 0 <= ALL(reminder_fees_rappen) AND 100000 >= ALL(reminder_fees_rappen))"
    )
    op.execute("ALTER TABLE public.invoice ADD COLUMN fees_rappen bigint NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE public.invoice ADD COLUMN fees_paid_rappen bigint NOT NULL DEFAULT 0")
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_fees CHECK ("
        "fees_rappen >= 0 AND fees_paid_rappen >= 0 AND fees_paid_rappen <= fees_rappen)"
    )
    op.execute("ALTER TABLE public.invoice_payment ADD COLUMN fee_rappen bigint NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT ck_invoice_payment_amount")
    op.execute("ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_amount "
               "CHECK (amount_rappen <> 0 OR fee_rappen <> 0)")
    op.execute(
        "ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_fee CHECK (fee_rappen = 0 OR "
        "(source <> 'credit' AND ((fee_rappen > 0 AND amount_rappen >= 0) OR (fee_rappen < 0 AND amount_rappen <= 0))))"
    )
    op.execute(PAYMENT_FEE_GUARD)
    op.execute(
        "CREATE TRIGGER trg_invoice_payment_fee_guard BEFORE UPDATE OF fee_rappen ON public.invoice_payment "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_payment_fee_guard()"
    )
    op.execute(
        """
        CREATE TABLE public.invoice_fee (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7() UNIQUE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            invoice_id bigint NOT NULL REFERENCES invoice(id) ON DELETE CASCADE,
            reminder_id bigint REFERENCES invoice_reminder(id) ON DELETE SET NULL,
            kind text NOT NULL,
            amount_rappen bigint NOT NULL,
            fee_on date NOT NULL,
            ledger_account_id bigint NOT NULL REFERENCES ledger_account(id),
            ledger_entry_id bigint REFERENCES ledger_entry(id) ON DELETE SET NULL,
            reason text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT ck_invoice_fee_kind CHECK (kind IN ('charge', 'waiver')),
            CONSTRAINT ck_invoice_fee_amount CHECK (
                (kind = 'charge' AND amount_rappen > 0 AND amount_rappen <= 100000 AND amount_rappen % 5 = 0)
                OR (kind = 'waiver' AND amount_rappen < 0 AND reason IS NOT NULL)),
            CONSTRAINT ck_invoice_fee_reason CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000)
        )
        """
    )
    op.execute("CREATE INDEX idx_invoice_fee_invoice ON public.invoice_fee (invoice_id, id)")
    op.execute("CREATE INDEX idx_invoice_fee_tenant ON public.invoice_fee (tenant_id)")
    op.execute("CREATE UNIQUE INDEX uq_invoice_fee_reminder ON public.invoice_fee (reminder_id) "
               "WHERE kind = 'charge' AND reminder_id IS NOT NULL")
    op.execute(FEE_CHECK)
    op.execute(
        "CREATE TRIGGER trg_invoice_fee_check BEFORE INSERT OR UPDATE ON public.invoice_fee "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_fee_check()"
    )
    op.execute(f"CREATE POLICY tenant_isolation ON public.invoice_fee FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.invoice_fee ENABLE ROW LEVEL SECURITY")
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.invoice_fee FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollennamen
    for view, new_sql, _old in VIEWS:
        op.execute(f"DROP VIEW IF EXISTS public.{view}")  # sql-ok: fester Sichtname
        op.execute(new_sql)
        op.execute(_own_and_grant(view))


def downgrade() -> None:
    # Gebuchte Gebühren nie still verlieren (Qualitätsregel Finanzen 10): Rückbau nur ohne Gebühren/Gebührenzahlungen
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM public.invoice_fee) OR EXISTS (SELECT 1 FROM public.invoice_payment "
        "WHERE fee_rappen <> 0) THEN RAISE EXCEPTION 'dunning_fees_in_use: Rückbau nur ohne gebuchte Mahngebühren'; "
        "END IF; END $$"
    )
    for view, _new, old_sql in VIEWS:
        op.execute(f"DROP VIEW IF EXISTS public.{view}")  # sql-ok: fester Sichtname
        op.execute(old_sql)
        op.execute(_own_and_grant(view))
    op.execute("DROP TABLE IF EXISTS public.invoice_fee")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_invoice_fee_check()")
    op.execute("DROP TRIGGER IF EXISTS trg_invoice_payment_fee_guard ON public.invoice_payment")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_invoice_payment_fee_guard()")
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT IF EXISTS ck_invoice_payment_fee")
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT ck_invoice_payment_amount")
    op.execute("ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_amount CHECK (amount_rappen <> 0)")
    op.execute("ALTER TABLE public.invoice_payment DROP COLUMN IF EXISTS fee_rappen")
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT IF EXISTS ck_invoice_fees")
    op.execute("ALTER TABLE public.invoice DROP COLUMN IF EXISTS fees_paid_rappen")
    op.execute("ALTER TABLE public.invoice DROP COLUMN IF EXISTS fees_rappen")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_reminder_fees")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS reminder_fees_rappen")
