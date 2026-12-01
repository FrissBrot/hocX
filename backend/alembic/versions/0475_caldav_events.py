"""Ein Gerät = ein CalDAV-Konto mit zwei Sammlungen (hocX 1.10, Entscheid User 2026-11-30).

``caldav_connection`` bekommt die Sammlung «Termine» (VEVENT, nur lesend) neben der
bisherigen Liste «Pendenzen» (VTODO):

- ``include_events`` / ``include_todos``: welche Sammlungen das Gerät sieht, mindestens eine.
  Bestandsgeräte bleiben wie bisher: nur Pendenzen (``include_events`` false).
- ``event_list_name``: Name der Sammlung «Termine» auf dem Gerät (vom Frontend in der UI-Sprache
  vorbelegt; NULL nur bei Bestandsgeräten ohne Termine).
- ``event_filter_tags`` / ``include_holidays``: Filter wie beim Kalender-Abo (Tags der Termine,
  Info-Termine «Ferien & Feiertage»); Zeitraum fest wie beim Abo.
- ``event_sync_snapshot``: sync-collection-Historie der Sammlung «Termine» (wie ``sync_snapshot``).

Keine neue Tabelle, die RLS-Policy von ``caldav_connection`` (0350) gilt weiter.

Revision ID: 0475_caldav_events
Revises: 0450_account_email_confirm
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0475_caldav_events"
down_revision = "0450_account_email_confirm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE caldav_connection ADD COLUMN include_events boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE caldav_connection ADD COLUMN include_todos boolean NOT NULL DEFAULT true")
    op.execute("ALTER TABLE caldav_connection ADD COLUMN event_list_name text")
    op.execute("ALTER TABLE caldav_connection ADD COLUMN event_filter_tags jsonb NOT NULL DEFAULT '[]'::jsonb")
    op.execute("ALTER TABLE caldav_connection ADD COLUMN include_holidays boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE caldav_connection ADD COLUMN event_sync_snapshot jsonb")
    op.execute(
        "ALTER TABLE caldav_connection ADD CONSTRAINT ck_caldav_connection_collections "
        "CHECK (include_events OR include_todos)"
    )
    op.execute(
        "ALTER TABLE caldav_connection ADD CONSTRAINT ck_caldav_connection_event_list_name "
        "CHECK (event_list_name IS NULL OR length(btrim(event_list_name)) BETWEEN 1 AND 120)"
    )
    op.execute(
        "ALTER TABLE caldav_connection ADD CONSTRAINT ck_caldav_connection_event_filter_tags "
        "CHECK (jsonb_typeof(event_filter_tags) = 'array' AND jsonb_array_length(event_filter_tags) <= 20)"
    )


def downgrade() -> None:
    # Ohne die neuen Spalten liefert der alte Code jeder Verbindung Pendenzen. Geräte, die nur
    # «Termine» abrufen, würden so ungefragt Pendenzen bekommen: diese Verbindungen entfallen
    # (Tickets per ON DELETE CASCADE). Die Person richtet das Gerät bei Bedarf neu ein.
    op.execute("DELETE FROM caldav_connection WHERE NOT include_todos")
    for constraint in ("ck_caldav_connection_event_filter_tags", "ck_caldav_connection_event_list_name", "ck_caldav_connection_collections"):
        op.execute(f"ALTER TABLE caldav_connection DROP CONSTRAINT IF EXISTS {constraint}")  # sql-ok: feste Bezeichner
    for column in ("event_sync_snapshot", "include_holidays", "event_filter_tags", "event_list_name", "include_todos", "include_events"):
        op.execute(f"ALTER TABLE caldav_connection DROP COLUMN IF EXISTS {column}")  # sql-ok: feste Bezeichner
