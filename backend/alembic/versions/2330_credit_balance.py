"""Überzahlung und Guthaben (1.19 Ü1-Ü5, Entscheide Nutzer 26.12.2026)

Revision ID: 2330_credit_balance
Revises: 2320_invoice_write_off
Create Date: 2026-12-26

Zu viel bezahltes Geld (Bankabgleich) wird je Fall entschieden (Ü1 D, Vorschlag «Guthaben»): Guthaben des Zahlers,
Rückzahlung über den Zahlungsauftrag (pain.001, Ü3) oder als Einnahme behalten. Unter einer Schwelle je Buch (Ü4, Standard
0 = aus) bucht hocX den Rest automatisch als Einnahme. Ein Guthaben wird als Vorschlag mit der nächsten Rechnung desselben
Zahlers verrechnet (Ü2). Beide Methoden führen das Guthaben gleich (Ü5): das Geld liegt auf dem Passivkonto
«Vorauszahlungen/Guthaben» (Vorlagen-Schlüssel ``prepayments``), im Kassenbuch als Kategorie ausserhalb von Ertrag/Aufwand.

* ``finance_credit_balance`` (``tenant_id`` + ``book_id`` NOT NULL, RLS ``tenant_isolation``, externe Rollen ohne Rechte):
  Zahler (Geschäftspartner bzw. Mitglied, aus der Rechnung), Herkunft (Rechnung, Kontoauszugszeile), Betrag > 0, Status
  open | refund_pending | applied | refunded | kept | voided, Eingangsbuchung und Auflösungsbuchungen, Verrechnung (Rechnung,
  Zahlung), Rückzahlungszeile; ``parent_id`` = Rest nach Teilverrechnung. Betrag, Herkunft und Eingangsbuchung fest
  (``hocx_credit_balance_guard``, HX006); Status nur vorwärts.
* ``finance_book.overpayment_threshold_rappen`` (0-10000, Standard 0).
* ``invoice_payment.source`` ``credit_balance`` (Verrechnung eines Guthabens; zählt wie eine Zahlung).
* ``payment_order_line.credit_balance_id``: Rückzahlungszeile eines Guthabens (Abgleich der Belastung über die EndToEndId).
* Sichten des Assistenten: ``v_assistant_finance_credit`` (je Buch Anzahl/Summe offen bzw. Rückzahlung ausstehend) und
  ``v_assistant_partner_credit`` (je Partner und Währung) - nur Summen.

Keine Datenänderung am Bestand (Qualitätsregel Finanzen 10). Rückbau nur ohne Guthaben.
"""

from __future__ import annotations

from alembic import op

revision = "2330_credit_balance"
down_revision = "2320_invoice_write_off"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")

_SOURCE_OLD = "source IN ('manual','bank','credit','write_off')"
_SOURCE_NEW = "source IN ('manual','bank','credit','write_off','credit_balance')"

GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_credit_balance_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (SELECT 1 FROM finance_book b WHERE b.id = NEW.book_id AND b.tenant_id = NEW.tenant_id) THEN
            RAISE EXCEPTION 'credit_balance_book_invalid' USING ERRCODE = 'HX003';
        END IF;
        IF NEW.status NOT IN ('open', 'refund_pending') THEN
            RAISE EXCEPTION 'credit_balance_status_invalid' USING ERRCODE = 'HX003';
        END IF;
        IF NEW.source_invoice_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM invoice i WHERE i.id = NEW.source_invoice_id AND i.tenant_id = NEW.tenant_id AND i.book_id = NEW.book_id
        ) THEN
            RAISE EXCEPTION 'credit_balance_invoice_invalid' USING ERRCODE = 'HX003';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM ledger_account a WHERE a.id = NEW.ledger_account_id AND a.book_id = NEW.book_id
               AND a.tenant_id = NEW.tenant_id AND a.template_key = 'prepayments' AND NOT a.is_group
        ) THEN
            RAISE EXCEPTION 'credit_balance_account_invalid' USING ERRCODE = 'HX003';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM finance_account f WHERE f.id = NEW.money_account_id AND f.tenant_id = NEW.tenant_id
                        AND f.book_id = NEW.book_id)
           OR (NEW.source_bank_line_id IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM bank_statement_line l WHERE l.id = NEW.source_bank_line_id AND l.tenant_id = NEW.tenant_id))
           OR (NEW.parent_id IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM finance_credit_balance p WHERE p.id = NEW.parent_id AND p.tenant_id = NEW.tenant_id
                  AND p.book_id = NEW.book_id))
           OR (NEW.recipient_user_id IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM app_user u WHERE u.id = NEW.recipient_user_id AND u.tenant_id = NEW.tenant_id)) THEN
            RAISE EXCEPTION 'credit_balance_reference_invalid' USING ERRCODE = 'HX003';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.applied_invoice_id IS NOT NULL AND NEW.applied_invoice_id IS DISTINCT FROM OLD.applied_invoice_id AND NOT EXISTS (
            SELECT 1 FROM invoice i WHERE i.id = NEW.applied_invoice_id AND i.tenant_id = NEW.tenant_id AND i.book_id = NEW.book_id))
       OR (NEW.payment_order_line_id IS NOT NULL AND NEW.payment_order_line_id IS DISTINCT FROM OLD.payment_order_line_id
           AND NOT EXISTS (SELECT 1 FROM payment_order_line pl WHERE pl.id = NEW.payment_order_line_id
                            AND pl.tenant_id = NEW.tenant_id)) THEN
        RAISE EXCEPTION 'credit_balance_reference_invalid' USING ERRCODE = 'HX003';
    END IF;
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id OR NEW.book_id IS DISTINCT FROM OLD.book_id
       OR NEW.amount_rappen IS DISTINCT FROM OLD.amount_rappen OR NEW.ledger_account_id IS DISTINCT FROM OLD.ledger_account_id
       OR NEW.money_account_id IS DISTINCT FROM OLD.money_account_id OR NEW.public_id IS DISTINCT FROM OLD.public_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at OR NEW.parent_id IS DISTINCT FROM OLD.parent_id
       OR (OLD.source_invoice_id IS NOT NULL AND NEW.source_invoice_id IS DISTINCT FROM OLD.source_invoice_id)
       OR (OLD.finance_transaction_id IS NOT NULL AND NEW.finance_transaction_id IS DISTINCT FROM OLD.finance_transaction_id)
       OR (OLD.resolve_transaction_ids IS NOT NULL AND NEW.resolve_transaction_ids IS DISTINCT FROM OLD.resolve_transaction_ids)
       OR (OLD.status IN ('applied', 'refunded', 'kept', 'voided') AND NEW.status IS DISTINCT FROM OLD.status)
       OR (OLD.status = 'refund_pending' AND NEW.status NOT IN ('refund_pending', 'refunded', 'open')) THEN
        RAISE EXCEPTION 'credit_balance_immutable' USING ERRCODE = 'HX006';
    END IF;
    RETURN NEW;
END
$$;
"""

CREDIT_VIEW = """
CREATE VIEW public.v_assistant_finance_credit AS
SELECT fb.id AS book_id, fb.public_id AS book_public_id, fb.name AS book_name, fb.currency,
       ('credit_' || c.status)::text AS metric, COUNT(*)::bigint AS item_count,
       COALESCE(SUM(c.amount_rappen), 0)::bigint AS sum_rappen
  FROM public.finance_credit_balance c
  JOIN public.finance_book fb ON fb.id = c.book_id AND fb.tenant_id = c.tenant_id
 WHERE c.tenant_id = public.hocx_rls_tenant() AND c.status IN ('open', 'refund_pending')
 GROUP BY fb.id, fb.public_id, fb.name, fb.currency, c.status
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

PARTNER_VIEW = """
CREATE VIEW public.v_assistant_partner_credit AS
SELECT c.partner_id, fb.currency, COUNT(*)::bigint AS item_count, COALESCE(SUM(c.amount_rappen), 0)::bigint AS credit_rappen
  FROM public.finance_credit_balance c
  JOIN public.finance_book fb ON fb.id = c.book_id AND fb.tenant_id = c.tenant_id
 WHERE c.tenant_id = public.hocx_rls_tenant() AND c.partner_id IS NOT NULL AND c.status IN ('open', 'refund_pending')
 GROUP BY c.partner_id, fb.currency
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _own_and_grant(view: str) -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_app') THEN ALTER VIEW public.{view} OWNER TO hocx_app; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_assistant') THEN GRANT SELECT ON public.{view} TO hocx_assistant; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    op.execute("ALTER TABLE public.finance_book ADD COLUMN overpayment_threshold_rappen integer NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_overpayment_threshold "
               "CHECK (overpayment_threshold_rappen BETWEEN 0 AND 10000)")
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT ck_invoice_payment_source")
    op.execute(f"ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_source CHECK ({_SOURCE_NEW})")  # sql-ok: feste Liste
    op.execute(
        """
        CREATE TABLE public.finance_credit_balance (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7() UNIQUE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            book_id bigint NOT NULL REFERENCES finance_book(id),
            partner_id bigint,
            recipient_user_id bigint REFERENCES app_user(id) ON DELETE SET NULL,
            source_invoice_id bigint REFERENCES invoice(id) ON DELETE SET NULL,
            source_bank_line_id bigint REFERENCES bank_statement_line(id) ON DELETE SET NULL,
            parent_id bigint REFERENCES finance_credit_balance(id),
            amount_rappen bigint NOT NULL,
            status text NOT NULL DEFAULT 'open',
            ledger_account_id bigint NOT NULL REFERENCES ledger_account(id),
            money_account_id bigint NOT NULL REFERENCES finance_account(id),
            finance_transaction_id bigint REFERENCES finance_transaction(id) ON DELETE SET NULL,
            resolve_transaction_ids bigint[],
            applied_invoice_id bigint REFERENCES invoice(id) ON DELETE SET NULL,
            applied_payment_id bigint REFERENCES invoice_payment(id) ON DELETE SET NULL,
            payment_order_line_id bigint REFERENCES payment_order_line(id) ON DELETE SET NULL,
            refund_iban text,
            note text,
            resolved_at timestamptz,
            resolved_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT ck_finance_credit_balance_amount CHECK (amount_rappen > 0 AND amount_rappen <= 99999999999),
            CONSTRAINT ck_finance_credit_balance_status CHECK (
                status IN ('open', 'refund_pending', 'applied', 'refunded', 'kept', 'voided')),
            CONSTRAINT ck_finance_credit_balance_note CHECK (note IS NULL OR char_length(note) <= 1000),
            CONSTRAINT fk_finance_credit_balance_partner FOREIGN KEY (tenant_id, partner_id)
                REFERENCES business_partner(tenant_id, id)
        )
        """
    )
    op.execute("CREATE INDEX idx_finance_credit_balance_book ON public.finance_credit_balance (book_id, status)")
    op.execute("CREATE INDEX idx_finance_credit_balance_tenant ON public.finance_credit_balance (tenant_id)")
    op.execute("CREATE INDEX idx_finance_credit_balance_partner ON public.finance_credit_balance (partner_id) "
               "WHERE partner_id IS NOT NULL")
    op.execute("CREATE INDEX idx_finance_credit_balance_user ON public.finance_credit_balance (recipient_user_id) "
               "WHERE recipient_user_id IS NOT NULL")
    op.execute("CREATE UNIQUE INDEX uq_finance_credit_balance_parent ON public.finance_credit_balance (parent_id) "
               "WHERE parent_id IS NOT NULL")
    op.execute(GUARD)
    op.execute("CREATE TRIGGER trg_finance_credit_balance_guard BEFORE INSERT OR UPDATE ON public.finance_credit_balance "
               "FOR EACH ROW EXECUTE FUNCTION public.hocx_credit_balance_guard()")
    op.execute(f"CREATE POLICY tenant_isolation ON public.finance_credit_balance FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.finance_credit_balance ENABLE ROW LEVEL SECURITY")
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.finance_credit_balance FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollennamen
    op.execute("ALTER TABLE public.payment_order_line ADD COLUMN credit_balance_id bigint "
               "REFERENCES finance_credit_balance(id) ON DELETE SET NULL")
    op.execute("CREATE UNIQUE INDEX uq_payment_order_line_credit ON public.payment_order_line (credit_balance_id) "
               "WHERE credit_balance_id IS NOT NULL")
    for view, sql in (("v_assistant_finance_credit", CREDIT_VIEW), ("v_assistant_partner_credit", PARTNER_VIEW)):
        op.execute(sql)
        op.execute(_own_and_grant(view))


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM public.finance_credit_balance) "
        "OR EXISTS (SELECT 1 FROM public.invoice_payment WHERE source = 'credit_balance') THEN "
        "RAISE EXCEPTION 'credit_balance_in_use: Rückbau nur ohne Guthaben'; END IF; END $$"
    )
    op.execute("DROP VIEW IF EXISTS public.v_assistant_partner_credit")
    op.execute("DROP VIEW IF EXISTS public.v_assistant_finance_credit")
    op.execute("DROP INDEX IF EXISTS public.uq_payment_order_line_credit")
    op.execute("ALTER TABLE public.payment_order_line DROP COLUMN IF EXISTS credit_balance_id")
    op.execute("DROP TABLE IF EXISTS public.finance_credit_balance")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_credit_balance_guard()")
    op.execute("ALTER TABLE public.invoice_payment DROP CONSTRAINT ck_invoice_payment_source")
    op.execute(f"ALTER TABLE public.invoice_payment ADD CONSTRAINT ck_invoice_payment_source CHECK ({_SOURCE_OLD})")  # sql-ok: feste Liste
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_overpayment_threshold")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS overpayment_threshold_rappen")
