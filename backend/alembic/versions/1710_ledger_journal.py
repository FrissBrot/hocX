"""Buchhaltung F2: Journal (Soll/Haben), Buchungsvorlagen, Eröffnung, Storno, Belege am Journal (hocX 1.18).

Grundlage ist das Hauptbuch (0860/0880) mit dem Kontenrahmen aus F1 (1700). F2 erlaubt freie
Buchungen (``ledger_entry.source = 'journal'``) mit beliebig vielen Soll-/Haben-Zeilen; Soll = Haben
je Währung sichert weiterhin der verzögerte Constraint-Trigger ``trg_ledger_line_balanced`` (HX004),
die Sperre abgeschlossener Jahre weiterhin ``trg_ledger_entry_guard``/``trg_ledger_line_guard`` (HX001).

1. **Buchungsnummer** (``ledger_entry.entry_number``): laufend je Geschäftsjahr und Mandant. Vergeben
   beim Einfügen vom Trigger ``trg_ledger_entry_number`` unter dem Advisory-Lock
   ``LEDGER_ENTRY_NUMBER_LOCK_NAMESPACE`` (909101710, keine Lücke/Doppelung bei gleichzeitigen
   Buchungen). Bündel («Bucket») ist das Geschäftsjahr, das das Datum enthält, sonst das Kalenderjahr.
   Der Bestand bekommt die Nummer im Backfill je Bündel nach ``(entry_date, id)`` - auch in
   abgeschlossenen Jahren (der Guard ist dafür nur in dieser Migration kurz aus).
2. **Storno im Journal** (``reversal_of_entry_id`` UNIQUE, ``reversal_reason`` Pflicht): eine
   Journalbuchung wird nicht geändert, sondern durch eine Gegenbuchung aufgehoben (Soll/Haben je
   Zeile vertauscht, dasselbe Datum). Der eindeutige Verweis verhindert ein doppeltes Storno; ein
   Storno in einem abgeschlossenen Jahr scheitert an HX001.
3. **Zeilen** (``ledger_line.event_id`` Kostenstelle, ``ledger_line.text`` Zeilentext).
4. **Geldkonto im Journal** (``finance_transaction.journal_entry_id``): eine Journalzeile auf
   Kasse/Bank schreibt zusätzlich eine einfache Buchung (für den Kassenbuch-Saldo, der aus
   ``finance_transaction`` gerechnet wird). Der Spiegel-Trigger ``hocx_finance_tx_ledger`` überspringt
   diese Buchungen (die Zeilen stehen schon im Journal), und der Schutz ``hocx_finance_tx_guard``
   lässt sie nicht direkt im Kassenbuch ändern (HX007) - nur das Journal (Storno) ändert sie.
5. **Buchungsvorlagen** (``ledger_entry_template``): «Umbuchung Bank → Kasse», «Rückstellung bilden» …
   - Konten als ``public_id``, Seite, fester Betrag in Rappen oder frei.
6. **Belege am Journal** (``finance_receipt``): ``transaction_id`` wird NULLBAR, neue Spalte
   ``ledger_entry_id``; genau eines von beidem (CHECK). ``hocx_file_context`` und der Mandanten-Guard
   kennen Journal-Belege (Kontext «finanzen», Priorität 0).

Revision ID: 1710_ledger_journal
Revises: 1540_list_classification
Create Date: 2026-12-16
"""

from __future__ import annotations

from alembic import op

revision = "1710_ledger_journal"
down_revision = "1540_list_classification"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Advisory-Lock-Namensraum (core/lock_ids.py LEDGER_ENTRY_NUMBER_LOCK_NAMESPACE); hier als Literal.
ENTRY_NUMBER_LOCK = 909101710

# ── Buchungsnummer ──────────────────────────────────────────────────────────────
# Bündel = Geschäftsjahr, das das Datum enthält, sonst das Kalenderjahr (ohne die von einem
# Geschäftsjahr abgedeckten Daten). Derselbe Schnitt gilt im Backfill unten.
ENTRY_NUMBER_FN = """
CREATE FUNCTION public.hocx_ledger_entry_number() RETURNS trigger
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
    -- Je Mandant nacheinander: zwei gleichzeitige Buchungen desselben Jahres bekommen keine gleiche
    -- oder lückige Nummer. Transaktions-Lock, am Ende der Buchung freigegeben. Der folgende max()+1
    -- ist nur unter READ COMMITTED lückenlos (frischer Snapshot nach dem Lock, sieht die eben
    -- freigegebene Buchung) - die App läuft bewusst auf READ COMMITTED (core/db.py, keine Übersteuerung).
    -- Würde die Isolationsstufe je auf REPEATABLE READ/SERIALIZABLE gehoben, müsste hier ein
    -- eindeutiger Index je (Mandant, Bündel) als Rückfall dazukommen.
    PERFORM pg_advisory_xact_lock(909101710, NEW.tenant_id::integer);
    SELECT fy.start_date, fy.end_date INTO v_lo, v_hi
      FROM fiscal_year fy
     WHERE fy.tenant_id = NEW.tenant_id AND NEW.entry_date BETWEEN fy.start_date AND fy.end_date
     ORDER BY fy.start_date DESC LIMIT 1;
    IF v_lo IS NOT NULL THEN
        SELECT COALESCE(max(e.entry_number), 0) + 1 INTO v_next
          FROM ledger_entry e
         WHERE e.tenant_id = NEW.tenant_id AND e.entry_date BETWEEN v_lo AND v_hi;
    ELSE
        SELECT COALESCE(max(e.entry_number), 0) + 1 INTO v_next
          FROM ledger_entry e
         WHERE e.tenant_id = NEW.tenant_id
           AND date_part('year', e.entry_date) = date_part('year', NEW.entry_date)
           AND NOT EXISTS (
               SELECT 1 FROM fiscal_year fy
                WHERE fy.tenant_id = e.tenant_id AND e.entry_date BETWEEN fy.start_date AND fy.end_date
           );
    END IF;
    NEW.entry_number := v_next;
    RETURN NEW;
END
$$
"""

# Backfill: Bestand je Bündel nach (entry_date, id) nummerieren (auch in abgeschlossenen Jahren).
ENTRY_NUMBER_BACKFILL = """
WITH numbered AS (
    SELECT e.id,
           row_number() OVER (PARTITION BY e.tenant_id, b.bucket ORDER BY e.entry_date, e.id) AS n
      FROM ledger_entry e
      CROSS JOIN LATERAL (
          SELECT COALESCE(
              (SELECT 'fy:' || fy.id FROM fiscal_year fy
                WHERE fy.tenant_id = e.tenant_id AND e.entry_date BETWEEN fy.start_date AND fy.end_date
                ORDER BY fy.start_date DESC LIMIT 1),
              'cal:' || date_part('year', e.entry_date)::text
          ) AS bucket
      ) b
)
UPDATE ledger_entry e SET entry_number = numbered.n FROM numbered WHERE numbered.id = e.id
"""

# ── Spiegel-Trigger (Stand 0860): Journalbuchungen nicht doppelt spiegeln ────────
TX_LEDGER_FN = """
CREATE OR REPLACE FUNCTION public.hocx_finance_tx_ledger() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    -- 1710: Zeilen einer Journalbuchung mit Geldkonto stehen schon im Journal; die einfache Buchung
    -- (journal_entry_id) dient nur dem Kassenbuch-Saldo und wird nicht ein zweites Mal gespiegelt.
    IF NEW.journal_entry_id IS NOT NULL THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'UPDATE'
       AND NEW.amount = OLD.amount
       AND NEW.transaction_date = OLD.transaction_date
       AND NEW.account_id = OLD.account_id
       AND NEW.description = OLD.description
       AND NEW.category_id IS NOT DISTINCT FROM OLD.category_id
       AND NEW.reversal_of_id IS NOT DISTINCT FROM OLD.reversal_of_id THEN
        RETURN NULL;
    END IF;
    PERFORM public.hocx_ledger_post_transaction(NEW.id);
    RETURN NULL;
END
$$
"""
TX_LEDGER_FN_0860 = """
CREATE OR REPLACE FUNCTION public.hocx_finance_tx_ledger() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.amount = OLD.amount
       AND NEW.transaction_date = OLD.transaction_date
       AND NEW.account_id = OLD.account_id
       AND NEW.description = OLD.description
       AND NEW.category_id IS NOT DISTINCT FROM OLD.category_id
       AND NEW.reversal_of_id IS NOT DISTINCT FROM OLD.reversal_of_id THEN
        RETURN NULL;
    END IF;
    PERFORM public.hocx_ledger_post_transaction(NEW.id);
    RETURN NULL;
END
$$
"""

# ── Schutz-Trigger (Stand 0860) + Sperre für Journal-Buchungen im Kassenbuch ─────
TX_GUARD_FN = """
CREATE OR REPLACE FUNCTION public.hocx_finance_tx_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.amount = OLD.amount
       AND NEW.transaction_date = OLD.transaction_date
       AND NEW.account_id = OLD.account_id
       AND NEW.description = OLD.description
       AND NEW.category_id IS NOT DISTINCT FROM OLD.category_id
       AND NEW.reversal_of_id IS NOT DISTINCT FROM OLD.reversal_of_id
       AND NEW.reversal_reason IS NOT DISTINCT FROM OLD.reversal_reason THEN
        -- Nur Verknüpfungen (protocol_id/event_id, z. B. beim Löschen): erlaubt, auch für
        -- Journal-Buchungen (ein gelöschter Termin setzt event_id NULL).
        RETURN NEW;
    END IF;
    -- 1710: eine einfache Buchung, die zu einer Journalbuchung gehört, lässt sich nicht direkt im
    -- Kassenbuch ändern (nur das Journal, per Storno). DELETE bleibt erlaubt (Kaskade vom Journal).
    IF TG_OP = 'UPDATE' AND OLD.journal_entry_id IS NOT NULL THEN
        RAISE EXCEPTION 'finance_tx_journal_locked' USING ERRCODE = 'HX007';
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT tenant_id INTO v_tenant FROM finance_account WHERE id = OLD.account_id;
        IF v_tenant IS NOT NULL AND public.hocx_fiscal_year_closed(v_tenant, OLD.transaction_date) THEN
            RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    SELECT tenant_id INTO v_tenant FROM finance_account WHERE id = NEW.account_id;
    IF v_tenant IS NOT NULL AND public.hocx_fiscal_year_closed(v_tenant, NEW.transaction_date) THEN
        RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
    END IF;
    RETURN NEW;
END
$$
"""
TX_GUARD_FN_0860 = """
CREATE OR REPLACE FUNCTION public.hocx_finance_tx_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.amount = OLD.amount
       AND NEW.transaction_date = OLD.transaction_date
       AND NEW.account_id = OLD.account_id
       AND NEW.description = OLD.description
       AND NEW.category_id IS NOT DISTINCT FROM OLD.category_id
       AND NEW.reversal_of_id IS NOT DISTINCT FROM OLD.reversal_of_id
       AND NEW.reversal_reason IS NOT DISTINCT FROM OLD.reversal_reason THEN
        RETURN NEW;
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT tenant_id INTO v_tenant FROM finance_account WHERE id = OLD.account_id;
        IF v_tenant IS NOT NULL AND public.hocx_fiscal_year_closed(v_tenant, OLD.transaction_date) THEN
            RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    SELECT tenant_id INTO v_tenant FROM finance_account WHERE id = NEW.account_id;
    IF v_tenant IS NOT NULL AND public.hocx_fiscal_year_closed(v_tenant, NEW.transaction_date) THEN
        RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
    END IF;
    RETURN NEW;
END
$$
"""

# ── Dateikontext (Stand 1650: ohne word_import) + Journal-Belege (Priorität 0) ───
FILE_CONTEXT_FN = """
CREATE OR REPLACE FUNCTION public.hocx_file_context(p_file bigint, OUT context_type text, OUT context_id bigint)
LANGUAGE sql STABLE
SET search_path = public, pg_temp
AS $$
    SELECT c.t, c.i FROM (
        SELECT 0 AS prio, 'finanzen'::text AS t, r.transaction_id AS i
          FROM finance_receipt r
         WHERE r.stored_file_id = p_file
        UNION ALL
        SELECT 0, 'finanzen', NULL::bigint
          FROM finance_receipt r
         WHERE r.stored_file_id = p_file AND r.ledger_entry_id IS NOT NULL
        UNION ALL
        SELECT 1, 'abgabe', u.assignment_id
          FROM submission_upload_file f JOIN submission_upload u ON u.id = f.upload_id
         WHERE f.stored_file_id = p_file
        UNION ALL
        SELECT 1, 'abgabe', g.submission_assignment_id FROM gallery_image g
         WHERE g.stored_file_id = p_file AND g.submission_assignment_id IS NOT NULL
        UNION ALL
        SELECT 2, 'protokoll', e.protocol_id
          FROM protocol_image pi
          JOIN protocol_element_block b ON b.id = pi.protocol_element_block_id
          JOIN protocol_element e ON e.id = b.protocol_element_id
         WHERE pi.stored_file_id = p_file
        UNION ALL
        SELECT 2, 'protokoll', d.protocol_id FROM document_export d
         WHERE d.stored_file_id = p_file AND d.protocol_id IS NOT NULL
        UNION ALL
        SELECT 3, 'album', NULL::bigint FROM gallery_image g
         WHERE g.stored_file_id = p_file OR g.live_video_stored_file_id = p_file
        UNION ALL
        SELECT 4, 'ablage', NULL::bigint
    ) c
    ORDER BY c.prio, c.i NULLS LAST
    LIMIT 1
$$
"""

# Mandanten-Guard (Stand 1190) plus Journalbuchung als Ziel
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
    -- Ziel ist entweder eine Buchung (über ihr Konto) oder eine Journalbuchung - immer im Mandanten.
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
    END IF;
    RETURN NEW;
END;
$$
"""
# Stand 1190 (für den Rückbau)
RECEIPT_TENANT_FN_1190 = """
CREATE OR REPLACE FUNCTION public.hocx_finance_receipt_tenant() RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM finance_transaction t JOIN finance_account a ON a.id = t.account_id
         WHERE t.id = NEW.transaction_id AND a.tenant_id = NEW.tenant_id
    ) OR NOT EXISTS (
        SELECT 1 FROM stored_file s WHERE s.id = NEW.stored_file_id AND s.tenant_id = NEW.tenant_id
    ) THEN
        RAISE EXCEPTION 'finance_receipt: Buchung und Datei müssen zum Mandanten gehören'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$
"""


def _ledger_entry() -> None:
    op.execute(
        """
        ALTER TABLE public.ledger_entry
            ADD COLUMN entry_number integer,
            ADD COLUMN reversal_of_entry_id bigint REFERENCES ledger_entry(id),
            ADD COLUMN reversal_reason text,
            ADD COLUMN created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            ADD COLUMN lock_version integer NOT NULL DEFAULT 1,
            ADD CONSTRAINT uq_ledger_entry_reversal UNIQUE (reversal_of_entry_id),
            ADD CONSTRAINT ck_ledger_entry_reversal_reason CHECK (
                reversal_of_entry_id IS NULL OR (reversal_reason IS NOT NULL AND btrim(reversal_reason) <> '')
            ),
            ADD CONSTRAINT ck_ledger_entry_self_reversal CHECK (reversal_of_entry_id IS NULL OR reversal_of_entry_id <> id)
        """
    )
    # source um die Quellen späterer Pakete erweitern (Eröffnung/Rechnung/Zahlung/Bank)
    op.execute("ALTER TABLE public.ledger_entry DROP CONSTRAINT ck_ledger_entry_source")
    op.execute(
        "ALTER TABLE public.ledger_entry ADD CONSTRAINT ck_ledger_entry_source CHECK "
        "(source IN ('simple', 'reversal', 'journal', 'opening', 'invoice', 'payment', 'bank'))"
    )
    op.execute("CREATE INDEX idx_ledger_entry_created_by ON public.ledger_entry (created_by) WHERE created_by IS NOT NULL")
    op.execute(ENTRY_NUMBER_FN)
    op.execute(
        "CREATE TRIGGER trg_ledger_entry_number BEFORE INSERT ON public.ledger_entry "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_entry_number()"
    )
    # Bestand nummerieren: der Guard sperrt abgeschlossene Jahre - für diesen einen Backfill aus
    # (0880-Muster). Keine Datenänderung an Buchungen, nur die neue Nummer.
    op.execute("ALTER TABLE public.ledger_entry DISABLE TRIGGER trg_ledger_entry_guard")
    op.execute(ENTRY_NUMBER_BACKFILL)
    op.execute("ALTER TABLE public.ledger_entry ENABLE TRIGGER trg_ledger_entry_guard")


def _ledger_line() -> None:
    op.execute(
        """
        ALTER TABLE public.ledger_line
            ADD COLUMN event_id bigint REFERENCES event(id) ON DELETE SET NULL,
            ADD COLUMN text text,
            ADD CONSTRAINT ck_ledger_line_text_len CHECK (text IS NULL OR char_length(text) <= 200)
        """
    )
    op.execute("CREATE INDEX idx_ledger_line_event ON public.ledger_line (event_id) WHERE event_id IS NOT NULL")


def _finance_transaction() -> None:
    op.execute(
        "ALTER TABLE public.finance_transaction "
        "ADD COLUMN journal_entry_id bigint REFERENCES ledger_entry(id) ON DELETE CASCADE"
    )
    op.execute(
        "CREATE INDEX idx_finance_transaction_journal ON public.finance_transaction (journal_entry_id) "
        "WHERE journal_entry_id IS NOT NULL"
    )
    op.execute(TX_LEDGER_FN)
    op.execute(TX_GUARD_FN)


def _receipts() -> None:
    op.execute("ALTER TABLE public.finance_receipt ALTER COLUMN transaction_id DROP NOT NULL")
    op.execute(
        "ALTER TABLE public.finance_receipt "
        "ADD COLUMN ledger_entry_id bigint REFERENCES ledger_entry(id) ON DELETE CASCADE, "
        "ADD CONSTRAINT ck_finance_receipt_target CHECK (num_nonnulls(transaction_id, ledger_entry_id) = 1)"
    )
    op.execute(
        "CREATE INDEX idx_finance_receipt_ledger_entry ON public.finance_receipt (ledger_entry_id, created_at) "
        "WHERE ledger_entry_id IS NOT NULL"
    )
    op.execute(RECEIPT_TENANT_FN)
    op.execute(FILE_CONTEXT_FN)


def _templates() -> None:
    op.execute(
        """
        CREATE TABLE public.ledger_entry_template (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            name text NOT NULL,
            lines jsonb NOT NULL DEFAULT '[]'::jsonb,
            sort_index integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_ledger_entry_template_public_id UNIQUE (public_id),
            CONSTRAINT ck_ledger_entry_template_name CHECK (char_length(btrim(name)) BETWEEN 1 AND 120),
            CONSTRAINT ck_ledger_entry_template_lines CHECK (jsonb_typeof(lines) = 'array')
        )
        """
    )
    op.execute("CREATE INDEX idx_ledger_entry_template_tenant ON public.ledger_entry_template (tenant_id, sort_index, id)")
    op.execute("CREATE INDEX idx_ledger_entry_template_created_by ON public.ledger_entry_template (created_by) WHERE created_by IS NOT NULL")
    op.execute(f"CREATE POLICY tenant_isolation ON public.ledger_entry_template FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.ledger_entry_template ENABLE ROW LEVEL SECURITY")
    for role in ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"):
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.ledger_entry_template FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def upgrade() -> None:
    # Ausstehende Ereignisse des zurückgestellten Soll=Haben-Triggers (frühere Migrationen derselben
    # Deploy-Transaktion) vor den ALTERs ausführen (Lehre 1.13.1, wie 1700/0880).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _ledger_entry()
    _ledger_line()
    _finance_transaction()
    _receipts()
    _templates()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # Belege einer Journalbuchung kennt die alte Version nicht (transaction_id wird wieder Pflicht).
    op.execute("DELETE FROM public.finance_receipt WHERE transaction_id IS NULL")
    op.execute("DROP INDEX IF EXISTS public.idx_finance_receipt_ledger_entry")
    op.execute(
        "ALTER TABLE public.finance_receipt DROP CONSTRAINT IF EXISTS ck_finance_receipt_target, "
        "DROP COLUMN IF EXISTS ledger_entry_id"
    )
    op.execute("ALTER TABLE public.finance_receipt ALTER COLUMN transaction_id SET NOT NULL")
    op.execute(RECEIPT_TENANT_FN_1190)
    op.execute(FILE_CONTEXT_FN.replace(
        """        UNION ALL
        SELECT 0, 'finanzen', NULL::bigint
          FROM finance_receipt r
         WHERE r.stored_file_id = p_file AND r.ledger_entry_id IS NOT NULL
""",
        "",
    ))

    op.execute("DROP TABLE IF EXISTS public.ledger_entry_template")

    op.execute(TX_GUARD_FN_0860)
    op.execute(TX_LEDGER_FN_0860)
    op.execute("DROP INDEX IF EXISTS public.idx_finance_transaction_journal")
    op.execute("ALTER TABLE public.finance_transaction DROP COLUMN IF EXISTS journal_entry_id")

    op.execute("DROP INDEX IF EXISTS public.idx_ledger_line_event")
    op.execute(
        "ALTER TABLE public.ledger_line DROP CONSTRAINT IF EXISTS ck_ledger_line_text_len, "
        "DROP COLUMN IF EXISTS text, DROP COLUMN IF EXISTS event_id"
    )

    op.execute("DROP TRIGGER IF EXISTS trg_ledger_entry_number ON public.ledger_entry")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_ledger_entry_number()")
    op.execute("DROP INDEX IF EXISTS public.idx_ledger_entry_created_by")
    op.execute("ALTER TABLE public.ledger_entry DROP CONSTRAINT ck_ledger_entry_source")
    op.execute(
        "ALTER TABLE public.ledger_entry ADD CONSTRAINT ck_ledger_entry_source CHECK "
        "(source IN ('simple', 'reversal', 'journal'))"
    )
    op.execute(
        "ALTER TABLE public.ledger_entry "
        "DROP CONSTRAINT IF EXISTS ck_ledger_entry_self_reversal, "
        "DROP CONSTRAINT IF EXISTS ck_ledger_entry_reversal_reason, "
        "DROP CONSTRAINT IF EXISTS uq_ledger_entry_reversal, "
        "DROP COLUMN IF EXISTS lock_version, DROP COLUMN IF EXISTS created_by, "
        "DROP COLUMN IF EXISTS reversal_reason, DROP COLUMN IF EXISTS reversal_of_entry_id, "
        "DROP COLUMN IF EXISTS entry_number"
    )
    op.execute("SET CONSTRAINTS ALL DEFERRED")
