"""Löschjournal: Einträge als «verzichtet» kennzeichnen (Security-Review 1.7, M2)

Wird bei einem Restore das erneute Anwenden der Löschungen bewusst abgeschaltet (mit Begründung),
sind die betroffenen Objekte wieder in Kraft. Ihre Journal-Einträge bleiben erhalten, dürfen aber
von keinem späteren Restore mehr angewendet werden - sonst löschte der Restore eines späteren
Punkts sie erneut (bei Art ``tenant`` den ganzen Mandanten). ``waived_at``/``waived_reason`` halten
den Verzicht am Eintrag fest; app/services/erasure_journal.py nimmt solche Einträge von jedem Replay
aus, die Kopie im Borg-Repository trägt das Kennzeichen mit.

Die Laufzeitrolle hocx_app behält nur INSERT/SELECT (0144): gekennzeichnet wird ausschliesslich vom
Backup-Worker und der Recovery-CLI. Plattformtabelle, keine RLS-Änderung.

Revision ID: 0336_erasure_journal_waived
Revises: 0335_photo_event_link_no_upload
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0336_erasure_journal_waived"
down_revision = "0335_photo_event_link_no_upload"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE erasure_journal ADD COLUMN waived_at timestamptz, ADD COLUMN waived_reason text")


def downgrade() -> None:
    op.execute("ALTER TABLE erasure_journal DROP COLUMN waived_reason, DROP COLUMN waived_at")
