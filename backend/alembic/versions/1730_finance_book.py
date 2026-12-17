"""Buchhaltung FB: mehrere Finanzbücher je Organisation (``finance_book`` + ``book_id``), hocX 1.18.

Fundament für mehrere unabhängige Bücher/Kassen je Verein (Entscheid 16.12.2026, Konzept
``2026-12-16-mehrere-buecher-kassen-KONZEPT.md``, Bau-Prüfung ``finanzen-buecher-BAU-PRUEFUNG.md``).
Diese Migration zieht die **Buch-Dimension** in das bestehende Finanzmodell ein und schreibt alle
Trigger/Sperren/Eindeutigkeiten **an einer Stelle** von «je Mandant» auf «je Buch» um (holt damit
F1/1700 und F2/1710 gemeinsam ein). Spätere Pakete (F3-Konsolidierung, Innentransfer, F4-F6) bauen
darauf buch-fähig auf — sie sind **nicht** Teil dieser Migration.

Neu:

- Tabelle ``finance_book`` (``method`` cashbook|double, ``chart``, ``currency``, ``is_default``,
  ``cycle_config_id``) mit ``tenant_id`` NOT NULL und RLS ``tenant_isolation`` (das Buch ist ein
  fachlicher Filter, **keine** zweite Sicherheitsgrenze). Genau ein Standard-Buch je Verein
  (Teilindex ``uq_finance_book_default``); der Guard ``hocx_finance_book_guard`` schützt das
  Standard-Buch und Bücher mit abgeschlossenen Jahren. Connector/Assistent/Abgabebox/Foto-Dienst
  bekommen keine Rechte (Regel ``no-claude-in-prod``).
- Spalte ``book_id`` (NOT NULL, FK ``finance_book``) auf ``finance_account``, ``ledger_account``,
  ``ledger_entry``, ``fiscal_year`` und ``ledger_entry_template`` sowie **denormalisiert** auf
  ``finance_transaction`` (hat kein eigenes ``tenant_id``) und ``ledger_line`` (wie ``tenant_id``).
  ``finance_receipt`` bekommt **kein** ``book_id`` (über ``transaction_id``/``ledger_entry_id``
  abgeleitet).

Umbau je Buch (vorher je Mandant):

- Spiegel ``hocx_ledger_post_transaction`` bucht je Buch; das Gegenkonto muss im **selben Buch** liegen
  (HX002 = «Gegenkonto in anderem Buch»). Eine buchübergreifende Umbuchung ist zwei verknüpfte
  Buchungen (spätere Pakete), nie ein Eintrag über zwei Bücher.
- Kontenplan-Wächter ``hocx_ledger_account_guard``: Advisory-Lock je **Buch** (zwei Bücher desselben
  Mandanten serialisieren sich nicht), Eltern-Gleichheit zusätzlich über ``book_id``.
- Jahressperre ``hocx_fiscal_year_closed(p_book, p_date)`` + die Aufrufer in den Schutz-Triggern von
  ``finance_transaction``/``ledger_entry``/``ledger_line`` leiten künftig ``book_id`` ab
  (denormalisiert, kein Join). Geschäftsjahre sind je Buch (eigener Abschlusszyklus).
- Schnappschuss ``hocx_fiscal_year_snapshot`` joined über ``book_id``; eingefrorene Schnappschüsse
  bleiben unberührt.
- Eindeutigkeiten je Buch: ``uq_ledger_account_number`` (book_id, number), ``uq_ledger_account_template``
  (book_id, template_key), ``uq_fiscal_year_start`` (book_id, start_date).
  ``uq_ledger_account_finance_account`` bleibt global (ein Geldkonto liegt in genau einem Buch).
- Buchungsnummer ``hocx_ledger_entry_number`` läuft je Buch (Lock + Bündel je ``book_id``).
- Helfer ``hocx_ledger_ensure_chart(p_book)`` und ``hocx_ledger_money_account(p_finance_account, p_book)``.
- ``finance_transaction.book_id`` füllt bei fehlender Angabe ein BEFORE-Trigger aus dem Konto
  (``hocx_finance_tx_book``); Buch muss gleich dem Buch des Kontos sein (HX003). ``ledger_line.book_id``
  wird analog aus der Buchung gefüllt/geprüft.

Backfill (automatisch beim Update, kein Knopf — Regel ``no-cleanup-buttons``; idempotent): je Verein mit
Finanzdaten genau ein Standard-Buch «Hauptbuch» (``method`` aus ``tenant_finance_settings.accounting_enabled``,
``chart`` aus ``accounting_chart``, ``currency`` aus ``tenant.finance_currency``); alle Bestandszeilen
erhalten dieses Buch. Vor dem ``ALTER`` werden ausstehende Ereignisse des verzögerten Soll=Haben-Triggers
ausgeführt (``SET CONSTRAINTS ALL IMMEDIATE``, Lehre 1.13.1). Nachweis Saldo je Geldkonto vorher = nachher,
sonst Abbruch des ganzen Deploys. Je Verein ein Audit-Eintrag ``finance.default_book_created``.

``tenant_finance_settings`` bleibt vorerst bestehen (Feature-Gate der Buchhaltung + Rückwärtskompat);
die Wahrheit über Methode/Kontenrahmen wandert ins Buch. Das vollständige Zusammenführen/Entfernen
bleibt einem späteren Paket überlassen (offene Klärung Nr. 8 der Bau-Prüfung).

Revision ID: 1730_finance_book
Revises: 1720_assistant_data_finance
Create Date: 2026-12-17
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op

revision = "1730_finance_book"
down_revision = "1720_assistant_data_finance"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Advisory-Lock-Namensräume (core/lock_ids.py); hier als Literal (wie in 0860/1700/1710). Der zweite
# Schlüssel ist ab dieser Migration die Buch-ID statt der Mandanten-ID.
LEDGER_CHART_LOCK = 909101700         # LEDGER_CHART_LOCK_NAMESPACE
LEDGER_ENTRY_NUMBER_LOCK = 909101710  # LEDGER_ENTRY_NUMBER_LOCK_NAMESPACE
FISCAL_YEAR_LOCK = 909100074          # FISCAL_YEAR_LOCK_NAMESPACE

# Tabellen mit eigenem tenant_id, die book_id direkt aus dem Standard-Buch bekommen.
_TENANT_BOOK_TABLES = ("finance_account", "ledger_account", "ledger_entry", "fiscal_year", "ledger_entry_template")

# Kontenrahmen-Vorlage «Organisation (minimal)» — feste Kopie wie 0860 (dort je Mandant, hier je Buch).
MINIMAL_CHART = (
    ("member_fees", "income", "410", 10, False),
    ("donations", "income", "420", 20, False),
    ("events_income", "income", "430", 30, False),
    ("fines", "income", "440", 40, True),
    ("other_income", "income", "490", 90, True),
    ("material", "expense", "310", 110, False),
    ("events_expense", "expense", "320", 120, False),
    ("admin_expense", "expense", "330", 130, False),
    ("bank_fees", "expense", "340", 140, False),
    ("other_expense", "expense", "390", 190, True),
    ("transfer", "clearing", "590", 290, True),
)


def _chart_values() -> str:
    def lit(value: str) -> str:
        assert all(ch.isalnum() or ch == "_" for ch in value), value
        return "'" + value + "'"

    return ", ".join(
        f"(v_tenant, p_book, {lit(kind)}, {lit(number)}, {lit(key)}, {sort}, {'true' if system else 'false'})"
        for key, kind, number, sort, system in MINIMAL_CHART
    )


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv, ändern sich nicht mehr) — fürs downgrade."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# ─────────────────────────────────────────────────────────────────────────────
# Buch-aware Funktionen (upgrade)
# ─────────────────────────────────────────────────────────────────────────────

# Standard-Buch je Verein lazy anlegen (Muster hocx_ledger_ensure_chart): genau ein is_default-Buch.
ENSURE_DEFAULT_BOOK = """
CREATE FUNCTION public.hocx_finance_ensure_default_book(p_tenant bigint) RETURNS bigint
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_book bigint;
    v_enabled boolean;
    v_chart text;
    v_currency text;
BEGIN
    SELECT id INTO v_book FROM finance_book WHERE tenant_id = p_tenant AND is_default LIMIT 1;
    IF v_book IS NOT NULL THEN
        RETURN v_book;
    END IF;
    SELECT accounting_enabled, accounting_chart INTO v_enabled, v_chart
      FROM tenant_finance_settings WHERE tenant_id = p_tenant;
    SELECT finance_currency INTO v_currency FROM tenant WHERE id = p_tenant;
    INSERT INTO finance_book (tenant_id, name, method, chart, currency, is_default)
    VALUES (
        p_tenant, 'Hauptbuch',
        CASE WHEN v_enabled THEN 'double' ELSE 'cashbook' END,
        CASE WHEN v_enabled THEN COALESCE(v_chart, 'verein') ELSE v_chart END,
        COALESCE(v_currency, 'CHF'), true
    )
    ON CONFLICT (tenant_id) WHERE is_default DO NOTHING
    RETURNING id INTO v_book;
    IF v_book IS NULL THEN
        SELECT id INTO v_book FROM finance_book WHERE tenant_id = p_tenant AND is_default LIMIT 1;
    END IF;
    RETURN v_book;
END
$$
"""

# Buch gehört zum Mandanten der Zeile (HX003). Für finance_account, ledger_account, ledger_entry,
# fiscal_year, ledger_entry_template (alle mit eigenem tenant_id).
BOOK_TENANT_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_book_tenant_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_book_tenant bigint;
BEGIN
    SELECT tenant_id INTO v_book_tenant FROM finance_book WHERE id = NEW.book_id;
    IF v_book_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'finance_book_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Standard-Buch und Bücher mit abgeschlossenen Jahren schützen; Methode nicht nach unten drehen.
BOOK_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_book_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        -- Mandant wird gerade gelöscht (Kaskade): erlaubt.
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;
        END IF;
        IF OLD.is_default THEN
            RAISE EXCEPTION 'finance_book_default_locked' USING ERRCODE = 'HX006';
        END IF;
        IF EXISTS (SELECT 1 FROM fiscal_year WHERE book_id = OLD.id AND status = 'closed') THEN
            RAISE EXCEPTION 'finance_book_has_closed_years' USING ERRCODE = 'HX006';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
            RAISE EXCEPTION 'finance_book_tenant_mismatch' USING ERRCODE = 'HX003';
        END IF;
        -- Standard nicht wegschaltbar, solange es das einzige (nicht archivierte) Buch ist.
        IF OLD.is_default AND NOT NEW.is_default
           AND NOT EXISTS (
               SELECT 1 FROM finance_book WHERE tenant_id = OLD.tenant_id AND id <> OLD.id AND NOT is_archived
           ) THEN
            RAISE EXCEPTION 'finance_book_default_required' USING ERRCODE = 'HX006';
        END IF;
        -- Standard-Buch nie archivieren (es muss ein aktives Standard-Buch geben).
        IF NEW.is_default AND NEW.is_archived THEN
            RAISE EXCEPTION 'finance_book_default_archived' USING ERRCODE = 'HX006';
        END IF;
        -- Methode nicht von doppelt auf einfach zurückdrehen, solange Journalsätze oder Bilanzkonten
        -- mit Zeilen bestehen (sonst gingen Buchungen verloren).
        IF OLD.method = 'double' AND NEW.method = 'cashbook'
           AND (EXISTS (SELECT 1 FROM ledger_entry WHERE book_id = OLD.id AND source = 'journal')
                OR EXISTS (
                    SELECT 1 FROM ledger_line l JOIN ledger_account a ON a.id = l.ledger_account_id
                     WHERE l.book_id = OLD.id AND a.finance_account_id IS NULL
                       AND a.kind IN ('asset', 'liability', 'equity')
                )) THEN
            RAISE EXCEPTION 'finance_book_method_locked' USING ERRCODE = 'HX006';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

ENSURE_CHART = f"""
CREATE FUNCTION public.hocx_ledger_ensure_chart(p_book bigint) RETURNS void
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
BEGIN
    SELECT tenant_id INTO v_tenant FROM finance_book WHERE id = p_book;
    IF v_tenant IS NULL THEN
        RETURN;
    END IF;
    IF EXISTS (SELECT 1 FROM ledger_account WHERE book_id = p_book AND template_key = 'other_expense') THEN
        RETURN;
    END IF;
    INSERT INTO ledger_account (tenant_id, book_id, kind, number, template_key, sort_index, is_system)
    VALUES {_chart_values()}
    ON CONFLICT (book_id, template_key) WHERE template_key IS NOT NULL DO NOTHING;
END
$$
"""

MONEY_ACCOUNT = """
CREATE FUNCTION public.hocx_ledger_money_account(p_finance_account bigint, p_book bigint) RETURNS bigint
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_id bigint;
    v_tenant bigint;
BEGIN
    SELECT id INTO v_id FROM ledger_account WHERE finance_account_id = p_finance_account;
    IF v_id IS NULL THEN
        SELECT tenant_id INTO v_tenant FROM finance_book WHERE id = p_book;
        INSERT INTO ledger_account (tenant_id, book_id, kind, finance_account_id, number, sort_index)
        VALUES (v_tenant, p_book, 'asset', p_finance_account, NULL, 0)
        ON CONFLICT (finance_account_id) DO NOTHING
        RETURNING id INTO v_id;
        IF v_id IS NULL THEN
            SELECT id INTO v_id FROM ledger_account WHERE finance_account_id = p_finance_account;
        END IF;
    END IF;
    RETURN v_id;
END
$$
"""

FISCAL_YEAR_CLOSED = f"""
CREATE FUNCTION public.hocx_fiscal_year_closed(p_book bigint, p_date date) RETURNS boolean
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_closed_until date;
BEGIN
    -- Geteilte Sperre je Buch (fiscal_year_service nimmt sie exklusiv je Buch); Abschlüsse laufen
    -- lückenlos von alt nach neu, auch Daten vor dem ersten Jahr (Rückdatieren).
    PERFORM pg_advisory_xact_lock_shared({FISCAL_YEAR_LOCK}, p_book::integer);
    SELECT max(end_date) INTO v_closed_until FROM fiscal_year
     WHERE book_id = p_book AND status = 'closed';
    RETURN v_closed_until IS NOT NULL AND p_date <= v_closed_until;
END
$$
"""

# Spiegel je Buch (Stand 1700 + Buch-Dimension).
POST_TRANSACTION = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_post_transaction(p_tx bigint) RETURNS bigint
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tx finance_transaction%ROWTYPE;
    v_tenant bigint;
    v_book bigint;
    v_currency text;
    v_money bigint;
    v_counter bigint;
    v_rappen bigint;
    v_entry bigint;
    v_cat_tenant bigint;
    v_cat_book bigint;
    v_cat_kind text;
    v_cat_money bigint;
    v_cat_group boolean;
BEGIN
    SELECT * INTO v_tx FROM finance_transaction WHERE id = p_tx;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT tenant_id, currency_label, book_id INTO v_tenant, v_currency, v_book
      FROM finance_account WHERE id = v_tx.account_id;
    IF v_tenant IS NULL THEN
        RETURN NULL;
    END IF;
    -- Buch der Buchung ist das Buch des Kontos (denormalisiert, vom Trigger gefüllt/geprüft).
    v_book := COALESCE(v_tx.book_id, v_book);
    PERFORM public.hocx_ledger_ensure_chart(v_book);
    v_money := public.hocx_ledger_money_account(v_tx.account_id, v_book);
    v_rappen := round(v_tx.amount * 100)::bigint;
    IF v_tx.category_id IS NOT NULL THEN
        SELECT tenant_id, book_id, kind, finance_account_id, is_group
          INTO v_cat_tenant, v_cat_book, v_cat_kind, v_cat_money, v_cat_group
          FROM ledger_account WHERE id = v_tx.category_id;
        -- Gegenkonto: gleiches Buch (HX002 = Gegenkonto in anderem Buch), auch Bilanzkonten
        -- (Debitoren, Kreditoren, Darlehen, Eigenkapital), nie ein Geldkonto, nie eine Gruppe.
        IF v_cat_book IS DISTINCT FROM v_book
           OR v_cat_tenant IS DISTINCT FROM v_tenant
           OR v_cat_group IS NOT FALSE
           OR v_cat_money IS NOT NULL
           OR v_cat_kind NOT IN ('income', 'expense', 'clearing', 'asset', 'liability', 'equity') THEN
            RAISE EXCEPTION 'ledger_category_invalid' USING ERRCODE = 'HX002';
        END IF;
        v_counter := v_tx.category_id;
    ELSE
        -- Storno ohne Kategorie spiegelt das Gegenkonto des Originals (F1-Review H1).
        IF v_tx.reversal_of_id IS NOT NULL THEN
            SELECT l.ledger_account_id INTO v_counter
              FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id
             WHERE e.finance_transaction_id = v_tx.reversal_of_id AND l.ledger_account_id <> v_money
             ORDER BY l.id LIMIT 1;
        END IF;
        IF v_counter IS NULL THEN
            SELECT id INTO v_counter FROM ledger_account
             WHERE book_id = v_book
               AND template_key = CASE WHEN v_rappen >= 0 THEN 'other_income' ELSE 'other_expense' END;
        END IF;
    END IF;
    INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source, finance_transaction_id)
    VALUES (
        v_tenant, v_book, v_tx.transaction_date, v_tx.description,
        CASE WHEN v_tx.reversal_of_id IS NULL THEN 'simple' ELSE 'reversal' END, v_tx.id
    )
    ON CONFLICT (finance_transaction_id) DO UPDATE
       SET entry_date = EXCLUDED.entry_date, description = EXCLUDED.description, source = EXCLUDED.source
    RETURNING id INTO v_entry;
    DELETE FROM ledger_line WHERE entry_id = v_entry;
    IF v_rappen > 0 THEN
        INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency)
        VALUES (v_tenant, v_book, v_entry, v_money, v_rappen, 0, v_currency),
               (v_tenant, v_book, v_entry, v_counter, 0, v_rappen, v_currency);
    ELSIF v_rappen < 0 THEN
        INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency)
        VALUES (v_tenant, v_book, v_entry, v_counter, -v_rappen, 0, v_currency),
               (v_tenant, v_book, v_entry, v_money, 0, -v_rappen, v_currency);
    END IF;
    RETURN v_entry;
END
$$
"""

# Buch der einfachen Buchung aus dem Konto füllen/prüfen (BEFORE INSERT/UPDATE, vor dem Jahres-Guard).
TX_BOOK = """
CREATE OR REPLACE FUNCTION public.hocx_finance_tx_book() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_book bigint;
BEGIN
    SELECT book_id INTO v_book FROM finance_account WHERE id = NEW.account_id;
    IF v_book IS NULL THEN
        -- Konto fehlt (Kaskade) oder noch ohne Buch: nichts erzwingen.
        RETURN NEW;
    END IF;
    IF NEW.book_id IS NULL THEN
        NEW.book_id := v_book;
    ELSIF NEW.book_id IS DISTINCT FROM v_book THEN
        RAISE EXCEPTION 'finance_tx_book_mismatch' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Schutz-Trigger finance_transaction (Stand 1710 + Jahressperre je Buch).
TX_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_tx_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_book bigint;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.amount = OLD.amount
       AND NEW.transaction_date = OLD.transaction_date
       AND NEW.account_id = OLD.account_id
       AND NEW.description = OLD.description
       AND NEW.category_id IS NOT DISTINCT FROM OLD.category_id
       AND NEW.reversal_of_id IS NOT DISTINCT FROM OLD.reversal_of_id
       AND NEW.reversal_reason IS NOT DISTINCT FROM OLD.reversal_reason THEN
        -- Nur Verknüpfungen (protocol_id/event_id, book_id-Backfill): erlaubt, auch für
        -- Journal-Buchungen (ein gelöschter Termin setzt event_id NULL).
        RETURN NEW;
    END IF;
    -- Eine einfache Buchung einer Journalbuchung lässt sich nicht direkt im Kassenbuch ändern (HX007).
    IF TG_OP = 'UPDATE' AND OLD.journal_entry_id IS NOT NULL THEN
        RAISE EXCEPTION 'finance_tx_journal_locked' USING ERRCODE = 'HX007';
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        v_book := OLD.book_id;
        IF v_book IS NOT NULL AND public.hocx_fiscal_year_closed(v_book, OLD.transaction_date) THEN
            RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    v_book := NEW.book_id;
    IF v_book IS NOT NULL AND public.hocx_fiscal_year_closed(v_book, NEW.transaction_date) THEN
        RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
    END IF;
    RETURN NEW;
END
$$
"""

# Schutz-Trigger ledger_entry (Stand 0860 + Jahressperre je Buch + Buch-Mandant-Prüfung).
ENTRY_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_entry_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        IF TG_OP = 'DELETE' AND NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;
        END IF;
        IF public.hocx_fiscal_year_closed(OLD.book_id, OLD.entry_date) THEN
            RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM finance_book WHERE id = NEW.book_id AND tenant_id = NEW.tenant_id) THEN
        RAISE EXCEPTION 'ledger_entry_book_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF public.hocx_fiscal_year_closed(NEW.book_id, NEW.entry_date) THEN
        RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
    END IF;
    RETURN NEW;
END
$$
"""

# Schutz-Trigger ledger_line (Stand 0880 + Jahressperre je Buch + Buch = Buch der Buchung).
LINE_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_line_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
    v_book bigint;
    v_date date;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.tenant_id = OLD.tenant_id
       AND NEW.book_id = OLD.book_id
       AND NEW.entry_id = OLD.entry_id
       AND NEW.ledger_account_id = OLD.ledger_account_id
       AND NEW.debit_rappen = OLD.debit_rappen
       AND NEW.credit_rappen = OLD.credit_rappen
       AND NEW.id = OLD.id
       AND NEW.currency IS DISTINCT FROM OLD.currency
       AND pg_trigger_depth() > 1
       AND NEW.currency = (
           SELECT fa.currency_label FROM ledger_entry e
             JOIN finance_transaction t ON t.id = e.finance_transaction_id
             JOIN finance_account fa ON fa.id = t.account_id
            WHERE e.id = NEW.entry_id
       ) THEN
        -- Nur die Währungsbezeichnung nachziehen (0880): auch in abgeschlossenen Jahren erlaubt.
        RETURN NEW;
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT tenant_id, book_id, entry_date INTO v_tenant, v_book, v_date FROM ledger_entry WHERE id = OLD.entry_id;
        -- Buchung bzw. Mandant gerade gelöscht (Kaskade): erlaubt.
        IF v_book IS NOT NULL AND public.hocx_fiscal_year_closed(v_book, v_date) THEN
            RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    SELECT tenant_id, book_id, entry_date INTO v_tenant, v_book, v_date FROM ledger_entry WHERE id = NEW.entry_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id OR v_book IS DISTINCT FROM NEW.book_id THEN
        RAISE EXCEPTION 'ledger_line_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM ledger_account WHERE id = NEW.ledger_account_id AND book_id = NEW.book_id) THEN
        RAISE EXCEPTION 'ledger_line_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF public.hocx_fiscal_year_closed(v_book, v_date) THEN
        RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
    END IF;
    RETURN NEW;
END
$$
"""

# Kontenplan-Wächter (Stand 1700 + Lock/Eltern je Buch).
ACCOUNT_GUARD = f"""
CREATE OR REPLACE FUNCTION public.hocx_ledger_account_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_parent_tenant bigint;
    v_parent_book bigint;
    v_parent_group boolean;
    v_parent_kind text;
    v_cursor bigint;
    v_above integer := 0;
    v_below integer := 0;
BEGIN
    -- Kontenplan-Änderungen je BUCH nacheinander (zwei Bücher desselben Mandanten serialisieren sich
    -- nicht; Namensraum LEDGER_CHART_LOCK_NAMESPACE in app/core/lock_ids.py).
    IF TG_OP = 'INSERT' OR NEW.parent_id IS DISTINCT FROM OLD.parent_id OR NEW.is_group IS DISTINCT FROM OLD.is_group THEN
        PERFORM pg_advisory_xact_lock({LEDGER_CHART_LOCK}, NEW.book_id::integer);
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION 'ledger_account_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.book_id IS DISTINCT FROM OLD.book_id THEN
        RAISE EXCEPTION 'ledger_account_book_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM finance_book WHERE id = NEW.book_id AND tenant_id = NEW.tenant_id) THEN
        RAISE EXCEPTION 'ledger_account_book_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF TG_OP = 'UPDATE'
       AND (NEW.kind IS DISTINCT FROM OLD.kind OR NEW.finance_account_id IS DISTINCT FROM OLD.finance_account_id)
       AND (EXISTS (SELECT 1 FROM ledger_line WHERE ledger_account_id = OLD.id)
            OR EXISTS (SELECT 1 FROM finance_transaction WHERE category_id = OLD.id)) THEN
        RAISE EXCEPTION 'ledger_account_in_use' USING ERRCODE = 'HX005';
    END IF;
    IF NEW.number IS NOT NULL AND (TG_OP = 'INSERT' OR NEW.number IS DISTINCT FROM OLD.number)
       AND NEW.number !~ '^[0-9]{{1,6}}([.][0-9]{{1,2}})?$' THEN
        RAISE EXCEPTION 'ledger_account_number_format' USING ERRCODE = 'HX005';
    END IF;
    IF NEW.is_group AND (TG_OP = 'INSERT' OR NOT OLD.is_group) THEN
        IF EXISTS (SELECT 1 FROM ledger_line WHERE ledger_account_id = NEW.id)
           OR EXISTS (SELECT 1 FROM finance_transaction WHERE category_id = NEW.id) THEN
            RAISE EXCEPTION 'ledger_group_has_bookings' USING ERRCODE = 'HX005';
        END IF;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.is_group AND NOT NEW.is_group
       AND EXISTS (SELECT 1 FROM ledger_account WHERE parent_id = NEW.id) THEN
        RAISE EXCEPTION 'ledger_group_has_children' USING ERRCODE = 'HX005';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.kind IS DISTINCT FROM OLD.kind
       AND EXISTS (SELECT 1 FROM ledger_account WHERE parent_id = NEW.id) THEN
        RAISE EXCEPTION 'ledger_group_kind_mismatch' USING ERRCODE = 'HX005';
    END IF;
    IF NEW.parent_id IS NULL THEN
        IF NEW.is_group AND EXISTS (
            SELECT 1 FROM ledger_account c JOIN ledger_account g ON g.parent_id = c.id
             JOIN ledger_account x ON x.parent_id = g.id WHERE c.parent_id = NEW.id
        ) THEN
            RAISE EXCEPTION 'ledger_group_depth' USING ERRCODE = 'HX005';
        END IF;
        RETURN NEW;
    END IF;
    SELECT tenant_id, book_id, is_group, kind INTO v_parent_tenant, v_parent_book, v_parent_group, v_parent_kind
      FROM ledger_account WHERE id = NEW.parent_id;
    IF v_parent_tenant IS DISTINCT FROM NEW.tenant_id OR v_parent_book IS DISTINCT FROM NEW.book_id THEN
        RAISE EXCEPTION 'ledger_account_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF NOT v_parent_group THEN
        RAISE EXCEPTION 'ledger_parent_not_group' USING ERRCODE = 'HX005';
    END IF;
    IF (CASE v_parent_kind WHEN 'equity' THEN 'liability' ELSE v_parent_kind END)
       <> (CASE NEW.kind WHEN 'equity' THEN 'liability' ELSE NEW.kind END) THEN
        RAISE EXCEPTION 'ledger_group_kind_mismatch' USING ERRCODE = 'HX005';
    END IF;
    v_cursor := NEW.parent_id;
    WHILE v_cursor IS NOT NULL LOOP
        v_above := v_above + 1;
        IF v_cursor = NEW.id OR v_above > 2 THEN
            RAISE EXCEPTION 'ledger_group_depth' USING ERRCODE = 'HX005';
        END IF;
        SELECT parent_id INTO v_cursor FROM ledger_account WHERE id = v_cursor;
    END LOOP;
    IF NEW.is_group THEN
        IF EXISTS (
            SELECT 1 FROM ledger_account c JOIN ledger_account g ON g.parent_id = c.id WHERE c.parent_id = NEW.id
        ) THEN
            v_below := 2;
        ELSE
            v_below := 1;
        END IF;
        IF v_above + v_below > 2 THEN
            RAISE EXCEPTION 'ledger_group_depth' USING ERRCODE = 'HX005';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# Buchungsnummer je BUCH (Stand 1710 + Buch statt Mandant).
ENTRY_NUMBER = f"""
CREATE OR REPLACE FUNCTION public.hocx_ledger_entry_number() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_lo date;
    v_hi date;
    v_next integer;
BEGIN
    IF NEW.entry_number IS NOT NULL THEN
        RETURN NEW;
    END IF;
    -- Je Buch nacheinander (Geschäftsjahre sind je Buch): keine Lücke/Doppelung, READ COMMITTED.
    PERFORM pg_advisory_xact_lock({LEDGER_ENTRY_NUMBER_LOCK}, NEW.book_id::integer);
    SELECT fy.start_date, fy.end_date INTO v_lo, v_hi
      FROM fiscal_year fy
     WHERE fy.book_id = NEW.book_id AND NEW.entry_date BETWEEN fy.start_date AND fy.end_date
     ORDER BY fy.start_date DESC LIMIT 1;
    IF v_lo IS NOT NULL THEN
        SELECT COALESCE(max(e.entry_number), 0) + 1 INTO v_next
          FROM ledger_entry e
         WHERE e.book_id = NEW.book_id AND e.entry_date BETWEEN v_lo AND v_hi;
    ELSE
        SELECT COALESCE(max(e.entry_number), 0) + 1 INTO v_next
          FROM ledger_entry e
         WHERE e.book_id = NEW.book_id
           AND date_part('year', e.entry_date) = date_part('year', NEW.entry_date)
           AND NOT EXISTS (
               SELECT 1 FROM fiscal_year fy
                WHERE fy.book_id = e.book_id AND e.entry_date BETWEEN fy.start_date AND fy.end_date
           );
    END IF;
    NEW.entry_number := v_next;
    RETURN NEW;
END
$$
"""

# Schnappschuss je Buch (Stand 1700 + Join über book_id).
SNAPSHOT = """
CREATE OR REPLACE FUNCTION public.hocx_fiscal_year_snapshot(p_year bigint) RETURNS jsonb
    LANGUAGE sql STABLE SET search_path = public
AS $$
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
               'account_id', la.id,
               'kind', la.kind,
               'number', la.number,
               'name', la.name,
               'template_key', la.template_key,
               'finance_account_id', la.finance_account_id,
               'finance_account_name', fa.name,
               'parent_id', la.parent_id,
               'parent_number', pa.number,
               'is_group', la.is_group
           ) ORDER BY la.id), '[]'::jsonb)
      FROM fiscal_year fy
      JOIN ledger_account la ON la.book_id = fy.book_id
      LEFT JOIN finance_account fa ON fa.id = la.finance_account_id
      LEFT JOIN ledger_account pa ON pa.id = la.parent_id
     WHERE fy.id = p_year
       AND (la.finance_account_id IS NOT NULL
            OR la.is_group
            OR EXISTS (
                SELECT 1 FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id
                 WHERE l.ledger_account_id = la.id AND e.entry_date <= fy.end_date
            ))
$$
"""

# Bussen-Kategorie je Buch des Konto-Buchs (Stand 0860 + Buch). Die Wahl, in welchem Buch eine Busse
# landet, trifft der Dienst (Standard-Buch); hier wird nur die «Bussen»-Kategorie des Buchs gesetzt,
# in dem die Buchung bereits liegt — das Gegenkonto muss im selben Buch sein.
FINE_TX_CATEGORY = """
CREATE OR REPLACE FUNCTION public.hocx_fine_tx_category() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_book bigint;
    v_category bigint;
BEGIN
    SELECT a.book_id INTO v_book
      FROM finance_transaction t JOIN finance_account a ON a.id = t.account_id
     WHERE t.id = NEW.collected_transaction_id;
    IF v_book IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM public.hocx_ledger_ensure_chart(v_book);
    SELECT id INTO v_category FROM ledger_account WHERE book_id = v_book AND template_key = 'fines';
    UPDATE finance_transaction SET category_id = v_category
     WHERE id = NEW.collected_transaction_id AND category_id IS NULL;
    RETURN NULL;
END
$$
"""


def _finance_book() -> None:
    op.execute(
        """
        CREATE TABLE public.finance_book (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            name text NOT NULL,
            method text NOT NULL,
            chart text,
            currency text NOT NULL DEFAULT 'CHF',
            cycle_config_id bigint REFERENCES cycle_config(id),
            is_default boolean NOT NULL DEFAULT false,
            is_archived boolean NOT NULL DEFAULT false,
            sort_index integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_finance_book_public_id UNIQUE (public_id),
            CONSTRAINT ck_finance_book_method CHECK (method IN ('cashbook', 'double')),
            CONSTRAINT ck_finance_book_chart CHECK (chart IS NULL OR chart IN ('jugendverein', 'verein')),
            CONSTRAINT ck_finance_book_double_chart CHECK (method <> 'double' OR chart IS NOT NULL),
            CONSTRAINT ck_finance_book_name CHECK (char_length(btrim(name)) BETWEEN 1 AND 120),
            CONSTRAINT ck_finance_book_currency CHECK (char_length(btrim(currency)) BETWEEN 1 AND 20)
        )
        """
    )
    op.execute("CREATE INDEX idx_finance_book_tenant ON public.finance_book (tenant_id, sort_index, id)")
    op.execute("CREATE INDEX idx_finance_book_cycle ON public.finance_book (cycle_config_id) WHERE cycle_config_id IS NOT NULL")
    op.execute("CREATE INDEX idx_finance_book_created_by ON public.finance_book (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_finance_book_updated_by ON public.finance_book (updated_by) WHERE updated_by IS NOT NULL")
    # Höchstens ein Standard-Buch je Mandant.
    op.execute("CREATE UNIQUE INDEX uq_finance_book_default ON public.finance_book (tenant_id) WHERE is_default")
    op.execute(f"CREATE POLICY tenant_isolation ON public.finance_book FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.finance_book ENABLE ROW LEVEL SECURITY")
    for role in ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"):
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.finance_book FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen
    op.execute(BOOK_GUARD)
    op.execute(
        "CREATE TRIGGER trg_finance_book_guard BEFORE INSERT OR UPDATE OR DELETE "
        "ON public.finance_book FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_book_guard()"
    )
    op.execute(ENSURE_DEFAULT_BOOK)


def _default_books() -> None:
    # Genau ein Standard-Buch «Hauptbuch» je Mandant mit Finanzdaten (Konten, Kontenplan,
    # Geschäftsjahre oder Finanzeinstellungen). Mandanten ohne Finanzdaten bekommen keines
    # (lazy über hocx_finance_ensure_default_book bei der ersten Nutzung).
    op.execute(
        """
        INSERT INTO public.finance_book (tenant_id, name, method, chart, currency, is_default)
        SELECT t.id, 'Hauptbuch',
               CASE WHEN s.accounting_enabled THEN 'double' ELSE 'cashbook' END,
               CASE WHEN s.accounting_enabled THEN COALESCE(s.accounting_chart, 'verein') ELSE s.accounting_chart END,
               COALESCE(t.finance_currency, 'CHF'), true
          FROM tenant t
          LEFT JOIN public.tenant_finance_settings s ON s.tenant_id = t.id
         WHERE t.id IN (
               SELECT tenant_id FROM public.finance_account
               UNION SELECT tenant_id FROM public.ledger_account
               UNION SELECT tenant_id FROM public.fiscal_year
               UNION SELECT tenant_id FROM public.tenant_finance_settings
               UNION SELECT tenant_id FROM public.ledger_entry
               UNION SELECT tenant_id FROM public.ledger_entry_template
         )
         ON CONFLICT (tenant_id) WHERE is_default DO NOTHING
        """
    )


def _add_book_columns() -> None:
    # Alle book_id-Spalten erst nullable; Backfill; danach SET NOT NULL.
    for table in _TENANT_BOOK_TABLES:
        op.execute(f"ALTER TABLE public.{table} ADD COLUMN book_id bigint REFERENCES finance_book(id)")  # sql-ok: feste Tabellennamen
    # finance_transaction (kein tenant_id) und ledger_line (denormalisiert wie tenant_id)
    op.execute("ALTER TABLE public.finance_transaction ADD COLUMN book_id bigint REFERENCES finance_book(id)")
    op.execute("ALTER TABLE public.ledger_line ADD COLUMN book_id bigint REFERENCES finance_book(id)")

    # Die bestehenden Jahressperre-Guards (Stand 0860/0880, mandantenweit) würden beim Setzen von
    # book_id auf Zeilen in abgeschlossenen Jahren HX001 werfen (kein «nur book_id»-Schnellpfad). Für
    # diesen reinen Backfill kurz aus (Muster 1710 entry_number / 0880 currency). Keine Datenänderung
    # an Buchungen, nur die neue Spalte. Soll=Haben ist bereits ALL IMMEDIATE (Lehre 1.13.1).
    op.execute("ALTER TABLE public.ledger_entry DISABLE TRIGGER trg_ledger_entry_guard")
    op.execute("ALTER TABLE public.ledger_line DISABLE TRIGGER trg_ledger_line_guard")
    # Backfill: Tabellen mit tenant_id aus dem Standard-Buch des Mandanten.
    for table in _TENANT_BOOK_TABLES:
        op.execute(
            f"UPDATE public.{table} x SET book_id = b.id "  # sql-ok: feste Tabellennamen
            "FROM public.finance_book b WHERE b.tenant_id = x.tenant_id AND b.is_default AND x.book_id IS NULL"
        )
    # finance_transaction aus dem Buch des Kontos; ledger_line aus dem Buch der Buchung.
    op.execute(
        "UPDATE public.finance_transaction t SET book_id = a.book_id "
        "FROM public.finance_account a WHERE a.id = t.account_id AND t.book_id IS NULL"
    )
    op.execute(
        "UPDATE public.ledger_line l SET book_id = e.book_id "
        "FROM public.ledger_entry e WHERE e.id = l.entry_id AND l.book_id IS NULL"
    )
    op.execute("ALTER TABLE public.ledger_line ENABLE TRIGGER trg_ledger_line_guard")
    op.execute("ALTER TABLE public.ledger_entry ENABLE TRIGGER trg_ledger_entry_guard")

    # NOT NULL + Indizes.
    for table in (*_TENANT_BOOK_TABLES, "finance_transaction", "ledger_line"):
        op.execute(f"ALTER TABLE public.{table} ALTER COLUMN book_id SET NOT NULL")  # sql-ok: feste Tabellennamen
    op.execute("CREATE INDEX idx_finance_account_book ON public.finance_account (book_id)")
    op.execute("CREATE INDEX idx_finance_transaction_book ON public.finance_transaction (book_id, transaction_date)")
    op.execute("CREATE INDEX idx_ledger_account_book ON public.ledger_account (book_id, kind)")
    op.execute("CREATE INDEX idx_ledger_entry_book ON public.ledger_entry (book_id, entry_date)")
    op.execute("CREATE INDEX idx_ledger_line_book ON public.ledger_line (book_id)")
    op.execute("CREATE INDEX idx_fiscal_year_book ON public.fiscal_year (book_id, start_date, end_date)")
    op.execute("CREATE INDEX idx_ledger_entry_template_book ON public.ledger_entry_template (book_id, sort_index, id)")


def _book_tenant_guards() -> None:
    op.execute(BOOK_TENANT_GUARD)
    for table in ("finance_account", "fiscal_year", "ledger_entry_template"):
        op.execute(
            f"CREATE TRIGGER trg_{table}_book_tenant BEFORE INSERT OR UPDATE OF tenant_id, book_id "  # sql-ok: feste Tabellennamen
            f"ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_book_tenant_guard()"
        )
    # finance_transaction: Buch aus Konto füllen/prüfen.
    op.execute(TX_BOOK)
    op.execute(
        "CREATE TRIGGER trg_finance_tx_book BEFORE INSERT OR UPDATE OF account_id, book_id "
        "ON public.finance_transaction FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_tx_book()"
    )


def _uniqueness() -> None:
    # je Buch statt je Mandant.
    op.execute("DROP INDEX IF EXISTS public.uq_ledger_account_number")
    op.execute(
        "CREATE UNIQUE INDEX uq_ledger_account_number ON public.ledger_account (book_id, number) "
        "WHERE number IS NOT NULL AND NOT is_archived"
    )
    op.execute("DROP INDEX IF EXISTS public.uq_ledger_account_template")
    op.execute(
        "CREATE UNIQUE INDEX uq_ledger_account_template ON public.ledger_account (book_id, template_key) "
        "WHERE template_key IS NOT NULL"
    )
    op.execute("ALTER TABLE public.fiscal_year DROP CONSTRAINT uq_fiscal_year_start")
    op.execute("ALTER TABLE public.fiscal_year ADD CONSTRAINT uq_fiscal_year_start UNIQUE (book_id, start_date)")


def _functions() -> None:
    # Helfer mit umbenanntem Parameter (p_tenant -> p_book): DROP + CREATE (CREATE OR REPLACE kann den
    # Parameternamen nicht ändern). Reihenfolge egal (plpgsql bindet Funktionsnamen spät).
    op.execute("DROP FUNCTION IF EXISTS public.hocx_ledger_ensure_chart(bigint)")
    op.execute(ENSURE_CHART)
    op.execute("DROP FUNCTION IF EXISTS public.hocx_ledger_money_account(bigint, bigint)")
    op.execute(MONEY_ACCOUNT)
    op.execute("DROP FUNCTION IF EXISTS public.hocx_fiscal_year_closed(bigint, date)")
    op.execute(FISCAL_YEAR_CLOSED)
    # Trigger-Funktionen (gleiche Signatur): CREATE OR REPLACE.
    op.execute(POST_TRANSACTION)
    op.execute(TX_GUARD)
    op.execute(ENTRY_GUARD)
    op.execute(LINE_GUARD)
    op.execute(ENTRY_NUMBER)
    op.execute(SNAPSHOT)
    op.execute(FINE_TX_CATEGORY)
    # Kontenplan-Wächter: neuer Trigger-Spaltenumfang (book_id ergänzt) -> Trigger neu.
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_account_guard ON public.ledger_account")
    op.execute(ACCOUNT_GUARD)
    op.execute(
        "CREATE TRIGGER trg_ledger_account_guard BEFORE INSERT OR UPDATE OF parent_id, is_group, kind, tenant_id, finance_account_id, number, book_id "
        "ON public.ledger_account FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_account_guard()"
    )


def _balance_proof() -> None:
    # Saldo je Geldkonto vorher = nachher (der Backfill ändert keine Rappen, nur book_id). Bei einer
    # Abweichung bricht der ganze Deploy ab (Regel finance-zero-error Punkt 10, Muster 1700).
    op.execute(
        """
        DO $$
        DECLARE
            v_bad integer;
        BEGIN
            -- (a) Saldo JE Hauptbuchkonto vorher = nachher (alle Konten, nicht nur Geldkonten).
            SELECT count(*) INTO v_bad FROM (
                SELECT COALESCE(b.ledger_account_id, a.ledger_account_id) AS id
                  FROM hocx_1730_ledger_before b
                  FULL JOIN (SELECT ledger_account_id, sum(debit_rappen - credit_rappen) AS saldo FROM ledger_line GROUP BY ledger_account_id) a
                    ON a.ledger_account_id = b.ledger_account_id
                 WHERE COALESCE(a.saldo, 0) IS DISTINCT FROM COALESCE(b.saldo, 0)
            ) diff;
            IF v_bad > 0 THEN
                RAISE EXCEPTION 'Buch-Fundament 1730: % Hauptbuchkonto/-konten mit abweichendem Saldo (vorher<>nachher)', v_bad;
            END IF;
            -- (b) Saldo je Geldkonto = Summe der einfachen Buchungen (Kassenbuch = Hauptbuch).
            SELECT count(*) INTO v_bad
              FROM finance_account fa
              LEFT JOIN ledger_account la ON la.finance_account_id = fa.id
             WHERE COALESCE((SELECT sum(round(ft.amount * 100))::bigint FROM finance_transaction ft WHERE ft.account_id = fa.id), 0)
                <> COALESCE((SELECT sum(l.debit_rappen - l.credit_rappen) FROM ledger_line l WHERE l.ledger_account_id = la.id), 0);
            IF v_bad > 0 THEN
                RAISE EXCEPTION 'Buch-Fundament 1730: % Geldkonto/-konten mit abweichendem Saldo', v_bad;
            END IF;
            -- Buch-Konsistenz: keine Zeile im falschen Buch.
            SELECT count(*) INTO v_bad FROM finance_transaction t JOIN finance_account a ON a.id = t.account_id
             WHERE t.book_id <> a.book_id;
            IF v_bad > 0 THEN
                RAISE EXCEPTION 'Buch-Fundament 1730: % Buchung(en) im falschen Buch', v_bad;
            END IF;
            SELECT count(*) INTO v_bad FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id
             WHERE l.book_id <> e.book_id;
            IF v_bad > 0 THEN
                RAISE EXCEPTION 'Buch-Fundament 1730: % Hauptbuchzeile(n) im falschen Buch', v_bad;
            END IF;
            SELECT count(*) INTO v_bad FROM finance_book WHERE is_default GROUP BY tenant_id HAVING count(*) > 1 LIMIT 1;
            IF v_bad IS NOT NULL THEN
                RAISE EXCEPTION 'Buch-Fundament 1730: mehr als ein Standard-Buch je Mandant';
            END IF;
        END
        $$
        """
    )


def _audit() -> None:
    op.execute(
        """
        INSERT INTO audit_log (tenant_id, action, entity_type, details_json)
        SELECT b.tenant_id, 'finance.default_book_created', 'tenant',
               jsonb_build_object(
                   'migration', '1730_finance_book',
                   'book_public_id', b.public_id,
                   'method', b.method,
                   'chart', b.chart,
                   'currency', b.currency,
                   'accounts', (SELECT count(*) FROM finance_account fa WHERE fa.book_id = b.id),
                   'transactions', (SELECT count(*) FROM finance_transaction ft WHERE ft.book_id = b.id),
                   'ledger_entries', (SELECT count(*) FROM ledger_entry e WHERE e.book_id = b.id),
                   'fiscal_years', (SELECT count(*) FROM fiscal_year fy WHERE fy.book_id = b.id)
               )
          FROM finance_book b
         WHERE b.is_default
        """
    )


def upgrade() -> None:
    # Ausstehende Ereignisse des zurückgestellten Soll=Haben-Triggers (frühere Migrationen derselben
    # Deploy-Transaktion) vor den ALTERs ausführen (Lehre 1.13.1, wie 0880/1700/1710).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # Saldo-Nachweis (Regel finance-zero-error Punkt 10, Muster REPAIR_REVERSALS in 1700): Stand JE
    # Hauptbuchkonto VOR dem Umbau festhalten; der Backfill ändert keine Rappen, nur book_id.
    op.execute(
        "CREATE TEMP TABLE hocx_1730_ledger_before ON COMMIT DROP AS "
        "SELECT ledger_account_id, sum(debit_rappen - credit_rappen) AS saldo "
        "FROM ledger_line GROUP BY ledger_account_id"
    )
    _finance_book()
    _default_books()
    _add_book_columns()
    _book_tenant_guards()
    _uniqueness()
    _functions()
    _balance_proof()
    _audit()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # Datenverlust-Sperre: ein zweites Buch liesse sich nicht ins mandantenweite Modell zurückführen.
    op.execute(
        """
        DO $$
        DECLARE
            v_bad integer;
        BEGIN
            SELECT count(*) INTO v_bad FROM (
                SELECT tenant_id FROM finance_book WHERE NOT is_archived GROUP BY tenant_id HAVING count(*) > 1
            ) x;
            IF v_bad > 0 THEN
                RAISE EXCEPTION 'Rückbau 1730 nicht möglich: % Organisation(en) mit mehr als einem Buch', v_bad;
            END IF;
        END
        $$
        """
    )

    _m1700 = _load("1700_accounting_chart.py")
    _m1710 = _load("1710_ledger_journal.py")
    _m0880 = _load("0880_finance_followup.py")

    # Funktionen auf den Stand vor 1730 (= nach 1700/1710) zurück. Helfer mit Parameterwechsel per DROP+CREATE.
    op.execute("DROP FUNCTION IF EXISTS public.hocx_ledger_ensure_chart(bigint)")
    op.execute(ENSURE_CHART_0860)
    op.execute("DROP FUNCTION IF EXISTS public.hocx_ledger_money_account(bigint, bigint)")
    op.execute(MONEY_ACCOUNT_0860)
    op.execute("DROP FUNCTION IF EXISTS public.hocx_fiscal_year_closed(bigint, date)")
    op.execute(FISCAL_YEAR_CLOSED_0860)
    op.execute(_m1700.POST_TRANSACTION)
    op.execute(_m1710.TX_GUARD_FN)
    op.execute(ENTRY_GUARD_0860)
    op.execute(_m0880.LINE_GUARD)
    op.execute(_m1710.ENTRY_NUMBER_FN.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute(_m1700.SNAPSHOT)
    op.execute(FINE_TX_CATEGORY_0860)
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_account_guard ON public.ledger_account")
    op.execute(_m1700.ACCOUNT_GUARD)
    op.execute(
        "CREATE TRIGGER trg_ledger_account_guard BEFORE INSERT OR UPDATE OF parent_id, is_group, kind, tenant_id, finance_account_id, number "
        "ON public.ledger_account FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_account_guard()"
    )

    # Eindeutigkeiten zurück auf je Mandant.
    op.execute("ALTER TABLE public.fiscal_year DROP CONSTRAINT uq_fiscal_year_start")
    op.execute("ALTER TABLE public.fiscal_year ADD CONSTRAINT uq_fiscal_year_start UNIQUE (tenant_id, start_date)")
    op.execute("DROP INDEX IF EXISTS public.uq_ledger_account_template")
    op.execute(
        "CREATE UNIQUE INDEX uq_ledger_account_template ON public.ledger_account (tenant_id, template_key) "
        "WHERE template_key IS NOT NULL"
    )
    op.execute("DROP INDEX IF EXISTS public.uq_ledger_account_number")
    op.execute(
        "CREATE UNIQUE INDEX uq_ledger_account_number ON public.ledger_account (tenant_id, number) "
        "WHERE number IS NOT NULL AND NOT is_archived"
    )

    # book_id-Trigger und -Spalten entfernen.
    op.execute("DROP TRIGGER IF EXISTS trg_finance_tx_book ON public.finance_transaction")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_tx_book()")
    for table in ("finance_account", "fiscal_year", "ledger_entry_template"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_book_tenant ON public.{table}")  # sql-ok: feste Tabellennamen
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_book_tenant_guard()")

    op.execute("DROP INDEX IF EXISTS public.idx_ledger_entry_template_book")
    op.execute("DROP INDEX IF EXISTS public.idx_fiscal_year_book")
    op.execute("DROP INDEX IF EXISTS public.idx_ledger_line_book")
    op.execute("DROP INDEX IF EXISTS public.idx_ledger_entry_book")
    op.execute("DROP INDEX IF EXISTS public.idx_ledger_account_book")
    op.execute("DROP INDEX IF EXISTS public.idx_finance_transaction_book")
    op.execute("DROP INDEX IF EXISTS public.idx_finance_account_book")
    for table in ("ledger_line", "finance_transaction", *_TENANT_BOOK_TABLES):
        op.execute(f"ALTER TABLE public.{table} DROP COLUMN IF EXISTS book_id")  # sql-ok: feste Tabellennamen

    op.execute("DROP TRIGGER IF EXISTS trg_finance_book_guard ON public.finance_book")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_book_guard()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_ensure_default_book(bigint)")
    op.execute("DROP TABLE IF EXISTS public.finance_book")
    op.execute("SET CONSTRAINTS ALL DEFERRED")


# ─────────────────────────────────────────────────────────────────────────────
# Stand vor 1730 (= 0860) der Funktionen, die 0860 inline definiert hat (kein Modul-Konstante):
# wörtliche Kopie fürs downgrade. ensure_chart/money_account/fiscal_year_closed tragen wieder p_tenant.
# ─────────────────────────────────────────────────────────────────────────────

ENSURE_CHART_0860 = """
CREATE FUNCTION public.hocx_ledger_ensure_chart(p_tenant bigint) RETURNS void
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM ledger_account WHERE tenant_id = p_tenant AND template_key = 'other_expense') THEN
        RETURN;
    END IF;
    INSERT INTO ledger_account (tenant_id, kind, number, template_key, sort_index, is_system)
    VALUES (p_tenant, 'income', '410', 'member_fees', 10, false), (p_tenant, 'income', '420', 'donations', 20, false), (p_tenant, 'income', '430', 'events_income', 30, false), (p_tenant, 'income', '440', 'fines', 40, true), (p_tenant, 'income', '490', 'other_income', 90, true), (p_tenant, 'expense', '310', 'material', 110, false), (p_tenant, 'expense', '320', 'events_expense', 120, false), (p_tenant, 'expense', '330', 'admin_expense', 130, false), (p_tenant, 'expense', '340', 'bank_fees', 140, false), (p_tenant, 'expense', '390', 'other_expense', 190, true), (p_tenant, 'clearing', '590', 'transfer', 290, true)
    ON CONFLICT (tenant_id, template_key) WHERE template_key IS NOT NULL DO NOTHING;
END
$$
"""

MONEY_ACCOUNT_0860 = """
CREATE FUNCTION public.hocx_ledger_money_account(p_finance_account bigint, p_tenant bigint) RETURNS bigint
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_id bigint;
BEGIN
    SELECT id INTO v_id FROM ledger_account WHERE finance_account_id = p_finance_account;
    IF v_id IS NULL THEN
        INSERT INTO ledger_account (tenant_id, kind, finance_account_id, number, sort_index)
        VALUES (p_tenant, 'asset', p_finance_account, NULL, 0)
        ON CONFLICT (finance_account_id) DO NOTHING
        RETURNING id INTO v_id;
        IF v_id IS NULL THEN
            SELECT id INTO v_id FROM ledger_account WHERE finance_account_id = p_finance_account;
        END IF;
    END IF;
    RETURN v_id;
END
$$
"""

FISCAL_YEAR_CLOSED_0860 = f"""
CREATE FUNCTION public.hocx_fiscal_year_closed(p_tenant bigint, p_date date) RETURNS boolean
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_closed_until date;
BEGIN
    PERFORM pg_advisory_xact_lock_shared({FISCAL_YEAR_LOCK}, p_tenant::integer);
    SELECT max(end_date) INTO v_closed_until FROM fiscal_year
     WHERE tenant_id = p_tenant AND status = 'closed';
    RETURN v_closed_until IS NOT NULL AND p_date <= v_closed_until;
END
$$
"""

ENTRY_GUARD_0860 = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_entry_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        IF TG_OP = 'DELETE' AND NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;
        END IF;
        IF public.hocx_fiscal_year_closed(OLD.tenant_id, OLD.entry_date) THEN
            RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    IF public.hocx_fiscal_year_closed(NEW.tenant_id, NEW.entry_date) THEN
        RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
    END IF;
    RETURN NEW;
END
$$
"""

FINE_TX_CATEGORY_0860 = """
CREATE OR REPLACE FUNCTION public.hocx_fine_tx_category() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
    v_category bigint;
BEGIN
    SELECT a.tenant_id INTO v_tenant
      FROM finance_transaction t JOIN finance_account a ON a.id = t.account_id
     WHERE t.id = NEW.collected_transaction_id;
    IF v_tenant IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM public.hocx_ledger_ensure_chart(v_tenant);
    SELECT id INTO v_category FROM ledger_account WHERE tenant_id = v_tenant AND template_key = 'fines';
    UPDATE finance_transaction SET category_id = v_category
     WHERE id = NEW.collected_transaction_id AND category_id IS NULL;
    RETURN NULL;
END
$$
"""
