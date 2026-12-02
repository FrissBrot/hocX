"""Erkennung, Alarmkanal, Admin-Passkey-Frist (hocX 1.9.1, Security-Audit D-02, B-02 Teil 2).

- ``platform_admin.passkey_setup_until``: bis wann ein Admin-Konto ohne Passkey den ersten Passkey
  im Login selbst einrichten darf (Trust on first use). Danach lehnt der Login die Einrichtung ab,
  bis eine andere Owner-Person das Konto neu anlegt bzw. ``admin_cli allow-passkey-setup`` /
  ``reset-passkeys`` die Frist neu setzt. NULL = Frist ab ``created_at`` (Standard
  ``ADMIN_PASSKEY_SETUP_HOURS``). Übergang: bestehende aktive Konten ohne Passkey bekommen
  7 Tage ab dem Update - niemand wird durch das Update sofort ausgesperrt.
- ``platform_notification_settings.status_polled_at``: letzte erfolgreiche Abfrage des
  Statusendpunkts mit dem Status-Token (Uptime Kuma). Der Check ``alert_channel`` warnt, wenn ein
  Token gesetzt ist, aber niemand mehr abfragt.

Revision ID: 0390_sec_detect
Revises: 0381_storage_readonly_key
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0390_sec_detect"
down_revision = "0381_storage_readonly_key"
branch_labels = None
depends_on = None

TRANSITION_DAYS = 7


def upgrade() -> None:
    op.execute("ALTER TABLE platform_admin ADD COLUMN IF NOT EXISTS passkey_setup_until timestamptz")
    op.execute(
        f"""
        UPDATE platform_admin a SET passkey_setup_until = now() + interval '{TRANSITION_DAYS} days'
        WHERE a.is_active AND NOT EXISTS (
            SELECT 1 FROM user_mfa_factor f WHERE f.platform_admin_id = a.id AND f.factor_type = 'webauthn'
        )
        """  # sql-ok: feste Zahl aus dem Modul
    )
    op.execute("ALTER TABLE platform_notification_settings ADD COLUMN IF NOT EXISTS status_polled_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE platform_notification_settings DROP COLUMN IF EXISTS status_polled_at")
    op.execute("ALTER TABLE platform_admin DROP COLUMN IF EXISTS passkey_setup_until")
