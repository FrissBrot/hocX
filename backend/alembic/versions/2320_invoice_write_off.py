"""Als Verlust ausbuchen (1.19 M7, Entscheid Nutzer 26.12.2026)

Revision ID: 2320_invoice_write_off
Revises: 2310_dunning_fees
Create Date: 2026-12-26

Nach der letzten Mahnstufe lässt sich der offene Betrag einer Kundenrechnung (Rechnung + Mahngebühren) mit Pflichtgrund als
Verlust ausbuchen; die Ausbuchung lässt sich stornieren.

* ``invoice.status`` ``written_off`` (``ck_invoice_status``), ``invoice_payment.source`` ``write_off``
  (``ck_invoice_payment_source``): eine Minderung ohne Geldfluss wie die Gutschrift, Rechnungsanteil ``amount_rappen``,
  Gebühren ``fee_rappen``, Storno als Spiegelbild (``reversed_payment_id``).
* MWST: die Ausbuchung ist eine Entgeltsminderung (Art. 41 MWSTG) mit Aufteilung je Satz (``vat_breakdown``).
  ``hocx_invoice_payment_vat_check`` (2060) erlaubt die Aufteilung auch für ``write_off``; ``hocx_vat_settled_guard``
  (2290) sperrt Ausbuchungen in der abgerechneten MWST-Periode wie Gutschriften; die Sicht ``v_assistant_finance_vat``
  (2060) zählt sie als Minderung im Ausbuchungsdatum.
* Assistent: ``v_assistant_finance_dunning`` zusätzlich ``written_off`` (Anzahl, Betrag) je Buch, neue Sicht
  ``v_assistant_partner_write_off`` (je Partner und Währung) - nur Summen, SELECT ``hocx_assistant``.

Keine Datenänderung am Bestand (Qualitätsregel Finanzen 10). Rückbau nur ohne Ausbuchungen (die Prüfung verweigert sonst).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2320_invoice_write_off"
down_revision = "2310_dunning_fees"
branch_labels = None
depends_on = None


def _load(filename: str):
    """Frühere Migration als Modul laden (ändert sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M2060 = _load("2060_invoice_vat_followup.py")
_M2260 = _load("2260_supplier_invoice_vat_date.py")
_M2310 = _load("2310_dunning_fees.py")

# Assistent: Mahnwesen-Sicht zusätzlich «ausgebucht» (Anzahl, netto ausgebuchter Betrag inkl. Gebühren) je Buch, und je
# Geschäftspartner die ausgebuchten Rechnungen (nur Summen, keine Nummern/Texte)
DUNNING_VIEW_OLD = _M2310.DUNNING_VIEW
DUNNING_VIEW = DUNNING_VIEW_OLD.rstrip() + """
UNION ALL
SELECT fb.id, fb.public_id, fb.name, fb.currency, 'written_off', NULL::integer,
       COUNT(DISTINCT i.id)::bigint, COALESCE(SUM(p.amount_rappen + p.fee_rappen), 0)::bigint
  FROM public.invoice i
  JOIN public.finance_book fb ON fb.id = i.book_id AND fb.tenant_id = i.tenant_id
  JOIN public.invoice_payment p ON p.invoice_id = i.id AND p.tenant_id = i.tenant_id AND p.source = 'write_off'
 WHERE i.tenant_id = public.hocx_rls_tenant() AND i.status = 'written_off'
 GROUP BY fb.id, fb.public_id, fb.name, fb.currency
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()
PARTNER_WRITE_OFF_VIEW = """
CREATE VIEW public.v_assistant_partner_write_off AS
SELECT i.partner_id, i.currency, COUNT(DISTINCT i.id)::bigint AS invoice_count,
       COALESCE(SUM(p.amount_rappen + p.fee_rappen), 0)::bigint AS written_off_rappen
  FROM public.invoice i
  JOIN public.invoice_payment p ON p.invoice_id = i.id AND p.tenant_id = i.tenant_id AND p.source = 'write_off'
 WHERE i.tenant_id = public.hocx_rls_tenant() AND i.partner_id IS NOT NULL AND i.status = 'written_off'
 GROUP BY i.partner_id, i.currency
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

_VAT_CHECK_OLD = _M2060.PAYMENT_VAT_CHECK
_VAT_MARKER = "NEW.source <> 'credit'"
assert _VAT_CHECK_OLD.count(_VAT_MARKER) == 1, "2060 hocx_invoice_payment_vat_check unerwartet"
VAT_CHECK = _VAT_CHECK_OLD.replace(_VAT_MARKER, "NEW.source NOT IN ('credit', 'write_off')")

# hocx_vat_settled_guard: Stand 2290 = 2260 mit sicherem Lock-Schlüssel
_GUARD_OLD = _M2260._GUARD.replace("v_book::integer", "public.hocx_lock_key(v_book)")
assert _M2260._GUARD.count("v_book::integer") == 1, "2260 hocx_vat_settled_guard unerwartet"
_GUARD_MARKER = "v_vat_row := NEW.source = 'credit';"
assert _GUARD_OLD.count(_GUARD_MARKER) == 1, "hocx_vat_settled_guard: Gutschrift-Zeile unerwartet"
GUARD = _GUARD_OLD.replace(_GUARD_MARKER, "v_vat_row := NEW.source IN ('credit', 'write_off');")

VIEW = _M2060.VIEW
_VIEW_OLD = _M2060._VIEW_SQL
_VIEW_MARKER = "WHERE p.source = 'credit' AND p.vat_breakdown IS NOT NULL"
assert _VIEW_OLD.count(_VIEW_MARKER) == 1, "2060 v_assistant_finance_vat unerwartet"
VIEW_SQL = _VIEW_OLD.replace(_VIEW_MARKER, "WHERE p.source IN ('credit', 'write_off') AND p.vat_breakdown IS NOT NULL")

_STATUS_OLD = "status IN ('draft','issued','partially_paid','paid','cancelled','credited')"
_STATUS_NEW = "status IN ('draft','issued','partially_paid','paid','cancelled','credited','written_off')"
_SOURCE_OLD = "source IN ('manual','bank','credit')"
_PVAT_OLD = ("(vat_breakdown IS NULL AND payable_rounding_rappen IS NULL) "
             "OR (vat_breakdown IS NOT NULL AND source = 'credit' AND payable_rounding_rappen BETWEEN -2 AND 2)")
_PVAT_NEW = ("(vat_breakdown IS NULL AND payable_rounding_rappen IS NULL) "
             "OR (vat_breakdown IS NOT NULL AND source IN ('credit', 'write_off') AND payable_rounding_rappen BETWEEN -2 AND 2)")
_SOURCE_NEW = "source IN ('manual','bank','credit','write_off')"


def upgrade() -> None:
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT ck_invoice_status")
    op.execute(f"ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_status CHECK ({_STATUS_NEW})")  # sql-ok: feste Liste
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT ck_invoice_payment_source")
    op.execute(f"ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_source CHECK ({_SOURCE_NEW})")  # sql-ok: feste Liste
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT ck_invoice_payment_vat")
    op.execute(f"ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_vat CHECK ({_PVAT_NEW})")  # sql-ok: feste Regel
    op.execute(VAT_CHECK)
    op.execute(GUARD)
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: fester Sichtname
    op.execute(VIEW_SQL)
    op.execute(_M2060._own_and_grant())
    op.execute("DROP VIEW IF EXISTS public.v_assistant_finance_dunning")
    op.execute(DUNNING_VIEW)
    op.execute(_M2310._own_and_grant("v_assistant_finance_dunning"))
    op.execute(PARTNER_WRITE_OFF_VIEW)
    op.execute(_M2310._own_and_grant("v_assistant_partner_write_off"))


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM public.invoice_payment WHERE source = 'write_off') "
        "OR EXISTS (SELECT 1 FROM public.invoice WHERE status = 'written_off') THEN "
        "RAISE EXCEPTION 'invoice_write_off_in_use: Rückbau nur ohne Ausbuchungen'; END IF; END $$"
    )
    op.execute("DROP VIEW IF EXISTS public.v_assistant_partner_write_off")
    op.execute("DROP VIEW IF EXISTS public.v_assistant_finance_dunning")
    op.execute(DUNNING_VIEW_OLD)
    op.execute(_M2310._own_and_grant("v_assistant_finance_dunning"))
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: fester Sichtname
    op.execute(_VIEW_OLD)
    op.execute(_M2060._own_and_grant())
    op.execute(_GUARD_OLD)
    op.execute(_VAT_CHECK_OLD)
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT ck_invoice_payment_vat")
    op.execute(f"ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_vat CHECK ({_PVAT_OLD})")  # sql-ok: feste Regel
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT ck_invoice_payment_source")
    op.execute(f"ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_source CHECK ({_SOURCE_OLD})")  # sql-ok: feste Liste
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT ck_invoice_status")
    op.execute(f"ALTER TABLE public.invoice ADD CONSTRAINT ck_invoice_status CHECK ({_STATUS_OLD})")  # sql-ok: feste Liste
