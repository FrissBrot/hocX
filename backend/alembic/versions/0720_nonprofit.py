"""hocX Nonprofit (1.13): Nonprofit-Kennzeichnung im Preiskatalog, Antrag und Zulassung.

- ``plan.nonprofit_only``: der Plan ist nur für zugelassene Nonprofit-Organisationen buchbar
  (unabhängig von ``is_bookable``, das weiterhin Website und «Neuer Mandant» steuert). Bestand:
  false - bestehende Pläne und Mandanten bleiben unverändert.
- ``tenant.nonprofit_*``: Zulassung durch einen Plattform-Admin (Zeitpunkt, Admin) und ein
  allfälliger Entzug. Buchbar ist ein Nonprofit-Plan nur mit Zulassung UND gültiger Verifizierung
  (``identity_verified_at``); geprüft im Backend (services/nonprofit_service.py), nicht per
  CHECK, weil ein Entzug der Verifizierung die Zulassung bewusst stehen lässt (Abo läuft bis
  Periodenende weiter, Meldung im Adminportal).
- ``nonprofit_application``: Antrag eines Mandanten-Admins mit den Angaben für die persönliche
  Prüfung. Höchstens ein offener Antrag je Mandant (partieller Unique-Index), Verlauf bleibt.
  ``tenant_id`` NOT NULL und RLS ``tenant_isolation`` wie identity_verification_request; der
  Claude-Connector bekommt keine Rechte.

Revision ID: 0720_nonprofit
Revises: 0680_mfa_reset_pending
Create Date: 2026-12-04
"""

from __future__ import annotations

from alembic import op

revision = "0720_nonprofit"
down_revision = "0680_mfa_reset_pending"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute("ALTER TABLE public.plan ADD COLUMN nonprofit_only boolean NOT NULL DEFAULT false")
    op.execute(
        """
        ALTER TABLE public.tenant
            ADD COLUMN nonprofit_approved_at timestamptz,
            ADD COLUMN nonprofit_approved_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            ADD COLUMN nonprofit_revoked_at timestamptz,
            ADD COLUMN nonprofit_revoked_note text
        """
    )
    op.execute(
        """
        CREATE TABLE nonprofit_application (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            status text NOT NULL DEFAULT 'pending',
            tenant_name text NOT NULL,
            legal_form text NOT NULL,
            purpose text NOT NULL,
            contribution text NOT NULL,
            areas text[] NOT NULL DEFAULT '{}',
            website_url text,
            evidence text,
            contact_name text NOT NULL,
            contact_role text NOT NULL,
            confirms_no_profit boolean NOT NULL,
            confirms_volunteer_led boolean NOT NULL,
            requested_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            requested_at timestamptz NOT NULL DEFAULT now(),
            decided_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            decided_at timestamptz,
            decision_note text,
            CONSTRAINT ck_nonprofit_application_status CHECK (status IN ('pending', 'approved', 'rejected', 'withdrawn')),
            CONSTRAINT ck_nonprofit_application_legal_form CHECK (legal_form IN ('association', 'foundation', 'cooperative', 'group', 'other')),
            CONSTRAINT ck_nonprofit_application_confirmed CHECK (confirms_no_profit AND confirms_volunteer_led),
            CONSTRAINT ck_nonprofit_application_lengths CHECK (
                char_length(purpose) <= 4000 AND char_length(contribution) <= 4000
                AND char_length(coalesce(evidence, '')) <= 2000 AND char_length(coalesce(website_url, '')) <= 500
                AND char_length(contact_name) <= 200 AND char_length(contact_role) <= 200
                AND cardinality(areas) <= 20
            )
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_nonprofit_application_pending ON nonprofit_application (tenant_id) WHERE status = 'pending'")
    op.execute("CREATE INDEX idx_nonprofit_application_tenant ON nonprofit_application (tenant_id, requested_at)")
    op.execute("CREATE INDEX idx_nonprofit_application_status ON nonprofit_application (status, requested_at)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.nonprofit_application FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.nonprofit_application ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS nonprofit_application")
    op.execute(
        """
        ALTER TABLE public.tenant
            DROP COLUMN IF EXISTS nonprofit_revoked_note,
            DROP COLUMN IF EXISTS nonprofit_revoked_at,
            DROP COLUMN IF EXISTS nonprofit_approved_by_admin_id,
            DROP COLUMN IF EXISTS nonprofit_approved_at
        """
    )
    op.execute("ALTER TABLE public.plan DROP COLUMN IF EXISTS nonprofit_only")
