"""Assistant quota snapshot

Revision ID: 1840_assistant_quota_snapshot
Revises: 1830_finance_account_book_fixed
Create Date: 2026-12-18
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision = "1840_assistant_quota_snapshot"
down_revision = "1830_finance_account_book_fixed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Historischer Snapshot des Monats-Kontingents (Entscheid 18.12.): in «Letzte Monate» soll jeder
    # vergangene Monat seinen damaligen Kontingentwert behalten, statt das aktuelle Kontingent
    # abzuleiten. Additiv: neue, nullbare Spalte an der bestehenden Tabelle assistant_usage_month.
    # Bestandszeilen bleiben NULL (vor Einführung) -> die Anzeige fällt dort auf das aktuelle
    # Kontingent zurück; ab jetzt schreibt app/assistant/credits.record_usage den geltenden Wert.
    # Keine RLS-Änderung nötig: die Tabelle ist bereits über tenant_id mit Policy geschützt (1600).
    op.add_column("assistant_usage_month", sa.Column("quota", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("assistant_usage_month", "quota")
