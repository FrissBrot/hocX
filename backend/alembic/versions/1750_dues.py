"""F5 Beiträge, Rechnungslauf, Sammeldruck (buch-fähig)

Revision ID: 1750_dues
Revises: 1740_invoice
Create Date: 2026-12-17

Legt die Mitgliederbeiträge und den Rechnungslauf an (F5, 1.18), buch-fähig (FB, 1730; F4, 1740):

* ``dues_type`` (Beitragsart): ``tenant_id`` + ``book_id`` NOT NULL, Betrag in Rappen, Ertragskonto
  (``income_account_id`` -> ledger_account), Zuordnung über **Liste** (``assign_list_id``) **oder**
  **Funktion/Rolle** (``assign_role_id`` -> tenant_role) - keine Personenfelder (Grundsatz 1/2). Genau
  eine der beiden Zuordnungen ist gesetzt (``ck_dues_type_assign``). ``priority`` entscheidet bei
  mehreren Treffern (höchste gewinnt).
* ``dues_run`` (Beitragslauf): Kopf mit ``fiscal_year_id`` (je Buch), Titel, Ausgabe-/Fälligkeitsdatum,
  ``status`` ∈ draft/ready/issuing/issued/cancelled, Vorschau (``preview_snapshot`` jsonb,
  ``preview_hash``), ``is_followup`` (Nachlauf), Verlauf (``created_by``, ``issued_by/at``).
* ``dues_run_item`` (eine Zeile je Mitglied im Lauf): ``user_id`` (app_user), ``dues_type_id``, Betrag,
  ``excluded``/``exclude_reason``, ``invoice_id`` (F4), ``delivery`` ∈ email/print. ``book_id``,
  ``fiscal_year_id`` und ``is_followup`` sind denormalisiert, damit die Teilindizes (nur eigene Spalten)
  die Doppelrechnung je Jahr/Buch verhindern.

Doppelrechnungs-Schutz: UNIQUE ``(run_id, user_id)`` (ein Beitrag je Person je Lauf) und der Teilindex
UNIQUE ``(fiscal_year_id, dues_type_id, user_id) WHERE invoice_id IS NOT NULL AND NOT is_followup`` -
sobald für ein (Jahr, Beitragsart, Person) eine Rechnung ausgestellt ist, kann im selben Jahr keine
zweite entstehen, ausser der Lauf ist ausdrücklich ein «Nachlauf». Der Wächter
``hocx_dues_run_item_guard`` lässt eine einmal gesetzte ``invoice_id`` nicht mehr umschreiben
(Idempotenz-Verteidigung des Ausstell-Jobs ``finance_dues_issue``).

Kein neues Abo-Feature: Beiträge laufen unter ``invoicing`` (F4, 1740). Der Rechnungslauf erzeugt
Rechnungen im selben Buch; das Geschäftsjahr ist über ``fiscal_year`` schon buch-gebunden.
"""

from alembic import op  # noqa: F401

revision = "1750_dues"
down_revision = "1740_invoice"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")


# --- Trigger-Funktionen ------------------------------------------------------------------------

# Mandantengleichheit der Lauf-Zeilen mit dem Lauf (Verteidigung in der Tiefe; der Dienst setzt
# tenant_id immer korrekt). Zugleich Idempotenz-Verteidigung: eine einmal gesetzte invoice_id wird
# nie durch eine andere ersetzt (der Ausstell-Job darf eine Zeile beliebig oft anfassen, aber die
# zugeordnete Rechnung nie umschreiben), und die denormalisierten Spalten (book_id, fiscal_year_id,
# is_followup) stimmen mit dem Lauf überein.
DUES_ITEM_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_dues_run_item_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
    v_book bigint;
    v_year bigint;
    v_followup boolean;
BEGIN
    SELECT tenant_id, book_id, fiscal_year_id, is_followup
      INTO v_tenant, v_book, v_year, v_followup FROM dues_run WHERE id = NEW.run_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'dues_run_item_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF NEW.book_id IS DISTINCT FROM v_book
       OR NEW.fiscal_year_id IS DISTINCT FROM v_year
       OR NEW.is_followup IS DISTINCT FROM v_followup THEN
        RAISE EXCEPTION 'dues_run_item_denormalized_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.invoice_id IS NOT NULL AND NEW.invoice_id IS DISTINCT FROM OLD.invoice_id THEN
        RAISE EXCEPTION 'dues_run_item_invoice_frozen' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$
"""


# --- Tabellen ----------------------------------------------------------------------------------

def _dues_type() -> None:
    op.execute(
        """
        CREATE TABLE public.dues_type (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            name text NOT NULL,
            amount_rappen bigint NOT NULL,
            income_account_id bigint NOT NULL REFERENCES ledger_account(id),
            assign_list_id bigint REFERENCES list_definition(id) ON DELETE SET NULL,
            assign_role_id bigint REFERENCES tenant_role(id) ON DELETE SET NULL,
            priority smallint NOT NULL DEFAULT 0,
            is_archived boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_dues_type_public_id UNIQUE (public_id),
            CONSTRAINT ck_dues_type_amount CHECK (amount_rappen >= 0),
            CONSTRAINT ck_dues_type_name_len CHECK (char_length(name) BETWEEN 1 AND 120),
            CONSTRAINT ck_dues_type_assign CHECK (
                (assign_list_id IS NOT NULL)::int + (assign_role_id IS NOT NULL)::int = 1
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_dues_type_book ON public.dues_type (book_id, is_archived, priority DESC)")
    op.execute("CREATE INDEX idx_dues_type_tenant ON public.dues_type (tenant_id)")
    op.execute("CREATE INDEX idx_dues_type_income ON public.dues_type (income_account_id)")
    op.execute("CREATE INDEX idx_dues_type_list ON public.dues_type (assign_list_id) WHERE assign_list_id IS NOT NULL")
    op.execute("CREATE INDEX idx_dues_type_role ON public.dues_type (assign_role_id) WHERE assign_role_id IS NOT NULL")
    _rls("dues_type")
    op.execute(
        "CREATE TRIGGER trg_dues_type_book_tenant BEFORE INSERT OR UPDATE OF tenant_id, book_id "
        "ON public.dues_type FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_book_tenant_guard()"
    )


def _dues_run() -> None:
    op.execute(
        """
        CREATE TABLE public.dues_run (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            fiscal_year_id bigint NOT NULL REFERENCES fiscal_year(id),
            title text NOT NULL,
            status text NOT NULL DEFAULT 'draft',
            issue_date date,
            due_date date,
            is_followup boolean NOT NULL DEFAULT false,
            preview_snapshot jsonb,
            preview_hash text,
            issued_count integer NOT NULL DEFAULT 0,
            total_count integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            issued_at timestamptz,
            issued_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_dues_run_public_id UNIQUE (public_id),
            CONSTRAINT ck_dues_run_status CHECK (status IN ('draft','ready','issuing','issued','cancelled')),
            CONSTRAINT ck_dues_run_title_len CHECK (char_length(title) BETWEEN 1 AND 160),
            CONSTRAINT ck_dues_run_ready_hash CHECK (status = 'draft' OR preview_hash IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX idx_dues_run_book ON public.dues_run (book_id, status, id DESC)")
    op.execute("CREATE INDEX idx_dues_run_tenant ON public.dues_run (tenant_id, status)")
    op.execute("CREATE INDEX idx_dues_run_fiscal_year ON public.dues_run (fiscal_year_id)")
    op.execute("CREATE INDEX idx_dues_run_issuing ON public.dues_run (id) WHERE status = 'issuing'")
    _rls("dues_run")
    op.execute(
        "CREATE TRIGGER trg_dues_run_book_tenant BEFORE INSERT OR UPDATE OF tenant_id, book_id "
        "ON public.dues_run FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_book_tenant_guard()"
    )


def _dues_run_item() -> None:
    op.execute(
        """
        CREATE TABLE public.dues_run_item (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            run_id bigint NOT NULL REFERENCES dues_run(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            fiscal_year_id bigint NOT NULL REFERENCES fiscal_year(id),
            dues_type_id bigint NOT NULL REFERENCES dues_type(id),
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            amount_rappen bigint NOT NULL,
            excluded boolean NOT NULL DEFAULT false,
            exclude_reason text,
            is_followup boolean NOT NULL DEFAULT false,
            invoice_id bigint REFERENCES invoice(id) ON DELETE SET NULL,
            delivery text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_dues_run_item_public_id UNIQUE (public_id),
            CONSTRAINT uq_dues_run_item_user UNIQUE (run_id, user_id),
            CONSTRAINT ck_dues_run_item_amount CHECK (amount_rappen >= 0),
            CONSTRAINT ck_dues_run_item_delivery CHECK (delivery IS NULL OR delivery IN ('email','print'))
        )
        """
    )
    op.execute("CREATE INDEX idx_dues_run_item_run ON public.dues_run_item (run_id, id)")
    op.execute("CREATE INDEX idx_dues_run_item_invoice ON public.dues_run_item (invoice_id) WHERE invoice_id IS NOT NULL")
    op.execute("CREATE INDEX idx_dues_run_item_user ON public.dues_run_item (tenant_id, user_id)")
    # Doppelrechnungs-Schutz je Jahr/Buch: pro (Geschäftsjahr, Beitragsart, Person) höchstens eine
    # ausgestellte Rechnung - ausser in einem ausdrücklichen Nachlauf. fiscal_year ist buch-gebunden,
    # das Buch ist damit implizit mit abgedeckt.
    op.execute(
        "CREATE UNIQUE INDEX uq_dues_run_item_year ON public.dues_run_item (fiscal_year_id, dues_type_id, user_id) "
        "WHERE invoice_id IS NOT NULL AND NOT is_followup"
    )
    _rls("dues_run_item")
    op.execute(DUES_ITEM_GUARD)
    op.execute(
        "CREATE TRIGGER trg_dues_run_item_guard BEFORE INSERT OR UPDATE ON public.dues_run_item "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_dues_run_item_guard()"
    )


def _rls(table: str) -> None:
    op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy, feste Tabelle
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabelle
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def upgrade() -> None:
    # Reine Neuanlage (keine Datenänderung an Bestandstabellen); SET CONSTRAINTS wie 1740, weil das
    # Deploy mehrere Migrationen in EINER Transaktion fährt.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _dues_type()
    _dues_run()
    _dues_run_item()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP TABLE IF EXISTS public.dues_run_item")
    op.execute("DROP TABLE IF EXISTS public.dues_run")
    op.execute("DROP TABLE IF EXISTS public.dues_type")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_dues_run_item_guard()")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
