"""Projekt-/Lagerbudget je Termin (Anlass) als Kostenstelle (hocX 1.18, Finanz-Grossausbau Paket 3).

Baut auf dem Budget-Kern (1850, ``budget``/``budget_line``) und dem Finanzbeschluss (1860/1870) auf.
Während der Budget-Kern das Budget je **Buch und Geschäftsjahr** führt, budgetiert dieses Paket je
**Projekt/Lager = Termin** (``event``). Die Kostenstelle existiert bereits: eine Hauptbuch-Zeile trägt
über ``ledger_line.event_id`` (1710) den Anlass. Projekt-/Lagerbudget = **Soll je Termin** (ggf. je
Termin × Ertrags-/Aufwandkonto bzw. -Gruppe); das **Ist** rechnet der Dienst unabhängig aus den
Hauptbuch-Zeilen dieses Anlasses (buch- und jahr-scoped, Rappen-Ganzzahlen) - nie aus diesen Tabellen.

Neu:

- ``project_budget``: ein Projekt-/Lagerbudget je Buch, Geschäftsjahr und Termin
  (``uq_project_budget_book_year_event``). ``tenant_id`` NOT NULL + RLS ``tenant_isolation`` + Entzug
  der eingeschränkten Rollen. Der Guard ``hocx_project_budget_guard`` erzwingt, dass der Termin zum
  selben Mandanten gehört (HX020, keine Cross-Tenant-Termine), das Geschäftsjahr zum selben Buch
  (HX021) und das Buch zum selben Mandanten (HX022, Defense-in-depth); er verlässt sich nicht auf die
  Angaben des Clients.
- ``project_budget_line``: Budgetwert je Ertrags-/Aufwandkonto oder -Gruppe (beide Ebenen, wie der
  Budget-Kern) innerhalb eines Projekt-/Lagerbudgets. ``tenant_id``/``book_id`` denormalisiert (wie
  ``budget_line``/``ledger_line``), Betrag in Rappen (bigint, CHECK ``amount_rappen >= 0``), je Konto
  höchstens eine Zeile (``uq_project_budget_line_account``). Der Guard
  ``hocx_project_budget_line_guard`` leitet ``tenant_id``/``book_id`` aus dem Projekt-Budget ab,
  erzwingt dasselbe Buch wie das Konto (HX010) und nur Ertrags-/Aufwandkonten (HX011).

Beide Guards sind BEFORE-Trigger (RETURNS trigger) und laufen als Eigentümer; sie sind nicht direkt
aufrufbar, darum braucht keiner ein ``REVOKE EXECUTE … FROM PUBLIC`` (nur direkt aufrufbare
SECURITY-DEFINER-Funktionen brauchen das, Muster 1870 ``recompute_line``; ``test_tenant_rls``).

Additiv: nur neue, leere Tabellen und neue Funktionen/Trigger, keine Änderung an Bestandsdaten, kein
Backfill. Der Rundlauf (up → down → up) ist strukturell im Deploy-nahen Test geprüft
(backend/tests/test_migration_1880_project_budget.py, Muster 1870).

Revision ID: 1880_project_budget
Revises: 1870_finance_decision_supplement
Create Date: 2026-12-18
"""

from alembic import op

revision = "1880_project_budget"
down_revision = "1870_finance_decision_supplement"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_RESTRICTED_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")

# BEFORE-Trigger des Projekt-/Lagerbudgets: der Termin gehört zum selben Mandanten (HX020, keine
# Cross-Tenant-Termine), das Geschäftsjahr zum selben Buch (HX021). Nichts aus der Client-Angabe
# übernommen, nur streng geprüft (wie finance_decision_guard, HX014).
PROJECT_BUDGET_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_project_budget_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_event_tenant bigint;
    v_year_book bigint;
    v_book_tenant bigint;
BEGIN
    SELECT tenant_id INTO v_event_tenant FROM public.event WHERE id = NEW.event_id;
    IF v_event_tenant IS NULL THEN
        RAISE EXCEPTION 'Termin % nicht gefunden', NEW.event_id;
    END IF;
    IF v_event_tenant <> NEW.tenant_id THEN
        RAISE EXCEPTION 'HX020: Termin gehört zu einem anderen Mandanten';
    END IF;
    SELECT book_id INTO v_year_book FROM public.fiscal_year WHERE id = NEW.fiscal_year_id;
    IF v_year_book IS NULL THEN
        RAISE EXCEPTION 'Geschäftsjahr % nicht gefunden', NEW.fiscal_year_id;
    END IF;
    IF v_year_book <> NEW.book_id THEN
        RAISE EXCEPTION 'HX021: Geschäftsjahr gehört zu einem anderen Buch';
    END IF;
    -- Defense-in-depth: das Buch gehört zum selben Mandanten (die Route löst das Buch zwar
    -- mandanten-scoped auf, aber auf reiner DB-Ebene soll die Invariante Buch→Mandant nicht
    -- ungeprüft bleiben; keine Cross-Tenant-Bücher).
    SELECT tenant_id INTO v_book_tenant FROM public.finance_book WHERE id = NEW.book_id;
    IF v_book_tenant IS NULL THEN
        RAISE EXCEPTION 'Buch % nicht gefunden', NEW.book_id;
    END IF;
    IF v_book_tenant <> NEW.tenant_id THEN
        RAISE EXCEPTION 'HX022: Buch gehört zu einem anderen Mandanten';
    END IF;
    RETURN NEW;
END;
$$;
"""

# BEFORE-Trigger der Zeile: tenant_id/book_id aus dem Projekt-Budget ableiten (kein Verlass auf den
# Client), dasselbe Buch wie das Konto (HX010) und nur Ertrags-/Aufwandkonten (HX011). Gruppen sind
# erlaubt (Budget je Gruppe), tragen aber selbst keine Buchungen (HX005 im Kontenplan-Guard).
PROJECT_BUDGET_LINE_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_project_budget_line_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_tenant bigint;
    v_book bigint;
    v_acct_book bigint;
    v_acct_kind text;
BEGIN
    SELECT tenant_id, book_id INTO v_tenant, v_book FROM public.project_budget WHERE id = NEW.project_budget_id;
    IF v_tenant IS NULL THEN
        RAISE EXCEPTION 'Projekt-Budget % nicht gefunden', NEW.project_budget_id;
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
        CREATE TABLE public.project_budget (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            fiscal_year_id bigint NOT NULL REFERENCES fiscal_year(id) ON DELETE CASCADE,
            event_id bigint NOT NULL REFERENCES event(id) ON DELETE CASCADE,
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_project_budget_public_id UNIQUE (public_id),
            CONSTRAINT uq_project_budget_book_year_event UNIQUE (book_id, fiscal_year_id, event_id),
            CONSTRAINT ck_project_budget_note CHECK (note IS NULL OR char_length(note) <= 2000)
        )
        """
    )
    op.execute("CREATE INDEX idx_project_budget_tenant ON public.project_budget (tenant_id)")
    op.execute("CREATE INDEX idx_project_budget_book ON public.project_budget (book_id)")
    op.execute("CREATE INDEX idx_project_budget_fiscal_year ON public.project_budget (fiscal_year_id)")
    op.execute("CREATE INDEX idx_project_budget_event ON public.project_budget (event_id)")
    op.execute("CREATE INDEX idx_project_budget_created_by ON public.project_budget (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_project_budget_updated_by ON public.project_budget (updated_by) WHERE updated_by IS NOT NULL")

    op.execute(
        """
        CREATE TABLE public.project_budget_line (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            project_budget_id bigint NOT NULL REFERENCES project_budget(id) ON DELETE CASCADE,
            ledger_account_id bigint NOT NULL REFERENCES ledger_account(id) ON DELETE CASCADE,
            amount_rappen bigint NOT NULL,
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_project_budget_line_public_id UNIQUE (public_id),
            CONSTRAINT uq_project_budget_line_account UNIQUE (project_budget_id, ledger_account_id),
            CONSTRAINT ck_project_budget_line_amount CHECK (amount_rappen >= 0),
            CONSTRAINT ck_project_budget_line_note CHECK (note IS NULL OR char_length(note) <= 2000)
        )
        """
    )
    op.execute("CREATE INDEX idx_project_budget_line_tenant ON public.project_budget_line (tenant_id)")
    op.execute("CREATE INDEX idx_project_budget_line_budget ON public.project_budget_line (project_budget_id)")
    op.execute("CREATE INDEX idx_project_budget_line_account ON public.project_budget_line (ledger_account_id)")
    op.execute("CREATE INDEX idx_project_budget_line_created_by ON public.project_budget_line (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_project_budget_line_updated_by ON public.project_budget_line (updated_by) WHERE updated_by IS NOT NULL")

    for table in ("project_budget", "project_budget_line"):
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabellennamen
        for role in _RESTRICTED_ROLES:
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
            )  # sql-ok: feste Rollen- und Tabellennamen

    op.execute(PROJECT_BUDGET_GUARD)
    op.execute(
        "CREATE TRIGGER trg_project_budget_guard BEFORE INSERT OR UPDATE ON public.project_budget "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_project_budget_guard()"
    )
    op.execute(PROJECT_BUDGET_LINE_GUARD)
    op.execute(
        "CREATE TRIGGER trg_project_budget_line_guard BEFORE INSERT OR UPDATE ON public.project_budget_line "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_project_budget_line_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_project_budget_line_guard ON public.project_budget_line")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_project_budget_line_guard()")
    op.execute("DROP TRIGGER IF EXISTS trg_project_budget_guard ON public.project_budget")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_project_budget_guard()")
    op.execute("DROP TABLE IF EXISTS public.project_budget_line")
    op.execute("DROP TABLE IF EXISTS public.project_budget")
