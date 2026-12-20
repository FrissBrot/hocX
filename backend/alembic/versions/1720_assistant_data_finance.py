"""Assistent: Org-Schalter Fragen zu Finanzzahlen

Revision ID: 1720_assistant_data_finance
Revises: 1710_ledger_journal
Create Date: 2026-12-16
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision = "1720_assistant_data_finance"
down_revision = "1710_ledger_journal"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Finanzzahlen (1.18): Org-Schalter «Fragen zu Finanzzahlen» in den Assistent-Einstellungen.
    # Standard aus; nur zusammen mit «vertraulich» (und damit Datenfragen) wirksam - der CHECK bildet
    # die Abstufung ab. Nur additive Spalte auf der bestehenden, RLS-geschützten Tabelle assistant_tenant.
    op.add_column(
        "assistant_tenant",
        sa.Column("data_finance", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_check_constraint(
        "ck_assistant_tenant_data_finance", "assistant_tenant", "NOT data_finance OR data_confidential"
    )


def downgrade() -> None:
    op.drop_constraint("ck_assistant_tenant_data_finance", "assistant_tenant", type_="check")
    op.drop_column("assistant_tenant", "data_finance")
