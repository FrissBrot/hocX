"""Finanzbeschluss → Budget → Ausgaben (hocX 1.18, Finanz-Grossausbau Paket 2).

Baut auf dem Budget-Kern (1850) auf und bringt die im Kern vorgesehenen Verknüpfungen:

- Tabelle ``finance_decision``: ein **Finanzbeschluss**, der zu genau einem Protokoll-Element
  (``protocol_element_id``, Element-Typ 18 ``finance_decision``) gehört und ein **Budget schafft** –
  er budgetiert ein Ertrags-/Aufwandkonto **oder** eine -Gruppe (``ledger_account_id``) im Buch
  (``book_id``) und Geschäftsjahr (``fiscal_year_id``) mit einem Betrag in Rappen
  (``amount_rappen`` bigint, nie Float, CHECK ≥ 0). ``status`` (draft|decided): beim Abschluss des
  Protokolls wird der Beschluss eingefroren (``decided``, ``decided_at``), wie andere Protokoll-Blöcke.
  ``tenant_id`` NOT NULL + RLS ``tenant_isolation`` + Entzug der eingeschränkten Rollen.
- Spalte ``budget_line.decision_id`` (Rückverweis Budgetzeile → Beschluss, ON DELETE CASCADE): die
  aus einem Beschluss abgeleitete Budgetzeile trägt diesen Verweis; eine Zeile mit ``decision_id``
  gilt als ``source = decision`` (manuelle Zeilen bleiben ``decision_id IS NULL``). CASCADE, damit die
  abgeleitete Budgetzeile mit dem Beschluss wegfällt - egal ob der Beschluss direkt gelöscht wird oder
  über das Protokoll-Element (keine verwaisten Zeilen, gleiche Wirkung auf beiden Wegen). Der Guard
  ``hocx_budget_line_guard`` erzwingt zusätzlich, dass eine verwiesene Budgetzeile dasselbe Konto und
  dasselbe Buch wie ihr Beschluss trägt (HX012).
- Spalte ``finance_transaction.decision_id`` (Ausgabe → Finanzbeschluss, ON DELETE SET NULL): eine
  Buchung kann einen Bezug zum Beschluss tragen. Trigger ``hocx_finance_tx_decision`` erzwingt, dass
  der Beschluss im selben Buch liegt (HX013); das Ist gegen den beschlossenen Betrag rechnet der
  Dienst unabhängig aus den Hauptbuch-Zeilen des Kontos (budget_service), nie aus diesem Tag.
- Guard ``hocx_finance_decision_guard`` (BEFORE INSERT/UPDATE): erzwingt Konto in demselben Buch wie
  der Beschluss (HX010), nur Ertrags-/Aufwandkonten (HX011) und Geschäftsjahr desselben Buchs (HX014);
  verlässt sich nicht auf die Angaben des Clients.
- Element-Typ 18 ``finance_decision`` (feste id, analog 0101_session_notes_element_type): ohne den
  Typ liesse sich der Protokoll-Block nicht anlegen.

Additiv: nur neue Spalten (nullbar) und eine neue Tabelle, keine Änderung an Bestandsdaten, kein
Backfill. Der Rundlauf (up → down → up) ist im Deploy-nahen Test geprüft
(backend/tests/test_migration_1860_finance_decision.py, Muster 1850).

Revision ID: 1860_finance_decision
Revises: 1850_budget_core
Create Date: 2026-12-18
"""

import sqlalchemy as sa
from alembic import op

revision = "1860_finance_decision"
down_revision = "1850_budget_core"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_RESTRICTED_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")

ELEMENT_TYPE_ID = 18
ELEMENT_TYPE_CODE = "finance_decision"
ELEMENT_TYPE_DESCRIPTION = "Finance decision block"

# BEFORE-Trigger des Beschlusses: erzwingt Konto im Buch des Beschlusses (HX010), nur Ertrags-/
# Aufwandkonten (HX011, Gruppen erlaubt) und Geschäftsjahr desselben Buchs (HX014). Wie beim
# Budget-Kern wird nichts aus der Client-Angabe übernommen, sondern streng geprüft.
FINANCE_DECISION_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_decision_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_acct_book bigint;
    v_acct_kind text;
    v_year_book bigint;
BEGIN
    SELECT book_id, kind INTO v_acct_book, v_acct_kind FROM public.ledger_account WHERE id = NEW.ledger_account_id;
    IF v_acct_book IS NULL THEN
        RAISE EXCEPTION 'Konto % nicht gefunden', NEW.ledger_account_id;
    END IF;
    IF v_acct_book <> NEW.book_id THEN
        RAISE EXCEPTION 'HX010: Beschlusskonto liegt in einem anderen Buch';
    END IF;
    IF v_acct_kind NOT IN ('income', 'expense') THEN
        RAISE EXCEPTION 'HX011: Finanzbeschluss nur auf Ertrags- und Aufwandkonten';
    END IF;
    SELECT book_id INTO v_year_book FROM public.fiscal_year WHERE id = NEW.fiscal_year_id;
    IF v_year_book IS NULL THEN
        RAISE EXCEPTION 'Geschäftsjahr % nicht gefunden', NEW.fiscal_year_id;
    END IF;
    IF v_year_book <> NEW.book_id THEN
        RAISE EXCEPTION 'HX014: Geschäftsjahr gehört zu einem anderen Buch';
    END IF;
    RETURN NEW;
END;
$$;
"""

# Buchung → Beschluss: der Beschluss muss im selben Buch liegen (HX013). book_id der Buchung setzt
# der Trigger hocx_finance_tx_book VORHER (alphabetisch 'book' < 'decision'), sodass NEW.book_id steht.
FINANCE_TX_DECISION_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_tx_decision() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_dec_book bigint;
BEGIN
    IF NEW.decision_id IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT book_id INTO v_dec_book FROM public.finance_decision WHERE id = NEW.decision_id;
    IF v_dec_book IS NULL THEN
        RAISE EXCEPTION 'Finanzbeschluss % nicht gefunden', NEW.decision_id;
    END IF;
    IF v_dec_book <> NEW.book_id THEN
        RAISE EXCEPTION 'HX013: Buchung und Finanzbeschluss gehören zu verschiedenen Büchern';
    END IF;
    RETURN NEW;
END;
$$;
"""

# Budget-Kern-Guard um den Beschluss-Rückverweis erweitert (HX012): eine Budgetzeile mit decision_id
# muss dasselbe Konto und dasselbe Buch wie ihr Beschluss tragen. Der übrige Rumpf ist identisch zu
# 1850 (tenant_id/book_id aus dem Budget ableiten, HX010/HX011); CREATE OR REPLACE, down() stellt
# die 1850-Fassung wieder her.
BUDGET_LINE_GUARD_V2 = """
CREATE OR REPLACE FUNCTION public.hocx_budget_line_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_tenant bigint;
    v_book bigint;
    v_acct_book bigint;
    v_acct_kind text;
    v_dec_book bigint;
    v_dec_account bigint;
BEGIN
    SELECT tenant_id, book_id INTO v_tenant, v_book FROM public.budget WHERE id = NEW.budget_id;
    IF v_tenant IS NULL THEN
        RAISE EXCEPTION 'Budget % nicht gefunden', NEW.budget_id;
    END IF;
    NEW.tenant_id := v_tenant;
    NEW.book_id := v_book;
    SELECT book_id, kind INTO v_acct_book, v_acct_kind FROM public.ledger_account WHERE id = NEW.ledger_account_id;
    IF v_acct_book IS NULL THEN
        RAISE EXCEPTION 'Konto % nicht gefunden', NEW.ledger_account_id;
    END IF;
    IF v_acct_book <> v_book THEN
        RAISE EXCEPTION 'HX010: Budgetkonto liegt in einem anderen Buch';
    END IF;
    IF v_acct_kind NOT IN ('income', 'expense') THEN
        RAISE EXCEPTION 'HX011: Budget nur auf Ertrags- und Aufwandkonten';
    END IF;
    IF NEW.decision_id IS NOT NULL THEN
        SELECT book_id, ledger_account_id INTO v_dec_book, v_dec_account
        FROM public.finance_decision WHERE id = NEW.decision_id;
        IF v_dec_book IS NULL THEN
            RAISE EXCEPTION 'Finanzbeschluss % nicht gefunden', NEW.decision_id;
        END IF;
        IF v_dec_book <> v_book OR v_dec_account <> NEW.ledger_account_id THEN
            RAISE EXCEPTION 'HX012: Budgetzeile passt nicht zu ihrem Finanzbeschluss';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
"""

# 1850-Fassung des Budget-Guards (ohne HX012) für das Downgrade.
BUDGET_LINE_GUARD_V1 = """
CREATE OR REPLACE FUNCTION public.hocx_budget_line_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_tenant bigint;
    v_book bigint;
    v_acct_book bigint;
    v_acct_kind text;
BEGIN
    SELECT tenant_id, book_id INTO v_tenant, v_book FROM public.budget WHERE id = NEW.budget_id;
    IF v_tenant IS NULL THEN
        RAISE EXCEPTION 'Budget % nicht gefunden', NEW.budget_id;
    END IF;
    NEW.tenant_id := v_tenant;
    NEW.book_id := v_book;
    SELECT book_id, kind INTO v_acct_book, v_acct_kind FROM public.ledger_account WHERE id = NEW.ledger_account_id;
    IF v_acct_book IS NULL THEN
        RAISE EXCEPTION 'Konto % nicht gefunden', NEW.ledger_account_id;
    END IF;
    IF v_acct_book <> v_book THEN
        RAISE EXCEPTION 'HX010: Budgetkonto liegt in einem anderen Buch';
    END IF;
    IF v_acct_kind NOT IN ('income', 'expense') THEN
        RAISE EXCEPTION 'HX011: Budget nur auf Ertrags- und Aufwandkonten';
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.finance_decision (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            fiscal_year_id bigint NOT NULL REFERENCES fiscal_year(id) ON DELETE CASCADE,
            protocol_element_id bigint NOT NULL REFERENCES protocol_element(id) ON DELETE CASCADE,
            ledger_account_id bigint NOT NULL REFERENCES ledger_account(id),
            title text NOT NULL,
            amount_rappen bigint NOT NULL,
            status text NOT NULL DEFAULT 'draft',
            decided_at timestamptz,
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_finance_decision_public_id UNIQUE (public_id),
            CONSTRAINT uq_finance_decision_element UNIQUE (protocol_element_id),
            CONSTRAINT ck_finance_decision_amount CHECK (amount_rappen >= 0),
            CONSTRAINT ck_finance_decision_status CHECK (status IN ('draft', 'decided')),
            CONSTRAINT ck_finance_decision_decided CHECK (status = 'draft' OR decided_at IS NOT NULL),
            CONSTRAINT ck_finance_decision_title CHECK (char_length(title) BETWEEN 1 AND 200),
            CONSTRAINT ck_finance_decision_note CHECK (note IS NULL OR char_length(note) <= 2000)
        )
        """
    )
    op.execute("CREATE INDEX idx_finance_decision_tenant ON public.finance_decision (tenant_id)")
    op.execute("CREATE INDEX idx_finance_decision_book ON public.finance_decision (book_id)")
    op.execute("CREATE INDEX idx_finance_decision_fiscal_year ON public.finance_decision (fiscal_year_id)")
    op.execute("CREATE INDEX idx_finance_decision_account ON public.finance_decision (ledger_account_id)")
    op.execute("CREATE INDEX idx_finance_decision_created_by ON public.finance_decision (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_finance_decision_updated_by ON public.finance_decision (updated_by) WHERE updated_by IS NOT NULL")

    op.execute("CREATE POLICY tenant_isolation ON public.finance_decision FOR ALL USING " f"{BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.finance_decision ENABLE ROW LEVEL SECURITY")
    for role in _RESTRICTED_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.finance_decision FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen

    op.execute(FINANCE_DECISION_GUARD)
    op.execute(
        "CREATE TRIGGER trg_finance_decision_guard BEFORE INSERT OR UPDATE ON public.finance_decision "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_decision_guard()"
    )

    # Budgetzeile → Beschluss (nullbar; CASCADE: die abgeleitete Zeile fällt mit dem Beschluss weg,
    # auf jedem Löschweg gleich - direkt oder über das Protokoll-Element).
    op.execute("ALTER TABLE public.budget_line ADD COLUMN decision_id bigint REFERENCES finance_decision(id) ON DELETE CASCADE")
    op.execute("CREATE INDEX idx_budget_line_decision ON public.budget_line (decision_id) WHERE decision_id IS NOT NULL")
    op.execute(BUDGET_LINE_GUARD_V2)

    # Buchung → Beschluss (nullbar; SET NULL). Eigener BEFORE-Trigger (nach trg_finance_tx_book).
    op.execute("ALTER TABLE public.finance_transaction ADD COLUMN decision_id bigint REFERENCES finance_decision(id) ON DELETE SET NULL")
    op.execute("CREATE INDEX idx_finance_transaction_decision ON public.finance_transaction (decision_id) WHERE decision_id IS NOT NULL")
    op.execute(FINANCE_TX_DECISION_GUARD)
    op.execute(
        # Auch bei UPDATE OF account_id, damit ein (künftiges) Umhängen des Kontos den Buch-Abgleich
        # erneut auslöst (trg_finance_tx_book läuft davor und setzt book_id neu).
        "CREATE TRIGGER trg_finance_tx_decision BEFORE INSERT OR UPDATE OF decision_id, book_id, account_id "
        "ON public.finance_transaction FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_tx_decision()"
    )

    # Element-Typ 18 (feste id, idempotent – analog 0101_session_notes_element_type).
    conn = op.get_bind()
    rows = {row.id: row.code for row in conn.execute(sa.text("SELECT id, code FROM element_type"))}
    if rows.get(ELEMENT_TYPE_ID) != ELEMENT_TYPE_CODE:
        if ELEMENT_TYPE_ID in rows:
            raise RuntimeError(f"element_type: id {ELEMENT_TYPE_ID} ist mit {rows[ELEMENT_TYPE_ID]!r} belegt - bitte manuell pruefen")
        if ELEMENT_TYPE_CODE in rows.values():
            raise RuntimeError(f"element_type: Code {ELEMENT_TYPE_CODE!r} existiert mit anderer id - bitte manuell pruefen")
        conn.execute(
            sa.text("INSERT INTO element_type (id, code, description) VALUES (:id, :code, :description)"),
            {"id": ELEMENT_TYPE_ID, "code": ELEMENT_TYPE_CODE, "description": ELEMENT_TYPE_DESCRIPTION},
        )
        conn.execute(sa.text(
            "SELECT setval(pg_get_serial_sequence('public.element_type', 'id'), (SELECT MAX(id) FROM element_type), true)"
        ))


def downgrade() -> None:
    conn = op.get_bind()
    # Blöcke des Typs: direkt am Protokollblock (protocol_element_block.element_type_id) bzw. über die
    # Elementdefinition der Vorlage (template_element_block → element_definition.element_type_id).
    in_use = conn.scalar(sa.text(
        "SELECT EXISTS (SELECT 1 FROM protocol_element_block WHERE element_type_id = :id)"
        " OR EXISTS (SELECT 1 FROM element_definition WHERE element_type_id = :id)"
    ), {"id": ELEMENT_TYPE_ID})
    if in_use:
        raise RuntimeError("element_type finance_decision wird noch von Bloecken verwendet - Downgrade abgebrochen")
    conn.execute(sa.text("DELETE FROM element_type WHERE id = :id AND code = :code"), {"id": ELEMENT_TYPE_ID, "code": ELEMENT_TYPE_CODE})

    op.execute("DROP TRIGGER IF EXISTS trg_finance_tx_decision ON public.finance_transaction")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_tx_decision()")
    op.execute("DROP INDEX IF EXISTS public.idx_finance_transaction_decision")
    op.execute("ALTER TABLE public.finance_transaction DROP COLUMN IF EXISTS decision_id")

    # Budget-Guard auf die 1850-Fassung zurück, dann die Spalte entfernen.
    op.execute("DROP INDEX IF EXISTS public.idx_budget_line_decision")
    op.execute("ALTER TABLE public.budget_line DROP COLUMN IF EXISTS decision_id")
    op.execute(BUDGET_LINE_GUARD_V1)

    op.execute("DROP TRIGGER IF EXISTS trg_finance_decision_guard ON public.finance_decision")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_decision_guard()")
    op.execute("DROP TABLE IF EXISTS public.finance_decision")
