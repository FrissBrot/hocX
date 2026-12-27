"""Finanz-Archiv: alte Buchhaltung aus Excel/CSV (1.19 B0)

Revision ID: 2360_finance_archive
Revises: 2350_submission_display_date
Create Date: 2026-12-27

Read-only Archivschicht neben der Buchhaltung (Entscheide Nutzer 20./27.12.2026): alte, in Excel geführte
Buchhaltungen werden als Archiv abgelegt - für Statistik und spätere Kontrolle, nie als Buchungen.

* ``finance_archive_batch`` - ein Stapel je (Buch, Geschäftsjahr) (``uq_finance_archive_batch_year``): Ursprungsdatei,
  Format, Zuordnung, Zeitpunkt, Person, ``source='import'``. Ein erneuter Import desselben Jahres ersetzt den Stapel.
* ``finance_archive_entry`` - die Zeilen: Datum (oder Rohwert), Text, Kategorie (Text) mit optional bestätigtem
  Konto des heutigen Kontenplans (Ertrag/Aufwand dieses Buchs), Betrag in Rappen (oder Rohwert), Saldo, Beleg-Nr.,
  Art (entry | sum | carry) und Auffälligkeiten (``warnings``).

Beide mit ``tenant_id`` NOT NULL und RLS ``tenant_isolation``; externe Rollen ohne Rechte auf die Tabellen. Der Trigger
``hocx_finance_archive_guard`` hält Mandant/Buch der Zeile gleich dem Stapel, das Konto im selben Buch (nur Ertrag/
Aufwand) und macht beide Tabellen unveränderlich (nur INSERT und DELETE; einzige erlaubte Änderung: das Konto fällt
beim Löschen eines Kontos bzw. die importierende Person beim Löschen der Person per ``ON DELETE SET NULL`` weg).

Kein Ledger-Bezug: keine Zeile in ``finance_transaction``/``ledger_entry``/``ledger_line``, keine Trigger darauf.

Assistent (Assistent-Zugang ist Teil von «fertig»): Sicht ``v_assistant_finance_archive`` - je (Buch, Archivjahr,
Kategorie) Anzahl, Einnahmen, Ausgaben, auffällige und unlesbare Zeilen; mandantengebunden über ``hocx_rls_tenant()``,
SELECT nur für ``hocx_assistant`` (nie die Basistabellen), nichts für den Connector.

Aufbewahrung: neue Vorschlagsart ``finance_archive`` (Stapel, dessen Jahresende länger als die Finanzfrist zurückliegt).
Keine Datenänderung an bestehenden Zeilen.
"""

from alembic import op

revision = "2360_finance_archive"
down_revision = "2350_submission_display_date"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
_TABLES = ("finance_archive_batch", "finance_archive_entry")
VIEW = "v_assistant_finance_archive"

GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_finance_archive_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
    batch_tenant bigint;
    batch_book bigint;
    acc_book bigint;
    acc_kind text;
    acc_group boolean;
    fk text;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        -- Einzige erlaubte Änderung: ein Verweis fällt per ON DELETE SET NULL weg - das Konto (Zeile) bzw. die Person,
        -- die importiert hat (Stapel, Recht auf Löschung). Über jsonb, damit der Ausdruck je Tabelle gültig bleibt.
        IF TG_TABLE_NAME = 'finance_archive_entry' THEN
            fk := 'account_id';
        ELSE
            fk := 'imported_by';
        END IF;
        IF (to_jsonb(NEW) -> fk) = 'null'::jsonb AND (to_jsonb(OLD) -> fk) <> 'null'::jsonb
           AND (to_jsonb(NEW) - fk) = (to_jsonb(OLD) - fk) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Archivzeilen sind unveränderlich (ersetzen oder löschen)' USING ERRCODE = 'P0001', HINT = 'HX020';
    END IF;
    IF TG_TABLE_NAME = 'finance_archive_batch' THEN
        IF NOT EXISTS (SELECT 1 FROM public.finance_book b WHERE b.id = NEW.book_id AND b.tenant_id = NEW.tenant_id) THEN
            RAISE EXCEPTION 'Buch gehört nicht zur Organisation' USING ERRCODE = 'P0001', HINT = 'HX020';
        END IF;
        RETURN NEW;
    END IF;
    SELECT tenant_id, book_id INTO batch_tenant, batch_book FROM public.finance_archive_batch WHERE id = NEW.batch_id;
    IF batch_tenant IS DISTINCT FROM NEW.tenant_id OR batch_book IS DISTINCT FROM NEW.book_id THEN
        RAISE EXCEPTION 'Archivzeile passt nicht zum Stapel' USING ERRCODE = 'P0001', HINT = 'HX020';
    END IF;
    IF NEW.account_id IS NOT NULL THEN
        SELECT book_id, kind, is_group INTO acc_book, acc_kind, acc_group FROM public.ledger_account WHERE id = NEW.account_id;
        IF acc_book IS DISTINCT FROM NEW.book_id OR acc_kind NOT IN ('income', 'expense') OR acc_group THEN
            RAISE EXCEPTION 'Konto passt nicht zum Archiv' USING ERRCODE = 'P0001', HINT = 'HX020';
        END IF;
    END IF;
    RETURN NEW;
END
$$;
"""  # sql-ok: feste Bezeichner

_VIEW_SQL = f"""
CREATE VIEW public.{VIEW} AS
SELECT fb.id AS book_id, fb.public_id AS book_public_id, fb.name AS book_name, fb.currency,
       b.public_id AS batch_public_id, b.year_label, b.year_start, b.year_end,
       CAST(b.imported_at AS date) AS imported_on,
       e.category, la.number AS account_number, COALESCE(la.name, la.template_key) AS account_name,
       COUNT(*) FILTER (WHERE e.kind = 'entry')::bigint AS entry_count,
       COALESCE(SUM(e.amount_rappen) FILTER (WHERE e.kind = 'entry' AND e.amount_rappen > 0), 0)::bigint AS income_rappen,
       COALESCE(-SUM(e.amount_rappen) FILTER (WHERE e.kind = 'entry' AND e.amount_rappen < 0), 0)::bigint AS expense_rappen,
       COUNT(*) FILTER (WHERE cardinality(array_remove(array_remove(e.warnings, 'sum_row'), 'carry_forward')) > 0)::bigint AS warning_count,
       COUNT(*) FILTER (WHERE e.kind = 'entry' AND e.warnings && ARRAY['amount_invalid', 'amount_too_large'])::bigint AS unreadable_count
  FROM public.finance_archive_entry e
  JOIN public.finance_archive_batch b ON b.id = e.batch_id AND b.tenant_id = e.tenant_id
  JOIN public.finance_book fb ON fb.id = b.book_id AND fb.tenant_id = b.tenant_id
  LEFT JOIN public.ledger_account la ON la.id = e.account_id AND la.tenant_id = e.tenant_id
 WHERE e.tenant_id = public.hocx_rls_tenant() AND b.tenant_id = public.hocx_rls_tenant()
 GROUP BY fb.id, fb.public_id, fb.name, fb.currency, b.id, b.public_id, b.year_label, b.year_start, b.year_end,
          b.imported_at, e.category, la.number, la.name, la.template_key
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

_KINDS_OLD = "'submission_upload', 'gallery_image', 'finance_year', 'contact_exit'"
_KINDS_NEW = "'submission_upload', 'gallery_image', 'finance_year', 'contact_exit', 'finance_archive'"


def _own_and_grant() -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_app') THEN ALTER VIEW public.{VIEW} OWNER TO hocx_app; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_assistant') THEN GRANT SELECT ON public.{VIEW} TO hocx_assistant; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    op.execute("""
        CREATE TABLE public.finance_archive_batch (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            source text NOT NULL DEFAULT 'import',
            year_label text NOT NULL,
            year_start date NOT NULL,
            year_end date NOT NULL,
            source_filename text NOT NULL,
            source_format text NOT NULL,
            column_map jsonb NOT NULL DEFAULT '{}'::jsonb,
            options jsonb NOT NULL DEFAULT '{}'::jsonb,
            imported_at timestamptz NOT NULL DEFAULT now(),
            imported_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_finance_archive_batch_year UNIQUE (book_id, year_start),
            CONSTRAINT ck_finance_archive_batch_source CHECK (source = 'import'),
            CONSTRAINT ck_finance_archive_batch_range CHECK (year_start <= year_end),
            CONSTRAINT ck_finance_archive_batch_format CHECK (source_format IN ('csv', 'xlsx')),
            CONSTRAINT ck_finance_archive_batch_lengths CHECK (char_length(year_label) BETWEEN 1 AND 60
                AND char_length(source_filename) BETWEEN 1 AND 255)
        )
    """)
    op.execute("CREATE INDEX idx_finance_archive_batch_tenant ON public.finance_archive_batch (tenant_id, book_id, year_start)")
    op.execute("""
        CREATE TABLE public.finance_archive_entry (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            batch_id bigint NOT NULL REFERENCES finance_archive_batch(id) ON DELETE CASCADE,
            source text NOT NULL DEFAULT 'import',
            row_number integer NOT NULL,
            entry_date date,
            date_raw text NOT NULL DEFAULT '',
            description text NOT NULL DEFAULT '',
            category text NOT NULL DEFAULT '',
            account_id bigint REFERENCES ledger_account(id) ON DELETE SET NULL,
            amount_rappen bigint,
            amount_raw text NOT NULL DEFAULT '',
            balance_rappen bigint,
            balance_raw text NOT NULL DEFAULT '',
            receipt text NOT NULL DEFAULT '',
            kind text NOT NULL DEFAULT 'entry',
            warnings text[] NOT NULL DEFAULT '{}',
            CONSTRAINT ck_finance_archive_entry_source CHECK (source = 'import'),
            CONSTRAINT ck_finance_archive_entry_kind CHECK (kind IN ('entry', 'sum', 'carry')),
            CONSTRAINT ck_finance_archive_entry_amount CHECK (amount_rappen IS NULL OR abs(amount_rappen) <= 10000000000000),
            CONSTRAINT ck_finance_archive_entry_balance CHECK (balance_rappen IS NULL OR abs(balance_rappen) <= 10000000000000),
            CONSTRAINT ck_finance_archive_entry_lengths CHECK (char_length(description) <= 500 AND char_length(category) <= 200
                AND char_length(date_raw) <= 100 AND char_length(amount_raw) <= 100 AND char_length(balance_raw) <= 100
                AND char_length(receipt) <= 60)
        )
    """)
    op.execute("CREATE INDEX idx_finance_archive_entry_batch ON public.finance_archive_entry (batch_id, row_number)")
    op.execute("CREATE INDEX idx_finance_archive_entry_tenant ON public.finance_archive_entry (tenant_id)")
    op.execute("CREATE INDEX idx_finance_archive_entry_account ON public.finance_archive_entry (account_id) WHERE account_id IS NOT NULL")
    op.execute(GUARD)
    for table in _TABLES:
        op.execute(f"CREATE TRIGGER trg_{table}_guard BEFORE INSERT OR UPDATE ON public.{table} "
                   "FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_archive_guard()")  # sql-ok: feste Tabellennamen
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname
        for role in _EXTERNAL_ROLES:
            op.execute(
                f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
                f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
            )  # sql-ok: feste Rollen- und Tabellennamen
    op.execute(_VIEW_SQL)
    op.execute(_own_and_grant())
    op.execute("ALTER TABLE public.retention_proposal DROP CONSTRAINT ck_retention_proposal_kind")
    op.execute(f"ALTER TABLE public.retention_proposal ADD CONSTRAINT ck_retention_proposal_kind CHECK (kind IN ({_KINDS_NEW}))")  # sql-ok: feste Werte


def downgrade() -> None:
    op.execute("DELETE FROM public.retention_proposal WHERE kind = 'finance_archive'")
    op.execute("ALTER TABLE public.retention_proposal DROP CONSTRAINT ck_retention_proposal_kind")
    op.execute(f"ALTER TABLE public.retention_proposal ADD CONSTRAINT ck_retention_proposal_kind CHECK (kind IN ({_KINDS_OLD}))")  # sql-ok: feste Werte
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: fester Sichtname
    op.execute("DROP TABLE IF EXISTS public.finance_archive_entry")
    op.execute("DROP TABLE IF EXISTS public.finance_archive_batch")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_finance_archive_guard()")
