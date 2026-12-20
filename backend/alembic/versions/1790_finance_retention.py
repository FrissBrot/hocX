"""Finance retention (FX, Querschnitt Finanzen / Aufbewahrung)

Revision ID: 1790_finance_retention
Revises: 1780_assistant_finance
Create Date: 2026-12-17

Aufbewahrungspflicht Finanzen (10 Jahre, OR Art. 958f): der Verein bewahrt Rechnungen, Zahlungen,
Kontoauszugzeilen und Belege eines Geschäftsjahres mindestens 10 Jahre auf. Diese Migration:

* ``tenant_retention_policy.finance_years`` (NOT NULL DEFAULT 10, CHECK >= 10): die Frist ist immer
  aktiv und lässt sich nicht unter 10 Jahre stellen. Anders als die übrigen Regeln (NULL = aus) ist
  die Finanz-Aufbewahrung eine gesetzliche Pflicht und damit ohne Abschaltung.
* Neue ``retention_proposal``-Art ``finance_year`` (Löschvorschlag «Finanzdaten des Geschäftsjahres
  X»). Der Vorschlag entsteht erst, wenn ein abgeschlossenes Geschäftsjahr ``finance_years`` Jahre
  nach Jahresende liegt. Immer Vorschlag, nie ``auto_apply`` (siehe tenant_retention_service).
* ``hocx_invoice_guard`` (HX006) lässt das endgültige Löschen ausgestellter Rechnungen nur zu,
  solange die session-lokale Einstellung ``app.finance_retention_tenant`` genau diesen Mandanten
  nennt - gesetzt ausschliesslich im Aufbewahrungs-Löschpfad (finance_retention_service), mandanten-
  scharf, damit die Unveränderlichkeit sonst unangetastet bleibt.
"""

from alembic import op

revision = "1790_finance_retention"
down_revision = "1780_assistant_finance"
branch_labels = None
depends_on = None


# Unveränderlichkeit nach dem Ausstellen (HX006, Stand 1740) + Aufbewahrungs-Löschpfad: ausgestellte
# Rechnungen bleiben eingefroren; einzig der mandanten-scharf markierte Aufbewahrungslauf
# (set_config('app.finance_retention_tenant', <tenant_id>, true)) darf sie nach Ablauf der 10-Jahres-
# Frist endgültig löschen. Das Setzen auf einen fremden Mandanten hilft nicht: der Vergleich prüft
# OLD.tenant_id.
INVOICE_GUARD_RETENTION = """
CREATE OR REPLACE FUNCTION public.hocx_invoice_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF NOT EXISTS (SELECT 1 FROM tenant WHERE id = OLD.tenant_id) THEN
            RETURN OLD;  -- Mandant wird gelöscht (Kaskade)
        END IF;
        IF OLD.status <> 'draft'
           AND COALESCE(current_setting('app.finance_retention_tenant', true), '') <> OLD.tenant_id::text THEN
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

# Stand 1740 (ohne Aufbewahrungs-Ausnahme) - für den Rückbau.
INVOICE_GUARD_1740 = """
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


def upgrade() -> None:
    # Finanz-Aufbewahrung: Pflichtfrist >= 10 Jahre, immer aktiv (kein NULL/aus wie die übrigen Regeln).
    op.execute(
        "ALTER TABLE public.tenant_retention_policy "
        "ADD COLUMN finance_years smallint NOT NULL DEFAULT 10 "
        "CONSTRAINT ck_tenant_retention_finance_years CHECK (finance_years >= 10)"
    )
    # Neue Vorschlagsart für Finanzdaten eines abgeschlossenen Geschäftsjahres (je Buch).
    op.execute("ALTER TABLE public.retention_proposal DROP CONSTRAINT ck_retention_proposal_kind")
    op.execute(
        "ALTER TABLE public.retention_proposal ADD CONSTRAINT ck_retention_proposal_kind "
        "CHECK (kind IN ('submission_upload', 'gallery_image', 'finance_year'))"
    )
    # Aufbewahrungs-Löschpfad darf ausgestellte Rechnungen nach Fristablauf löschen (mandanten-scharf).
    op.execute(INVOICE_GUARD_RETENTION)


def downgrade() -> None:
    op.execute(INVOICE_GUARD_1740)
    op.execute("DELETE FROM public.retention_proposal WHERE kind = 'finance_year'")
    op.execute("ALTER TABLE public.retention_proposal DROP CONSTRAINT ck_retention_proposal_kind")
    op.execute(
        "ALTER TABLE public.retention_proposal ADD CONSTRAINT ck_retention_proposal_kind "
        "CHECK (kind IN ('submission_upload', 'gallery_image'))"
    )
    op.execute(
        "ALTER TABLE public.tenant_retention_policy "
        "DROP CONSTRAINT IF EXISTS ck_tenant_retention_finance_years"
    )
    op.execute("ALTER TABLE public.tenant_retention_policy DROP COLUMN finance_years")
