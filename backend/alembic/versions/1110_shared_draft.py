"""Kennzeichen geteilter Entwurf an der Entwurfs-Revision

Revision ID: 1110_shared_draft
Revises: 1100_protocol_classification
Create Date: 2026-12-12
"""

from alembic import op

revision = "1110_shared_draft"
down_revision = "1100_protocol_classification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Spalte an bestehender Tabelle (Mandantenbezug und RLS liegen an document_template_revision schon vor).
    # Erst Spalte, dann Backfill, danach keine DDL mehr auf der Tabelle (zurückgestellte Trigger im Deploy).
    op.execute("ALTER TABLE document_template_revision ADD COLUMN shared_draft boolean NOT NULL DEFAULT false")
    # Bestand: ein offener Entwurf, den zuletzt eine andere Person als die anlegende geändert hat, ist geteilt.
    op.execute(
        "UPDATE document_template_revision SET shared_draft = true "
        "WHERE status = 'draft' AND updated_by IS DISTINCT FROM created_by"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE document_template_revision DROP COLUMN shared_draft")
