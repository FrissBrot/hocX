"""Löschjournal: neue Arten für CalDAV-Passwort und Kalender-Abo (hocX 1.9.1).

Ein Restore spielt Löschungen und Widerrufe nach dem Sicherungspunkt erneut ab
(``services/erasure_journal.py``). Ein zurückgesetztes CalDAV-Passwort, eine neu erzeugte
Kalender-Abo-URL und ein gelöschtes Abo standen bisher nicht im Journal - ein Backup von davor
machte das alte Passwort bzw. die alte URL wieder gültig (1.9-Review).

- ``caldav_secret``: Passwort-Reset einer CalDAV-Verbindung; Replay = neues, unbekanntes Passwort.
- ``calendar_feed_token``: neue Abo-URL; Replay = neue URL (die Einstellungsseite zeigt sie).
- ``calendar_feed``: gelöschtes Abo; Replay = Löschung.

Revision ID: 0380_erasure_secret_kinds
Revises: 0371_connector_db_role
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0380_erasure_secret_kinds"
down_revision = "0371_connector_db_role"
branch_labels = None
depends_on = None

ERASURE_KINDS_OLD = (
    "tenant", "app_user", "protocol", "event", "submission_assignment", "submission_upload", "stored_file",
    "claude_connection", "caldav_connection",
)
ERASURE_KINDS_NEW = ERASURE_KINDS_OLD + ("caldav_secret", "calendar_feed_token", "calendar_feed")


def _kinds(kinds: tuple[str, ...]) -> str:
    return ", ".join(f"'{kind}'" for kind in kinds)


def upgrade() -> None:
    op.execute("ALTER TABLE erasure_journal DROP CONSTRAINT ck_erasure_journal_kind")
    op.execute(f"ALTER TABLE erasure_journal ADD CONSTRAINT ck_erasure_journal_kind CHECK (kind IN ({_kinds(ERASURE_KINDS_NEW)}))")  # sql-ok: feste Arten aus dieser Migration


def downgrade() -> None:
    op.execute("DELETE FROM erasure_journal WHERE kind IN ('caldav_secret', 'calendar_feed_token', 'calendar_feed')")
    op.execute("ALTER TABLE erasure_journal DROP CONSTRAINT ck_erasure_journal_kind")
    op.execute(f"ALTER TABLE erasure_journal ADD CONSTRAINT ck_erasure_journal_kind CHECK (kind IN ({_kinds(ERASURE_KINDS_OLD)}))")  # sql-ok: feste Arten aus dieser Migration
