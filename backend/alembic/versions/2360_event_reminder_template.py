"""Eigene Erinnerungszeitpunkte je Sitzungsvorlage (1.19, Roadmap D2 Ausbau)

- ``template.reminder_config`` (jsonb, NULL = Vorgabe der Organisation): ``{"days": [1-3 Zahlen], "audience": ...}``.
  Reine nullable Spalte auf einer bestehenden Tabelle; keine Daten ändern, keine neue Tabelle (RLS der
  Tabelle ``template`` gilt unverändert).

Revision ID: 2360_event_reminder_template
Revises: 2350_submission_display_date
Create Date: 2026-12-27
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "2360_event_reminder_template"
down_revision = "2350_submission_display_date"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("template", sa.Column("reminder_config", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(
        "ck_template_reminder_config", "template",
        "reminder_config IS NULL OR (jsonb_typeof(reminder_config) = 'object' AND jsonb_typeof(reminder_config -> 'days') = 'array' "
        "AND jsonb_array_length(reminder_config -> 'days') BETWEEN 1 AND 3)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_template_reminder_config", "template", type_="check")
    op.drop_column("template", "reminder_config")
