"""Anmeldeschluss und Sichtbarkeit pro Termin (1.18, Entscheide 17.12.)

Zwei neue, mandantengebundene Eigenschaften am bestehenden ``event`` (tenant_id + RLS bereits
vorhanden, keine neue Policy nötig):

- ``rsvp_deadline_at``: optionaler Anmeldeschluss (Datum/Zeit, NULL = kein Schluss, Standard).
  Nach Ablauf ist An-/Abmelden für normale Eingeladene gesperrt; die Leitung trägt weiter nach.
- ``attendance_list_visible``: pro Termin, ob die An-/Abmeldungen für alle Eingeladenen sichtbar
  sind. NULL = Vorgabe der Organisation (tenant.attendance_list_visible_to_invited) - «wie bisher».

Revision ID: 1760_anmeldeschluss_sichtbarkeit
Revises: 1750_dues
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op

revision = "1760_anmeldeschluss_sichtbarkeit"
down_revision = "1750_dues"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("event", sa.Column("rsvp_deadline_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("event", sa.Column("attendance_list_visible", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("event", "attendance_list_visible")
    op.drop_column("event", "rsvp_deadline_at")
