"""F-Härtung: Geldkonto bleibt fest in seinem Buch (``finance_account.book_id`` unveränderlich).

Hintergrund (``release-1.18/finanzen-BAU-PRUEFUNG.md``, Qualitätsregel Finanzen 2 «Invarianten als
Constraints UND Tests»): Seit 1730 trägt ``finance_account`` ein ``book_id`` und hängt am generischen
``hocx_finance_book_tenant_guard``. Dieser prüft nur, dass das NEUE ``book_id`` zum selben Mandanten
gehört - er verbietet NICHT, ein Geldkonto auf ein anderes Buch **desselben** Mandanten umzuhängen.
Ein solcher Buchwechsel würde ``ledger_account``/``finance_transaction`` und den Spiegel ``ledger_entry``
desynchronisieren (``uq_ledger_account_finance_account`` ist global: ein Geldkonto liegt in genau einem
Buch). Analog zum Kontenplan-Wächter (``hocx_ledger_account_guard`` sperrt ``book_id``-Wechsel mit HX003)
wird ``finance_account.book_id`` nach dem Anlegen fest.

Umgesetzt mit einem dedizierten BEFORE-UPDATE-Guard NUR auf ``finance_account`` (der generische
``hocx_finance_book_tenant_guard`` bleibt unverändert, damit legitime ``book_id``-Vorgänge auf anderen
Tabellen - z. B. ``fiscal_year``/``ledger_entry_template`` - nicht brechen). INSERT und das Umhängen zur
Laufzeit anderer Spalten bleiben erlaubt; nur das Ändern von ``book_id`` bricht mit HX003 ab.

Zusätzlich (Gürtel-und-Hosenträger, Defense-in-depth): der Spiegel ``hocx_ledger_post_transaction``
frischt im ``ON CONFLICT (finance_transaction_id) DO UPDATE`` künftig auch ``book_id`` und ``tenant_id``
aus den berechneten Werten auf (vorher nur ``entry_date``/``description``/``source``). Nach dieser
Migration ist das unkritisch (``book_id`` einer Buchung kann nicht mehr wandern), stellt den Spiegel aber
auch bei künftigen Änderungen konsistent. Der ``hocx_ledger_entry_guard`` prüft lediglich, dass
``book_id`` zum Mandanten gehört und das Jahr offen ist - das neue SET verletzt ihn nicht.

Keine Datenänderung an Bestandszeilen (nur Funktionen/Trigger, idempotent per ``CREATE OR REPLACE``).

Revision ID: 1830_finance_account_book_fixed
Revises: 1820_hitobito_person_fields
Create Date: 2026-12-18
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "1830_finance_account_book_fixed"
down_revision = "1820_hitobito_person_fields"
branch_labels = None
depends_on = None


def _finance_book_module():
    """Migration 1730 als Modul laden (lief in der Kette, ändert sich nicht mehr) - liefert den
    Original-Text von ``hocx_ledger_post_transaction`` für up()-Patch und down()-Rückbau."""
    path = Path(__file__).with_name("1730_finance_book.py")
    spec = importlib.util.spec_from_file_location("hocx_migration_1730_finance_book", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# Geldkonto bleibt fest in seinem Buch: ``book_id`` nach dem Anlegen unveränderlich (HX003).
ACCOUNT_BOOK_IMMUTABLE = """
CREATE OR REPLACE FUNCTION public.hocx_finance_account_book_immutable() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.book_id IS DISTINCT FROM OLD.book_id THEN
        RAISE EXCEPTION 'finance_account_book_locked' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Marker in 1730.POST_TRANSACTION, der das ON-CONFLICT-SET um book_id/tenant_id erweitert (Fix 3).
_ON_CONFLICT_OLD = (
    "SET entry_date = EXCLUDED.entry_date, description = EXCLUDED.description, source = EXCLUDED.source"
)
_ON_CONFLICT_NEW = _ON_CONFLICT_OLD + ", book_id = EXCLUDED.book_id, tenant_id = EXCLUDED.tenant_id"


def _post_transaction_with_book_tenant() -> str:
    """1730-Spiegel + book_id/tenant_id im ON-CONFLICT-SET; bricht laut ab, falls 1730 driftet."""
    base = _finance_book_module().POST_TRANSACTION
    assert base.count(_ON_CONFLICT_OLD) == 1, "1730 hocx_ledger_post_transaction ON CONFLICT unerwartet"
    return base.replace(_ON_CONFLICT_OLD, _ON_CONFLICT_NEW)


def upgrade() -> None:
    # Fix 1: finance_account.book_id unveränderlich (dedizierter Guard, nur diese Tabelle).
    op.execute(ACCOUNT_BOOK_IMMUTABLE)
    op.execute(
        "CREATE TRIGGER trg_finance_account_book_immutable BEFORE UPDATE OF book_id "
        "ON public.finance_account FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_account_book_immutable()"
    )
    # Fix 3: Spiegel frischt im ON CONFLICT auch book_id/tenant_id auf (Defense-in-depth).
    op.execute(_post_transaction_with_book_tenant())


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_finance_account_book_immutable ON public.finance_account")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_account_book_immutable()")
    # Spiegel auf den Stand von 1730 zurücksetzen (ohne book_id/tenant_id im ON CONFLICT).
    op.execute(_finance_book_module().POST_TRANSACTION)
