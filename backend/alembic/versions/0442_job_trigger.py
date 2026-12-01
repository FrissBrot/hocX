"""Handaktion «Job jetzt ausführen» (hocX 1.10, Plan Admin-Panel §6.4).

Der Web-Prozess ruft keinen Job direkt auf. Er legt eine Anforderung in ``job_trigger`` ab (eine
Zeile je Job, ``picked_at`` NULL = offen); die Loops in ``run_advisory_locked_loop`` sehen offene
Anforderungen (Abfrage alle paar Sekunden je Prozess, core/job_triggers.py) und ticken dann
sofort statt erst nach dem Takt. Nur Jobs mit ``manual=True`` in job_registry.py; Backups,
Restores und Löschjobs haben eigene Wege bzw. laufen nur im Takt. Plattformdaten, kein RLS.

Revision ID: 0442_job_trigger
Revises: 0441_system_error_group
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0442_job_trigger"
down_revision = "0441_system_error_group"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE job_trigger (
            job_name text PRIMARY KEY,
            requested_at timestamptz NOT NULL DEFAULT now(),
            requested_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            picked_at timestamptz,
            CONSTRAINT ck_job_trigger_name CHECK (job_name ~ '^[a-z0-9_]{1,64}$')
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS job_trigger")
