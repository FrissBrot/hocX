"""Aufgabenpaket-Budget: neue Kostenstellen-Achse ``task_package_id`` an der Buchungszeile und
Budget/Ist je Aufgabenpaket (hocX 1.18, Finanz-Grossausbau Paket 3b).

Baut auf dem Projekt-/Lagerbudget je Termin (Paket 3, 1880) auf und spiegelt dessen Aufbau, mit
dem **Aufgabenpaket** (``task_package``, Feature TASK_PACKAGES) als zweiter, zum Termin
**orthogonaler** Kostenstelle: eine Buchung kann einen Termin UND/ODER ein Aufgabenpaket tragen - es
sind unabhängige Kostenobjekte.

Teil A - neue Kostenstellen-Achse an der Buchungszeile (analog ``event_id``, 1710/1150):

- ``ledger_line.task_package_id`` (nullable, FK ``task_package`` ON DELETE SET NULL): das
  Aufgabenpaket einer **Journal**-Zeile (F2). Partieller Index nur über die gesetzten Werte.
- ``finance_transaction.task_package_id`` (nullable, FK, ON DELETE SET NULL): das Aufgabenpaket einer
  **einfachen Buchung** (Kassenbuch); der Spiegel-Trigger (``hocx_ledger_post_transaction``) lässt
  ``ledger_line.task_package_id`` leer, genau wie bei ``event_id``. So trägt der wirksame Wert
  ``COALESCE(ledger_line.task_package_id, finance_transaction.task_package_id)`` Kassenbuch- UND
  Journalbuchungen, ohne Doppelzählung (genau eine Hauptbuch-Zeile je Betrag). Beide Spalten sind
  rein additiv, nullable und ohne Backfill; der Dienst löst das Aufgabenpaket beim Buchen
  mandanten-scoped auf (``public_id_service.resolve_internal_id(..., tenant_id=...)``), genau wie den
  Termin - darum braucht keine der beiden Buchungs-Tabellen einen eigenen Cross-Tenant-Trigger (RLS
  auf ``ledger_line`` bzw. das Konto von ``finance_transaction`` scoped ohnehin je Mandant).

Teil B - Budget/Ist je Aufgabenpaket (analog ``project_budget``/``project_budget_line``):

- ``task_package_budget``: ein Budget je Buch, Geschäftsjahr und Aufgabenpaket
  (``uq_task_package_budget_book_year_package``). ``tenant_id`` NOT NULL + RLS ``tenant_isolation`` +
  Entzug der eingeschränkten Rollen. Der Guard ``hocx_task_package_budget_guard`` erzwingt, dass das
  Aufgabenpaket zum selben Mandanten gehört (HX023, keine Cross-Tenant-Pakete), das Geschäftsjahr zum
  selben Buch (HX021) und das Buch zum selben Mandanten (HX022, Defense-in-depth); er verlässt sich
  nicht auf die Angaben des Clients.
- ``task_package_budget_line``: Budgetwert je Ertrags-/Aufwandkonto oder -Gruppe innerhalb eines
  Aufgabenpaket-Budgets. ``tenant_id``/``book_id`` denormalisiert, Betrag in Rappen (bigint, CHECK
  ``amount_rappen >= 0``), je Konto höchstens eine Zeile (``uq_task_package_budget_line_account``). Der
  Guard ``hocx_task_package_budget_line_guard`` leitet ``tenant_id``/``book_id`` aus dem
  Aufgabenpaket-Budget ab, erzwingt dasselbe Buch wie das Konto (HX010) und nur Ertrags-/Aufwandkonten
  (HX011).

Beide Guards sind BEFORE-Trigger (RETURNS trigger) und laufen als Eigentümer; sie sind nicht direkt
aufrufbar, darum braucht keiner ein ``REVOKE EXECUTE … FROM PUBLIC`` (nur direkt aufrufbare
SECURITY-DEFINER-Funktionen brauchen das, Muster 1870 ``recompute_line``; ``test_tenant_rls``).

Additiv: zwei neue, leere Tabellen, zwei neue nullable Spalten und neue Funktionen/Trigger, keine
Änderung an Bestandsdaten, kein Backfill. Der Rundlauf (up → down → up) ist strukturell im Deploy-nahen
Test geprüft (backend/tests/test_migration_1890_task_package_budget.py, Muster 1880).

Revision ID: 1890_task_package_budget
Revises: 1880_project_budget
Create Date: 2026-12-19
"""

from alembic import op

revision = "1890_task_package_budget"
down_revision = "1880_project_budget"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_RESTRICTED_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")

# BEFORE-Trigger des Aufgabenpaket-Budgets: das Aufgabenpaket gehört zum selben Mandanten (HX023,
# keine Cross-Tenant-Pakete), das Geschäftsjahr zum selben Buch (HX021), das Buch zum selben Mandanten
# (HX022, Defense-in-depth). Nichts aus der Client-Angabe übernommen, nur streng geprüft (wie
# hocx_project_budget_guard, 1880).
TASK_PACKAGE_BUDGET_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_task_package_budget_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_package_tenant bigint;
    v_year_book bigint;
    v_book_tenant bigint;
BEGIN
    SELECT tenant_id INTO v_package_tenant FROM public.task_package WHERE id = NEW.task_package_id;
    IF v_package_tenant IS NULL THEN
        RAISE EXCEPTION 'Aufgabenpaket % nicht gefunden', NEW.task_package_id;
    END IF;
    IF v_package_tenant <> NEW.tenant_id THEN
        RAISE EXCEPTION 'HX023: Aufgabenpaket gehört zu einem anderen Mandanten';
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

# BEFORE-Trigger der Zeile: tenant_id/book_id aus dem Aufgabenpaket-Budget ableiten (kein Verlass auf
# den Client), dasselbe Buch wie das Konto (HX010) und nur Ertrags-/Aufwandkonten (HX011). Gruppen sind
# erlaubt (Budget je Gruppe), tragen aber selbst keine Buchungen (HX005 im Kontenplan-Guard). Gleiche
# Invarianten wie hocx_project_budget_line_guard (1880).
TASK_PACKAGE_BUDGET_LINE_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_task_package_budget_line_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_tenant bigint;
    v_book bigint;
    v_acct_book bigint;
    v_acct_kind text;
BEGIN
    SELECT tenant_id, book_id INTO v_tenant, v_book FROM public.task_package_budget WHERE id = NEW.task_package_budget_id;
    IF v_tenant IS NULL THEN
        RAISE EXCEPTION 'Aufgabenpaket-Budget % nicht gefunden', NEW.task_package_budget_id;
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
    # ── Teil A: neue Kostenstellen-Achse an der Buchungszeile (analog event_id) ──
    op.execute(
        "ALTER TABLE public.ledger_line "
        "ADD COLUMN task_package_id bigint REFERENCES task_package(id) ON DELETE SET NULL"
    )
    op.execute(
        "CREATE INDEX idx_ledger_line_task_package ON public.ledger_line (task_package_id) "
        "WHERE task_package_id IS NOT NULL"
    )
    op.execute(
        "ALTER TABLE public.finance_transaction "
        "ADD COLUMN task_package_id bigint REFERENCES task_package(id) ON DELETE SET NULL"
    )
    op.execute(
        "CREATE INDEX idx_finance_transaction_task_package ON public.finance_transaction "
        "(task_package_id, transaction_date) WHERE task_package_id IS NOT NULL"
    )

    # ── Teil B: Budget/Ist je Aufgabenpaket (analog project_budget) ──
    op.execute(
        """
        CREATE TABLE public.task_package_budget (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            fiscal_year_id bigint NOT NULL REFERENCES fiscal_year(id) ON DELETE CASCADE,
            task_package_id bigint NOT NULL REFERENCES task_package(id) ON DELETE CASCADE,
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_task_package_budget_public_id UNIQUE (public_id),
            CONSTRAINT uq_task_package_budget_book_year_package UNIQUE (book_id, fiscal_year_id, task_package_id),
            CONSTRAINT ck_task_package_budget_note CHECK (note IS NULL OR char_length(note) <= 2000)
        )
        """
    )
    op.execute("CREATE INDEX idx_task_package_budget_tenant ON public.task_package_budget (tenant_id)")
    op.execute("CREATE INDEX idx_task_package_budget_book ON public.task_package_budget (book_id)")
    op.execute("CREATE INDEX idx_task_package_budget_fiscal_year ON public.task_package_budget (fiscal_year_id)")
    op.execute("CREATE INDEX idx_task_package_budget_package ON public.task_package_budget (task_package_id)")
    op.execute("CREATE INDEX idx_task_package_budget_created_by ON public.task_package_budget (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_task_package_budget_updated_by ON public.task_package_budget (updated_by) WHERE updated_by IS NOT NULL")

    op.execute(
        """
        CREATE TABLE public.task_package_budget_line (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            task_package_budget_id bigint NOT NULL REFERENCES task_package_budget(id) ON DELETE CASCADE,
            ledger_account_id bigint NOT NULL REFERENCES ledger_account(id) ON DELETE CASCADE,
            amount_rappen bigint NOT NULL,
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_task_package_budget_line_public_id UNIQUE (public_id),
            CONSTRAINT uq_task_package_budget_line_account UNIQUE (task_package_budget_id, ledger_account_id),
            CONSTRAINT ck_task_package_budget_line_amount CHECK (amount_rappen >= 0),
            CONSTRAINT ck_task_package_budget_line_note CHECK (note IS NULL OR char_length(note) <= 2000)
        )
        """
    )
    op.execute("CREATE INDEX idx_task_package_budget_line_tenant ON public.task_package_budget_line (tenant_id)")
    op.execute("CREATE INDEX idx_task_package_budget_line_budget ON public.task_package_budget_line (task_package_budget_id)")
    op.execute("CREATE INDEX idx_task_package_budget_line_account ON public.task_package_budget_line (ledger_account_id)")
    op.execute("CREATE INDEX idx_task_package_budget_line_created_by ON public.task_package_budget_line (created_by) WHERE created_by IS NOT NULL")
    op.execute("CREATE INDEX idx_task_package_budget_line_updated_by ON public.task_package_budget_line (updated_by) WHERE updated_by IS NOT NULL")

    for table in ("task_package_budget", "task_package_budget_line"):
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabellennamen
        for role in _RESTRICTED_ROLES:
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
            )  # sql-ok: feste Rollen- und Tabellennamen

    op.execute(TASK_PACKAGE_BUDGET_GUARD)
    op.execute(
        "CREATE TRIGGER trg_task_package_budget_guard BEFORE INSERT OR UPDATE ON public.task_package_budget "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_task_package_budget_guard()"
    )
    op.execute(TASK_PACKAGE_BUDGET_LINE_GUARD)
    op.execute(
        "CREATE TRIGGER trg_task_package_budget_line_guard BEFORE INSERT OR UPDATE ON public.task_package_budget_line "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_task_package_budget_line_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_task_package_budget_line_guard ON public.task_package_budget_line")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_task_package_budget_line_guard()")
    op.execute("DROP TRIGGER IF EXISTS trg_task_package_budget_guard ON public.task_package_budget")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_task_package_budget_guard()")
    op.execute("DROP TABLE IF EXISTS public.task_package_budget_line")
    op.execute("DROP TABLE IF EXISTS public.task_package_budget")
    op.execute("DROP INDEX IF EXISTS public.idx_finance_transaction_task_package")
    op.execute("ALTER TABLE public.finance_transaction DROP COLUMN IF EXISTS task_package_id")
    op.execute("DROP INDEX IF EXISTS public.idx_ledger_line_task_package")
    op.execute("ALTER TABLE public.ledger_line DROP COLUMN IF EXISTS task_package_id")
