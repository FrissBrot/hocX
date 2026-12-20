"""F4 Rechnungen mit QR-Code (buch-fähig)

Revision ID: 1740_invoice
Revises: 1730_finance_book
Create Date: 2026-12-17

Legt die Rechnungen (QR-Rechnung) an, buch-fähig (FB, 1730):

* buchweite Einstellungen auf ``finance_book``: ``qr_iban``, ``invoice_prefix``, ``payment_terms_days``
  (nicht auf ``tenant_finance_settings`` - die QR-IBAN/der Nummernkreis/die Frist gehören zum Buch).
* ``invoice`` (Kopf, mit ``tenant_id`` + ``book_id`` NOT NULL, RLS ``tenant_isolation``, REVOKE für die
  externen Rollen), ``invoice_line``, ``invoice_payment``, ``invoice_delivery`` (Kinder mit eigener
  ``tenant_id`` + RLS; ein Wächter prüft Mandantengleichheit mit der Rechnung).
* Rechnungsnummer ``{prefix}{Jahr}-{laufend}`` wird beim Ausstellen vom Trigger ``hocx_invoice_number``
  unter dem Advisory-Lock ``INVOICE_NUMBER_LOCK_NAMESPACE`` (909101740) **je Mandant** vergeben
  (lückenlos, mandantenweit konsistent über alle Bücher). ``UNIQUE (tenant_id, number)`` und
  ``UNIQUE (tenant_id, reference)`` je Mandant (die Referenz muss je Gläubiger eindeutig sein, damit
  der Bankabgleich F6 eine Zahlung eindeutig einer Rechnung zuordnet).
* Unveränderlichkeit nach dem Ausstellen: ``hocx_invoice_guard`` (HX006) lässt Snapshot/Beträge/Nummer/
  Referenz/Daten nach ``status <> 'draft'`` nicht mehr ändern; Löschen nur im Entwurf.

Die Jahressperre (HX001) wirkt automatisch über die Buchungen: Ausstellen schreibt eine Journalbuchung
(``ledger_entry``, source ``invoice``), Zahlung eine einfache Buchung (``finance_transaction``) - beide
haben schon ihre Guard-Trigger. Die Rechnung selbst ist keine Buchung und braucht keine Jahressperre.
"""

from alembic import op  # noqa: F401

revision = "1740_invoice"
down_revision = "1730_finance_book"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

# Advisory-Lock-Namensraum (core/lock_ids.py INVOICE_NUMBER_LOCK_NAMESPACE); hier als Literal wie in
# 0860/1700/1710/1730. Zweiter Schlüssel = Mandanten-ID (Nummernkreis je Mandant).
INVOICE_NUMBER_LOCK = 909101740

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")
_CHILD_TABLES = ("invoice_line", "invoice_payment", "invoice_delivery")

# Abo-Feature «Rechnungen» (invoicing). Wie accounting (1700) nur im Katalog anlegen; welche Pläne es
# bekommen, pflegt der Plattform-Admin. Backfill bestehender Mandanten erfolgt nicht automatisch.
_FEATURE = ("invoicing", "Rechnungen", "Rechnungen mit QR-Zahlteil erstellen, versenden und Zahlungen erfassen")


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _feature() -> None:
    code, name, description = _FEATURE
    op.execute(
        f"INSERT INTO feature (code, name, description) VALUES ({_quote(code)}, {_quote(name)}, {_quote(description)}) "  # sql-ok: Literale aus dieser Migration
        "ON CONFLICT (code) DO NOTHING"
    )


# --- Trigger-Funktionen ------------------------------------------------------------------------

# Unveränderlichkeit nach dem Ausstellen (HX006). Im Entwurf ist alles frei; ab 'issued' sind
# Snapshot, Beträge, Nummer, Referenz, Währung, Buch, Daten eingefroren (Korrektur nur über
# Gutschrift/Storno). Der Betrag paid_rappen, der Status, Erinnerungsfelder, pdf_sha256,
# ledger_entry_id, cancel_reason und lock_version/updated_* bleiben änderbar.
INVOICE_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;  -- Mandant wird gelöscht (Kaskade)
        END IF;
        IF OLD.status <> 'draft' THEN
            RAISE EXCEPTION 'invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
        RETURN OLD;
    END IF;
    -- UPDATE
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION 'invoice_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF OLD.status <> 'draft' THEN
        IF NEW.book_id IS DISTINCT FROM OLD.book_id
           OR NEW.number IS DISTINCT FROM OLD.number
           OR NEW.recipient_snapshot IS DISTINCT FROM OLD.recipient_snapshot
           OR NEW.creditor_snapshot IS DISTINCT FROM OLD.creditor_snapshot
           OR NEW.currency IS DISTINCT FROM OLD.currency
           OR NEW.total_rappen IS DISTINCT FROM OLD.total_rappen
           OR NEW.reference IS DISTINCT FROM OLD.reference
           OR NEW.reference_type IS DISTINCT FROM OLD.reference_type
           OR NEW.message IS DISTINCT FROM OLD.message
           OR NEW.issue_date IS DISTINCT FROM OLD.issue_date
           OR NEW.due_date IS DISTINCT FROM OLD.due_date
           OR NEW.event_id IS DISTINCT FROM OLD.event_id
           OR NEW.recipient_user_id IS DISTINCT FROM OLD.recipient_user_id THEN
            RAISE EXCEPTION 'invoice_immutable' USING ERRCODE = 'HX006';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# Rechnungszeilen/-positionen sind nach dem Ausstellen der Rechnung ebenfalls eingefroren.
INVOICE_CHILD_FROZEN_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_line_frozen() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_status text;
    v_invoice bigint;
BEGIN
    v_invoice := COALESCE(NEW.invoice_id, OLD.invoice_id);
    SELECT status INTO v_status FROM invoice WHERE id = v_invoice;
    IF v_status IS NULL THEN
        RETURN COALESCE(NEW, OLD);  -- Rechnung wird gerade gelöscht (Entwurf) / Kaskade
    END IF;
    IF v_status <> 'draft' THEN
        RAISE EXCEPTION 'invoice_immutable' USING ERRCODE = 'HX006';
    END IF;
    RETURN COALESCE(NEW, OLD);
END
$$
"""

# Mandantengleichheit der Kinder mit der Rechnung (Verteidigung in der Tiefe; der Dienst setzt
# tenant_id immer korrekt). Kein book_id auf den Kindern - das Buch ergibt sich aus der Rechnung.
INVOICE_CHILD_TENANT_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_child_tenant_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
BEGIN
    SELECT tenant_id INTO v_tenant FROM invoice WHERE id = NEW.invoice_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'invoice_child_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""

# Rechnungsnummer beim Ausstellen lückenlos je Mandant und Jahr vergeben. Prefix aus dem Buch.
INVOICE_NUMBER = f"""
CREATE OR REPLACE FUNCTION public.hocx_invoice_number() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_year integer;
    v_seq integer;
    v_prefix text;
BEGIN
    IF NEW.status = 'issued' AND NEW.number IS NULL THEN
        PERFORM pg_advisory_xact_lock({INVOICE_NUMBER_LOCK}, NEW.tenant_id::integer);
        v_year := EXTRACT(YEAR FROM COALESCE(NEW.issue_date, CURRENT_DATE))::integer;
        SELECT COALESCE(max(number_seq), 0) + 1 INTO v_seq
          FROM invoice WHERE tenant_id = NEW.tenant_id AND number_year = v_year;
        SELECT COALESCE(invoice_prefix, '') INTO v_prefix FROM finance_book WHERE id = NEW.book_id;
        NEW.number_year := v_year;
        NEW.number_seq := v_seq;
        NEW.number := COALESCE(v_prefix, '') || v_year::text || '-' || lpad(v_seq::text, 4, '0');
    END IF;
    RETURN NEW;
END
$$
"""


# --- Tabellen ----------------------------------------------------------------------------------

def _book_settings() -> None:
    # Buchweite Rechnungs-Einstellungen auf finance_book (nicht tenant_finance_settings).
    op.execute("ALTER TABLE public.finance_book ADD COLUMN qr_iban text")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN invoice_prefix text")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN payment_terms_days integer NOT NULL DEFAULT 30")
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_payment_terms "
        "CHECK (payment_terms_days BETWEEN 0 AND 365)"
    )
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_invoice_prefix "
        "CHECK (invoice_prefix IS NULL OR char_length(invoice_prefix) <= 16)"
    )


def _invoice() -> None:
    op.execute(
        """
        CREATE TABLE public.invoice (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            number text,
            number_year integer,
            number_seq integer,
            status text NOT NULL DEFAULT 'draft',
            recipient_user_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
            recipient_snapshot jsonb NOT NULL,
            creditor_snapshot jsonb NOT NULL,
            currency text NOT NULL DEFAULT 'CHF',
            total_rappen bigint NOT NULL DEFAULT 0,
            paid_rappen bigint NOT NULL DEFAULT 0,
            issue_date date,
            due_date date,
            reference text,
            reference_type text NOT NULL DEFAULT 'NON',
            message text,
            event_id bigint REFERENCES event(id) ON DELETE SET NULL,
            ledger_entry_id bigint REFERENCES ledger_entry(id) ON DELETE SET NULL,
            cancel_reason text,
            pdf_sha256 text,
            reminder_level smallint NOT NULL DEFAULT 0,
            last_reminded_at timestamptz,
            issued_at timestamptz,
            issued_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            lock_version integer NOT NULL DEFAULT 1,
            CONSTRAINT uq_invoice_public_id UNIQUE (public_id),
            CONSTRAINT ck_invoice_status CHECK (status IN ('draft','issued','partially_paid','paid','cancelled','credited')),
            CONSTRAINT ck_invoice_currency CHECK (currency IN ('CHF','EUR')),
            CONSTRAINT ck_invoice_reference_type CHECK (reference_type IN ('QRR','SCOR','NON')),
            CONSTRAINT ck_invoice_message_len CHECK (message IS NULL OR char_length(message) <= 140),
            CONSTRAINT ck_invoice_amounts CHECK (total_rappen >= 0 AND paid_rappen >= 0),
            CONSTRAINT ck_invoice_issued_fields CHECK (status = 'draft' OR number IS NOT NULL)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_invoice_number ON public.invoice (tenant_id, number) WHERE number IS NOT NULL")
    op.execute("CREATE UNIQUE INDEX uq_invoice_reference ON public.invoice (tenant_id, reference) WHERE reference IS NOT NULL")
    op.execute("CREATE INDEX idx_invoice_tenant ON public.invoice (tenant_id, status, due_date)")
    op.execute("CREATE INDEX idx_invoice_book ON public.invoice (book_id, status)")
    op.execute("CREATE INDEX idx_invoice_recipient ON public.invoice (recipient_user_id) WHERE recipient_user_id IS NOT NULL")
    op.execute("CREATE INDEX idx_invoice_event ON public.invoice (event_id) WHERE event_id IS NOT NULL")
    op.execute("CREATE INDEX idx_invoice_due ON public.invoice (tenant_id, due_date) WHERE status IN ('issued','partially_paid')")
    op.execute("CREATE INDEX idx_invoice_ledger_entry ON public.invoice (ledger_entry_id) WHERE ledger_entry_id IS NOT NULL")
    _rls("invoice")
    op.execute(INVOICE_GUARD)
    op.execute(
        "CREATE TRIGGER trg_invoice_guard BEFORE UPDATE OR DELETE ON public.invoice "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_guard()"
    )
    # Mandantengleichheit mit dem Buch (generische Funktion aus 1730 wiederverwendet).
    op.execute(
        "CREATE TRIGGER trg_invoice_book_tenant BEFORE INSERT OR UPDATE OF tenant_id, book_id "
        "ON public.invoice FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_book_tenant_guard()"
    )
    op.execute(INVOICE_NUMBER)
    op.execute(
        "CREATE TRIGGER trg_invoice_number BEFORE INSERT OR UPDATE OF status ON public.invoice "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_number()"
    )


def _invoice_line() -> None:
    op.execute(
        """
        CREATE TABLE public.invoice_line (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            invoice_id bigint NOT NULL REFERENCES invoice(id) ON DELETE CASCADE,
            position integer NOT NULL,
            description text NOT NULL,
            quantity numeric(10,2) NOT NULL DEFAULT 1,
            unit_rappen bigint NOT NULL,
            amount_rappen bigint NOT NULL,
            income_account_id bigint REFERENCES ledger_account(id),
            event_id bigint REFERENCES event(id) ON DELETE SET NULL,
            CONSTRAINT uq_invoice_line_public_id UNIQUE (public_id),
            CONSTRAINT uq_invoice_line_position UNIQUE (invoice_id, position),
            CONSTRAINT ck_invoice_line_quantity CHECK (quantity > 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_invoice_line_invoice ON public.invoice_line (invoice_id, position)")
    op.execute("CREATE INDEX idx_invoice_line_income ON public.invoice_line (income_account_id) WHERE income_account_id IS NOT NULL")


def _invoice_payment() -> None:
    op.execute(
        """
        CREATE TABLE public.invoice_payment (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            invoice_id bigint NOT NULL REFERENCES invoice(id) ON DELETE CASCADE,
            amount_rappen bigint NOT NULL,
            paid_on date NOT NULL,
            source text NOT NULL,
            finance_transaction_id bigint REFERENCES finance_transaction(id) ON DELETE SET NULL,
            ledger_entry_id bigint REFERENCES ledger_entry(id) ON DELETE SET NULL,
            auto boolean NOT NULL DEFAULT false,
            reversed_payment_id bigint REFERENCES invoice_payment(id),
            note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_invoice_payment_public_id UNIQUE (public_id),
            CONSTRAINT ck_invoice_payment_source CHECK (source IN ('manual','bank','credit')),
            CONSTRAINT ck_invoice_payment_amount CHECK (amount_rappen <> 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_invoice_payment_invoice ON public.invoice_payment (invoice_id, paid_on)")


def _invoice_delivery() -> None:
    op.execute(
        """
        CREATE TABLE public.invoice_delivery (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            invoice_id bigint NOT NULL REFERENCES invoice(id) ON DELETE CASCADE,
            channel text NOT NULL,
            to_address text NOT NULL DEFAULT '',
            status text NOT NULL DEFAULT 'queued',
            attempts integer NOT NULL DEFAULT 0,
            deliver_after timestamptz,
            sent_at timestamptz,
            error_code text,
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_invoice_delivery_public_id UNIQUE (public_id),
            CONSTRAINT ck_invoice_delivery_channel CHECK (channel IN ('email','print','app')),
            CONSTRAINT ck_invoice_delivery_status CHECK (status IN ('queued','sent','failed','cancelled'))
        )
        """
    )
    op.execute("CREATE INDEX idx_invoice_delivery_invoice ON public.invoice_delivery (invoice_id, created_at)")
    op.execute(
        "CREATE INDEX idx_invoice_delivery_queue ON public.invoice_delivery (deliver_after) "
        "WHERE channel = 'email' AND status = 'queued'"
    )


def _rls(table: str) -> None:
    op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy, feste Tabelle
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabelle
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def _child_guards() -> None:
    op.execute(INVOICE_CHILD_TENANT_GUARD)
    op.execute(INVOICE_CHILD_FROZEN_GUARD)
    for table in _CHILD_TABLES:
        _rls(table)
        op.execute(
            f"CREATE TRIGGER trg_{table}_tenant BEFORE INSERT OR UPDATE OF tenant_id, invoice_id "  # sql-ok: feste Tabellennamen
            f"ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_child_tenant_guard()"
        )
    # Positionen sind nach dem Ausstellen eingefroren (Zahlungen/Lieferungen dürfen weiter entstehen).
    op.execute(
        "CREATE TRIGGER trg_invoice_line_frozen BEFORE INSERT OR UPDATE OR DELETE ON public.invoice_line "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_invoice_line_frozen()"
    )


def upgrade() -> None:
    # Reine Neuanlage (keine Datenänderung an Bestandstabellen); SET CONSTRAINTS trotzdem sauber,
    # weil das Deploy mehrere Migrationen in EINER Transaktion fährt.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _book_settings()
    _invoice()
    _invoice_line()
    _invoice_payment()
    _invoice_delivery()
    _child_guards()
    _feature()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    for table, column in (("tenant_feature", "feature_code"), ("plan_feature", "feature_code"), ("feature", "code")):
        op.execute(f"DELETE FROM {table} WHERE {column} = {_quote(_FEATURE[0])}")  # sql-ok: feste Bezeichner und Literal
    op.execute("DROP TABLE IF EXISTS public.invoice_delivery")
    op.execute("DROP TABLE IF EXISTS public.invoice_payment")
    op.execute("DROP TABLE IF EXISTS public.invoice_line")
    op.execute("DROP TABLE IF EXISTS public.invoice")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_invoice_guard()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_invoice_number()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_invoice_child_tenant_guard()")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_invoice_line_frozen()")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_payment_terms")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_invoice_prefix")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS payment_terms_days")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS invoice_prefix")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS qr_iban")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
