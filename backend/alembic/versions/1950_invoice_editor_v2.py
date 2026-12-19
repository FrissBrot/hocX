"""Invoice editor v2

Revision ID: 1950_invoice_editor_v2
Revises: 1940_payment_order
Create Date: 2026-12-19
"""

import sqlalchemy as sa
from alembic import op

revision = "1950_invoice_editor_v2"
down_revision = "1940_payment_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Geplantes Rechnungsdatum im Entwurf (Rechnungs-Editor v2, F4/Paket 10). Nur relevant, solange
    # die Rechnung Entwurf ist: beim Ausstellen übernimmt hocX diesen Wert als endgültiges
    # issue_date (Fallback heute). Keine neue Tabelle, keine Mandantenspalte, keine Funktion -
    # die Spalte liegt auf der bestehenden, bereits RLS-geschützten Tabelle ``invoice``.
    op.add_column("invoice", sa.Column("draft_issue_date", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("invoice", "draft_issue_date")
