"""Notfallmappe (Admin-Konsole › Backups): Zeitpunkt der letzten bestätigten Mappe.

``backup_settings.recovery_kit`` (JSONB, NULL = nie bestätigt): ``confirmed_at``, ``confirmed_by_email``,
``key_fingerprint`` (SHA-256 der erwarteten Schlüssel- und Dateinamen beim Erstellen), ``keys`` (die Namen,
keine Werte), ``hocx_version``. Das Skript meldet nichts an den Server zurück - der Owner bestätigt per
Klick, dass die Mappe erstellt und abgelegt ist (auditiert). Ändert sich die Erwartungsliste (neuer
Schlüssel nach Update/Rotation), zeigt die Konsole die Mappe als veraltet.

Revision ID: 0366_recovery_kit
Revises: 0360_openholidays
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0366_recovery_kit"
down_revision = "0360_openholidays"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("backup_settings", sa.Column("recovery_kit", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("backup_settings", "recovery_kit")
