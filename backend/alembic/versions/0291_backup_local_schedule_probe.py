"""Backup 1.7: Zeitplan in Schweizer Lokalzeit und «Verbindung jetzt prüfen».

- ``backup_settings.schedule_offset_minutes`` bedeutet neu «Minuten ab 00:00 Schweizer Zeit» statt
  «ab 00:00 UTC» (app/backup/schedule.py). Bestehende Werte werden um 60 Minuten verschoben
  (User-Entscheid 2026-11-27, F4 a: Winterzeit). So bleiben die heutigen Laufzeiten im Winter
  unverändert, und im Sommer laufen die Backups zur gleichen Schweizer Uhrzeit statt eine Stunde
  später. Der Standard wird 75 (01:15 Uhr), entsprechend dem bisherigen 15 (00:15 UTC).
  Das Raster bleibt für Intervalle, die 24 h teilen, identisch; bei anderen Intervallen verschiebt
  sich die Phase höchstens einmalig.
- Sofortige Verbindungsprüfung: das Backend vermerkt die Anfrage (``probe_requested_at``,
  ``probe_requested_by_email``), der backup-worker prüft Lesen, Schreiben und Sperren auf der
  Storage Box und schreibt das Ergebnis (nur Codes, keine Rohfehler) nach ``probe_result``.

Revision ID: 0291_backup_local_schedule_probe
Revises: 0290_mfa_factor_label_optional
Create Date: 2026-11-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0291_backup_local_schedule_probe"
down_revision = "0290_mfa_factor_label_optional"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE backup_settings SET schedule_offset_minutes = (schedule_offset_minutes + 60) % 1440")
    op.alter_column("backup_settings", "schedule_offset_minutes", server_default=sa.text("75"))
    op.add_column("backup_settings", sa.Column("probe_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("backup_settings", sa.Column("probe_requested_by_email", sa.Text(), nullable=True))
    op.add_column("backup_settings", sa.Column("probe_result", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("backup_settings", "probe_result")
    op.drop_column("backup_settings", "probe_requested_by_email")
    op.drop_column("backup_settings", "probe_requested_at")
    op.alter_column("backup_settings", "schedule_offset_minutes", server_default=sa.text("15"))
    op.execute("UPDATE backup_settings SET schedule_offset_minutes = (schedule_offset_minutes + 1380) % 1440")
