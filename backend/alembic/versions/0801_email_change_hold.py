"""Gekapertes Postfach (1.13, Bedrohungsmodell TM-03)

account_token (email_change):
- veto_token_hash/veto_expires_at: «Das war ich nicht»-Link in der Mail an die bisherige Adresse
  (nur SHA-256, Token nur im URL-Fragment), bricht die Änderung ab und beendet alle Sitzungen.
- confirmed_at/effective_at: Konten ohne zweiten Faktor - die neue Adresse ist bestätigt, wird aber
  erst nach der Haltefrist wirksam (Job email_change_apply).
app_user.sensitive_locked_until: nach «Passwort vergessen» ohne zweiten Faktor sind sensible
Aktionen bis dann gesperrt (Adresse, Faktor hinzufügen, Exporte, Claude-Verbindung, Rechte).
Beide Tabellen haben tenant_id mit RLS.

Revision ID: 0801_email_change_hold
Revises: 0800_passkey_policy
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0801_email_change_hold"
down_revision = "0800_passkey_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("account_token", sa.Column("veto_token_hash", sa.Text(), nullable=True))
    op.add_column("account_token", sa.Column("veto_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("account_token", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("account_token", sa.Column("effective_at", sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint("uq_account_token_veto_hash", "account_token", ["veto_token_hash"])
    op.create_index(
        "idx_account_token_held", "account_token", ["effective_at"],
        postgresql_where=sa.text("purpose = 'email_change' AND confirmed_at IS NOT NULL AND used_at IS NULL AND revoked_at IS NULL"),
    )
    op.add_column("app_user", sa.Column("sensitive_locked_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("app_user", "sensitive_locked_until")
    op.drop_index("idx_account_token_held", table_name="account_token")
    op.drop_constraint("uq_account_token_veto_hash", "account_token", type_="unique")
    op.drop_column("account_token", "effective_at")
    op.drop_column("account_token", "confirmed_at")
    op.drop_column("account_token", "veto_expires_at")
    op.drop_column("account_token", "veto_token_hash")
