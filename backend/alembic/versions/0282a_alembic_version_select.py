"""Leserecht der Laufzeitrolle auf alembic_version (1.6.2).

Einstellungen › Technik im Plattform-Admin (GET /api/admin/settings/system) zeigt den Stand der
Datenbankmigrationen. Die Tabelle ``alembic_version`` legt Alembic selbst an, bevor die
Standardrechte für neue Tabellen greifen; die Laufzeitrolle ``hocx_app`` hatte darauf kein
Leserecht. In Produktion (Backend als hocx_app) endete die Seite mit «permission denied for table
alembic_version». In den Tests fiel es nicht auf, weil sie als Eigentümerrolle laufen.

Nur SELECT: die Rolle darf den Stand lesen, nie ändern.

Revision ID: 0282a_alembic_version_select
Revises: 0282_security_incidents
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0282a_alembic_version_select"
down_revision = "0282_security_incidents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_app') THEN
                GRANT SELECT ON TABLE public.alembic_version TO hocx_app;
            END IF;
        END
        $$
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_app') THEN
                REVOKE SELECT ON TABLE public.alembic_version FROM hocx_app;
            END IF;
        END
        $$
        """
    )
