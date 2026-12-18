"""Budget-Kern: Jahresbudget je Finanzbuch und Geschäftsjahr (hocX 1.18, Paket 1).

Fundament für die Folgepakete des Finanz-Grossausbaus (Finanzbeschluss→Budget→Ausgaben,
Projekt-/Lagerbudgets). Dieses Paket baut **nur** Budget/Ist je Jahr; Verknüpfungen zu
Finanzbeschluss bzw. Termin/Aufgabenpaket bringen die Folgepakete mit eigener Migration.

Neu:

- Tabelle ``budget`` (genau ein Budget je ``book_id`` + ``fiscal_year_id``, ``uq_budget_book_year``)
  mit ``tenant_id`` NOT NULL und RLS ``tenant_isolation``. ``source`` (manual|decision) ist schon jetzt
  vorgesehen, damit ein künftig aus einem Finanzbeschluss abgeleitetes Budget ohne Schemabruch passt.
- Tabelle ``budget_line`` (Budgetwert je Ertrags-/Aufwandkonto **oder** -Gruppe, Entscheid 18.12.:
  beide Ebenen) mit ``tenant_id``/``book_id`` (denormalisiert wie ``ledger_line``) und RLS. Betrag in
  Rappen (bigint, nie Float), CHECK ``amount_rappen >= 0``. Je Konto höchstens eine Zeile
  (``uq_budget_line_account``).
- Guard ``hocx_budget_line_guard`` (BEFORE INSERT/UPDATE): füllt/prüft ``tenant_id``/``book_id`` aus dem
  Budget, erzwingt dasselbe Buch wie das Konto (HX010) und lässt nur Konten der Art ``income``/``expense``
  zu (HX011). Budget auf Bilanzkonten gibt es (noch) nicht.

Das Ist (Soll=Haben-Bewegung je Konto/Gruppe im Jahr) rechnet der Dienst aus ``ledger_line`` desselben
Buchs; diese Migration ändert **keine** Bestandsdaten (nur neue, leere Tabellen) und braucht daher
keinen Backfill. Connector/Assistent/Abgabebox/Foto-Dienst bekommen keine Rechte (Regel
``no-claude-in-prod``; Budget-Zahlen für den KI-Assistenten folgen im Finanz-KI-Paket).

Revision ID: 1850_budget_core
Revises: 1840_assistant_quota_snapshot
Create Date: 2026-12-18
"""

from alembic import op

revision = "1850_budget_core"
down_revision = "1840_assistant_quota_snapshot"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_RESTRICTED_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")

# BEFORE-Trigger: leitet tenant_id/book_id aus dem Budget ab (kein Verlass auf die Angabe des Clients),
# erzwingt dasselbe Buch wie das Konto (HX010) und nur Ertrags-/Aufwandkonten (HX011). Gruppen sind
# erlaubt (Budget je Gruppe), tragen aber selbst keine Buchungen (HX005 im Kontenplan-Guard).
BUDGET_LINE_GUARD = """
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
        CREATE TABLE public.budget (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            fiscal_year_id bigint NOT NULL REFERENCES fiscal_year(id) ON DELETE CASCADE,
            source text NOT NULL DEFAULT 'manual',
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_budget_public_id UNIQUE (public_id),
            CONSTRAINT uq_budget_book_year UNIQUE (book_id, fiscal_year_id),
            CONSTRAINT ck_budget_source CHECK (source IN ('manual', 'decision')),
            CONSTRAINT ck_budget_note CHECK (note IS NULL OR char_length(note) <= 2000)
        )
        """
    )
    op.execute("CREATE INDEX idx_budget_tenant ON public.budget (tenant_id)")
    op.execute("CREATE INDEX idx_budget_book ON public.budget (book_id)")
    op.execute("CREATE INDEX idx_budget_fiscal_year ON public.budget (fiscal_year_id)")
    op.execute("CREATE INDEX idx_budget_created_by ON public.budget (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_budget_updated_by ON public.budget (updated_by) WHERE updated_by IS NOT NULL")

    op.execute(
        """
        CREATE TABLE public.budget_line (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            budget_id bigint NOT NULL REFERENCES budget(id) ON DELETE CASCADE,
            ledger_account_id bigint NOT NULL REFERENCES ledger_account(id) ON DELETE CASCADE,
            amount_rappen bigint NOT NULL,
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_budget_line_public_id UNIQUE (public_id),
            CONSTRAINT uq_budget_line_account UNIQUE (budget_id, ledger_account_id),
            CONSTRAINT ck_budget_line_amount CHECK (amount_rappen >= 0),
            CONSTRAINT ck_budget_line_note CHECK (note IS NULL OR char_length(note) <= 2000)
        )
        """
    )
    op.execute("CREATE INDEX idx_budget_line_tenant ON public.budget_line (tenant_id)")
    op.execute("CREATE INDEX idx_budget_line_budget ON public.budget_line (budget_id)")
    op.execute("CREATE INDEX idx_budget_line_account ON public.budget_line (ledger_account_id)")
    op.execute("CREATE INDEX idx_budget_line_created_by ON public.budget_line (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_budget_line_updated_by ON public.budget_line (updated_by) WHERE updated_by IS NOT NULL")

    for table in ("budget", "budget_line"):
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabellennamen
        for role in _RESTRICTED_ROLES:
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
            )  # sql-ok: feste Rollen- und Tabellennamen

    op.execute(BUDGET_LINE_GUARD)
    op.execute(
        "CREATE TRIGGER trg_budget_line_guard BEFORE INSERT OR UPDATE ON public.budget_line "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_budget_line_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_budget_line_guard ON public.budget_line")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_budget_line_guard()")
    op.execute("DROP TABLE IF EXISTS public.budget_line")
    op.execute("DROP TABLE IF EXISTS public.budget")
