"""Finanz-Altfehler: Eröffnung offener Posten, Sperrgrund Kundenzahlungen (1.19, Entscheid Nutzer 23.12.2026)

Revision ID: 2190_finance_open_items
Revises: 2180_assistant_business_partners
Create Date: 2026-12-25

Drei Altfehler aus der GP6-Analyse, «in 1.19 beheben, beim Update automatische Nachbuchung für den Bestand»:

1. Beim Einschalten der Buchhaltung (Kassenbuch → doppelt) wurden offene Kundenrechnungen nie als Debitoren gebucht
   (``backfill_open_receivables`` wurde nie aufgerufen).
2. Buchungen von Kundenzahlungen hatten im Kassenbuch keinen Sperrgrund (änder-/löschbar, Rechnung und Kasse liefen
   auseinander).
3. Offene Lieferantenrechnungen wurden bei der Umstellung nicht als Kreditoren eröffnet.

Diese Migration ändert nur Schema und **Verweise**, keine Beträge und keine Buchungen (Qualitätsregel Finanzen 10):

* ``invoice.opening_entry_id`` / ``supplier_invoice.opening_entry_id``: Eröffnungsbuchung einer Rechnung, die nach der
  Umstellung offen war (nur der offene Teil, ``finance_open_items``). ``invoice.cancel_entry_id``: Storno-Buchung einer
  Kundenrechnung (bisher nicht verknüpft). Alle drei einmal gesetzt fest (Guard HX006).
* ``invoice_payment.booking_ids``: ALLE Kassenbuch-Buchungen einer Zahlung bzw. Rückbuchung (Sperrgrund
  ``invoice_payment``, Prüflauf). Einmal gesetzt fest (``hocx_invoice_payment_split_check``). **Bestand**: aus
  ``transaction_ids`` (ab 2080), bei doppischen Zahlungen die eine Buchung, bei älteren Kassenbuch-Zahlungen die
  Aufteilung auf mehrere Ertragskonten über eindeutige Merkmale (ab der ersten Buchung, gleiches Geldkonto, Datum und
  Text «Zahlung/MWST/Rundung Rechnung <Nr.>», noch keiner Zahlung zugeordnet, Summe = Zahlbetrag exakt); Rückbuchungen
  bekommen die Gegenbuchungen der Buchungen ihrer Zahlung. Passt die Summe nicht exakt, bleibt die Spalte leer (gesperrt
  bleibt dann die erste Buchung über ``finance_transaction_id``).
* ``invoice.cancel_entry_id`` für Bestand: die Gegenbuchung «Gutschrift Rechnung <Nr.>» (Quelle ``reversal``) eines
  Stornos, die keiner Gutschrift-Zeile gehört.
* Eröffnungsbuchungen werden über ihren festen Text wieder verknüpft (Rückbau + erneutes Upgrade bucht nie doppelt).
* ``finance_book.opening_due``: Erledigt-Markierung des Einmal-Jobs ``finance_opening_backfill``; gesetzt für doppische
  Bücher mit ausgestellten Rechnungen ohne Ausstellungs-/Erfassungsbuchung. Der Job bucht mit dem Code des Dienstes
  (dieselbe Rechnung wie beim Umstellen) und setzt die Markierung zurück.

Rückbau: Spalten und Markierung fallen weg, die Trigger-Funktionen kehren auf 2060/2080/2150 zurück. Bereits gebuchte
Eröffnungen bleiben stehen (Finanzdaten werden nie gelöscht) und werden beim erneuten Upgrade über ihren Text wieder
verknüpft.
"""

from __future__ import annotations

import importlib.util
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "2190_finance_open_items"
down_revision = "2180_assistant_business_partners"
branch_labels = None
depends_on = None

# Texte der Eröffnungs-/Storno-Buchungen (gleich wie im Dienst finance_open_items / invoice_service)
OPENING_PREFIX = "Eröffnung Rechnung "
REOPEN_PREFIX = "Wiedereröffnung Rechnung "
SUPPLIER_OPENING_PREFIX = "Eröffnung Lieferantenrechnung "
CANCEL_PREFIX = "Gutschrift Rechnung "
CANCEL_DELTA_PREFIX = "Storno Rechnung "
PAYMENT_TEXTS = ("Zahlung Rechnung ", "MWST Rechnung ", "Rundung Rechnung ")
SIBLING_WINDOW = 64  # Aufteilung einer Altzahlung: Buchungen im selben Flush, IDs direkt nacheinander


def _load(filename: str):
    """Frühere Migration als Modul laden (ändert sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M2060 = _load("2060_invoice_vat_followup.py")
_M2080 = _load("2080_invoice_rounding_all.py")
_M2150 = _load("2150_supplier_invoice_discount.py")

INVOICE_GUARD_2060 = _M2060._guard_2060()
_INVOICE_MARKER = "           OR NEW.rounding_account_id IS DISTINCT FROM OLD.rounding_account_id\n"
INVOICE_GUARD = INVOICE_GUARD_2060.replace(
    _INVOICE_MARKER,
    _INVOICE_MARKER
    + "           -- 2190: Eröffnungs- und Storno-Buchung nur einmal setzen\n"
    + "           OR (OLD.opening_entry_id IS NOT NULL AND NEW.opening_entry_id IS DISTINCT FROM OLD.opening_entry_id)\n"
    + "           OR (OLD.cancel_entry_id IS NOT NULL AND NEW.cancel_entry_id IS DISTINCT FROM OLD.cancel_entry_id)\n",
)
assert INVOICE_GUARD != INVOICE_GUARD_2060, "2060 hocx_invoice_guard unerwartet"

_SUPPLIER_MARKER = "           OR (OLD.cancel_entry_id IS NOT NULL AND NEW.cancel_entry_id IS DISTINCT FROM OLD.cancel_entry_id)\n"
SUPPLIER_GUARD = _M2150.GUARD_FN.replace(
    _SUPPLIER_MARKER,
    _SUPPLIER_MARKER
    + "           OR (OLD.opening_entry_id IS NOT NULL AND NEW.opening_entry_id IS DISTINCT FROM OLD.opening_entry_id)\n",
)
assert SUPPLIER_GUARD != _M2150.GUARD_FN, "2150 hocx_supplier_invoice_guard unerwartet"

_SPLIT_MARKER = "           OR NEW.transaction_ids IS DISTINCT FROM OLD.transaction_ids\n"
SPLIT_CHECK = _M2080.PAYMENT_SPLIT_CHECK.replace(
    _SPLIT_MARKER,
    _SPLIT_MARKER + "           OR (OLD.booking_ids IS NOT NULL AND NEW.booking_ids IS DISTINCT FROM OLD.booking_ids)\n",
)
assert SPLIT_CHECK != _M2080.PAYMENT_SPLIT_CHECK, "2080 hocx_invoice_payment_split_check unerwartet"


def _rappen(amount) -> int:
    return int((Decimal(amount) * 100).to_integral_value())


def _backfill_booking_ids(conn) -> None:
    """Alle Buchungen je Kundenzahlung festhalten (Sperrgrund). Nur Verweise, keine Beträge."""
    rows = conn.execute(text(
        "SELECT p.id, p.invoice_id, p.amount_rappen, p.finance_transaction_id, p.transaction_ids, p.reversed_payment_id, "
        "       i.number, i.book_id, i.vat_account_id, i.rounding_account_id "
        "FROM invoice_payment p JOIN invoice i ON i.id = p.invoice_id "
        "WHERE p.source <> 'credit' AND p.booking_ids IS NULL ORDER BY p.id"
    )).mappings().all()
    if not rows:
        return
    receivables = dict(conn.execute(text(
        "SELECT book_id, id FROM ledger_account WHERE template_key = 'receivables' AND book_id IS NOT NULL"
    )).all())
    income_by_invoice: dict[int, set[int]] = defaultdict(set)
    for invoice_id, account_id in conn.execute(text(
        "SELECT DISTINCT l.invoice_id, l.income_account_id FROM invoice_line l "
        "WHERE l.income_account_id IS NOT NULL AND l.invoice_id IN (SELECT invoice_id FROM invoice_payment WHERE source <> 'credit')"
    )).all():
        income_by_invoice[invoice_id].add(account_id)
    claimed: set[int] = set()
    for tx_ids in conn.execute(text("SELECT transaction_ids FROM invoice_payment WHERE transaction_ids IS NOT NULL")).scalars():
        claimed |= set(tx_ids or [])
    for tx_id in conn.execute(text("SELECT finance_transaction_id FROM invoice_payment WHERE finance_transaction_id IS NOT NULL")).scalars():
        claimed.add(tx_id)
    booking: dict[int, list[int]] = {}

    for row in rows:
        if row["reversed_payment_id"] is not None:
            continue
        if row["transaction_ids"] is not None:
            ids = list(dict.fromkeys(row["transaction_ids"]))
            if row["finance_transaction_id"] is not None and row["finance_transaction_id"] not in ids:
                ids.insert(0, row["finance_transaction_id"])
            booking[row["id"]] = ids
            continue
        first_id = row["finance_transaction_id"]
        if first_id is None:
            continue
        first = conn.execute(text(
            "SELECT id, account_id, book_id, transaction_date, category_id, amount FROM finance_transaction WHERE id = :id"
        ), {"id": first_id}).mappings().first()
        if first is None:
            continue
        amount = int(row["amount_rappen"])
        if first["category_id"] is not None and first["category_id"] == receivables.get(row["book_id"]):
            if _rappen(first["amount"]) == amount:
                booking[row["id"]] = [first_id]
            continue
        allowed = set(income_by_invoice.get(row["invoice_id"], set())) | {
            a for a in (row["vat_account_id"], row["rounding_account_id"]) if a is not None
        }
        texts = [f"{prefix}{row['number']}" for prefix in PAYMENT_TEXTS]
        candidates = conn.execute(text(
            "SELECT id, amount, category_id FROM finance_transaction "
            "WHERE id > :first AND id <= :last AND account_id = :acc AND book_id = :book AND transaction_date = :d "
            "  AND description = ANY(CAST(:texts AS text[])) AND reversal_of_id IS NULL AND journal_entry_id IS NULL "
            "ORDER BY id"
        ), {"first": first_id, "last": first_id + SIBLING_WINDOW, "acc": first["account_id"], "book": first["book_id"],
            "d": first["transaction_date"], "texts": texts}).mappings().all()
        ids = [first_id]
        total = _rappen(first["amount"])
        for cand in candidates:
            if total == amount:
                break
            if cand["id"] in claimed or cand["category_id"] not in allowed:
                break  # nur lückenlos direkt anschliessende Buchungen derselben Zahlung
            ids.append(cand["id"])
            total += _rappen(cand["amount"])
        if total == amount:
            booking[row["id"]] = ids
            claimed |= set(ids)

    # Rückbuchungen: Gegenbuchungen der Buchungen ihrer Zahlung (+ eigene Neuaufteilung ab 2080)
    for row in rows:
        original = row["reversed_payment_id"]
        if original is None:
            continue
        source_ids = booking.get(original)
        if source_ids is None:
            source_ids = conn.execute(text("SELECT booking_ids FROM invoice_payment WHERE id = :id"), {"id": original}).scalar()
        if not source_ids:
            continue
        mirrors = list(conn.execute(text(
            "SELECT id FROM finance_transaction WHERE reversal_of_id = ANY(CAST(:ids AS bigint[])) ORDER BY id"
        ), {"ids": list(source_ids)}).scalars())
        own = [t for t in (row["transaction_ids"] or []) if t not in mirrors]
        ids = mirrors + own
        total = sum(_rappen(a) for a in conn.execute(text(
            "SELECT amount FROM finance_transaction WHERE id = ANY(CAST(:ids AS bigint[]))"), {"ids": ids}).scalars())
        if ids and total == int(row["amount_rappen"]):
            booking[row["id"]] = ids

    for payment_id, ids in booking.items():
        conn.execute(text("UPDATE invoice_payment SET booking_ids = CAST(:ids AS bigint[]) WHERE id = :id AND booking_ids IS NULL"),
                     {"ids": ids, "id": payment_id})


def _relink_entries(conn) -> None:
    """Verweise auf Eröffnungs- und Storno-Buchungen (Bestand bzw. nach Rückbau) über den festen Text herstellen."""
    conn.execute(text(
        "UPDATE invoice i SET opening_entry_id = ("
        "  SELECT e.id FROM ledger_entry e WHERE e.book_id = i.book_id AND e.tenant_id = i.tenant_id AND e.source = 'invoice' "
        "   AND e.description = :prefix || i.number ORDER BY e.id LIMIT 1) "
        "WHERE i.opening_entry_id IS NULL AND i.number IS NOT NULL AND EXISTS ("
        "  SELECT 1 FROM ledger_entry e WHERE e.book_id = i.book_id AND e.tenant_id = i.tenant_id AND e.source = 'invoice' "
        "   AND e.description = :prefix || i.number)"
    ), {"prefix": OPENING_PREFIX})
    # Wiedereröffnung (Rückgängig einer Kassenbuch-Zahlung) als Eröffnung einer Rechnung ohne Ausstellungsbuchung
    conn.execute(text(
        "UPDATE invoice i SET opening_entry_id = ("
        "  SELECT e.id FROM ledger_entry e WHERE e.book_id = i.book_id AND e.tenant_id = i.tenant_id AND e.source = 'invoice' "
        "   AND e.description = :prefix || i.number ORDER BY e.id LIMIT 1) "
        "WHERE i.opening_entry_id IS NULL AND i.ledger_entry_id IS NULL AND i.number IS NOT NULL AND EXISTS ("
        "  SELECT 1 FROM ledger_entry e WHERE e.book_id = i.book_id AND e.tenant_id = i.tenant_id AND e.source = 'invoice' "
        "   AND e.description = :prefix || i.number)"
    ), {"prefix": REOPEN_PREFIX})
    conn.execute(text(
        "UPDATE supplier_invoice i SET opening_entry_id = ("
        "  SELECT e.id FROM ledger_entry e WHERE e.book_id = i.book_id AND e.tenant_id = i.tenant_id AND e.source = 'invoice' "
        "   AND e.description = :prefix || i.number ORDER BY e.id LIMIT 1) "
        "WHERE i.opening_entry_id IS NULL AND i.number IS NOT NULL AND EXISTS ("
        "  SELECT 1 FROM ledger_entry e WHERE e.book_id = i.book_id AND e.tenant_id = i.tenant_id AND e.source = 'invoice' "
        "   AND e.description = :prefix || i.number)"
    ), {"prefix": SUPPLIER_OPENING_PREFIX})
    # Storno: «Gutschrift Rechnung <Nr.>» (Ausstellung gespiegelt) bzw. «Storno Rechnung <Nr.>» (eröffnete Rechnung), die
    # keiner Gutschrift-Zeile gehört, nach der Ausstellung liegt und kein Journal-Storno ist (der trüge reversal_of_entry_id;
    # Security-Review: eine von Hand erfasste und stornierte «Gutschrift Rechnung X» darf nicht verknüpft werden)
    for prefix in (CANCEL_PREFIX, CANCEL_DELTA_PREFIX):
        conn.execute(text(
            "UPDATE invoice i SET cancel_entry_id = ("
            "  SELECT e.id FROM ledger_entry e WHERE e.book_id = i.book_id AND e.tenant_id = i.tenant_id "
            "   AND e.source IN ('reversal', 'invoice') AND e.description = :prefix || i.number "
            "   AND e.reversal_of_entry_id IS NULL AND e.id > COALESCE(i.ledger_entry_id, i.opening_entry_id) "
            "   AND NOT EXISTS (SELECT 1 FROM invoice_payment p WHERE p.ledger_entry_id = e.id) ORDER BY e.id DESC LIMIT 1) "
            "WHERE i.status = 'cancelled' AND i.cancel_entry_id IS NULL AND i.number IS NOT NULL "
            "  AND (i.ledger_entry_id IS NOT NULL OR i.opening_entry_id IS NOT NULL) AND EXISTS ("
            "  SELECT 1 FROM ledger_entry e WHERE e.book_id = i.book_id AND e.tenant_id = i.tenant_id "
            "   AND e.source IN ('reversal', 'invoice') AND e.description = :prefix || i.number "
            "   AND e.reversal_of_entry_id IS NULL AND e.id > COALESCE(i.ledger_entry_id, i.opening_entry_id) "
            "   AND NOT EXISTS (SELECT 1 FROM invoice_payment p WHERE p.ledger_entry_id = e.id))"
        ), {"prefix": prefix})


def upgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(
        "ALTER TABLE public.invoice ADD COLUMN opening_entry_id bigint REFERENCES public.ledger_entry(id) ON DELETE SET NULL, "
        "ADD COLUMN cancel_entry_id bigint REFERENCES public.ledger_entry(id) ON DELETE SET NULL"
    )
    op.execute("ALTER TABLE public.supplier_invoice ADD COLUMN opening_entry_id bigint REFERENCES public.ledger_entry(id)")
    op.execute("ALTER TABLE public.invoice_payment ADD COLUMN booking_ids bigint[]")
    op.execute("CREATE INDEX idx_invoice_payment_booking_ids ON public.invoice_payment USING gin (booking_ids)")
    # Sperrgrund-Abfrage je Buchungsliste (booking_ids && … OR finance_transaction_id IN …): beide Seiten mit Index
    op.execute("CREATE INDEX IF NOT EXISTS idx_invoice_payment_finance_tx ON public.invoice_payment (finance_transaction_id) "
               "WHERE finance_transaction_id IS NOT NULL")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN opening_due boolean NOT NULL DEFAULT false")
    op.execute(INVOICE_GUARD)
    op.execute(SUPPLIER_GUARD)
    op.execute(SPLIT_CHECK)

    conn = op.get_bind()
    _backfill_booking_ids(conn)
    _relink_entries(conn)
    # Erledigt-Markierung für den Einmal-Job: doppische Bücher mit erfassten Rechnungen ohne Ausstellungsbuchung
    conn.execute(text(
        "UPDATE finance_book b SET opening_due = true WHERE b.method = 'double' AND ("
        "  EXISTS (SELECT 1 FROM invoice i WHERE i.book_id = b.id AND i.status NOT IN ('draft', 'cancelled') "
        "          AND i.ledger_entry_id IS NULL AND i.opening_entry_id IS NULL) "
        "  OR EXISTS (SELECT 1 FROM supplier_invoice s WHERE s.book_id = b.id AND s.status NOT IN ('draft', 'cancelled') "
        "          AND s.ledger_entry_id IS NULL AND s.opening_entry_id IS NULL))"
    ))
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(_M2080.PAYMENT_SPLIT_CHECK)
    op.execute(_M2150.GUARD_FN)
    op.execute(INVOICE_GUARD_2060)
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS opening_due")
    op.execute("DROP INDEX IF EXISTS public.idx_invoice_payment_finance_tx")
    op.execute("DROP INDEX IF EXISTS public.idx_invoice_payment_booking_ids")
    op.execute("ALTER TABLE public.invoice_payment DROP COLUMN IF EXISTS booking_ids")
    op.execute("ALTER TABLE public.supplier_invoice DROP COLUMN IF EXISTS opening_entry_id")
    op.execute("ALTER TABLE public.invoice DROP COLUMN IF EXISTS cancel_entry_id, DROP COLUMN IF EXISTS opening_entry_id")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
