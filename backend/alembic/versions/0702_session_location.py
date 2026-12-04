"""Sitzungsnutzung überwachen (1.12.1, Cookie-Diebstahl)

auth_session bekommt den Netzbetreiber (ASN) bei Anmeldung bzw. letzter Bestätigung (Land steht
schon in country) und den Zeitpunkt, seit dem die Sitzung wegen eines Orts-/Netzwechsels eine
erneute Bestätigung braucht (app/auth_security/session_location.py). Keine IP-Adressen.
auth_session hat tenant_id mit RLS (0282), daran ändert sich nichts.

Revision ID: 0702_session_location
Revises: 0701_rls_unscoped_query
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0702_session_location"
down_revision = "0701_rls_unscoped_query"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("auth_session", sa.Column("asn", sa.BigInteger(), nullable=True))
    op.add_column("auth_session", sa.Column("location_reconfirm_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("auth_session", "location_reconfirm_at")
    op.drop_column("auth_session", "asn")
