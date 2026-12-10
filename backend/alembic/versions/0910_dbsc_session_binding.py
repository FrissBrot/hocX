"""Gerätegebundene Sitzungen (DBSC, Bedrohungsmodell TM-17)

auth_session bekommt die Bindung an einen Geräteschlüssel (app/auth_security/dbsc.py): Kennung der
DBSC-Sitzung im Browser, öffentlicher Schlüssel (JWK, nur öffentliche Teile), Algorithmus, Zeitpunkt
der Bindung und der letzten erfolgreichen Erneuerung des kurzlebigen Cookies. Kein privater
Schlüssel, keine Daten im Bestand (alle Spalten NULL = nicht gebunden). auth_session hat tenant_id
mit RLS (0282, fail-closed seit 0900); daran ändert sich nichts.

Revision ID: 0910_dbsc_session_binding
Revises: 0900_rls_fail_closed
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0910_dbsc_session_binding"
down_revision = "0900_rls_fail_closed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("auth_session", sa.Column("dbsc_session_id", sa.Text(), nullable=True))
    op.add_column("auth_session", sa.Column("dbsc_public_jwk", postgresql.JSONB(), nullable=True))
    op.add_column("auth_session", sa.Column("dbsc_alg", sa.Text(), nullable=True))
    op.add_column("auth_session", sa.Column("dbsc_bound_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("auth_session", sa.Column("dbsc_refreshed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_auth_session_dbsc_alg", "auth_session", "dbsc_alg IS NULL OR dbsc_alg IN ('ES256', 'RS256')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_auth_session_dbsc_alg", "auth_session", type_="check")
    for column in ("dbsc_refreshed_at", "dbsc_bound_at", "dbsc_alg", "dbsc_public_jwk", "dbsc_session_id"):
        op.drop_column("auth_session", column)
