"""Zahlungsauftrag (pain.001-Export, Paket 9)

Revision ID: 1940_payment_order
Revises: 1930_revisor_expiry
Create Date: 2026-12-19

Legt den ausgehenden Zahlungsauftrag an, mit dem der Nutzer eine ``pain.001.001.09``-Datei fürs
E-Banking erzeugt (hocX sendet nichts an die Bank):

* ``payment_order`` (Kopf, ``tenant_id`` + ``book_id`` NOT NULL, RLS ``tenant_isolation``, REVOKE für
  die externen Rollen). Debitor = Vereins-Geldkonto (IBAN als Snapshot). Mandantengleichheit mit dem
  Buch über die generische Funktion ``hocx_finance_book_tenant_guard`` (aus 1730).
* ``payment_order_line`` (Kind mit eigener ``tenant_id`` + RLS; ein Wächter prüft Mandantengleichheit
  mit dem Auftrag). Betrag in Rappen (CHECK 1..99'999'999'999), Referenztyp QRR/SCOR/NON.

Rein export-orientiert: es wird keine Buchung ausgelöst und nichts eingefroren (ein Auftrag bleibt
nach dem Download wiederverwendbar). Kein neues Abo-Feature (nutzt ``finance``), keine neue
Berechtigung (nutzt ``finances.read``/``finances.manage``).
"""

from alembic import op  # noqa: F401

revision = "1940_payment_order"
down_revision = "1930_revisor_expiry"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")

# Mandantengleichheit der Zeile mit dem Auftrag (Verteidigung in der Tiefe; der Dienst setzt
# tenant_id immer korrekt). Kein book_id auf der Zeile - das Buch ergibt sich aus dem Auftrag.
LINE_TENANT_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_payment_order_line_tenant_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_tenant bigint;
BEGIN
    SELECT tenant_id INTO v_tenant FROM payment_order WHERE id = NEW.order_id;
    IF v_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'payment_order_line_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    RETURN NEW;
END
$$
"""


def _rls(table: str) -> None:
    op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy, feste Tabelle
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: feste Tabelle
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def _payment_order() -> None:
    op.execute(
        """
        CREATE TABLE public.payment_order (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            title text NOT NULL,
            account_id bigint REFERENCES finance_account(id) ON DELETE SET NULL,
            debtor_name text NOT NULL,
            debtor_iban text NOT NULL,
            currency text NOT NULL DEFAULT 'CHF',
            execution_date date,
            status text NOT NULL DEFAULT 'draft',
            exported_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT uq_payment_order_public_id UNIQUE (public_id),
            CONSTRAINT ck_payment_order_status CHECK (status IN ('draft','exported')),
            CONSTRAINT ck_payment_order_currency CHECK (currency = 'CHF'),
            CONSTRAINT ck_payment_order_title_len CHECK (char_length(title) BETWEEN 1 AND 140),
            CONSTRAINT ck_payment_order_debtor_len CHECK (char_length(debtor_name) BETWEEN 1 AND 70)
        )
        """
    )
    op.execute("CREATE INDEX idx_payment_order_tenant ON public.payment_order (tenant_id, status, id)")
    op.execute("CREATE INDEX idx_payment_order_book ON public.payment_order (book_id, id)")
    _rls("payment_order")
    # Mandantengleichheit mit dem Buch (generische Funktion aus 1730 wiederverwendet).
    op.execute(
        "CREATE TRIGGER trg_payment_order_book_tenant BEFORE INSERT OR UPDATE OF tenant_id, book_id "
        "ON public.payment_order FOR EACH ROW EXECUTE FUNCTION public.hocx_finance_book_tenant_guard()"
    )


def _payment_order_line() -> None:
    op.execute(
        """
        CREATE TABLE public.payment_order_line (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            order_id bigint NOT NULL REFERENCES payment_order(id) ON DELETE CASCADE,
            position integer NOT NULL,
            creditor_name text NOT NULL,
            creditor_street text,
            creditor_building text,
            creditor_postal_code text NOT NULL,
            creditor_town text NOT NULL,
            creditor_country text NOT NULL DEFAULT 'CH',
            creditor_iban text NOT NULL,
            amount_rappen bigint NOT NULL,
            reference_type text NOT NULL DEFAULT 'NON',
            reference text,
            message text,
            CONSTRAINT uq_payment_order_line_public_id UNIQUE (public_id),
            CONSTRAINT uq_payment_order_line_position UNIQUE (order_id, position),
            CONSTRAINT ck_payment_order_line_amount CHECK (amount_rappen BETWEEN 1 AND 99999999999),
            CONSTRAINT ck_payment_order_line_ref_type CHECK (reference_type IN ('QRR','SCOR','NON')),
            CONSTRAINT ck_payment_order_line_name_len CHECK (char_length(creditor_name) BETWEEN 1 AND 70),
            CONSTRAINT ck_payment_order_line_message_len CHECK (message IS NULL OR char_length(message) <= 140)
        )
        """
    )
    op.execute("CREATE INDEX idx_payment_order_line_order ON public.payment_order_line (order_id, position)")
    _rls("payment_order_line")
    op.execute(LINE_TENANT_GUARD)
    op.execute(
        "CREATE TRIGGER trg_payment_order_line_tenant BEFORE INSERT OR UPDATE OF tenant_id, order_id "
        "ON public.payment_order_line FOR EACH ROW EXECUTE FUNCTION public.hocx_payment_order_line_tenant_guard()"
    )


def upgrade() -> None:
    # Reine Neuanlage (keine Datenänderung an Bestandstabellen). SET CONSTRAINTS sauber, weil das
    # Deploy mehrere Migrationen in EINER Transaktion fährt.
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _payment_order()
    _payment_order_line()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP TABLE IF EXISTS public.payment_order_line")
    op.execute("DROP TABLE IF EXISTS public.payment_order")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_payment_order_line_tenant_guard()")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
