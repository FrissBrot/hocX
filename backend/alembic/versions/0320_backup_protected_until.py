"""Geschützte Sicherungspunkte laufen ab (Datenschutz-Audit 2026-11-28, DEL-02)

Bisher überlebte ein geschützter Punkt (vor Deploy, vor Restore, von Hand) jede Aufbewahrungsregel
für immer: vollständige Kopien aller Daten ohne Ablauf. ``backup_set.protected_until`` begrenzt den
Schutz; danach gelten für den Punkt die normalen Regeln (app/backup/retention.py). Neue Punkte:
vor Deploy 30 Tage, vor Restore 90 Tage, von Hand mit Pflichtdatum.

Bestand: alle heute geschützten Punkte bekommen eine Frist AB DIESER MIGRATION - vor Deploy 30 Tage,
alle anderen (vor Restore, von Hand, CLI) 90 Tage. Wer einen Punkt länger braucht, verlängert den
Schutz vor Ablauf im Admin-Portal (System -> Backups -> Details des Punkts).

Dazu gehört: das Löschjournal bleibt neu so lange wie der älteste vorhandene Sicherungspunkt
(mindestens 400 Tage, erasure_journal.retention_days). Der Kommentar in 0144 («länger als jedes
Backup») traf bei längerer Aufbewahrung nicht zu; die Funktion erasure_journal_purge bleibt
unverändert (sie erzwingt nur die Untergrenze).

Plattformtabelle ohne Mandantendaten-Spalte, keine RLS-Änderung.

Revision ID: 0320_backup_protected_until
Revises: 0301_time_markers_manage
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0320_backup_protected_until"
down_revision = "0301_time_markers_manage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE backup_set ADD COLUMN protected_until timestamptz")
    op.execute(
        """
        UPDATE backup_set
        SET protected_until = now() + CASE WHEN trigger = 'pre_deploy' THEN interval '30 days' ELSE interval '90 days' END
        WHERE protected
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE backup_set DROP COLUMN protected_until")
