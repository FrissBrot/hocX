"""Lieferantenrechnungen: Vorsteuer laut Beleg, Skonto, Abschreibung (1.19 GP6b)

Revision ID: 2150_supplier_invoice_discount
Revises: 2140_assistant_feedback_reason
Create Date: 2026-12-24

Entscheide Nutzer 24.12.2026 zu GP6. Nur neue, leere Spalten und ersetzte Trigger-Funktionen, **keine Datenänderung**
(Bestandszeilen bekommen ``kind = 'payment'``, das ist genau ihre bisherige Bedeutung; der Deploy-Test vergleicht den
Fingerabdruck):

* ``supplier_invoice.vat_declared`` («Vorsteuer laut Beleg» je Satz, ``[{code, rate_bp, vat_rappen}]``), ``discount_bp`` +
  ``discount_until`` (Skonto-Bedingung des Lieferanten, beides oder keines). Nach dem Erfassen eingefroren (Guard).
* ``supplier_invoice_payment.kind`` (``payment`` | ``discount`` | ``write_off``): Skonto und Abschreibung mindern den offenen
  Betrag ohne Geldfluss; ``ledger_entry_id`` (doppisch: Minderungsbuchung «Kreditoren an Aufwand + Vorsteuer»),
  ``vat_breakdown`` (Anteil je Satz für die Vorsteuer-Auswertung). Eine Minderung hat kein Geldkonto als Quelle des
  Betrags; ihre Buchungen im Kassenbuch sind reine Neuaufteilungen (Summe 0). ``reduction_split`` = Anteil der Minderung an
  Aufwand je Zeile und Vorsteuer (wegunabhängig: Sollwert aller geltenden Minderungen − bisher gespeicherte Anteile).
* ``payment_order_line.supplier_discount_rappen``: Skonto, das beim Übernehmen in den Zahlungsauftrag abgezogen wurde
  (Betrag + Skonto ≤ offen; gesperrt wie die übrigen Felder einer Lieferanten-Zeile).
* ``bank_statement_line.supplier_discount_payment_id``: beim Bankabgleich mitgebuchtes Skonto (für «Rückgängig»).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2150_supplier_invoice_discount"
down_revision = "2140_assistant_feedback_reason"
branch_labels = None
depends_on = None


def _load(filename: str):
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M2100 = _load("2100_supplier_invoice.py")

_GUARD_MARKER = "           OR NEW.message IS DISTINCT FROM OLD.message\n"
GUARD_FN = _M2100.GUARD_FN.replace(
    _GUARD_MARKER,
    _GUARD_MARKER
    + "           OR NEW.vat_declared IS DISTINCT FROM OLD.vat_declared\n"
    + "           OR NEW.discount_bp IS DISTINCT FROM OLD.discount_bp\n"
    + "           OR NEW.discount_until IS DISTINCT FROM OLD.discount_until\n",
)
assert GUARD_FN != _M2100.GUARD_FN, "2100 hocx_supplier_invoice_guard unerwartet"

_PO_LOCK_MARKER = "           OR NEW.message IS DISTINCT FROM OLD.message THEN\n"
_PO_AMOUNT_MARKER = "       OR NEW.amount_rappen > v_inv.total_rappen - v_inv.paid_rappen THEN\n"
PO_LINE_FN = (
    _M2100.PO_LINE_FN
    .replace(_PO_LOCK_MARKER, "           OR NEW.message IS DISTINCT FROM OLD.message\n"
             "           OR NEW.supplier_discount_rappen IS DISTINCT FROM OLD.supplier_discount_rappen THEN\n")
    .replace(_PO_AMOUNT_MARKER, "       OR NEW.amount_rappen + COALESCE(NEW.supplier_discount_rappen, 0) > v_inv.total_rappen - v_inv.paid_rappen THEN\n")
)
assert PO_LINE_FN.count("supplier_discount_rappen") == 3, "2100 hocx_payment_order_line_supplier unerwartet"
# Skonto in einer Zeile ohne Lieferantenrechnung ergibt keinen Sinn
PO_LINE_FN = PO_LINE_FN.replace(
    "    IF NEW.supplier_invoice_id IS NULL THEN\n        RETURN NEW;\n    END IF;\n",
    "    IF NEW.supplier_invoice_id IS NULL THEN\n"
    "        IF NEW.supplier_discount_rappen IS NOT NULL THEN\n"
    "            RAISE EXCEPTION 'payment_order_line_supplier_invalid' USING ERRCODE = 'HX003';\n"
    "        END IF;\n"
    "        RETURN NEW;\n    END IF;\n",
)
assert "supplier_discount_rappen IS NOT NULL" in PO_LINE_FN


def upgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(
        "ALTER TABLE public.supplier_invoice ADD COLUMN vat_declared jsonb, "
        "ADD COLUMN discount_bp integer, ADD COLUMN discount_until date, "
        "ADD CONSTRAINT ck_supplier_invoice_discount CHECK ("
        "(discount_bp IS NULL) = (discount_until IS NULL) AND (discount_bp IS NULL OR discount_bp BETWEEN 1 AND 2000))"
    )
    op.execute(
        "ALTER TABLE public.supplier_invoice_payment ADD COLUMN kind text NOT NULL DEFAULT 'payment', "
        "ADD COLUMN ledger_entry_id bigint REFERENCES public.ledger_entry(id), ADD COLUMN vat_breakdown jsonb, "
        "ADD COLUMN reduction_split jsonb, "
        "ADD CONSTRAINT ck_supplier_invoice_payment_kind CHECK (kind IN ('payment','discount','write_off'))"
    )
    op.execute(
        "ALTER TABLE public.payment_order_line ADD COLUMN supplier_discount_rappen bigint, "
        "ADD CONSTRAINT ck_payment_order_line_supplier_discount CHECK (supplier_discount_rappen IS NULL OR supplier_discount_rappen >= 0)"
    )
    op.execute(
        "ALTER TABLE public.bank_statement_line ADD COLUMN supplier_discount_payment_id bigint "
        "REFERENCES public.supplier_invoice_payment(id) ON DELETE SET NULL"
    )
    op.execute(GUARD_FN)
    op.execute(PO_LINE_FN)
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(_M2100.GUARD_FN)
    op.execute(_M2100.PO_LINE_FN)
    op.execute("ALTER TABLE public.bank_statement_line DROP COLUMN IF EXISTS supplier_discount_payment_id")
    op.execute(
        "ALTER TABLE public.payment_order_line DROP CONSTRAINT IF EXISTS ck_payment_order_line_supplier_discount, "
        "DROP COLUMN IF EXISTS supplier_discount_rappen"
    )
    # Minderungen gibt es vor 2110 nicht: Rückbau nur ohne solche Zeilen (sonst bricht er laut ab, statt Geld zu verlieren)
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM public.supplier_invoice_payment WHERE kind <> 'payment') THEN "
        "RAISE EXCEPTION 'downgrade_with_discounts'; END IF; END $$"
    )
    op.execute(
        "ALTER TABLE public.supplier_invoice_payment DROP CONSTRAINT IF EXISTS ck_supplier_invoice_payment_kind, "
        "DROP COLUMN IF EXISTS reduction_split, DROP COLUMN IF EXISTS vat_breakdown, DROP COLUMN IF EXISTS ledger_entry_id, DROP COLUMN IF EXISTS kind"
    )
    op.execute(
        "ALTER TABLE public.supplier_invoice DROP CONSTRAINT IF EXISTS ck_supplier_invoice_discount, "
        "DROP COLUMN IF EXISTS discount_until, DROP COLUMN IF EXISTS discount_bp, DROP COLUMN IF EXISTS vat_declared"
    )
    op.execute("SET CONSTRAINTS ALL DEFERRED")
