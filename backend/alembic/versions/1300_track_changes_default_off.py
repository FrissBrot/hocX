"""Nachverfolgen bei neuen Protokollen standardmässig aus (hocX 1.16)

Ändert nur den Spalten-Default von ``protocol.track_changes_enabled`` (true -> false). Bestehende
Protokolle behalten ihren Wert; es werden keine Daten verändert.

Revision ID: 1300_track_changes_default_off
Revises: 1240_classification_protection
Create Date: 2026-12-13
"""

from alembic import op

revision = "1300_track_changes_default_off"
down_revision = "1240_classification_protection"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE protocol ALTER COLUMN track_changes_enabled SET DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE protocol ALTER COLUMN track_changes_enabled SET DEFAULT true")
