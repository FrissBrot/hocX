"""Dashboard-System 1.12: persönliches Layout der Übersicht (``user_dashboard_preference``).

Je Konto und Mandant eine Zeile mit dem angepassten Layout (JSONB: aktiver Schwerpunkt und je
Schwerpunkt die Widgets in Reihenfolge mit Grösse, dazu die beim Speichern bekannten Widgets) und
der Katalog-Version (``layout_version``), mit der es gespeichert wurde. Ohne Zeile gilt der
Standard des Schwerpunkts (``permissions/dashboard-widgets.json``). Der Server entfernt beim
Lesen alles, was das Konto nicht mehr sehen darf; die Zeile enthält nur Widget-IDs, keine Daten.

- ``tenant_id`` NOT NULL und RLS ``tenant_isolation`` wie die übrigen ``user_*_preference``-
  Tabellen (0153); die Routen filtern zusätzlich auf das eigene Konto (``user_id``).
- Der Claude-Connector (``hocx_connector``) bekommt keine Rechte auf die Tabelle.

Revision ID: 0600_user_dashboard_pref
Revises: 0555_claude_original_link
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op

revision = "0600_user_dashboard_pref"
down_revision = "0555_claude_original_link"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE user_dashboard_preference (
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            layout jsonb NOT NULL DEFAULT '{}'::jsonb,
            layout_version integer NOT NULL DEFAULT 1,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, tenant_id),
            CONSTRAINT ck_user_dashboard_layout_object CHECK (jsonb_typeof(layout) = 'object'),
            CONSTRAINT ck_user_dashboard_layout_size CHECK (pg_column_size(layout) <= 16384)
        )
        """
    )
    op.execute("CREATE INDEX idx_user_dashboard_preference_tenant ON user_dashboard_preference (tenant_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.user_dashboard_preference FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.user_dashboard_preference ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS user_dashboard_preference")
