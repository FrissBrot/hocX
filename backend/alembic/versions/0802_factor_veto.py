"""Neuer zweiter Faktor: «Das war ich nicht» und 24 h Abkühlung (1.13, Bedrohungsmodell TM-14)

user_mfa_factor:
- veto_token_hash/veto_expires_at: Einmal-Link im Hinweis «Neuer Faktor hinzugefügt» (nur SHA-256,
  Token nur im URL-Fragment, 7 Tage); entfernt genau diesen Faktor und beendet alle Sitzungen.
- cooldown_until: Faktor eines Kontos, das schon einen Faktor hatte, aus neuer Sitzung bzw. von
  unbekanntem Gerät hinzugefügt - bis dann keine anderen Faktoren entfernen und keine Login-Adresse
  ändern (app/auth_security/action_confirm.py::ensure_no_factor_cooldown).
user_mfa_factor hängt über app_user am Mandanten (Policy über die Elterntabelle, 0134).

Revision ID: 0802_factor_veto
Revises: 0801_email_change_hold
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0802_factor_veto"
down_revision = "0801_email_change_hold"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_mfa_factor", sa.Column("veto_token_hash", sa.Text(), nullable=True))
    op.add_column("user_mfa_factor", sa.Column("veto_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("user_mfa_factor", sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint("uq_user_mfa_factor_veto_hash", "user_mfa_factor", ["veto_token_hash"])


def downgrade() -> None:
    op.drop_constraint("uq_user_mfa_factor_veto_hash", "user_mfa_factor", type_="unique")
    op.drop_column("user_mfa_factor", "cooldown_until")
    op.drop_column("user_mfa_factor", "veto_expires_at")
    op.drop_column("user_mfa_factor", "veto_token_hash")
