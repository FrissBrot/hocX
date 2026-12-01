"""Leserechte der Rolle ``hocx_connector`` für den Claude-Zugriff Schritt 2 (hocX 1.10).

Die Rolle aus ``0371_connector_db_role`` hat keine Default-Rechte: jede Tabelle, die ein Werkzeug
liest, braucht eine ausdrückliche Freigabe. 1.10 bringt die Werkzeuge ``todos_list``,
``events_list``, ``files_search``, ``file_get_text``, ``submissions_list``, ``submission_get`` und
``submission_file_get``; dazu lesen die Fotos-Werkzeuge seit den Videos (0400) Live-Clip-Aufträge.

Nur ``SELECT`` und nur, was die Werkzeuge unter der Rolle tatsächlich abfragen
(``tests/test_connector_db_role.py`` ruft jedes Werkzeug unter ``SET ROLE hocx_connector`` auf):

- Pendenzen: Zuständige (``protocol_todo_assignee``) und Herkunft aus Aufgabenpaketen
  (``task_package``, ``task_package_item``),
- Termine: Kategorien (``event_category``),
- Dateien: extrahierter Text und Verarbeitungsstand (``document_extraction``, ``document_job``),
  Ausschluss von Cloud-Importen (``import_job``, ``import_item``),
- Fotos/Videos: ``live_clip_job`` (nur fertig umgewandelte Clips werden ausgeliefert).

Die übrigen Tabellen der Werkzeuge (Protokolle, Termine, Dateien, Abgaben, Personen) gibt 0371
bereits frei. Schreibrechte ändern sich nicht.

Revision ID: 0490_connector_step2_grants
Revises: 0485_task_pkg_event_tags
Create Date: 2026-12-01
"""

from __future__ import annotations

from alembic import op

revision = "0490_connector_step2_grants"
down_revision = "0485_task_pkg_event_tags"
branch_labels = None
depends_on = None

ROLE = "hocx_connector"
READ_TABLES = (
    "protocol_todo_assignee", "task_package", "task_package_item", "event_category",
    "document_extraction", "document_job", "import_job", "import_item", "live_clip_job",
)


def _existing(tables: tuple[str, ...]) -> list[str]:
    bind = op.get_bind()
    return [t for t in tables if bind.exec_driver_sql(f"SELECT to_regclass('public.{t}') IS NOT NULL").scalar()]  # sql-ok: feste Tabellennamen


def upgrade() -> None:
    tables = _existing(READ_TABLES)
    if tables:
        op.execute(f"GRANT SELECT ON TABLE {', '.join('public.' + t for t in tables)} TO {ROLE}")  # sql-ok: feste Namen


def downgrade() -> None:
    tables = _existing(READ_TABLES)
    if tables:
        op.execute(f"REVOKE SELECT ON TABLE {', '.join('public.' + t for t in tables)} FROM {ROLE}")  # sql-ok: feste Namen
