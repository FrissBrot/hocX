"""Abschreibungen (Anlagegüter, Paket 4): finance_asset + finance_asset_depreciation

Revision ID: 1900_finance_asset_depreciation
Revises: 1890_task_package_budget
Create Date: 2026-12-19

Zwei neue Tabellen mit Mandantendaten (RLS ``tenant_isolation``), nur für die doppelte Buchhaltung
(Paket 4, 1.18):

- ``finance_asset``: Anlagegut (Anschaffungswert in Rappen, Datum, Nutzungsdauer, Anlage- und
  Abschreibungskonto, Buch). Der Trigger ``hocx_finance_asset_guard`` erzwingt Mandant/Buch der
  beiden Konten, die Kontoarten (Anlagekonto = Aktivkonto ohne Geldkonto, Abschreibungskonto =
  Aufwand), das doppische Buch und lässt die finanzrelevanten Felder nach der ersten Buchung nicht
  mehr ändern (HX014).
- ``finance_asset_depreciation``: je Anlage und Jahr höchstens eine aktive Jahresbuchung (Teilindex
  auf nicht stornierte Zeilen) – damit ist das Buchen idempotent. Der Trigger
  ``hocx_finance_asset_depreciation_guard`` hält Mandant/Buch gleich der Anlage.

Die Triggerfunktionen sind ``RETURNS trigger`` (kein ``REVOKE EXECUTE … FROM PUBLIC`` nötig); die
beiden Tabellen entziehen Connector/Assistent/Abgabebox/Foto-Dienst wie die übrigen Finanztabellen
jedes Recht.
"""

from alembic import op

revision = "1900_finance_asset_depreciation"
down_revision = "1890_task_package_budget"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Finanzrelevante Felder einer Anlage, die nach der ersten (nicht stornierten) Buchung fest sind.
_LOCKED_COLUMNS = (
    "book_id",
    "asset_account_id",
    "depreciation_account_id",
    "acquisition_value_rappen",
    "acquisition_date",
    "useful_life_years",
    "first_year_mode",
    "method",
)

ASSET_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_asset_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_book_tenant bigint;
    v_book_method text;
    v_asset_tenant bigint; v_asset_book bigint; v_asset_kind text; v_asset_money bigint;
    v_asset_group boolean; v_asset_archived boolean;
    v_depr_tenant bigint; v_depr_book bigint; v_depr_kind text;
    v_depr_group boolean; v_depr_archived boolean;
BEGIN
    -- Buch gehört zum Mandanten und ist doppisch (Kassenbuch kennt keine Abschreibung).
    SELECT tenant_id, method INTO v_book_tenant, v_book_method FROM finance_book WHERE id = NEW.book_id;
    IF v_book_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'finance_asset_book_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF v_book_method IS DISTINCT FROM 'double' THEN
        RAISE EXCEPTION 'finance_asset_not_double' USING ERRCODE = 'HX014';
    END IF;
    -- Anlagekonto: Aktivkonto desselben Mandanten/Buchs, kein Geldkonto, keine Gruppe, nicht archiviert.
    SELECT tenant_id, book_id, kind, finance_account_id, is_group, is_archived
      INTO v_asset_tenant, v_asset_book, v_asset_kind, v_asset_money, v_asset_group, v_asset_archived
      FROM ledger_account WHERE id = NEW.asset_account_id;
    IF v_asset_tenant IS DISTINCT FROM NEW.tenant_id OR v_asset_book IS DISTINCT FROM NEW.book_id THEN
        RAISE EXCEPTION 'finance_asset_account_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF v_asset_kind IS DISTINCT FROM 'asset' OR v_asset_money IS NOT NULL OR v_asset_group OR v_asset_archived THEN
        RAISE EXCEPTION 'finance_asset_account_invalid' USING ERRCODE = 'HX014';
    END IF;
    -- Abschreibungskonto: Aufwandkonto desselben Mandanten/Buchs, keine Gruppe, nicht archiviert.
    SELECT tenant_id, book_id, kind, is_group, is_archived
      INTO v_depr_tenant, v_depr_book, v_depr_kind, v_depr_group, v_depr_archived
      FROM ledger_account WHERE id = NEW.depreciation_account_id;
    IF v_depr_tenant IS DISTINCT FROM NEW.tenant_id OR v_depr_book IS DISTINCT FROM NEW.book_id THEN
        RAISE EXCEPTION 'finance_asset_account_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF v_depr_kind IS DISTINCT FROM 'expense' OR v_depr_group OR v_depr_archived THEN
        RAISE EXCEPTION 'finance_asset_account_invalid' USING ERRCODE = 'HX014';
    END IF;
    -- Nach der ersten nicht stornierten Buchung sind die finanzrelevanten Felder fest (sonst liefe der
    -- Plan gegen bereits gebuchte Jahre auseinander).
    IF TG_OP = 'UPDATE' AND (
            NEW.book_id IS DISTINCT FROM OLD.book_id
         OR NEW.asset_account_id IS DISTINCT FROM OLD.asset_account_id
         OR NEW.depreciation_account_id IS DISTINCT FROM OLD.depreciation_account_id
         OR NEW.acquisition_value_rappen IS DISTINCT FROM OLD.acquisition_value_rappen
         OR NEW.acquisition_date IS DISTINCT FROM OLD.acquisition_date
         OR NEW.useful_life_years IS DISTINCT FROM OLD.useful_life_years
         OR NEW.first_year_mode IS DISTINCT FROM OLD.first_year_mode
         OR NEW.method IS DISTINCT FROM OLD.method
       ) AND EXISTS (
            SELECT 1 FROM finance_asset_depreciation
             WHERE asset_id = OLD.id AND reversed_at IS NULL
       ) THEN
        RAISE EXCEPTION 'finance_asset_in_use' USING ERRCODE = 'HX014';
    END IF;
    RETURN NEW;
END
$$
"""

DEPRECIATION_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_asset_depreciation_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint; v_book bigint;
BEGIN
    SELECT tenant_id, book_id INTO v_tenant, v_book FROM finance_asset WHERE id = NEW.asset_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id OR v_book IS DISTINCT FROM NEW.book_id THEN
        RAISE EXCEPTION 'finance_asset_depreciation_mismatch' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""


def _revoke(table: str) -> None:
    # Connector/Assistent/Abgabebox/Foto-Dienst lesen Finanz-Anlagen nie (wie die übrigen Finanztabellen).
    for role in ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"):
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen aus dieser Migration


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.finance_asset (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            name text NOT NULL,
            acquisition_value_rappen bigint NOT NULL,
            acquisition_date date NOT NULL,
            useful_life_years integer NOT NULL,
            method text NOT NULL DEFAULT 'linear',
            first_year_mode text NOT NULL DEFAULT 'full',
            asset_account_id bigint NOT NULL REFERENCES ledger_account(id),
            depreciation_account_id bigint NOT NULL REFERENCES ledger_account(id),
            description text,
            is_archived boolean NOT NULL DEFAULT false,
            sort_index integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT ck_finance_asset_value_positive CHECK (acquisition_value_rappen > 0),
            CONSTRAINT ck_finance_asset_useful_life CHECK (useful_life_years BETWEEN 1 AND 100),
            CONSTRAINT ck_finance_asset_first_year_mode CHECK (first_year_mode IN ('full', 'prorata')),
            CONSTRAINT ck_finance_asset_method CHECK (method = 'linear')
        )
        """
    )
    op.execute("CREATE INDEX idx_finance_asset_tenant ON public.finance_asset (tenant_id, is_archived, sort_index, id)")
    op.execute("CREATE INDEX idx_finance_asset_book ON public.finance_asset (book_id, is_archived)")
    op.execute("CREATE INDEX idx_finance_asset_asset_account ON public.finance_asset (asset_account_id)")
    op.execute("CREATE INDEX idx_finance_asset_depreciation_account ON public.finance_asset (depreciation_account_id)")
    op.execute("CREATE INDEX idx_finance_asset_created_by ON public.finance_asset (created_by) WHERE created_by IS NOT NULL")
    op.execute(f"CREATE POLICY tenant_isolation ON public.finance_asset FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.finance_asset ENABLE ROW LEVEL SECURITY")
    _revoke("finance_asset")

    op.execute(
        """
        CREATE TABLE public.finance_asset_depreciation (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            asset_id bigint NOT NULL REFERENCES finance_asset(id) ON DELETE CASCADE,
            fiscal_period_year integer NOT NULL,
            amount_rappen bigint NOT NULL,
            ledger_entry_id bigint REFERENCES ledger_entry(id) ON DELETE SET NULL,
            reversal_entry_id bigint REFERENCES ledger_entry(id) ON DELETE SET NULL,
            reversed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT ck_finance_asset_depreciation_amount_positive CHECK (amount_rappen > 0),
            CONSTRAINT ck_finance_asset_depreciation_reversal CHECK ((reversed_at IS NULL) = (reversal_entry_id IS NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_finance_asset_depreciation_year ON public.finance_asset_depreciation "
        "(asset_id, fiscal_period_year) WHERE reversed_at IS NULL"
    )
    op.execute("CREATE INDEX idx_finance_asset_depreciation_asset ON public.finance_asset_depreciation (asset_id, fiscal_period_year)")
    op.execute("CREATE INDEX idx_finance_asset_depreciation_tenant ON public.finance_asset_depreciation (tenant_id)")
    op.execute("CREATE INDEX idx_finance_asset_depreciation_entry ON public.finance_asset_depreciation (ledger_entry_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.finance_asset_depreciation FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.finance_asset_depreciation ENABLE ROW LEVEL SECURITY")
    _revoke("finance_asset_depreciation")

    op.execute(ASSET_GUARD)
    op.execute(
        "CREATE TRIGGER trg_finance_asset_guard BEFORE INSERT OR UPDATE ON public.finance_asset "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_asset_guard()"
    )
    op.execute(DEPRECIATION_GUARD)
    op.execute(
        "CREATE TRIGGER trg_finance_asset_depreciation_guard BEFORE INSERT OR UPDATE ON public.finance_asset_depreciation "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_asset_depreciation_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_finance_asset_depreciation_guard ON public.finance_asset_depreciation")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_asset_depreciation_guard()")
    op.execute("DROP TRIGGER IF EXISTS trg_finance_asset_guard ON public.finance_asset")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_asset_guard()")
    op.execute("DROP TABLE IF EXISTS public.finance_asset_depreciation")
    op.execute("DROP TABLE IF EXISTS public.finance_asset")
