"""Notweg der Passkey-Pflicht (1.15, Passkey-Pflicht für Admins, Paket P3)

- ``account_token.purpose`` kennt ``passkey_reset``: nach dem Zurücksetzen der Passkeys eines
  Pflicht-Kontos richtet die Person den neuen Passkey nur mit diesem Einmal-Link (an die hinterlegte
  Adresse, 24 h) UND ihrem Passwort ein - nicht mehr mit dem Passwort allein.
- Rücksetzung durch den hocX-Support mit Wartefrist: ``app_user.mfa_support_reset_due_at`` (Ausführung
  durch den Job ``mfa_support_reset``), ``mfa_support_reset_by`` (Plattform-Admin) und
  ``mfa_support_reset_reason``. Jede Person mit Rechteverwaltung der Organisation und die Person
  selbst können abbrechen.
- Claude-Connector (``hocx_connector``) liest von ``user_mfa_factor`` zusätzlich ``factor_type`` und
  ``locked_at`` (P4: Pflicht-Konto ohne nutzbaren Passkey gesperrt) - weiterhin keine Geheimnisse.
Nur Spalten, Rechte und eine erweiterte Prüfregel, keine Daten.

Revision ID: 1090_passkey_reset_paths
Revises: 1080_passkey_backup_flags
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision = "1090_passkey_reset_paths"
down_revision = "1080_passkey_backup_flags"
branch_labels = None
depends_on = None

_CONNECTOR_GRANT = """
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hocx_connector') THEN
        EXECUTE '{statement}';
    END IF;
END
$$;
"""
_PURPOSES_OLD = "('password_reset', 'invite', 'email_change', 'login_confirm')"
_PURPOSES_NEW = "('password_reset', 'invite', 'email_change', 'login_confirm', 'passkey_reset')"


def upgrade() -> None:
    op.execute("ALTER TABLE account_token DROP CONSTRAINT ck_account_token_purpose")
    op.execute(f"ALTER TABLE account_token ADD CONSTRAINT ck_account_token_purpose CHECK (purpose IN {_PURPOSES_NEW})")  # sql-ok: feste Liste aus dem Code
    op.add_column("app_user", sa.Column("mfa_support_reset_due_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "app_user",
        sa.Column("mfa_support_reset_by", sa.BigInteger(), sa.ForeignKey("platform_admin.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("app_user", sa.Column("mfa_support_reset_reason", sa.Text(), nullable=True))
    op.execute(_CONNECTOR_GRANT.format(statement="GRANT SELECT (factor_type, locked_at) ON user_mfa_factor TO hocx_connector"))  # sql-ok: feste Anweisung
    op.create_index(
        "idx_app_user_mfa_support_reset_due", "app_user", ["mfa_support_reset_due_at"],
        postgresql_where=sa.text("mfa_support_reset_due_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute(_CONNECTOR_GRANT.format(statement="REVOKE SELECT (factor_type, locked_at) ON user_mfa_factor FROM hocx_connector"))  # sql-ok: feste Anweisung
    op.drop_index("idx_app_user_mfa_support_reset_due", table_name="app_user")
    op.drop_column("app_user", "mfa_support_reset_reason")
    op.drop_column("app_user", "mfa_support_reset_by")
    op.drop_column("app_user", "mfa_support_reset_due_at")
    op.execute("DELETE FROM account_token WHERE purpose = 'passkey_reset'")
    op.execute("ALTER TABLE account_token DROP CONSTRAINT ck_account_token_purpose")
    op.execute(f"ALTER TABLE account_token ADD CONSTRAINT ck_account_token_purpose CHECK (purpose IN {_PURPOSES_OLD})")  # sql-ok: feste Liste aus dem Code
