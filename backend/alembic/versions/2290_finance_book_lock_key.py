"""Buch-Sperren ohne int4-Überlauf (1.19 Finanz-Reste C5, FB-Rest «book_id-Lock-Cast int4»)

Revision ID: 2290_finance_book_lock_key
Revises: 2280_assistant_finance_month
Create Date: 2026-12-26

``finance_book.id`` ist ``bigint``, die zweite Hälfte eines zweiteiligen Advisory-Locks aber ``integer``. Die Funktionen
aus 1730/2260 casten ``book_id::integer`` - ab einer Buch-ID über 2'147'483'647 bräche jede Buchung mit «integer out of
range» ab (latent; heute weit darunter). Neu bildet ``hocx_lock_key(bigint)`` den Schlüssel als ``id % 2147483647``:
für alle heutigen IDs identisch mit dem bisherigen Wert (kein Wechsel der Sperren während des Deploys), darüber ohne
Überlauf (ein seltener gemeinsamer Schlüssel zweier Bücher serialisiert nur, nie falsch). Python nimmt denselben
Schlüssel (``fiscal_year_service.lock_key``).

Neu definiert (aus der jeweils letzten Fassung, nur die Casts ersetzt): ``hocx_fiscal_year_closed`` (1730),
``hocx_ledger_account_guard`` (1730), ``hocx_ledger_entry_number`` (1730), ``hocx_vat_settled_guard`` (2260). Keine
Datenänderung.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2290_finance_book_lock_key"
down_revision = "2280_assistant_finance_month"
branch_labels = None
depends_on = None

LOCK_KEY = """
CREATE OR REPLACE FUNCTION public.hocx_lock_key(p_id bigint) RETURNS integer
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = public
AS $$ SELECT (p_id % 2147483647)::integer $$
"""


def _load(filename: str):
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _originals() -> list[tuple[str, str, str]]:
    """(Fassung bisher, Cast, Ersatz) je Funktion; bricht laut ab, falls eine Vorlage driftet."""
    m1730 = _load("1730_finance_book.py")
    m2260 = _load("2260_supplier_invoice_vat_date.py")
    return [
        (m1730.FISCAL_YEAR_CLOSED.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1), "p_book::integer", "public.hocx_lock_key(p_book)"),
        (m1730.ACCOUNT_GUARD, "NEW.book_id::integer", "public.hocx_lock_key(NEW.book_id)"),
        (m1730.ENTRY_NUMBER, "NEW.book_id::integer", "public.hocx_lock_key(NEW.book_id)"),
        (m2260._GUARD, "v_book::integer", "public.hocx_lock_key(v_book)"),
    ]


def upgrade() -> None:
    op.execute(LOCK_KEY)
    op.execute("REVOKE EXECUTE ON FUNCTION public.hocx_lock_key(bigint) FROM PUBLIC")
    op.execute("DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_app') THEN "
               "GRANT EXECUTE ON FUNCTION public.hocx_lock_key(bigint) TO hocx_app; END IF; END $$")
    for original, cast, replacement in _originals():
        assert original.count(cast) == 1, f"Vorlage unerwartet: {cast}"
        op.execute(original.replace(cast, replacement))


def downgrade() -> None:
    for original, _cast, _replacement in _originals():
        op.execute(original)
    op.execute("DROP FUNCTION IF EXISTS public.hocx_lock_key(bigint)")
