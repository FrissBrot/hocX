"""Persönliche UI-Einstellungen je Konto und Mandant (``user_ui_preference``, 1.14).

Kleine, generische Ablage für Bedienzustände, die einer Person auf jedem Gerät folgen sollen
(Entscheid 9./10.12.2026: Ein-/Ausklappzustand der Leisten im Document Studio pro Person). Je Konto,
Mandant und Schlüssel eine Zeile mit einem kleinen JSON-Wert. Welche Schlüssel es gibt und wie ihr
Wert aussieht, legt allein der Server fest (Allowlist ``services/ui_preference_service.py``); die
Datenbank begrenzt zusätzlich Schlüsselformat und Grösse, damit die Tabelle nie zum freien Speicher
wird. Keine Inhalte, keine Personendaten ausser der Zuordnung zum Konto.

- ``tenant_id`` NOT NULL und RLS ``tenant_isolation`` wie ``user_dashboard_preference`` (0600); die
  Routen filtern zusätzlich auf das eigene Konto (``user_id`` aus der Sitzung, nie aus der Anfrage).
  Eine Policy auf ``user_id`` ist nicht möglich, weil die Datenbank nur den Mandanten der Sitzung
  kennt (``app.tenant_id``), nicht das Konto.
- Der Claude-Connector (``hocx_connector``) bekommt keine Rechte auf die Tabelle.
- Nur neue Tabelle, keine Datenänderung.

Revision ID: 0970_user_ui_preference
Revises: 0960_todo_collective
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op

revision = "0970_user_ui_preference"
down_revision = "0960_todo_collective"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE user_ui_preference (
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            key text NOT NULL,
            value jsonb NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, tenant_id, key),
            CONSTRAINT ck_user_ui_preference_key CHECK (key ~ '^[a-z][a-z0-9_.]{0,63}$'),
            CONSTRAINT ck_user_ui_preference_size CHECK (pg_column_size(value) <= 2048)
        )
        """
    )
    op.execute("CREATE INDEX idx_user_ui_preference_tenant ON user_ui_preference (tenant_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.user_ui_preference FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.user_ui_preference ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS user_ui_preference")
