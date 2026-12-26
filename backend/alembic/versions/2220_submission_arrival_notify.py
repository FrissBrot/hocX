"""Meldung bei neuen Abgaben (1.19, Roadmap D4)

- ``submission_assignment.notify_mode`` (off|instant|daily): je Abgabe sofort (10 min gebündelt) oder
  gesammelt um 18:00 Ortszeit; bestehende Abgaben bleiben «aus» (Entscheid R14), neue Abgaben
  bekommen «täglich» vom Formular/API.
- ``notify_recipient_ids`` (jsonb, interne Konto-IDs): bestimmte Personen statt Prüfer/Verwaltung (R13);
  beim Versand gilt nur, wer die Abgabe noch lesen darf.
- ``notify_cursor_at``: ab wann gemeldet wird (Einschalten setzt jetzt) - ältere Eingänge nie.
- ``submission_upload_file.arrival_notified_at``: Datei schon gemeldet (je Datei genau einmal; im
  Virenscan erst, wenn sauber).

Revision ID: 2220_submission_arrival_notify
Revises: 2210_assistant_models_gemma
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "2220_submission_arrival_notify"
down_revision = "2210_assistant_models_gemma"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("submission_assignment", sa.Column("notify_mode", sa.Text(), nullable=False, server_default=sa.text("'off'")))
    op.add_column(
        "submission_assignment",
        sa.Column("notify_recipient_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.add_column("submission_assignment", sa.Column("notify_cursor_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint("ck_submission_assignment_notify_mode", "submission_assignment", "notify_mode IN ('off', 'instant', 'daily')")
    op.create_check_constraint(
        "ck_submission_assignment_notify_recipients", "submission_assignment",
        "jsonb_typeof(notify_recipient_ids) = 'array' AND jsonb_array_length(notify_recipient_ids) <= 100",
    )
    op.add_column("submission_upload_file", sa.Column("arrival_notified_at", sa.DateTime(timezone=True), nullable=True))
    # Nur offene (noch nicht gemeldete) Dateien suchen
    op.create_index(
        "idx_submission_upload_file_arrival_open", "submission_upload_file", ["upload_id"],
        postgresql_where=sa.text("arrival_notified_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_submission_upload_file_arrival_open", table_name="submission_upload_file")
    op.drop_column("submission_upload_file", "arrival_notified_at")
    op.drop_constraint("ck_submission_assignment_notify_recipients", "submission_assignment", type_="check")
    op.drop_constraint("ck_submission_assignment_notify_mode", "submission_assignment", type_="check")
    op.drop_column("submission_assignment", "notify_cursor_at")
    op.drop_column("submission_assignment", "notify_recipient_ids")
    op.drop_column("submission_assignment", "notify_mode")
