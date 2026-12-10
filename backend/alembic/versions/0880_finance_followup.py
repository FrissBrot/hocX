"""Finanz-Fundament 1.13, Nachträge: eingefrorene Kontennamen, Bussen-Rückerstattung, Währungen,
angenommene Geschäftsjahre.

1. **Kontennamen je abgeschlossenem Jahr** (``fiscal_year.account_snapshot``, jsonb): Beim Abschluss
   friert ``hocx_fiscal_year_snapshot`` je verwendetem Konto (Kategorie bzw. Geldkonto) Nummer und
   Name ein; die Auswertung eines abgeschlossenen Jahres zeigt diese, Umbenennen wirkt nur ab dem
   offenen Jahr. Wiedereröffnen verwirft den Schnappschuss (CHECK: nur abgeschlossene Jahre haben
   einen), der nächste Abschluss erstellt ihn neu. Bereits abgeschlossene Jahre bekommen ihn hier.
   Einträge: ``account_id`` (intern), ``kind``, ``number``, ``name``, ``template_key``,
   ``finance_account_id``, ``finance_account_name``.
2. **Angenommene Geschäftsjahre** (``fiscal_year.assumed``): rückwirkend (nach ihrem Ende) mit dem
   heutigen Stichtag angelegte Jahre. Die Oberfläche kennzeichnet sie; Beginn/Ende eines offenen,
   angenommenen Jahres lassen sich korrigieren. Bestand: angenommen = beim Anlegen schon vorbei.
3. **Bussen zurückerstatten**: Status ``refunded`` für ``attendance_fine`` und ``todo_fine`` mit
   ``refunded_at``, ``refunded_by_user_id``, ``refund_reason`` (Pflicht) und
   ``refund_transaction_id`` (Gegenbuchung im offenen Jahr, Kategorie «Bussen», ``reversal_of_id``
   auf die Bussen-Buchung - der eindeutige Index darauf verhindert eine doppelte Rückerstattung).
4. **Währung je Hauptbuchzeile** (``ledger_line.currency``): Kopie der Währung des Geldkontos der
   Buchung (``finance_account.currency_label``). Soll = Haben gilt je Währung (HX004). Ändert sich
   die Währungsbezeichnung eines Kontos, zieht ein Trigger die Zeilen nach - nur diese Spalte darf
   sich in abgeschlossenen Jahren ändern (Bezeichnung, keine Umrechnung). Übernahme: alle
   bestehenden Zeilen bekommen die Währung ihres Geldkontos.

Revision ID: 0880_finance_followup
Revises: 0870_history_edit
Create Date: 2026-12-04
"""

from __future__ import annotations

from alembic import op

revision = "0880_finance_followup"
down_revision = "0870_history_edit"
branch_labels = None
depends_on = None


POST_TRANSACTION = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_post_transaction(p_tx bigint) RETURNS bigint
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tx finance_transaction%ROWTYPE;
    v_tenant bigint;
    v_currency text;
    v_money bigint;
    v_counter bigint;
    v_rappen bigint;
    v_entry bigint;
    v_cat_tenant bigint;
    v_cat_kind text;
BEGIN
    SELECT * INTO v_tx FROM finance_transaction WHERE id = p_tx;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT tenant_id, currency_label INTO v_tenant, v_currency FROM finance_account WHERE id = v_tx.account_id;
    IF v_tenant IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM public.hocx_ledger_ensure_chart(v_tenant);
    v_money := public.hocx_ledger_money_account(v_tx.account_id, v_tenant);
    v_rappen := round(v_tx.amount * 100)::bigint;
    IF v_tx.category_id IS NOT NULL THEN
        SELECT tenant_id, kind INTO v_cat_tenant, v_cat_kind FROM ledger_account WHERE id = v_tx.category_id;
        IF v_cat_tenant IS DISTINCT FROM v_tenant OR v_cat_kind NOT IN ('income', 'expense', 'clearing') THEN
            RAISE EXCEPTION 'ledger_category_invalid' USING ERRCODE = 'HX002';
        END IF;
        v_counter := v_tx.category_id;
    ELSE
        SELECT id INTO v_counter FROM ledger_account
         WHERE tenant_id = v_tenant
           AND template_key = CASE WHEN v_rappen >= 0 THEN 'other_income' ELSE 'other_expense' END;
    END IF;
    INSERT INTO ledger_entry (tenant_id, entry_date, description, source, finance_transaction_id)
    VALUES (
        v_tenant, v_tx.transaction_date, v_tx.description,
        CASE WHEN v_tx.reversal_of_id IS NULL THEN 'simple' ELSE 'reversal' END, v_tx.id
    )
    ON CONFLICT (finance_transaction_id) DO UPDATE
       SET entry_date = EXCLUDED.entry_date, description = EXCLUDED.description, source = EXCLUDED.source
    RETURNING id INTO v_entry;
    DELETE FROM ledger_line WHERE entry_id = v_entry;
    IF v_rappen > 0 THEN
        INSERT INTO ledger_line (tenant_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency)
        VALUES (v_tenant, v_entry, v_money, v_rappen, 0, v_currency), (v_tenant, v_entry, v_counter, 0, v_rappen, v_currency);
    ELSIF v_rappen < 0 THEN
        INSERT INTO ledger_line (tenant_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency)
        VALUES (v_tenant, v_entry, v_counter, -v_rappen, 0, v_currency), (v_tenant, v_entry, v_money, 0, -v_rappen, v_currency);
    END IF;
    RETURN v_entry;
END
$$
"""

POST_TRANSACTION_0740 = POST_TRANSACTION.replace(", currency)", ")").replace(", v_currency)", ")").replace(
    "SELECT tenant_id, currency_label INTO v_tenant, v_currency", "SELECT tenant_id INTO v_tenant"
)

LINE_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_line_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
    v_date date;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.tenant_id = OLD.tenant_id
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
        -- Nur die Währungsbezeichnung nachziehen (Konto bzw. Organisation umbenannt, Trigger
        -- trg_finance_account_currency): auch in abgeschlossenen Jahren erlaubt, es wird nichts
        -- umgerechnet (0880). Ein direktes UPDATE (Tiefe 1) oder ein anderer Wert bleibt gesperrt.
        RETURN NEW;
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT tenant_id, entry_date INTO v_tenant, v_date FROM ledger_entry WHERE id = OLD.entry_id;
        -- Buchung bzw. Mandant gerade gelöscht (Kaskade): erlaubt.
        IF v_tenant IS NOT NULL AND public.hocx_fiscal_year_closed(v_tenant, v_date) THEN
            RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    SELECT tenant_id, entry_date INTO v_tenant, v_date FROM ledger_entry WHERE id = NEW.entry_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'ledger_line_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM ledger_account WHERE id = NEW.ledger_account_id AND tenant_id = NEW.tenant_id) THEN
        RAISE EXCEPTION 'ledger_line_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF public.hocx_fiscal_year_closed(v_tenant, v_date) THEN
        RAISE EXCEPTION 'fiscal_year_closed' USING ERRCODE = 'HX001';
    END IF;
    RETURN NEW;
END
$$
"""

LINE_GUARD_0740 = LINE_GUARD.split("    IF TG_OP = 'UPDATE'\n       AND NEW.tenant_id", 1)[0] + "    IF TG_OP IN ('UPDATE', 'DELETE') THEN" + LINE_GUARD.split(
    "        RETURN NEW;\n    END IF;\n    IF TG_OP IN ('UPDATE', 'DELETE') THEN", 1
)[1]

BALANCED = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_entry_balanced() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_entry bigint;
BEGIN
    v_entry := CASE WHEN TG_OP = 'DELETE' THEN OLD.entry_id ELSE NEW.entry_id END;
    IF NOT EXISTS (SELECT 1 FROM ledger_entry WHERE id = v_entry) THEN
        RETURN NULL;
    END IF;
    -- Soll = Haben je Währung (0880): Beträge verschiedener Währungen gleichen sich nie aus.
    IF EXISTS (
        SELECT 1 FROM ledger_line WHERE entry_id = v_entry
         GROUP BY currency HAVING sum(debit_rappen) <> sum(credit_rappen)
    ) THEN
        RAISE EXCEPTION 'ledger_entry_unbalanced' USING ERRCODE = 'HX004';
    END IF;
    RETURN NULL;
END
$$
"""

BALANCED_0740 = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_entry_balanced() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_entry bigint;
    v_diff bigint;
BEGIN
    v_entry := CASE WHEN TG_OP = 'DELETE' THEN OLD.entry_id ELSE NEW.entry_id END;
    IF NOT EXISTS (SELECT 1 FROM ledger_entry WHERE id = v_entry) THEN
        RETURN NULL;
    END IF;
    SELECT COALESCE(sum(debit_rappen) - sum(credit_rappen), 0) INTO v_diff FROM ledger_line WHERE entry_id = v_entry;
    IF v_diff <> 0 THEN
        RAISE EXCEPTION 'ledger_entry_unbalanced' USING ERRCODE = 'HX004';
    END IF;
    RETURN NULL;
END
$$
"""

# Schnappschuss der Kontennamen eines Geschäftsjahres: alle Konten mit Zeilen bis zum Jahresende
# (Anfangsbestände und Bewegungen) plus alle Geldkonten. SECURITY INVOKER (RLS des Aufrufers).
SNAPSHOT = """
CREATE FUNCTION public.hocx_fiscal_year_snapshot(p_year bigint) RETURNS jsonb
    LANGUAGE sql STABLE SET search_path = public
AS $$
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
               'account_id', la.id,
               'kind', la.kind,
               'number', la.number,
               'name', la.name,
               'template_key', la.template_key,
               'finance_account_id', la.finance_account_id,
               'finance_account_name', fa.name
           ) ORDER BY la.id), '[]'::jsonb)
      FROM fiscal_year fy
      JOIN ledger_account la ON la.tenant_id = fy.tenant_id
      LEFT JOIN finance_account fa ON fa.id = la.finance_account_id
     WHERE fy.id = p_year
       AND (la.finance_account_id IS NOT NULL
            OR EXISTS (
                SELECT 1 FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id
                 WHERE l.ledger_account_id = la.id AND e.entry_date <= fy.end_date
            ))
$$
"""

CURRENCY_SYNC = """
CREATE FUNCTION public.hocx_finance_account_currency() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF NEW.currency_label IS DISTINCT FROM OLD.currency_label THEN
        UPDATE ledger_line l SET currency = NEW.currency_label
          FROM ledger_entry e JOIN finance_transaction t ON t.id = e.finance_transaction_id
         WHERE l.entry_id = e.id AND t.account_id = NEW.id AND l.currency IS DISTINCT FROM NEW.currency_label;
    END IF;
    RETURN NULL;
END
$$
"""


def upgrade() -> None:
    # ── 1./2. Geschäftsjahre ─────────────────────────────────────────────────────
    op.execute(
        """
        ALTER TABLE fiscal_year
            ADD COLUMN account_snapshot jsonb,
            ADD COLUMN assumed boolean NOT NULL DEFAULT false
        """
    )
    op.execute("UPDATE fiscal_year SET assumed = true WHERE end_date < (created_at AT TIME ZONE 'Europe/Zurich')::date")
    op.execute(SNAPSHOT)
    op.execute("UPDATE fiscal_year SET account_snapshot = public.hocx_fiscal_year_snapshot(id) WHERE status = 'closed'")
    op.execute(
        "ALTER TABLE fiscal_year ADD CONSTRAINT ck_fiscal_year_snapshot CHECK (status = 'closed' OR account_snapshot IS NULL)"
    )

    # ── 3. Bussen zurückerstatten ────────────────────────────────────────────────
    for table, status_check in (("attendance_fine", "attendance_fine_status_check"), ("todo_fine", "ck_todo_fine_status")):
        op.execute(
            f"""
            ALTER TABLE {table}
                ADD COLUMN refunded_at timestamptz,
                ADD COLUMN refunded_by_user_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
                ADD COLUMN refund_reason text,
                ADD COLUMN refund_transaction_id bigint REFERENCES finance_transaction(id) ON DELETE SET NULL
            """  # sql-ok: feste Tabellennamen
        )
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {status_check}")  # sql-ok: feste Namen
        if table == "attendance_fine":
            op.execute("ALTER TABLE attendance_fine DROP CONSTRAINT IF EXISTS ck_attendance_fine_status")
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {status_check} "  # sql-ok: feste Namen
            "CHECK (status IN ('pending', 'collected', 'deleted', 'refunded'))"
        )
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_refund_reason CHECK ("  # sql-ok: feste Namen
            "status <> 'refunded' OR (refund_reason IS NOT NULL AND btrim(refund_reason) <> '' AND refunded_at IS NOT NULL))"
        )
        op.execute(f"CREATE INDEX idx_{table}_refunded_by ON {table} (refunded_by_user_id)")  # sql-ok: feste Namen
        op.execute(f"CREATE INDEX idx_{table}_refund_transaction ON {table} (refund_transaction_id)")  # sql-ok: feste Namen

    # ── 4. Währung je Hauptbuchzeile ─────────────────────────────────────────────
    # Das Deploy fährt 0860 und diese Migration in EINER Transaktion: die Übernahme in 0860 hat Ereignisse
    # des zurückgestellten Constraint-Triggers trg_ledger_line_balanced eingereiht, und ALTER TABLE /
    # ENABLE|DISABLE TRIGGER scheitern sonst mit «pending trigger events» (Lehre 1.13.1, 0790).
    op.execute("SET CONSTRAINTS trg_ledger_line_balanced IMMEDIATE")
    op.execute("ALTER TABLE ledger_line ADD COLUMN currency text")
    op.execute(LINE_GUARD)
    # Übernahme: Guard kurz aus (sonst bräuchte die Ausnahme Trigger-Tiefe > 1; abgeschlossene Jahre
    # bekommen hier nur die Bezeichnung ihres Kontos)
    op.execute("ALTER TABLE ledger_line DISABLE TRIGGER trg_ledger_line_guard")
    op.execute(
        """
        UPDATE ledger_line l SET currency = fa.currency_label
          FROM ledger_entry e
          JOIN finance_transaction t ON t.id = e.finance_transaction_id
          JOIN finance_account fa ON fa.id = t.account_id
         WHERE l.entry_id = e.id
        """
    )
    # Ohne einfache Buchung (Buchhaltung, später): Organisationswährung
    op.execute(
        "UPDATE ledger_line l SET currency = t.finance_currency FROM tenant t WHERE t.id = l.tenant_id AND l.currency IS NULL"
    )
    op.execute("ALTER TABLE ledger_line ENABLE TRIGGER trg_ledger_line_guard")
    op.execute("SET CONSTRAINTS trg_ledger_line_balanced DEFERRED")
    op.execute("ALTER TABLE ledger_line ALTER COLUMN currency SET NOT NULL")
    op.execute(
        "ALTER TABLE ledger_line ADD CONSTRAINT ck_ledger_line_currency CHECK (char_length(btrim(currency)) BETWEEN 1 AND 20)"
    )
    op.execute(POST_TRANSACTION)
    op.execute(BALANCED)
    op.execute(CURRENCY_SYNC)
    op.execute(
        "CREATE TRIGGER trg_finance_account_currency AFTER UPDATE OF currency_label ON finance_account "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_account_currency()"
    )


def downgrade() -> None:
    op.execute("SET CONSTRAINTS trg_ledger_line_balanced IMMEDIATE")  # keine ausstehenden Ereignisse beim Umbau
    op.execute("DROP TRIGGER IF EXISTS trg_finance_account_currency ON finance_account")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_account_currency()")
    op.execute(BALANCED_0740)
    op.execute(POST_TRANSACTION_0740)
    op.execute(LINE_GUARD_0740)
    op.execute("ALTER TABLE ledger_line DROP CONSTRAINT IF EXISTS ck_ledger_line_currency, DROP COLUMN IF EXISTS currency")
    for table, status_check in (("attendance_fine", "attendance_fine_status_check"), ("todo_fine", "ck_todo_fine_status")):
        # Zurückerstattete Bussen kennt die alte Version nicht: als einkassiert zurücklassen (die
        # Gegenbuchung bleibt als gewöhnliches Storno bestehen).
        op.execute(f"UPDATE {table} SET status = 'collected' WHERE status = 'refunded'")  # sql-ok: feste Namen
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS ck_{table}_refund_reason")  # sql-ok: feste Namen
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {status_check}")  # sql-ok: feste Namen
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {status_check} CHECK (status IN ('pending', 'collected', 'deleted'))"  # sql-ok: feste Namen
        )
        op.execute(
            f"ALTER TABLE {table} DROP COLUMN IF EXISTS refund_transaction_id, DROP COLUMN IF EXISTS refund_reason, "  # sql-ok: feste Namen
            "DROP COLUMN IF EXISTS refunded_by_user_id, DROP COLUMN IF EXISTS refunded_at"
        )
    op.execute("ALTER TABLE fiscal_year DROP CONSTRAINT IF EXISTS ck_fiscal_year_snapshot")
    op.execute("ALTER TABLE fiscal_year DROP COLUMN IF EXISTS account_snapshot, DROP COLUMN IF EXISTS assumed")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_fiscal_year_snapshot(bigint)")
    op.execute("SET CONSTRAINTS trg_ledger_line_balanced DEFERRED")
