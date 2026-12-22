"""Projekt als Kostenstelle (1.19 P3, Migration B Finanzen)

Revision ID: 2040_project_cost_center
Revises: 2030_kassier_reader_rights
Create Date: 2026-12-22

Bau-Prüfung ``release-1.19/projekt-modul-BAU-PRUEFUNG.md`` 2.2 «Migration B (Finanzen)» und 2.3:

* ``finance_transaction.project_id`` (einfache Buchung, Kassenbuch) und ``ledger_line.project_id``
  (Journalzeile, F2) - dritte Kostenstellen-Achse neben ``event_id`` (1150/1710) und ``task_package_id``
  (1890), nach demselben Aufbau: die einfache Buchung trägt das Projekt auf der Transaktion (der Spiegel
  ``hocx_ledger_post_transaction`` lässt ``ledger_line.project_id`` leer), das Journal auf der Zeile. Das
  wirksame Projekt einer Hauptbuch-Zeile ist ``COALESCE(ledger_line.project_id, finance_transaction.project_id)``
  - genau eine Hauptbuch-Zeile je Betrag, keine Doppelzählung. **Eine Zahlenquelle:** die Projektrechnung liest
  nur dieses Feld, nie zusätzlich über den Termin oder das Aufgabenpaket (``project_finance_service``).
* Mandantengleich: ``ledger_line`` über ``FOREIGN KEY (tenant_id, project_id) REFERENCES project (tenant_id, id)``.
  ``finance_transaction`` hat kein eigenes ``tenant_id`` (Mandant über das Konto): einfacher FK auf
  ``project(id)`` plus BEFORE-Trigger ``hocx_finance_tx_project`` (Projekt im Mandanten des Kontos, HX003).
* ``invoice.project_id`` / ``invoice_line.project_id`` (Spalten aus 1990, bisher ohne FK, kein Schreibweg hat sie
  gesetzt): jetzt mandantengleicher FK auf ``project (tenant_id, id)``. Eingefroren nach dem Ausstellen bleibt
  ``invoice.project_id`` über ``hocx_invoice_guard`` (HX006, Stand 1990, unverändert).
* Alle vier Fremdschlüssel **ohne Löschaktion** (NO ACTION, wie ``invoice.partner_id`` in 1990): ein Projekt mit
  Buchungen oder Rechnungen lässt sich nicht löschen, nur abschliessen/abbrechen und archivieren (2.2). Ein
  ``SET NULL`` würde gebuchte Zeilen in abgeschlossenen Jahren und ausgestellte Rechnungen ändern (HX001/HX006).
  NO ACTION statt RESTRICT, damit das Löschen eines ganzen Mandanten (Kaskade über ``tenant_id``) erst am Ende
  der Anweisung geprüft wird.
* Guard ``hocx_finance_tx_guard`` (Stand 1730) wie bei ``event_id``: reine Verknüpfungsänderungen bleiben erlaubt.
  Neu: das **Projekt** einer Buchung ändert sich nie in einem abgeschlossenen Geschäftsjahr (HX001) und nie an
  der einfachen Buchung einer Journalbuchung (HX007; das Journal korrigiert per Storno). Anders als beim Termin
  fällt das Projekt nie per Fremdschlüssel-Aktion weg, darum braucht es diese Lücke nicht.
  ``hocx_ledger_line_guard`` (Stand 1730) sperrt Zeilen in abgeschlossenen Jahren schon vollständig.
* Storno-Invariante in ``hocx_finance_tx_project`` (HX003): ein Storno trägt das Projekt des Originals, und das
  Projekt einer stornierten Buchung ändert sich nicht mehr (sonst lägen +X und −X auf zwei Projekten).
* Invariante «eine Quelle» als Trigger ``hocx_ledger_line_project`` (HX003): ``ledger_line.project_id`` nur an
  Zeilen einer Journal-/Rechnungsbuchung, nie an der Spiegelzeile einer einfachen Buchung (dort steht es auf der
  Transaktion) - sonst gäbe es zwei Werte für denselben Betrag.

Keine Datenänderung: neue Spalten leer, kein Backfill (Qualitätsregel Finanzen 10; der Deploy-Test vergleicht
einen Fingerabdruck über alle Buchungen, Hauptbuch-Zeilen und Rechnungen vorher/nachher). Neue Funktionen sind
nicht für PUBLIC ausführbar (REVOKE EXECUTE, Lehre #561).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "2040_project_cost_center"
down_revision = "2030_kassier_reader_rights"
branch_labels = None
depends_on = None

FUNCTIONS = ("hocx_finance_tx_project()", "hocx_ledger_line_project()")


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv bzw. ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# Stand 1730 (letzte Fassung von hocx_finance_tx_guard; für den Rückbau und als Basis).
TX_GUARD_1730 = _load("1730_finance_book.py").TX_GUARD

_TX_GUARD_MARKER = "BEGIN\n    IF TG_OP = 'UPDATE'\n       AND NEW.amount = OLD.amount"
_TX_GUARD_PROJECT = """BEGIN
    -- 2030: Projekt-Kostenstelle. Sie fällt nie per Fremdschlüssel-Aktion weg (FK ohne SET NULL), jede
    -- Änderung ist also eine bewusste Umbuchung: nie an der einfachen Buchung einer Journalbuchung (nur im
    -- Journal per Storno, HX007) und nie in einem abgeschlossenen Geschäftsjahr (HX001).
    IF TG_OP = 'UPDATE' AND NEW.project_id IS DISTINCT FROM OLD.project_id THEN
        IF OLD.journal_entry_id IS NOT NULL THEN
            RAISE EXCEPTION 'finance_tx_journal_locked' USING ERRCODE = 'HX007';
        END IF;
        IF OLD.book_id IS NOT NULL AND public.hocx_fiscal_year_closed(OLD.book_id, OLD.transaction_date) THEN
            RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
        END IF;
    END IF;
    IF TG_OP = 'UPDATE'
       AND NEW.amount = OLD.amount"""


def _tx_guard_with_project() -> str:
    """1730-Guard + Projekt-Regel vor dem Verknüpfungs-Ausgang; bricht laut ab, falls 1730 driftet."""
    assert TX_GUARD_1730.count(_TX_GUARD_MARKER) == 1, "1730 hocx_finance_tx_guard unerwartet"
    return TX_GUARD_1730.replace(_TX_GUARD_MARKER, _TX_GUARD_PROJECT)


# Projekt einer einfachen Buchung gehört zum Mandanten ihres Kontos (finance_transaction hat kein tenant_id).
# Läuft im Kontext der schreibenden Sitzung (RLS): ein fremdes Projekt ist dort ohnehin unsichtbar.
TX_PROJECT = """
CREATE OR REPLACE FUNCTION public.hocx_finance_tx_project() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    -- Storno trägt das Projekt des Originals (Summe je Projekt gleicht sich aus), und das Projekt einer
    -- stornierten Buchung bleibt fest - sonst lägen +X und −X auf zwei Projekten.
    IF NEW.reversal_of_id IS NOT NULL
       AND NEW.project_id IS DISTINCT FROM (SELECT o.project_id FROM finance_transaction o WHERE o.id = NEW.reversal_of_id) THEN
        RAISE EXCEPTION 'finance_tx_reversal_project' USING ERRCODE = 'HX003';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.project_id IS DISTINCT FROM OLD.project_id
       AND EXISTS (SELECT 1 FROM finance_transaction r WHERE r.reversal_of_id = NEW.id) THEN
        RAISE EXCEPTION 'finance_tx_reversal_project' USING ERRCODE = 'HX003';
    END IF;
    IF NEW.project_id IS NULL THEN
        RETURN NEW;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM project p JOIN finance_account a ON a.tenant_id = p.tenant_id
         WHERE p.id = NEW.project_id AND a.id = NEW.account_id
    ) THEN
        RAISE EXCEPTION 'finance_tx_project_tenant' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Eine Quelle je Betrag: an der Spiegelzeile einer einfachen Buchung steht das Projekt auf der Transaktion.
LINE_PROJECT = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_line_project() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.project_id IS NOT NULL
       AND EXISTS (SELECT 1 FROM ledger_entry e WHERE e.id = NEW.entry_id AND e.finance_transaction_id IS NOT NULL) THEN
        RAISE EXCEPTION 'ledger_line_project_on_simple_booking' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion: ausstehende Ereignisse des
    # verzögerten Soll=Haben-Triggers vor dem ALTER TABLE ausführen (Lehre 1.13.1).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.finance_transaction ADD COLUMN project_id bigint REFERENCES public.project(id)")
    op.execute(
        "CREATE INDEX idx_finance_transaction_project ON public.finance_transaction (project_id, transaction_date) "
        "WHERE project_id IS NOT NULL"
    )
    op.execute("ALTER TABLE public.ledger_line ADD COLUMN project_id bigint")
    op.execute(
        "ALTER TABLE public.ledger_line ADD CONSTRAINT fk_ledger_line_project FOREIGN KEY (tenant_id, project_id) "
        "REFERENCES public.project (tenant_id, id)"
    )
    op.execute("CREATE INDEX idx_ledger_line_project ON public.ledger_line (project_id) WHERE project_id IS NOT NULL")
    op.execute(
        "ALTER TABLE public.invoice ADD CONSTRAINT fk_invoice_project FOREIGN KEY (tenant_id, project_id) "
        "REFERENCES public.project (tenant_id, id)"
    )
    op.execute(
        "ALTER TABLE public.invoice_line ADD CONSTRAINT fk_invoice_line_project FOREIGN KEY (tenant_id, project_id) "
        "REFERENCES public.project (tenant_id, id)"
    )
    op.execute(_tx_guard_with_project())
    op.execute(TX_PROJECT)
    op.execute(
        "CREATE TRIGGER trg_finance_tx_project BEFORE INSERT OR UPDATE OF project_id, account_id, reversal_of_id "
        "ON public.finance_transaction FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_tx_project()"
    )
    op.execute(LINE_PROJECT)
    op.execute(
        "CREATE TRIGGER trg_ledger_line_project BEFORE INSERT OR UPDATE OF project_id, entry_id "
        "ON public.ledger_line FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_line_project()"
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")  # sql-ok: feste Funktionsnamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_line_project ON public.ledger_line")
    op.execute("DROP TRIGGER IF EXISTS trg_finance_tx_project ON public.finance_transaction")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS public.{signature}")  # sql-ok: feste Funktionsnamen
    op.execute(TX_GUARD_1730)
    op.execute("ALTER TABLE public.invoice_line DROP CONSTRAINT IF EXISTS fk_invoice_line_project")
    op.execute("ALTER TABLE public.invoice DROP CONSTRAINT IF EXISTS fk_invoice_project")
    op.execute("DROP INDEX IF EXISTS public.idx_ledger_line_project")
    op.execute("ALTER TABLE public.ledger_line DROP CONSTRAINT IF EXISTS fk_ledger_line_project")
    op.execute("ALTER TABLE public.ledger_line DROP COLUMN IF EXISTS project_id")
    op.execute("DROP INDEX IF EXISTS public.idx_finance_transaction_project")
    op.execute("ALTER TABLE public.finance_transaction DROP COLUMN IF EXISTS project_id")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
