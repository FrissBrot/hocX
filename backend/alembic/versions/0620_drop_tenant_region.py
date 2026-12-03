"""1.12: Kanton der Organisation entfernen (``tenant.region_code``, Migration 0505).

Der Kanton diente nur als Vorschlag für Feiertags- und Schulferienquellen. Diese speichern ihre
Regionen selbst (``integration_connection``, OpenHolidays-Subdivisions) und lesen den Kanton der
Organisation nirgends - es ist also nichts zu übertragen. Die Region wählt die Person seit 1.12 in
der Quelle selbst.

Downgrade legt die Spalte samt CHECK leer wieder an (die Werte sind weg).

Revision ID: 0620_drop_tenant_region
Revises: 0600_user_dashboard_pref
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op

revision = "0620_drop_tenant_region"
down_revision = "0600_user_dashboard_pref"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenant DROP CONSTRAINT IF EXISTS ck_tenant_region_code")
    op.execute("ALTER TABLE tenant DROP COLUMN IF EXISTS region_code")


def downgrade() -> None:
    op.execute("ALTER TABLE tenant ADD COLUMN IF NOT EXISTS region_code text")
    op.execute(
        "ALTER TABLE tenant ADD CONSTRAINT ck_tenant_region_code "
        "CHECK (region_code IS NULL OR region_code ~ '^[A-Z]{2}-[A-Z0-9]{1,12}$')"
    )
