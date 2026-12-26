"""MWST abgerechnet bis je Buch

Revision ID: 2230_vat_settled_until
Revises: 2220_submission_arrival_notify
Create Date: 2026-12-25

Entscheid Nutzer 25.12.2026: die Organisation hält je Buch fest, bis zu welchem Tag sie die MWST mit der ESTV
abgerechnet hat (``finance_book.vat_settled_until``, NULL = nichts festgehalten). Danach entsteht oder ändert sich in
diesem Zeitraum keine MWST-relevante Zahl mehr (gleiche Daten wie die MWST-Auswertung, ``invoice_vat_service.vat_report``
und ``supplier_invoice_service.input_vat_report``):

* Kundenrechnung ausstellen mit Rechnungsdatum ≤ Sperre, Gutschrift mit Datum ≤ Sperre, Storno mit Stornodatum ≤ Sperre,
* Lieferantenrechnung erfassen mit Rechnungsdatum ≤ Sperre, Skonto/Abschreibung (auch deren Rückbuchung) mit Datum ≤
  Sperre, Storno mit Stornodatum ≤ Sperre.

Die Dienste lehnen neue Belege klar ab bzw. legen Storno/Rückbuchung auf den ersten offenen Tag
(``fiscal_year_service.locked_until``); der Trigger ``hocx_vat_settled_guard`` ist die Absicherung in der Datenbank
(Qualitätsregel Finanzen: Invariante als Constraint, Fehlercode HX015). Bestehende Belege bleiben unberührt (Sperre wirkt
nur beim Schreiben). Sicht ``v_assistant_finance_vat_settled``: das Datum je Buch für das Assistent-Werkzeug ``finance_vat``
(DEFINER-Sicht wie 2060, Eigentümer hocx_app, Mandant im Rumpf, nur Lesen für hocx_assistant).
"""

from alembic import op

revision = "2230_vat_settled_until"
down_revision = "2220_submission_arrival_notify"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
TOOL_ROLE = "hocx_assistant"
VIEW = "v_assistant_finance_vat_settled"

FISCAL_YEAR_LOCK = 909100074  # FISCAL_YEAR_LOCK_NAMESPACE (core/lock_ids.py), zweiter Schlüssel = Buch

# Absicherung: neue MWST-Belege (Ausstellung, Gutschrift, Erfassung, Skonto/Abschreibung, Storno) mit Datum ≤ Sperre
# ablehnen, ebenso das Verschieben eines solchen Datums in die Sperre (oder heraus). Die geteilte Advisory-Sperre je Buch
# (wie HX001 beim Jahresabschluss) verhindert, dass ein Beleg durchrutscht, während die Sperre gesetzt wird:
# ``invoice_vat_service.set_settled_until`` nimmt sie exklusiv.
_GUARD = f"""
CREATE OR REPLACE FUNCTION public.hocx_vat_settled_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp AS $$
DECLARE
    v_until date;
    v_book bigint;
    v_days date[] := ARRAY[]::date[];
    v_day date;
    v_vat_row boolean;
BEGIN
    IF TG_TABLE_NAME = 'invoice' OR TG_TABLE_NAME = 'supplier_invoice' THEN
        v_book := NEW.book_id;
    ELSIF TG_TABLE_NAME = 'invoice_payment' THEN
        SELECT i.book_id INTO v_book FROM invoice i WHERE i.id = NEW.invoice_id;
    ELSE
        SELECT i.book_id INTO v_book FROM supplier_invoice i WHERE i.id = NEW.invoice_id;
    END IF;
    IF v_book IS NULL THEN
        RETURN NEW;
    END IF;
    PERFORM pg_advisory_xact_lock_shared({FISCAL_YEAR_LOCK}, v_book::integer);
    SELECT b.vat_settled_until INTO v_until FROM finance_book b WHERE b.id = v_book;
    IF v_until IS NULL THEN
        RETURN NEW;
    END IF;
    IF TG_TABLE_NAME = 'invoice' OR TG_TABLE_NAME = 'supplier_invoice' THEN
        IF NEW.status <> 'draft' AND (TG_OP = 'INSERT' OR OLD.status = 'draft') THEN
            IF TG_TABLE_NAME = 'invoice' THEN
                v_days := v_days || NEW.issue_date;
            ELSE
                v_days := v_days || NEW.invoice_date;
            END IF;
        END IF;
        IF NEW.status = 'cancelled' AND (TG_OP = 'INSERT' OR OLD.status <> 'cancelled') THEN
            v_days := v_days || NEW.cancelled_on;
        END IF;
    ELSE
        -- MWST-Beleg: Gutschrift (invoice_payment.source = 'credit') bzw. Minderung (supplier_invoice_payment.kind <>
        -- 'payment'); getrennt abgefragt, weil PL/pgSQL beide Seiten eines OR auswertet (Spalte fehlt je Tabelle)
        IF TG_TABLE_NAME = 'invoice_payment' THEN
            v_vat_row := NEW.source = 'credit';
        ELSE
            v_vat_row := NEW.kind <> 'payment';
        END IF;
        IF v_vat_row AND TG_OP = 'INSERT' THEN
            v_days := v_days || NEW.paid_on;
        ELSIF v_vat_row AND NEW.paid_on IS DISTINCT FROM OLD.paid_on THEN
            v_days := v_days || NEW.paid_on || OLD.paid_on;
        END IF;
    END IF;
    FOREACH v_day IN ARRAY v_days LOOP
        IF v_day IS NOT NULL AND v_day <= v_until THEN
            RAISE EXCEPTION 'vat_period_settled' USING ERRCODE = 'HX015';
        END IF;
    END LOOP;
    RETURN NEW;
END
$$
"""  # sql-ok: feste Lock-ID

_TRIGGERS = (
    ("invoice", "trg_invoice_vat_settled", "INSERT OR UPDATE"),
    ("invoice_payment", "trg_invoice_payment_vat_settled", "INSERT OR UPDATE"),
    ("supplier_invoice", "trg_supplier_invoice_vat_settled", "INSERT OR UPDATE"),
    ("supplier_invoice_payment", "trg_supplier_invoice_payment_vat_settled", "INSERT OR UPDATE"),
)

_VIEW_SQL = f"""
CREATE VIEW public.{VIEW} AS
SELECT fb.id AS book_id, fb.public_id AS book_public_id, fb.name AS book_name, fb.currency, fb.vat_settled_until
  FROM public.finance_book fb
 WHERE fb.tenant_id = public.hocx_rls_tenant() AND fb.vat_settled_until IS NOT NULL
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _own_and_grant() -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN ALTER VIEW public.{VIEW} OWNER TO {APP_ROLE}; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{TOOL_ROLE}') THEN GRANT SELECT ON public.{VIEW} TO {TOOL_ROLE}; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    # Das Deploy fährt alle ausstehenden Migrationen in EINER Transaktion (Lehre 1.13.1).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.finance_book ADD COLUMN vat_settled_until date")
    op.execute(
        "ALTER TABLE public.finance_book ADD CONSTRAINT ck_finance_book_vat_settled "
        "CHECK (vat_settled_until IS NULL OR vat_settled_until >= DATE '2000-01-01')"
    )
    op.execute(_GUARD)
    for table, trigger, events in _TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {trigger} BEFORE {events} ON public.{table} "  # sql-ok: feste Bezeichner
            "FOR EACH ROW EXECUTE FUNCTION public.hocx_vat_settled_guard()"
        )
    op.execute(_VIEW_SQL)
    op.execute(_own_and_grant())


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: fester Sichtname
    for table, trigger, _events in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON public.{table}")  # sql-ok: feste Bezeichner
    op.execute("DROP FUNCTION IF EXISTS public.hocx_vat_settled_guard()")
    op.execute("ALTER TABLE public.finance_book DROP CONSTRAINT IF EXISTS ck_finance_book_vat_settled")
    op.execute("ALTER TABLE public.finance_book DROP COLUMN IF EXISTS vat_settled_until")
