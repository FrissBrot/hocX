"""Passkey-Backup-Flags (1.15, B-04)

``user_mfa_factor.webauthn_backup_eligible`` (BE: der Schlüssel darf synchronisiert werden, fest je
Schlüssel) und ``webauthn_backup_state`` (BS: gerade synchronisiert, bei jeder Anmeldung nachgeführt).
Bestand NULL = unbekannt; die nächste Anmeldung füllt beide Werte. Nur Spalten, keine Daten.

Revision ID: 1080_passkey_backup_flags
Revises: 1070_reading_circles
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision = "1080_passkey_backup_flags"
down_revision = "1070_reading_circles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_mfa_factor", sa.Column("webauthn_backup_eligible", sa.Boolean(), nullable=True))
    op.add_column("user_mfa_factor", sa.Column("webauthn_backup_state", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("user_mfa_factor", "webauthn_backup_state")
    op.drop_column("user_mfa_factor", "webauthn_backup_eligible")
