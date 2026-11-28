"""Kennzeichen «Datenschutzverletzung» am Vorfall mit eigener Aufbewahrung (LEG-005, LOG-001)

Vorfälle des Sicherheitsbereichs werden 365 Tage nach der letzten Aktivität gelöscht
(``security_incident_retention``). Dient ein Vorfall als Beleg einer dokumentierten Verletzung der
Datensicherheit, verlangt DSV Art. 15 Abs. 4 mindestens zwei Jahre ab der Meldung.

- ``security_incident.privacy_breach`` (Standard false) und ``privacy_breach_marked_at``: setzt ein
  Plattform-Admin (owner, mit Passkey) im Vorfall. Der Aufbewahrungsjob behält gekennzeichnete
  Vorfälle mindestens 730 Tage ab letzter Aktivität und ab der Kennzeichnung
  (app/auth_security/incidents.py::purge).
- Kein Backfill: bestehende Vorfälle bleiben ungekennzeichnet.
- Plattformdaten ohne neuen Mandantenbezug; RLS der Tabelle (0282) gilt unverändert.

Das Kennzeichen ersetzt das Verzeichnis der Verletzungen nicht (RUNBOOK, Abschnitt
«Datenschutzverletzung»): die Tabelle kennt nur Vorfälle des Anmeldeschutzes (``auth:%``), und mit
einem Mandanten bzw. Konto verschwinden bzw. anonymisieren sich dessen Vorfälle weiterhin.

Revision ID: 0334_security_incident_privacy_breach
Revises: 0333_submission_link_expiry
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0334_security_incident_privacy_breach"
down_revision = "0333_submission_link_expiry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE security_incident
            ADD COLUMN privacy_breach boolean NOT NULL DEFAULT false,
            ADD COLUMN privacy_breach_marked_at timestamptz,
            ADD CONSTRAINT ck_security_incident_privacy_breach CHECK (privacy_breach = (privacy_breach_marked_at IS NOT NULL))
        """
    )
    op.execute("CREATE INDEX idx_security_incident_privacy_breach ON security_incident (privacy_breach_marked_at) WHERE privacy_breach")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_security_incident_privacy_breach")
    op.execute(
        """
        ALTER TABLE security_incident
            DROP CONSTRAINT IF EXISTS ck_security_incident_privacy_breach,
            DROP COLUMN IF EXISTS privacy_breach_marked_at,
            DROP COLUMN IF EXISTS privacy_breach
        """
    )
