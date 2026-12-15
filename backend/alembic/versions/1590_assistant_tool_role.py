"""Zweite Linie für die Werkzeuge des KI-Assistenten (hocX 1.17, Paket T0)

Der Assistent ruft die Lese-Werkzeuge des Claude-Connectors im Backend auf (Rolle ``hocx_app``).
Damit für diese Werkzeug-Phase dieselbe zweite Linie in der Datenbank gilt wie für den Connector
(nur lesende Tabellenrechte, RESTRICTIVE-Policies «höchstens intern» aus 1220 und 1240), wechselt die
Werkzeug-Session per ``SET LOCAL ROLE hocx_connector`` die Rolle (``app/claude_access/tool_db_role.py``).

Dafür wird ``hocx_app`` Mitglied von ``hocx_connector`` mit

- ``INHERIT FALSE``: ``hocx_app`` erbt weder Rechte noch Policies der Rolle. Wichtig: Policies
  ``TO hocx_connector`` gälten sonst für jede Abfrage der App - vertrauliche Dateien und Termine wären
  in der App unsichtbar.
- ``SET TRUE``: ``hocx_app`` darf ausdrücklich in die Rolle wechseln (nur nach unten: die Rolle hat
  weniger Rechte als ``hocx_app``).
- ohne ``ADMIN OPTION``.

Keine Datenänderung, kein Secret (``SET ROLE`` braucht kein Passwort). Fehlt eine der Rollen (z. B.
Restore-Datenbanken ohne Laufzeitrollen), tut die Migration nichts; die Werkzeug-Session scheitert
dann geschlossen (``ToolRoleUnavailable``).

Revision ID: 1590_assistant_tool_role
Revises: 1440_circle_source_filter_option
Create Date: 2026-12-14
"""

from alembic import op

revision = "1590_assistant_tool_role"
down_revision = "1440_circle_source_filter_option"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
TOOL_ROLE = "hocx_connector"

_BOTH_ROLES = f"""
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}')
       AND EXISTS (SELECT FROM pg_roles WHERE rolname = '{TOOL_ROLE}') THEN
"""  # sql-ok: feste Rollennamen


def upgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            {_BOTH_ROLES}
                GRANT {TOOL_ROLE} TO {APP_ROLE} WITH INHERIT FALSE, SET TRUE, ADMIN FALSE;
            END IF;
        END
        $$;
        """  # sql-ok: feste Rollennamen
    )


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            {_BOTH_ROLES}
                REVOKE {TOOL_ROLE} FROM {APP_ROLE};
            END IF;
        END
        $$;
        """  # sql-ok: feste Rollennamen
    )
