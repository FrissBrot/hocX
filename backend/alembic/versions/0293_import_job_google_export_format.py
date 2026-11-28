"""Datei-Import aus Google Drive: Google-Dokumente wahlweise als PDF (1.7, Plan 2026-11-21 §3.4).

``import_job.google_export_format``: ``office`` (Standard, wie bisher: Docs → DOCX, Tabellen → XLSX,
Präsentationen → PPTX) oder ``pdf`` (alle drei als PDF). Zeichnungen kommen in beiden Fällen als PDF.
Gewählt beim Anlegen des Auftrags im Wizard, gilt fürs Auflisten (Dateiendung) und den Export.
Bestehende Aufträge behalten das Office-Format (Standardwert).

Revision ID: 0293_import_job_google_export_format
Revises: 0292_security_incident_groups
Create Date: 2026-11-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0293_import_job_google_export_format"
down_revision = "0292_security_incident_groups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("import_job", sa.Column("google_export_format", sa.Text(), nullable=False, server_default=sa.text("'office'")))
    op.create_check_constraint("ck_import_job_google_export_format", "import_job", "google_export_format IN ('office', 'pdf')")


def downgrade() -> None:
    op.drop_constraint("ck_import_job_google_export_format", "import_job", type_="check")
    op.drop_column("import_job", "google_export_format")
