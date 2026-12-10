"""Finanz-Fundament 1.13, Teil 1: Hauptbuch im Hintergrund, Geschäftsjahre, Storno.

Die einfache Buchung (``finance_transaction``, «Milchbüchlein») bleibt die Erfassung. Jede Buchung
wird zusätzlich als Soll/Haben ins Hauptbuch gespiegelt - so ist beim späteren Einschalten der
Buchhaltung (Feature ``finance.ledger``, 1.14) nichts umzuwandeln.

Neue Tabellen (alle mit ``tenant_id`` NOT NULL und RLS ``tenant_isolation``; der Claude-Connector
bekommt keine Rechte - Claude-Zugriff bleibt ohne Finanzen):

- ``ledger_account``: Konten des Hauptbuchs. Geldkonten (Kasse/Bank) sind Aktivkonten mit
  ``finance_account_id``; Kategorien sind Ertrags-/Aufwandkonten (bzw. ``clearing`` für Umbuchungen
  zwischen Geldkonten). Vorlagen-Konten tragen ``template_key`` und keinen Namen (die Oberfläche
  übersetzt ``finances.categories.templates.<key>``); ein eigener Name übersteuert.
- ``ledger_entry`` (Buchung) und ``ledger_line`` (Soll-/Habenzeile in Rappen, bigint). Eine
  Buchung gleicht sich immer aus (Soll = Haben), geprüft per verzögertem Constraint-Trigger.
- ``fiscal_year``: feste Geschäftsjahre am Hauptzyklus (Beginn, Ende, Status offen/abgeschlossen).
  ``cycle_config_id`` ohne Kaskade: ein Zyklus mit Geschäftsjahren lässt sich nicht löschen.

``finance_transaction`` bekommt ``category_id`` (Kategorie = Gegenkonto), ``reversal_of_id`` und
``reversal_reason`` (Storno statt Löschen nach dem Abschluss: Gegenbuchung mit Verweis und Grund).

Datenbank-Schutz (zusätzlich zu den Prüfungen in der App):

- ``hocx_finance_tx_ledger`` spiegelt jede Buchung ins Hauptbuch (anlegen/ändern; Löschen per
  Kaskade). Ohne Kategorie geht der Betrag auf «Übrige Einnahmen» bzw. «Übrige Ausgaben».
- Bussen buchen automatisch auf die Kategorie «Bussen»: Trigger auf ``attendance_fine`` und
  ``todo_fine`` setzt beim Einkassieren die Kategorie der Buchung (idempotent, nur wenn leer).
- Buchungen und Hauptbuchzeilen bis zum Ende des zuletzt abgeschlossenen Geschäftsjahres sind
  unveränderlich (Fehlercode ``HX001``), auch rückdatierte vor dem ersten Jahr. Ausnahme ist nur die
  Kaskade beim Löschen eines Kontos bzw. Mandanten. Die Prüfung nimmt eine geteilte Advisory-Sperre
  je Mandant; Abschliessen nimmt sie exklusiv und wartet so auf laufende Buchungen.

Übernahme der bisherigen Buchungen (idempotent): Kontenrahmen je Mandant mit Geldkonten anlegen,
eingezogene Bussen auf «Bussen» setzen, jede noch nicht gespiegelte Buchung buchen. Danach prüft
die Migration je Geldkonto Saldo vorher (Summe der Buchungen) = nachher (Soll - Haben) und schreibt
je Mandant einen Zähler-Eintrag ins Audit-Log (``finance.ledger_backfill``). Dieselbe Übernahme
läuft bei Bedarf erneut mit ``python -m app.finance_cli ledger-backfill`` (RUNBOOK).

Revision ID: 0860_finance_ledger
Revises: 0850_font_license_confirm
Create Date: 2026-12-04
"""

from __future__ import annotations

from alembic import op

revision = "0860_finance_ledger"
down_revision = "0850_font_license_confirm"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

TABLES = ("ledger_account", "ledger_entry", "ledger_line", "fiscal_year")

# Kontenrahmen-Vorlage «Organisation (minimal)» - feste Kopie, eine Migration ändert sich nie mehr.
# (template_key, kind, number, sort_index, is_system). Die Liste für die Oberfläche/weitere Vorlagen
# steht in app/services/ledger_templates.py.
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
        f"(p_tenant, {lit(kind)}, {lit(number)}, {lit(key)}, {sort}, {'true' if system else 'false'})"
        for key, kind, number, sort, system in MINIMAL_CHART
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ledger_account (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            kind text NOT NULL,
            number text,
            name text,
            template_key text,
            finance_account_id bigint REFERENCES finance_account(id) ON DELETE CASCADE,
            is_system boolean NOT NULL DEFAULT false,
            is_archived boolean NOT NULL DEFAULT false,
            sort_index integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_ledger_account_public_id UNIQUE (public_id),
            CONSTRAINT uq_ledger_account_finance_account UNIQUE (finance_account_id),
            CONSTRAINT ck_ledger_account_kind CHECK (kind IN ('asset', 'liability', 'equity', 'income', 'expense', 'clearing')),
            CONSTRAINT ck_ledger_account_label CHECK (name IS NOT NULL OR template_key IS NOT NULL OR finance_account_id IS NOT NULL),
            CONSTRAINT ck_ledger_account_money CHECK (finance_account_id IS NULL OR kind = 'asset'),
            CONSTRAINT ck_ledger_account_name_len CHECK (name IS NULL OR char_length(name) BETWEEN 1 AND 120),
            CONSTRAINT ck_ledger_account_number_len CHECK (number IS NULL OR char_length(number) BETWEEN 1 AND 12)
        )
        """
    )
    op.execute("CREATE INDEX idx_ledger_account_tenant ON ledger_account (tenant_id, kind)")
    op.execute(
        "CREATE UNIQUE INDEX uq_ledger_account_template ON ledger_account (tenant_id, template_key) WHERE template_key IS NOT NULL"
    )

    op.execute(
        """
        CREATE TABLE ledger_entry (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            entry_date date NOT NULL,
            description text NOT NULL,
            source text NOT NULL DEFAULT 'simple',
            finance_transaction_id bigint REFERENCES finance_transaction(id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_ledger_entry_public_id UNIQUE (public_id),
            CONSTRAINT uq_ledger_entry_transaction UNIQUE (finance_transaction_id),
            CONSTRAINT ck_ledger_entry_source CHECK (source IN ('simple', 'reversal', 'journal'))
        )
        """
    )
    op.execute("CREATE INDEX idx_ledger_entry_tenant_date ON ledger_entry (tenant_id, entry_date)")

    op.execute(
        """
        CREATE TABLE ledger_line (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            entry_id bigint NOT NULL REFERENCES ledger_entry(id) ON DELETE CASCADE,
            ledger_account_id bigint NOT NULL REFERENCES ledger_account(id),
            debit_rappen bigint NOT NULL DEFAULT 0,
            credit_rappen bigint NOT NULL DEFAULT 0,
            CONSTRAINT ck_ledger_line_amounts CHECK (
                debit_rappen >= 0 AND credit_rappen >= 0 AND ((debit_rappen > 0) <> (credit_rappen > 0))
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_ledger_line_entry ON ledger_line (entry_id)")
    op.execute("CREATE INDEX idx_ledger_line_account ON ledger_line (ledger_account_id)")
    op.execute("CREATE INDEX idx_ledger_line_tenant ON ledger_line (tenant_id)")

    op.execute(
        """
        CREATE TABLE fiscal_year (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            cycle_config_id bigint REFERENCES cycle_config(id),
            start_date date NOT NULL,
            end_date date NOT NULL,
            label text NOT NULL,
            status text NOT NULL DEFAULT 'open',
            closed_at timestamptz,
            closed_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            reopened_at timestamptz,
            reopened_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            reopen_reason text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_fiscal_year_public_id UNIQUE (public_id),
            CONSTRAINT uq_fiscal_year_start UNIQUE (tenant_id, start_date),
            CONSTRAINT ck_fiscal_year_range CHECK (end_date >= start_date),
            CONSTRAINT ck_fiscal_year_status CHECK (status IN ('open', 'closed')),
            CONSTRAINT ck_fiscal_year_closed CHECK (status <> 'closed' OR closed_at IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX idx_fiscal_year_tenant_range ON fiscal_year (tenant_id, start_date, end_date)")
    op.execute("CREATE INDEX idx_fiscal_year_cycle ON fiscal_year (cycle_config_id) WHERE cycle_config_id IS NOT NULL")

    op.execute(
        """
        ALTER TABLE finance_transaction
            ADD COLUMN category_id bigint REFERENCES ledger_account(id),
            ADD COLUMN reversal_of_id bigint REFERENCES finance_transaction(id),
            ADD COLUMN reversal_reason text,
            ADD CONSTRAINT ck_finance_tx_reversal_reason CHECK (
                reversal_of_id IS NULL OR (reversal_reason IS NOT NULL AND btrim(reversal_reason) <> '')
            )
        """
    )
    op.execute("CREATE INDEX idx_finance_transaction_category ON finance_transaction (category_id) WHERE category_id IS NOT NULL")
    op.execute(
        "CREATE UNIQUE INDEX uq_finance_transaction_reversal ON finance_transaction (reversal_of_id) WHERE reversal_of_id IS NOT NULL"
    )

    for table in TABLES:
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Tabellennamen/Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabellennamen

    # ── Funktionen ─────────────────────────────────────────────────────────────
    # Alle SECURITY INVOKER (laufen mit den Rechten und dem RLS-Kontext des Aufrufers).
    op.execute(
        f"""
        CREATE FUNCTION public.hocx_ledger_ensure_chart(p_tenant bigint) RETURNS void
            LANGUAGE plpgsql SET search_path = public
        AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM ledger_account WHERE tenant_id = p_tenant AND template_key = 'other_expense') THEN
                RETURN;
            END IF;
            INSERT INTO ledger_account (tenant_id, kind, number, template_key, sort_index, is_system)
            VALUES {_chart_values()}
            ON CONFLICT (tenant_id, template_key) WHERE template_key IS NOT NULL DO NOTHING;
        END
        $$
        """  # sql-ok: feste Literale aus dieser Migration
    )
    op.execute(
        """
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
    )
    op.execute(
        """
        CREATE FUNCTION public.hocx_fiscal_year_closed(p_tenant bigint, p_date date) RETURNS boolean
            LANGUAGE plpgsql SET search_path = public
        AS $$
        DECLARE
            v_closed_until date;
        BEGIN
            -- Geteilte Sperre im Namensraum der Geschäftsjahre (fiscal_year_service,
            -- FISCAL_YEAR_LOCK_NAMESPACE): Abschliessen/Anlegen nehmen sie exklusiv und warten so
            -- auf laufende Buchungen; diese Prüfung sieht danach den neuen Stand.
            PERFORM pg_advisory_xact_lock_shared(909100074, p_tenant::integer);
            -- Abschlüsse laufen lückenlos von alt nach neu: alles bis zum Ende des zuletzt
            -- abgeschlossenen Jahres ist fest - auch Daten vor dem ersten angelegten Jahr
            -- (Rückdatieren) und unabhängig von überlappenden Einträgen.
            SELECT max(end_date) INTO v_closed_until FROM fiscal_year
             WHERE tenant_id = p_tenant AND status = 'closed';
            RETURN v_closed_until IS NOT NULL AND p_date <= v_closed_until;
        END
        $$
        """
    )
    # Bucht eine einfache Buchung ins Hauptbuch (neu oder ersetzt die Zeilen). Aufgerufen vom Trigger
    # und von der Übernahme bestehender Buchungen.
    op.execute(
        """
        CREATE FUNCTION public.hocx_ledger_post_transaction(p_tx bigint) RETURNS bigint
            LANGUAGE plpgsql SET search_path = public
        AS $$
        DECLARE
            v_tx finance_transaction%ROWTYPE;
            v_tenant bigint;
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
            SELECT tenant_id INTO v_tenant FROM finance_account WHERE id = v_tx.account_id;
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
                INSERT INTO ledger_line (tenant_id, entry_id, ledger_account_id, debit_rappen, credit_rappen)
                VALUES (v_tenant, v_entry, v_money, v_rappen, 0), (v_tenant, v_entry, v_counter, 0, v_rappen);
            ELSIF v_rappen < 0 THEN
                INSERT INTO ledger_line (tenant_id, entry_id, ledger_account_id, debit_rappen, credit_rappen)
                VALUES (v_tenant, v_entry, v_counter, -v_rappen, 0), (v_tenant, v_entry, v_money, 0, -v_rappen);
            END IF;
            RETURN v_entry;
        END
        $$
        """
    )

    # ── Trigger: Spiegelung, Unveränderlichkeit, Ausgleich, Bussen ───────────────
    op.execute(
        """
        CREATE FUNCTION public.hocx_finance_tx_ledger() RETURNS trigger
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
    )
    op.execute(
        "CREATE TRIGGER trg_finance_tx_ledger AFTER INSERT OR UPDATE ON finance_transaction "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_tx_ledger()"
    )
    op.execute(
        """
        CREATE FUNCTION public.hocx_finance_tx_guard() RETURNS trigger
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
                -- Nur Verknüpfungen (z. B. protocol_id beim Löschen eines Protokolls): erlaubt.
                RETURN NEW;
            END IF;
            IF TG_OP IN ('UPDATE', 'DELETE') THEN
                SELECT tenant_id INTO v_tenant FROM finance_account WHERE id = OLD.account_id;
                -- Konto bzw. Mandant wird gerade gelöscht (Kaskade): erlaubt.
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
    )
    op.execute(
        "CREATE TRIGGER trg_finance_tx_guard BEFORE INSERT OR UPDATE OR DELETE ON finance_transaction "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_tx_guard()"
    )
    op.execute(
        """
        CREATE FUNCTION public.hocx_ledger_entry_guard() RETURNS trigger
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
    )
    op.execute(
        "CREATE TRIGGER trg_ledger_entry_guard BEFORE INSERT OR UPDATE OR DELETE ON ledger_entry "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_entry_guard()"
    )
    op.execute(
        """
        CREATE FUNCTION public.hocx_ledger_line_guard() RETURNS trigger
            LANGUAGE plpgsql SET search_path = public
        AS $$
        DECLARE
            v_tenant bigint;
            v_date date;
        BEGIN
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
    )
    op.execute(
        "CREATE TRIGGER trg_ledger_line_guard BEFORE INSERT OR UPDATE OR DELETE ON ledger_line "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_line_guard()"
    )
    op.execute(
        """
        CREATE FUNCTION public.hocx_ledger_entry_balanced() RETURNS trigger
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
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_ledger_line_balanced AFTER INSERT OR UPDATE OR DELETE ON ledger_line "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_entry_balanced()"
    )
    op.execute(
        """
        CREATE FUNCTION public.hocx_fine_tx_category() RETURNS trigger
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
    )
    for table in ("attendance_fine", "todo_fine"):
        op.execute(
            f"CREATE TRIGGER trg_{table}_ledger AFTER INSERT OR UPDATE OF collected_transaction_id ON {table} "  # sql-ok: feste Tabellennamen
            "FOR EACH ROW WHEN (NEW.collected_transaction_id IS NOT NULL) EXECUTE FUNCTION public.hocx_fine_tx_category()"
        )

    # ── Übernahme der bisherigen Buchungen ───────────────────────────────────────
    op.execute("SELECT public.hocx_ledger_ensure_chart(t.tenant_id) FROM (SELECT DISTINCT tenant_id FROM finance_account) t")
    op.execute(
        "SELECT public.hocx_ledger_money_account(fa.id, fa.tenant_id) FROM finance_account fa"
    )
    # Eingezogene Bussen → Kategorie «Bussen» (feuert die Spiegelung für genau diese Buchungen)
    op.execute(
        """
        UPDATE finance_transaction ft
           SET category_id = la.id
          FROM finance_account fa, ledger_account la
         WHERE fa.id = ft.account_id
           AND la.tenant_id = fa.tenant_id
           AND la.template_key = 'fines'
           AND ft.category_id IS NULL
           AND (EXISTS (SELECT 1 FROM attendance_fine af WHERE af.collected_transaction_id = ft.id)
                OR EXISTS (SELECT 1 FROM todo_fine tf WHERE tf.collected_transaction_id = ft.id))
        """
    )
    op.execute(
        """
        SELECT public.hocx_ledger_post_transaction(ft.id)
          FROM finance_transaction ft
         WHERE NOT EXISTS (SELECT 1 FROM ledger_entry e WHERE e.finance_transaction_id = ft.id)
         ORDER BY ft.id
        """
    )
    # Saldo vorher = nachher je Geldkonto, sonst bricht die Migration ab (nichts wird übernommen).
    op.execute(
        """
        DO $$
        DECLARE
            v_bad integer;
        BEGIN
            SELECT count(*) INTO v_bad
              FROM finance_account fa
              LEFT JOIN ledger_account la ON la.finance_account_id = fa.id
             WHERE COALESCE((SELECT sum(round(ft.amount * 100))::bigint FROM finance_transaction ft WHERE ft.account_id = fa.id), 0)
                <> COALESCE((SELECT sum(l.debit_rappen - l.credit_rappen) FROM ledger_line l WHERE l.ledger_account_id = la.id), 0);
            IF v_bad > 0 THEN
                RAISE EXCEPTION 'Hauptbuch-Übernahme: % Konto/Konten mit abweichendem Saldo', v_bad;
            END IF;
        END
        $$
        """
    )
    op.execute(
        """
        INSERT INTO audit_log (tenant_id, action, entity_type, details_json)
        SELECT fa.tenant_id, 'finance.ledger_backfill', 'tenant',
               jsonb_build_object(
                   'migration', '0860_finance_ledger',
                   'accounts', count(DISTINCT fa.id),
                   'transactions', count(ft.id),
                   'entries', (SELECT count(*) FROM ledger_entry e WHERE e.tenant_id = fa.tenant_id),
                   'fine_transactions', count(ft.id) FILTER (
                       WHERE ft.category_id IN (SELECT id FROM ledger_account WHERE tenant_id = fa.tenant_id AND template_key = 'fines')
                   ),
                   'balance_rappen', COALESCE(sum(round(ft.amount * 100))::bigint, 0)
               )
          FROM finance_account fa
          LEFT JOIN finance_transaction ft ON ft.account_id = fa.id
         GROUP BY fa.tenant_id
        """
    )


def downgrade() -> None:
    # Ausstehende Ereignisse des zurückgestellten Triggers vor dem Entfernen der Tabellen ausführen
    # (sonst «cannot DROP TABLE … pending trigger events» bei einem Rückbau in derselben Transaktion).
    op.execute("SET CONSTRAINTS trg_ledger_line_balanced IMMEDIATE")
    for table in ("attendance_fine", "todo_fine"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_ledger ON {table}")  # sql-ok: feste Tabellennamen
    op.execute("DROP TRIGGER IF EXISTS trg_finance_tx_ledger ON finance_transaction")
    op.execute("DROP TRIGGER IF EXISTS trg_finance_tx_guard ON finance_transaction")
    op.execute("DROP INDEX IF EXISTS uq_finance_transaction_reversal")
    op.execute("DROP INDEX IF EXISTS idx_finance_transaction_category")
    op.execute(
        "ALTER TABLE finance_transaction DROP CONSTRAINT IF EXISTS ck_finance_tx_reversal_reason, "
        "DROP COLUMN IF EXISTS reversal_reason, DROP COLUMN IF EXISTS reversal_of_id, DROP COLUMN IF EXISTS category_id"
    )
    op.execute("DROP TABLE IF EXISTS ledger_line")
    op.execute("DROP TABLE IF EXISTS ledger_entry")
    op.execute("DROP TABLE IF EXISTS ledger_account")
    op.execute("DROP TABLE IF EXISTS fiscal_year")
    for function in (
        "hocx_fine_tx_category()",
        "hocx_ledger_entry_balanced()",
        "hocx_ledger_line_guard()",
        "hocx_ledger_entry_guard()",
        "hocx_finance_tx_guard()",
        "hocx_finance_tx_ledger()",
        "hocx_ledger_post_transaction(bigint)",
        "hocx_fiscal_year_closed(bigint, date)",
        "hocx_ledger_money_account(bigint, bigint)",
        "hocx_ledger_ensure_chart(bigint)",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS public.{function}")  # sql-ok: feste Funktionsnamen
