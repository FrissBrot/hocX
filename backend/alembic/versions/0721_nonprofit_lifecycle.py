"""hocX Nonprofit (1.13): Ablauf der Zulassung, Bestätigung alle 2 Jahre, Nur-Lesen nach Entzug.

Nutzer-Entscheide 4.12.2026:
- ``tenant.nonprofit_expires_at``: Ende der Zulassung (Genehmigung bzw. letzte Bestätigung + 24
  Monate). Bestand: aus ``nonprofit_approved_at`` nachgetragen. ``nonprofit_reconfirmed_at``:
  letzte Bestätigung durch die Organisation. ``nonprofit_reminder_sent_at`` /
  ``nonprofit_expiry_reported_at``: Einmaligkeit der Erinnerung (30 Tage vorher) und der Meldung an
  die Plattform-Owner bei Ablauf; beide werden bei Genehmigung, Bestätigung und Verlängerung
  zurückgesetzt. Ein Ablauf sperrt nichts (der Plattform-Admin entscheidet).
- ``tenant.nonprofit_lapsed_at``: der Job ``nonprofit_lifecycle`` hat nach Entzug und Ende der
  bezahlten Periode die Features des Nonprofit-Plans auf «nur lesen» gesetzt und gemeldet. Wird
  geleert, sobald ein anderes Abo gebucht oder die Berechtigung wiederhergestellt ist.
- ``tenant.nonprofit_revoked_reason``: ``admin`` (Entzug von Hand) oder ``verification_revoked``
  (Entzug der Verifizierung entzieht die Zulassung in derselben Transaktion).
- ``nonprofit_confirmation``: bestätigte Angaben einer Organisation, gehen zur Kenntnis an
  /admin/nonprofit. RLS ``tenant_isolation`` wie ``nonprofit_application``.

Revision ID: 0721_nonprofit_lifecycle
Revises: 0720_nonprofit
Create Date: 2026-12-04
"""

from __future__ import annotations

from alembic import op

revision = "0721_nonprofit_lifecycle"
down_revision = "0720_nonprofit"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE public.tenant
            ADD COLUMN nonprofit_expires_at timestamptz,
            ADD COLUMN nonprofit_reconfirmed_at timestamptz,
            ADD COLUMN nonprofit_reminder_sent_at timestamptz,
            ADD COLUMN nonprofit_expiry_reported_at timestamptz,
            ADD COLUMN nonprofit_lapsed_at timestamptz,
            ADD COLUMN nonprofit_revoked_reason text,
            ADD CONSTRAINT ck_tenant_nonprofit_revoked_reason
                CHECK (nonprofit_revoked_reason IS NULL OR nonprofit_revoked_reason IN ('admin', 'verification_revoked'))
        """
    )
    # Neue Regel auch für den Bestand: ohne Verifizierung keine Zulassung (Grund verification_revoked)
    op.execute(
        "UPDATE public.tenant SET nonprofit_approved_at = NULL, nonprofit_approved_by_admin_id = NULL, "
        "nonprofit_revoked_at = COALESCE(identity_verification_revoked_at, now()), nonprofit_revoked_reason = 'verification_revoked' "
        "WHERE nonprofit_approved_at IS NOT NULL AND identity_verified_at IS NULL"
    )
    op.execute(
        "UPDATE public.tenant SET nonprofit_expires_at = nonprofit_approved_at + interval '24 months' "
        "WHERE nonprofit_approved_at IS NOT NULL AND nonprofit_expires_at IS NULL"
    )
    op.execute(
        """
        CREATE TABLE nonprofit_confirmation (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            tenant_name text NOT NULL,
            legal_form text NOT NULL,
            purpose text NOT NULL,
            contribution text NOT NULL,
            areas text[] NOT NULL DEFAULT '{}',
            website_url text,
            evidence text,
            contact_name text NOT NULL,
            contact_role text NOT NULL,
            changed boolean NOT NULL DEFAULT false,
            confirmed_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            confirmed_at timestamptz NOT NULL DEFAULT now(),
            previous_expires_at timestamptz,
            acknowledged_at timestamptz,
            acknowledged_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            CONSTRAINT ck_nonprofit_confirmation_legal_form CHECK (legal_form IN ('association', 'foundation', 'cooperative', 'group', 'other')),
            CONSTRAINT ck_nonprofit_confirmation_lengths CHECK (
                char_length(purpose) <= 4000 AND char_length(contribution) <= 4000
                AND char_length(coalesce(evidence, '')) <= 2000 AND char_length(coalesce(website_url, '')) <= 500
                AND char_length(contact_name) <= 200 AND char_length(contact_role) <= 200
                AND cardinality(areas) <= 20
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_nonprofit_confirmation_tenant ON nonprofit_confirmation (tenant_id, confirmed_at)")
    op.execute("CREATE INDEX idx_nonprofit_confirmation_open ON nonprofit_confirmation (confirmed_at) WHERE acknowledged_at IS NULL")
    op.execute(f"CREATE POLICY tenant_isolation ON public.nonprofit_confirmation FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.nonprofit_confirmation ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS nonprofit_confirmation")
    op.execute(
        """
        ALTER TABLE public.tenant
            DROP CONSTRAINT IF EXISTS ck_tenant_nonprofit_revoked_reason,
            DROP COLUMN IF EXISTS nonprofit_revoked_reason,
            DROP COLUMN IF EXISTS nonprofit_lapsed_at,
            DROP COLUMN IF EXISTS nonprofit_expiry_reported_at,
            DROP COLUMN IF EXISTS nonprofit_reminder_sent_at,
            DROP COLUMN IF EXISTS nonprofit_reconfirmed_at,
            DROP COLUMN IF EXISTS nonprofit_expires_at
        """
    )
