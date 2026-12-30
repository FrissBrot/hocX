"""Auslagen (1.20 K13 FU4)

Revision ID: 3100_expense_claim
Revises: 3090_approval_request
Create Date: 2026-12-28

Erster Nutzer von «Anfrage mit Entscheid» (Bau-Prüfung ``release-1.20/fundament-BAU-PRUEFUNG.md`` §4, Entscheide Nutzer
28.12.2026): eine Person reicht eigene Ausgaben mit Belegen ein, eine andere Person mit «Auslagen freigeben» entscheidet.
Bei der Freigabe entsteht eine **erfasste, freigegebene Lieferantenrechnung** an die Person (bestehende, geprüfte
Buchungslogik: doppelt «Aufwand an Kreditoren», Kassenbuch offener Posten); bezahlt wird über den Zahlungsauftrag oder
bar aus einer Kasse wie jede Lieferantenrechnung.

* ``expense_claim`` - die Auslage: Buch, anfragende Person, Zweck, Projekt (optional), Auszahlung an (IBAN),
  Summe, Status (``draft`` → ``submitted`` → ``approved`` | ``rejected`` | ``changes_requested`` → … | ``withdrawn``), nach
  der Freigabe die Lieferantenrechnung.
* ``expense_claim_line`` - Positionen (Datum, Text, Betrag in Rappen > 0, Aufwandkonto erst durch die entscheidende
  Person).
* ``expense_claim_file`` - Belege (Datei je Position, ``stored_file`` eindeutig).

Trigger ``hocx_expense_claim_guard``: Inhalt (Zweck, Projekt, IBAN, Positionen, Belege) nur im Entwurf bzw. nach einer
Rückfrage änderbar; das Aufwandkonto einer Position nur, solange die Auslage eingereicht ist; nach dem Entscheid ist alles
fest (einzige Änderungen: Personen-Verweise fallen per ``ON DELETE SET NULL`` weg). Positionen und Belege im selben
Mandanten wie die Auslage, die Summe gleich der Summe der Positionen beim Einreichen (Dienst + Trigger).

Rechte: ``expenses.submit`` (alle Standardrollen) und ``expenses.decide`` (Kasse). Alle drei Tabellen mit ``tenant_id``
und RLS; externe Rollen ohne Rechte; der Assistent liest nur die Sicht ``v_assistant_expense_claim`` (keine Texte,
Belege oder Kontoangaben).
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "3100_expense_claim"
down_revision = "3090_approval_request"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
_TABLES = ("expense_claim", "expense_claim_line", "expense_claim_file")
VIEW = "v_assistant_expense_claim"
PERMISSIONS = ("expenses.submit", "expenses.decide")
STATUSES = ("draft", "submitted", "changes_requested", "approved", "rejected", "withdrawn")


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv bzw. ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M1200 = _load("1200_event_attendance.py")
_MPREV = _load("2390_project_billing.py")
_M2100 = _load("2100_supplier_invoice.py")

# Dateikontext «finanzen» auch für Belege einer Auslage: nie über die allgemeinen Dateiwege, Alben oder Links
# (access_service: has_finance_context), wie die Belege der Kasse
FILE_CONTEXT_FN = _M2100.FILE_CONTEXT_FN.replace(
    _M2100._FILE_CONTEXT_MARKER,
    _M2100._FILE_CONTEXT_MARKER + """        UNION ALL
        SELECT 0, 'finanzen', NULL::bigint
          FROM expense_claim_file x
         WHERE x.stored_file_id = p_file
""",
)
assert FILE_CONTEXT_FN != _M2100.FILE_CONTEXT_FN, "2100 hocx_file_context unerwartet"

# Entscheid E11 a: einreichen alle mit Konto (alle Standardrollen), freigeben die Rollen mit «Finanzen verwalten»
NEW_FOR_ROLE: dict[str, tuple[str, ...]] = {
    "president": ("expenses.submit",),
    "writer": ("expenses.submit",),
    "kassier": ("expenses.submit", "expenses.decide"),
    "reader": ("expenses.submit",),
}
PREVIOUS_SYSTEM_ROLES: dict[str, tuple[str, ...]] = dict(_MPREV.SYSTEM_ROLES)
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    role: (*keys, *(key for key in NEW_FOR_ROLE.get(role, ()) if key not in keys)) for role, keys in PREVIOUS_SYSTEM_ROLES.items()
}


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(_quote(v) for v in values)


GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_expense_claim_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
    v_status text;
    v_tenant bigint;
    v_claim bigint;
BEGIN
    IF TG_TABLE_NAME = 'expense_claim' THEN
        IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'draft' OR NEW.supplier_invoice_id IS NOT NULL THEN
                RAISE EXCEPTION 'Auslage beginnt als Entwurf' USING ERRCODE = 'P0001', HINT = 'HX033';
            END IF;
            RETURN NEW;
        END IF;
        IF TG_OP = 'DELETE' THEN
            -- nur nie eingereichte Entwürfe (bzw. die Kaskade beim Löschen der Organisation)
            IF OLD.status <> 'draft' AND EXISTS (SELECT 1 FROM public.tenant WHERE id = OLD.tenant_id) THEN
                RAISE EXCEPTION 'Nur Entwürfe lassen sich löschen' USING ERRCODE = 'P0001', HINT = 'HX033';
            END IF;
            RETURN OLD;
        END IF;
        IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.public_id IS DISTINCT FROM OLD.public_id
           OR NEW.created_at IS DISTINCT FROM OLD.created_at
           OR (NEW.requested_by IS DISTINCT FROM OLD.requested_by AND NEW.requested_by IS NOT NULL) THEN
            RAISE EXCEPTION 'Anfragende Person einer Auslage ist fest' USING ERRCODE = 'P0001', HINT = 'HX033';
        END IF;
        -- Buch: im Entwurf bzw. nach Rückfrage durch die Person, eingereicht durch die entscheidende Person
        IF NEW.book_id IS DISTINCT FROM OLD.book_id AND NOT (OLD.status = NEW.status AND OLD.status IN ('draft', 'changes_requested', 'submitted')) THEN
            RAISE EXCEPTION 'Das Buch einer entschiedenen Auslage ist fest' USING ERRCODE = 'P0001', HINT = 'HX033';
        END IF;
        IF OLD.status IN ('approved', 'rejected', 'withdrawn') THEN
            -- Endzustand: nur Wegfall von Personen-/Projekt-Verweisen
            IF (to_jsonb(NEW) - 'requested_by' - 'project_id') = (to_jsonb(OLD) - 'requested_by' - 'project_id')
               AND (NEW.project_id IS NOT DISTINCT FROM OLD.project_id OR NEW.project_id IS NULL) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Entschiedene Auslagen sind unveränderlich' USING ERRCODE = 'P0001', HINT = 'HX033';
        END IF;
        IF NOT (OLD.status = NEW.status
                OR (OLD.status = 'draft' AND NEW.status = 'submitted')
                OR (OLD.status = 'submitted' AND NEW.status IN ('changes_requested', 'approved', 'rejected', 'withdrawn'))
                OR (OLD.status = 'changes_requested' AND NEW.status IN ('submitted', 'withdrawn'))) THEN
            RAISE EXCEPTION 'Ungültiger Statuswechsel der Auslage' USING ERRCODE = 'P0001', HINT = 'HX033';
        END IF;
        IF (NEW.status = 'approved') <> (NEW.supplier_invoice_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Freigegebene Auslagen haben genau eine Lieferantenrechnung' USING ERRCODE = 'P0001', HINT = 'HX033';
        END IF;
        IF OLD.status = 'submitted' AND NEW.status = 'submitted'
           AND (NEW.title, NEW.project_id, NEW.payee_iban, NEW.total_rappen, NEW.currency)
               IS DISTINCT FROM (OLD.title, OLD.project_id, OLD.payee_iban, OLD.total_rappen, OLD.currency) THEN
            RAISE EXCEPTION 'Eingereichte Auslage: zuerst zurückziehen oder Rückfrage abwarten' USING ERRCODE = 'P0001', HINT = 'HX033';
        END IF;
        RETURN NEW;
    END IF;
    -- Positionen und Belege
    IF TG_OP = 'DELETE' THEN
        v_claim := OLD.claim_id;
    ELSE
        v_claim := NEW.claim_id;
    END IF;
    SELECT status, tenant_id INTO v_status, v_tenant FROM public.expense_claim WHERE id = v_claim;
    IF v_status IS NULL THEN
        RETURN COALESCE(NEW, OLD);  -- Auslage wird gelöscht (Kaskade)
    END IF;
    IF TG_OP <> 'DELETE' AND NEW.tenant_id IS DISTINCT FROM v_tenant THEN
        RAISE EXCEPTION 'Position bzw. Beleg passt nicht zur Auslage' USING ERRCODE = 'P0001', HINT = 'HX033';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.claim_id IS DISTINCT FROM OLD.claim_id THEN
        RAISE EXCEPTION 'Position bzw. Beleg gehört fest zur Auslage' USING ERRCODE = 'P0001', HINT = 'HX033';
    END IF;
    IF v_status IN ('draft', 'changes_requested') THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    -- (verschachtelt: PL/pgSQL wertet AND nicht verkürzt aus, NEW hat je Tabelle andere Spalten)
    IF TG_OP = 'UPDATE' THEN
        -- Eingereicht: nur das Aufwandkonto einer Position (entscheidende Person), sonst nichts
        IF TG_TABLE_NAME = 'expense_claim_line' AND v_status = 'submitted' THEN
            IF (to_jsonb(NEW) - 'expense_account_id') = (to_jsonb(OLD) - 'expense_account_id') THEN
                RETURN NEW;
            END IF;
        END IF;
        -- Datei per ON DELETE SET NULL der Position: Beleg bleibt an der Auslage
        IF TG_TABLE_NAME = 'expense_claim_file' THEN
            IF (to_jsonb(NEW) ->> 'line_id') IS NULL AND (to_jsonb(NEW) - 'line_id') = (to_jsonb(OLD) - 'line_id') THEN
                RETURN NEW;
            END IF;
        END IF;
    END IF;
    RAISE EXCEPTION 'Positionen und Belege sind nach dem Einreichen fest' USING ERRCODE = 'P0001', HINT = 'HX033';
END
$$;
"""  # sql-ok: feste Bezeichner

_VIEW_SQL = f"""
CREATE VIEW public.{VIEW} AS
SELECT c.public_id, c.status, fb.public_id AS book_public_id, fb.name AS book_name, c.currency, c.total_rappen,
       (SELECT COUNT(*) FROM public.expense_claim_line l WHERE l.claim_id = c.id AND l.tenant_id = c.tenant_id)::bigint AS line_count,
       (SELECT MIN(l.spent_on) FROM public.expense_claim_line l WHERE l.claim_id = c.id AND l.tenant_id = c.tenant_id) AS first_spent_on,
       CAST(c.submitted_at AS date) AS submitted_on, CAST(c.decided_at AS date) AS decided_on,
       (si.status = 'paid') AS paid, p.public_id AS project_public_id, c.requested_by
  FROM public.expense_claim c
  JOIN public.finance_book fb ON fb.id = c.book_id AND fb.tenant_id = c.tenant_id
  LEFT JOIN public.supplier_invoice si ON si.id = c.supplier_invoice_id AND si.tenant_id = c.tenant_id
  LEFT JOIN public.project p ON p.id = c.project_id AND p.tenant_id = c.tenant_id
 WHERE c.tenant_id = public.hocx_rls_tenant() AND c.status <> 'draft'
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _own_and_grant() -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_app') THEN ALTER VIEW public.{VIEW} OWNER TO hocx_app; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_assistant') THEN GRANT SELECT ON public.{VIEW} TO hocx_assistant; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(f"""
        CREATE TABLE public.expense_claim (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            requested_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            status text NOT NULL DEFAULT 'draft',
            title text NOT NULL,
            project_id bigint REFERENCES project(id) ON DELETE SET NULL,
            payee_iban text,
            currency text NOT NULL DEFAULT 'CHF',
            total_rappen bigint NOT NULL DEFAULT 0,
            supplier_invoice_id bigint REFERENCES supplier_invoice(id),
            submitted_at timestamptz,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT ck_expense_claim_status CHECK (status IN ({_in(STATUSES)})),
            CONSTRAINT ck_expense_claim_texts CHECK (char_length(title) BETWEEN 1 AND 200
                AND (payee_iban IS NULL OR payee_iban ~ '^[A-Z]{{2}}[0-9]{{2}}[A-Z0-9]{{10,30}}$')),
            CONSTRAINT ck_expense_claim_total CHECK (total_rappen BETWEEN 0 AND 10000000000),
            CONSTRAINT ck_expense_claim_currency CHECK (currency ~ '^[A-Z]{{3}}$')
        )
    """)  # sql-ok: feste Werte aus dieser Migration
    op.execute("CREATE UNIQUE INDEX uq_expense_claim_supplier_invoice ON public.expense_claim (supplier_invoice_id) "
               "WHERE supplier_invoice_id IS NOT NULL")
    op.execute("CREATE INDEX idx_expense_claim_tenant ON public.expense_claim (tenant_id, status, created_at)")
    op.execute("CREATE INDEX idx_expense_claim_requester ON public.expense_claim (requested_by) WHERE requested_by IS NOT NULL")
    op.execute("CREATE INDEX idx_expense_claim_project ON public.expense_claim (project_id) WHERE project_id IS NOT NULL")
    op.execute("""
        CREATE TABLE public.expense_claim_line (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            claim_id bigint NOT NULL REFERENCES expense_claim(id) ON DELETE CASCADE,
            position integer NOT NULL,
            spent_on date NOT NULL,
            description text NOT NULL,
            amount_rappen bigint NOT NULL,
            expense_account_id bigint REFERENCES ledger_account(id),
            CONSTRAINT uq_expense_claim_line_position UNIQUE (claim_id, position),
            CONSTRAINT ck_expense_claim_line_amount CHECK (amount_rappen BETWEEN 1 AND 1000000000),
            CONSTRAINT ck_expense_claim_line_text CHECK (char_length(description) BETWEEN 1 AND 200),
            CONSTRAINT ck_expense_claim_line_position CHECK (position BETWEEN 1 AND 100)
        )
    """)
    op.execute("CREATE INDEX idx_expense_claim_line_tenant ON public.expense_claim_line (tenant_id)")
    op.execute("CREATE INDEX idx_expense_claim_line_account ON public.expense_claim_line (expense_account_id) "
               "WHERE expense_account_id IS NOT NULL")
    op.execute("""
        CREATE TABLE public.expense_claim_file (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            claim_id bigint NOT NULL REFERENCES expense_claim(id) ON DELETE CASCADE,
            line_id bigint REFERENCES expense_claim_line(id) ON DELETE SET NULL,
            stored_file_id bigint NOT NULL REFERENCES stored_file(id) ON DELETE CASCADE,
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_expense_claim_file_stored_file UNIQUE (stored_file_id)
        )
    """)
    op.execute("CREATE INDEX idx_expense_claim_file_claim ON public.expense_claim_file (claim_id, created_at)")
    op.execute("CREATE INDEX idx_expense_claim_file_tenant ON public.expense_claim_file (tenant_id)")
    op.execute("CREATE INDEX idx_expense_claim_file_line ON public.expense_claim_file (line_id) WHERE line_id IS NOT NULL")
    op.execute(GUARD)
    op.execute(FILE_CONTEXT_FN)
    op.execute(
        "CREATE TRIGGER trg_expense_claim_file_context AFTER INSERT OR UPDATE OF stored_file_id "
        "ON public.expense_claim_file FOR EACH ROW EXECUTE FUNCTION public.hocx_refresh_file_context('stored_file_id', NULL)"
    )
    for table in _TABLES:
        events = "INSERT OR UPDATE OR DELETE"
        op.execute(f"CREATE TRIGGER trg_{table}_guard BEFORE {events} ON public.{table} "
                   "FOR EACH ROW EXECUTE FUNCTION public.hocx_expense_claim_guard()")  # sql-ok: feste Tabellennamen
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname
        for role in _EXTERNAL_ROLES:
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
            )  # sql-ok: feste Rollen- und Tabellennamen
    op.execute(_VIEW_SQL)
    op.execute(_own_and_grant())
    for key in PERMISSIONS:
        op.execute(f"INSERT INTO permission (key) VALUES ({_quote(key)}) ON CONFLICT DO NOTHING")  # sql-ok: Literal aus dieser Migration
    for role, keys in NEW_FOR_ROLE.items():
        for key in keys:
            op.execute(
                "INSERT INTO public.tenant_role_permission (role_id, permission_key) "
                f"SELECT r.id, {_quote(key)} FROM public.tenant_role r WHERE r.system_key = {_quote(role)} "  # sql-ok: Literale aus dieser Migration
                "ON CONFLICT DO NOTHING"
            )
    op.execute(_M1200._seed_function(SYSTEM_ROLES))
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(_M1200._seed_function(PREVIOUS_SYSTEM_ROLES))
    for key in PERMISSIONS:
        op.execute(f"DELETE FROM tenant_role_permission WHERE permission_key = {_quote(key)}")  # sql-ok: Literal aus dieser Migration
        op.execute(f"DELETE FROM permission WHERE key = {_quote(key)}")  # sql-ok: Literal aus dieser Migration
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: feste Sicht
    op.execute("DROP TRIGGER IF EXISTS trg_expense_claim_file_context ON public.expense_claim_file")
    op.execute(_M2100.FILE_CONTEXT_FN)
    op.execute("DELETE FROM public.approval_request WHERE kind = 'expense_claim'")
    op.execute("DROP TABLE IF EXISTS public.expense_claim_file")
    op.execute("DROP TABLE IF EXISTS public.expense_claim_line")
    op.execute("DROP TABLE IF EXISTS public.expense_claim")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_expense_claim_guard()")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
