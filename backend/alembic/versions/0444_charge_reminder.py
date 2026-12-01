"""Mahnungen für Forderungen (hocX 1.10, Plan Admin-Panel §6.4).

``tenant_charge.reminder_level`` (0 = keine, 1-3 = Mahnstufe) und ``reminder_sent_at``: der
Betreiber verschickt eine Zahlungserinnerung von Hand (Cashflow › Forderungen › «Mahnung senden»),
an die Vereins-Admins des Mandanten. Kein automatischer Versand, keine Gebühren - die fachlichen
Regeln (Fristen, Gebühren, QR-Rechnung) sind noch offen.

Revision ID: 0444_charge_reminder
Revises: 0443_domain_check_detail
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0444_charge_reminder"
down_revision = "0443_domain_check_detail"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenant_charge ADD COLUMN reminder_level smallint NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE tenant_charge ADD COLUMN reminder_sent_at timestamptz")
    op.execute("ALTER TABLE tenant_charge ADD CONSTRAINT ck_tenant_charge_reminder_level CHECK (reminder_level BETWEEN 0 AND 3)")


def downgrade() -> None:
    op.execute("ALTER TABLE tenant_charge DROP CONSTRAINT IF EXISTS ck_tenant_charge_reminder_level")
    op.execute("ALTER TABLE tenant_charge DROP COLUMN IF EXISTS reminder_sent_at")
    op.execute("ALTER TABLE tenant_charge DROP COLUMN IF EXISTS reminder_level")
