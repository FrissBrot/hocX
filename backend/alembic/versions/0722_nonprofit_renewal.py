"""hocX Nonprofit: Bestätigung nach Ablauf wird zum Verlängerungsantrag (1.13, Nutzer-Entscheid 5.12.2026).

Bestätigt eine Organisation ihre Angaben erst nach Ablauf der 2-Jahres-Frist, verlängert das nicht
mehr automatisch: die Bestätigung ist ein Antrag (``nonprofit_confirmation.renewal_requested``), den
der Plattform-Admin unter /admin/nonprofit prüft (Verlängern oder Entziehen). Vor Ablauf verlängert
eine Bestätigung weiter sofort. Bestand: ``false`` (alle bisherigen Bestätigungen haben verlängert).

Revision ID: 0722_nonprofit_renewal
Revises: 0721_nonprofit_lifecycle
Create Date: 2026-12-05
"""

from __future__ import annotations

from alembic import op

revision = "0722_nonprofit_renewal"
down_revision = "0721_nonprofit_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.nonprofit_confirmation ADD COLUMN renewal_requested boolean NOT NULL DEFAULT false")
    # Offene Verlängerungsanträge im Adminportal (Liste und Zähler)
    op.execute(
        "CREATE INDEX ix_nonprofit_confirmation_open_renewal ON public.nonprofit_confirmation (tenant_id) "
        "WHERE renewal_requested AND acknowledged_at IS NULL"
    )


def downgrade() -> None:
    # Ein offener Antrag nach Ablauf wäre in der älteren Version eine gewöhnliche Bestätigung zur
    # Kenntnis - die Zulassung bleibt abgelaufen, bis der Plattform-Admin verlängert.
    op.execute("DROP INDEX IF EXISTS public.ix_nonprofit_confirmation_open_renewal")
    op.execute("ALTER TABLE public.nonprofit_confirmation DROP COLUMN IF EXISTS renewal_requested")
