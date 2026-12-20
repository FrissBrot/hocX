"""F6 Kontoauszug (camt) mit Abgleich und Erinnerungen (buch-fähig)

Revision ID: 1770_bank_statement
Revises: 1760_anmeldeschluss_sichtbarkeit
Create Date: 2026-12-17

Legt den Bankabgleich (camt.053/054) und die Rechnungs-Erinnerungen an, buch-fähig (FB, 1730):

* buchweite Einstellungen auf ``finance_book`` (nicht ``tenant_finance_settings``): ``bank_match_mode``
  (``suggest`` Standard / ``auto``), ``reminder_mode`` (``suggest`` / ``auto``), ``reminder_after_days``
  (``int[]`` Standard ``{10,30}``, höchstens zwei Stufen, **keine Gebühren** - die Datenbank hat kein
  Gebührenfeld).
* ``bank_statement_import`` (ein Kontoauszug je Import, ``tenant_id`` + ``book_id`` NOT NULL, RLS
  ``tenant_isolation``, REVOKE für externe Rollen). ``file_sha256`` UNIQUE je Mandant erkennt den
  Doppelimport. **Die Rohdatei wird nie gespeichert** - nur der Hash und die geparsten Zeilen.
* ``bank_statement_line`` (eine Buchung des Auszugs). UNIQUE ``(finance_account_id, bank_ref)`` gegen
  überlappende Auszüge. Gegenpartei-Name/IBAN sind mandanten-vertraulich (nur in der Zeile, RLS).
* ``invoice_reminder`` (Zahlungserinnerung je Rechnung und Stufe, ``manual``/``auto``).
* Das Buch der Auszüge/Zeilen leitet sich aus dem Geldkonto ab: der Trigger ``hocx_bank_statement_book``
  füllt/prüft ``book_id = finance_account.book_id`` (HX003), der generische ``hocx_finance_book_tenant_guard``
  (1730) prüft die Mandantengleichheit mit dem Buch.
* ``finance_account.bank_csv_map`` merkt die Spaltenzuordnung des CSV-Rückfalls je Geldkonto.

Kein neues Abo-Feature: der Bankabgleich gehört zum Finanz-Modul (``accounting``); der
Rechnungsabgleich nutzt zusätzlich ``invoicing`` (F4), wo vorhanden.
"""

from alembic import op  # noqa: F401

revision = "1770_bank_statement"
down_revision = "1760_anmeldeschluss_sichtbarkeit"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")


# --- Trigger-Funktionen ------------------------------------------------------------------------

# Buch der Auszüge/Zeilen aus dem Geldkonto ableiten und gegen das mitgegebene book_id prüfen
# (Verteidigung in der Tiefe wie hocx_finance_tx_book, 1730). Spiegelt zugleich das Konto-tenant.
BANK_STATEMENT_BOOK_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_bank_statement_book() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_book bigint;
BEGIN
    SELECT book_id INTO v_book FROM finance_account WHERE id = NEW.finance_account_id;
    IF v_book IS NULL THEN
        RAISE EXCEPTION 'bank_statement_account_missing' USING ERRCODE = 'HX003';
    END IF;
    IF NEW.book_id IS NULL THEN
        NEW.book_id := v_book;
    ELSIF NEW.book_id IS DISTINCT FROM v_book THEN
        RAISE EXCEPTION 'bank_statement_book_mismatch' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Mandantengleichheit der Zeile mit ihrem Import (die Zeile trägt eigenes tenant_id für die RLS).
BANK_LINE_IMPORT_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_bank_line_import_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
    v_account bigint;
BEGIN
    SELECT tenant_id, finance_account_id INTO v_tenant, v_account
      FROM bank_statement_import WHERE id = NEW.import_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'bank_line_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF v_account IS DISTINCT FROM NEW.finance_account_id THEN
        RAISE EXCEPTION 'bank_line_account_mismatch' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Mandantengleichheit der Erinnerung mit ihrer Rechnung.
REMINDER_INVOICE_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_reminder_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
BEGIN
    SELECT tenant_id INTO v_tenant FROM invoice WHERE id = NEW.invoice_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'invoice_reminder_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""


# --- Tabellen ----------------------------------------------------------------------------------


def _book_settings() -> None:
    # Buchweite Abgleich-/Erinnerungs-Einstellungen auf finance_book.
    op.execute("ALTER TABLE public.finance_book ADD COLUMN bank_match_mode text NOT NULL DEFAULT 'suggest'")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN reminder_mode text NOT NULL DEFAULT 'suggest'")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN reminder_after_days integer[] NOT NULL DEFAULT '{10,30}'")
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_bank_match_mode "
        "CHECK (bank_match_mode IN ('suggest','auto'))"
    )
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_reminder_mode "
        "CHECK (reminder_mode IN ('suggest','auto'))"
    )
    # Höchstens zwei Stufen; die Werte (1..365) prüft der Dienst (CHECK kennt kein unnest).
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_reminder_days "
        "CHECK (reminder_after_days IS NULL OR array_length(reminder_after_days, 1) BETWEEN 1 AND 2)"
    )
    # Gemerkte CSV-Spaltenzuordnung je Geldkonto (Datum/Betrag/Text/Referenz) für den CSV-Rückfall.
    op.execute("ALTER TABLE public.finance_account ADD COLUMN bank_csv_map jsonb")


def _bank_statement_import() -> None:
    op.execute(
        """
        CREATE TABLE public.bank_statement_import (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            finance_account_id bigint NOT NULL REFERENCES finance_account(id) ON DELETE CASCADE,
            format text NOT NULL,
            file_sha256 text NOT NULL,
            message_id text,
            period_from date,
            period_to date,
            line_count integer NOT NULL DEFAULT 0,
            auto_booked_count integer NOT NULL DEFAULT 0,
            status text NOT NULL DEFAULT 'parsed',
            imported_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            imported_at timestamptz NOT NULL DEFAULT now(),
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_bank_statement_import_public_id UNIQUE (public_id),
            CONSTRAINT uq_bank_statement_import_sha UNIQUE (tenant_id, file_sha256),
            CONSTRAINT ck_bank_statement_import_format CHECK (format IN ('camt053','camt054','csv')),
            CONSTRAINT ck_bank_statement_import_status CHECK (status IN ('parsed','matched','done'))
        )
        """
    )
    op.execute("CREATE INDEX idx_bank_statement_import_account ON public.bank_statement_import (finance_account_id, imported_at)")
    op.execute("CREATE INDEX idx_bank_statement_import_book ON public.bank_statement_import (book_id, imported_at)")
    op.execute("CREATE INDEX idx_bank_statement_import_tenant ON public.bank_statement_import (tenant_id, imported_at)")
    _rls("bank_statement_import")
    op.execute(BANK_STATEMENT_BOOK_GUARD)
    op.execute(
        "CREATE TRIGGER trg_bank_statement_import_book BEFORE INSERT OR UPDATE OF book_id, finance_account_id "
        "ON public.bank_statement_import FOR EACH ROW EXECUTE FUNCTION public.hocx_bank_statement_book()"
    )
    op.execute(
        "CREATE TRIGGER trg_bank_statement_import_tenant BEFORE INSERT OR UPDATE OF tenant_id, book_id "
        "ON public.bank_statement_import FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_book_tenant_guard()"
    )


def _bank_statement_line() -> None:
    op.execute(
        """
        CREATE TABLE public.bank_statement_line (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            import_id bigint NOT NULL REFERENCES bank_statement_import(id) ON DELETE CASCADE,
            finance_account_id bigint NOT NULL REFERENCES finance_account(id) ON DELETE CASCADE,
            bank_ref text NOT NULL,
            booking_date date,
            value_date date,
            amount_rappen bigint NOT NULL,
            currency text NOT NULL DEFAULT 'CHF',
            reference text,
            remittance text,
            counterparty_name text,
            counterparty_iban text,
            status text NOT NULL DEFAULT 'new',
            suggestion jsonb,
            invoice_payment_id bigint REFERENCES invoice_payment(id) ON DELETE SET NULL,
            finance_transaction_id bigint REFERENCES finance_transaction(id) ON DELETE SET NULL,
            booked_transaction_ids bigint[],
            decided_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            decided_at timestamptz,
            auto boolean NOT NULL DEFAULT false,
            undone_at timestamptz,
            undone_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_bank_statement_line_public_id UNIQUE (public_id),
            CONSTRAINT uq_bank_statement_line_ref UNIQUE (finance_account_id, bank_ref),
            CONSTRAINT ck_bank_statement_line_status CHECK (status IN ('new','suggested','matched','booked','ignored')),
            CONSTRAINT ck_bank_statement_line_remittance_len CHECK (remittance IS NULL OR char_length(remittance) <= 140)
        )
        """
    )
    op.execute("CREATE INDEX idx_bank_statement_line_import ON public.bank_statement_line (import_id, id)")
    op.execute("CREATE INDEX idx_bank_statement_line_account ON public.bank_statement_line (finance_account_id, status)")
    op.execute("CREATE INDEX idx_bank_statement_line_book ON public.bank_statement_line (book_id, status)")
    op.execute("CREATE INDEX idx_bank_statement_line_tenant ON public.bank_statement_line (tenant_id, status)")
    op.execute(
        "CREATE INDEX idx_bank_statement_line_payment ON public.bank_statement_line (invoice_payment_id) "
        "WHERE invoice_payment_id IS NOT NULL"
    )
    _rls("bank_statement_line")
    op.execute(BANK_STATEMENT_BOOK_GUARD)  # idempotent (CREATE OR REPLACE) - dieselbe Funktion
    op.execute(
        "CREATE TRIGGER trg_bank_statement_line_book BEFORE INSERT OR UPDATE OF book_id, finance_account_id "
        "ON public.bank_statement_line FOR EACH ROW EXECUTE FUNCTION public.hocx_bank_statement_book()"
    )
    op.execute(BANK_LINE_IMPORT_GUARD)
    op.execute(
        "CREATE TRIGGER trg_bank_statement_line_import BEFORE INSERT OR UPDATE OF tenant_id, import_id, finance_account_id "
        "ON public.bank_statement_line FOR EACH ROW EXECUTE FUNCTION public.hocx_bank_line_import_guard()"
    )


def _invoice_reminder() -> None:
    op.execute(
        """
        CREATE TABLE public.invoice_reminder (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            invoice_id bigint NOT NULL REFERENCES invoice(id) ON DELETE CASCADE,
            level smallint NOT NULL,
            status text NOT NULL DEFAULT 'proposed',
            mode text NOT NULL DEFAULT 'manual',
            delivery_id bigint REFERENCES invoice_delivery(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            sent_at timestamptz,
            CONSTRAINT uq_invoice_reminder_public_id UNIQUE (public_id),
            CONSTRAINT ck_invoice_reminder_status CHECK (status IN ('proposed','sent','cancelled')),
            CONSTRAINT ck_invoice_reminder_mode CHECK (mode IN ('manual','auto')),
            CONSTRAINT ck_invoice_reminder_level CHECK (level BETWEEN 1 AND 2)
        )
        """
    )
    # Je Rechnung und Stufe höchstens eine offene/gesendete Erinnerung (abgebrochene erlauben Neuanlage).
    op.execute(
        "CREATE UNIQUE INDEX uq_invoice_reminder_level ON public.invoice_reminder (invoice_id, level) "
        "WHERE status <> 'cancelled'"
    )
    op.execute("CREATE INDEX idx_invoice_reminder_invoice ON public.invoice_reminder (invoice_id, level)")
    op.execute("CREATE INDEX idx_invoice_reminder_tenant ON public.invoice_reminder (tenant_id, status)")
    _rls("invoice_reminder")
    op.execute(REMINDER_INVOICE_GUARD)
    op.execute(
        "CREATE TRIGGER trg_invoice_reminder_tenant BEFORE INSERT OR UPDATE OF tenant_id, invoice_id "
        "ON public.invoice_reminder FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_reminder_guard()"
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
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _book_settings()
    _bank_statement_import()
    _bank_statement_line()
    _invoice_reminder()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP TABLE IF EXISTS public.invoice_reminder")
    op.execute("DROP TABLE IF EXISTS public.bank_statement_line")
    op.execute("DROP TABLE IF EXISTS public.bank_statement_import")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_bank_statement_book()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_bank_line_import_guard()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_invoice_reminder_guard()")
    op.execute("ALTER TABLE public.finance_account DROP COLUMN IF EXISTS bank_csv_map")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_reminder_days")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_reminder_mode")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_bank_match_mode")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS reminder_after_days")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS reminder_mode")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS bank_match_mode")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
