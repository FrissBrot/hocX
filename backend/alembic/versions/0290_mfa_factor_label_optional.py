"""MFA-Faktoren ohne gespeicherte deutsche Standardbezeichnung (1.7).

Bisher bekam jeder Faktor ohne eigenen Namen eine deutsche Bezeichnung gespeichert
(«Authenticator App für <E-Mail>», «Passkey für <E-Mail>»), die in jeder UI-Sprache deutsch blieb.
Neu ist ``user_mfa_factor.label`` optional: ohne eigenen Namen bleibt die Spalte leer, die
Oberfläche zeigt den übersetzten Typ.

Bestehende Zeilen: nur Bezeichnungen, die **exakt** der alten Standardbezeichnung mit der aktuellen
E-Mail des Kontos entsprechen, werden geleert. Eigene Namen (und Standardbezeichnungen mit einer
inzwischen geänderten E-Mail - nicht mehr eindeutig als Standard erkennbar) bleiben.

Revision ID: 0290_mfa_factor_label_optional
Revises: 0284_protocol_change_log
Create Date: 2026-11-27
"""

from __future__ import annotations

from alembic import op

revision = "0290_mfa_factor_label_optional"
down_revision = "0284_protocol_change_log"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE user_mfa_factor ALTER COLUMN label DROP NOT NULL")
    op.execute(
        """
        UPDATE user_mfa_factor f SET label = NULL
        FROM app_user u
        WHERE f.user_id = u.id
          AND ((f.factor_type = 'totp' AND f.label = 'Authenticator App für ' || u.email)
            OR (f.factor_type = 'webauthn' AND f.label = 'Passkey für ' || u.email))
        """
    )
    op.execute(
        """
        UPDATE user_mfa_factor f SET label = NULL
        FROM platform_admin a
        WHERE f.platform_admin_id = a.id AND f.factor_type = 'webauthn' AND f.label = 'Passkey für ' || a.email
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE user_mfa_factor f SET label = CASE WHEN f.factor_type = 'totp' THEN 'Authenticator App für ' ELSE 'Passkey für ' END || u.email
        FROM app_user u WHERE f.user_id = u.id AND f.label IS NULL
        """
    )
    op.execute(
        """
        UPDATE user_mfa_factor f SET label = 'Passkey für ' || a.email
        FROM platform_admin a WHERE f.platform_admin_id = a.id AND f.label IS NULL
        """
    )
    op.execute("UPDATE user_mfa_factor SET label = 'Passkey' WHERE label IS NULL")
    op.execute("ALTER TABLE user_mfa_factor ALTER COLUMN label SET NOT NULL")
