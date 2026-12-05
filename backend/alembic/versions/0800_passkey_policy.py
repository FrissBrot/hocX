"""Passkey-Pflicht je Organisation und Rolle (1.13, Bedrohungsmodell TM-01)

tenant.require_passkey / tenant_role.require_passkey: Konten der Organisation bzw. mit dieser Rolle
melden sich nur noch mit Passkey an und bestätigen nur noch mit Passkey (kein TOTP, kein E-Mail-Code,
kein Passwort als Bestätigung). app_user.passkey_grace_until: Übergangsfrist für bestehende Konten
ohne Passkey (wie mfa_grace_until, app/core/passkey_policy.py).
Alle drei Tabellen haben bereits tenant_id mit RLS bzw. hängen daran; neue Spalten ändern daran nichts.

Revision ID: 0800_passkey_policy
Revises: 0790_list_block_display
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0800_passkey_policy"
down_revision = "0790_list_block_display"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenant", sa.Column("require_passkey", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")))
    op.add_column("tenant_role", sa.Column("require_passkey", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")))
    op.add_column("app_user", sa.Column("passkey_grace_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("app_user", "passkey_grace_until")
    op.drop_column("tenant_role", "require_passkey")
    op.drop_column("tenant", "require_passkey")
