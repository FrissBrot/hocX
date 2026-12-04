"""Messphase «Abfragen ohne Mandantenkontext» (A-03/M15, 1.12.1)

Zähler je Tag und Quelle (Route-Vorlage, Job oder Prozess) für Abfragen, die ohne gebundenen
Mandanten und ohne Systemkontext eine Tabelle mit Row-Level-Security lesen oder schreiben
(app/core/rls_unscoped_monitor.py). Nur Bezeichner aus dem Code, keine Werte, keine IDs.
Plattformtabelle ohne tenant_id und ohne RLS (rls_global_tables.json); der Monitor löscht
Einträge nach 30 Tagen selbst.

Revision ID: 0701_rls_unscoped_query
Revises: 0700_rls_inventory_gaps
Create Date: 2026-12-04
"""

from alembic import op

revision = "0701_rls_unscoped_query"
down_revision = "0700_rls_inventory_gaps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE rls_unscoped_query (
            day date NOT NULL,
            source text NOT NULL,
            tables text NOT NULL DEFAULT '',
            caller text,
            count bigint NOT NULL DEFAULT 0,
            first_seen timestamptz NOT NULL DEFAULT now(),
            last_seen timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (day, source),
            CONSTRAINT ck_rls_unscoped_query_source CHECK (length(source) BETWEEN 1 AND 200)
        )
        """
    )
    # Default-Privilegien (0064) geben hocx_app alles; nötig sind nur Lesen, Zählen, Aufräumen.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_app') THEN "
        "REVOKE ALL ON rls_unscoped_query FROM hocx_app; "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON rls_unscoped_query TO hocx_app; END IF; END $$"
    )
    for role in ("hocx_abgabebox", "hocx_photo_worker", "hocx_connector", "hocx_geo"):
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON rls_unscoped_query FROM {role}; END IF; END $$"
        )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS rls_unscoped_query")
