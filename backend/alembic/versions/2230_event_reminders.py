"""Erinnerungen an Sitzungen und Termine (1.19, Roadmap D2)

- ``tenant.event_reminder_config`` (jsonb): an/aus und bis zu drei Zeitpunkte in Tagen vor dem
  Termin (Versand ab 07:00 Ortszeit). Nach dem Update aus (Entscheid R7), Vorgabe «2 Tage vorher» (R5).
- ``event.reminders_off``: «Für diesen Termin keine Erinnerung» (R8).

Revision ID: 2230_event_reminders
Revises: 2220_submission_arrival_notify
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "2230_event_reminders"
down_revision = "2220_submission_arrival_notify"
branch_labels = None
depends_on = None

DEFAULT = """'{"enabled": false, "days": [2]}'::jsonb"""


def upgrade() -> None:
    op.add_column("tenant", sa.Column("event_reminder_config", postgresql.JSONB(), nullable=False, server_default=sa.text(DEFAULT)))
    op.create_check_constraint(
        "ck_tenant_event_reminder_config", "tenant",
        "jsonb_typeof(event_reminder_config) = 'object' AND jsonb_typeof(event_reminder_config -> 'days') = 'array' "
        "AND jsonb_array_length(event_reminder_config -> 'days') BETWEEN 1 AND 3",
    )
    op.add_column("event", sa.Column("reminders_off", sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    op.drop_column("event", "reminders_off")
    op.drop_constraint("ck_tenant_event_reminder_config", "tenant", type_="check")
    op.drop_column("tenant", "event_reminder_config")
