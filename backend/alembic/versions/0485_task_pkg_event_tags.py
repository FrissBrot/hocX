"""Aufgabenpakete: mehrere Termin-Tags pro Aufgabe (hocX 1.10).

``task_package_item.recurrence_json`` speichert bei der Wiederholung «pro Termin» statt eines
einzelnen ``event_tag`` jetzt eine Liste ``event_tags`` (mindestens ein Tag, einer genügt; ein
Termin erzeugt die Aufgabe genau einmal, weil die Instanz über ``event:<id>`` eindeutig ist).

upgrade: jedes vorhandene ``event_tag`` wird zu ``event_tags`` = [getrimmter Tag] (leerer Tag →
leere Liste), ``event_tag`` fällt weg. Steht nach einem früheren Downgrade noch eine Liste
``event_tags`` im JSON und ist ``event_tag`` deren erster Eintrag, bleibt die Liste erhalten
(sonst hat der alte Code den Tag geändert, dann gilt der einzelne Tag). Bestehende Instanzen bleiben gültig (gleicher
occurrence_key), es entsteht nichts doppelt.

downgrade: genau ein Tag → wieder ``event_tag``, ``event_tags`` fällt weg. Mehrere Tags → der
alte Stand kennt nur einen Tag: ``event_tag`` = erster Tag, ``event_tags`` bleibt zusätzlich im
JSON stehen (der alte Code ignoriert den Schlüssel), damit beim erneuten Upgrade keine Tags
verloren sind. Keine Tags → ``event_tags`` fällt weg.

RLS: ``task_package_item`` ist über das Elternpaket gescopet (0134); ohne gesetzten Mandanten
(Migration) sieht die Policy alle Zeilen.

Revision ID: 0485_task_pkg_event_tags
Revises: 0475_caldav_events
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0485_task_pkg_event_tags"
down_revision = "0475_caldav_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE task_package_item
        SET recurrence_json = (recurrence_json - 'event_tag') || jsonb_build_object(
            'event_tags',
            CASE
                -- erneutes Upgrade nach einem Downgrade mit mehreren Tags: die erhaltene Liste
                -- gilt weiter, solange der alte Code den ersten Tag nicht geändert hat
                WHEN jsonb_typeof(recurrence_json -> 'event_tags') = 'array'
                     AND jsonb_array_length(recurrence_json -> 'event_tags') > 0
                     AND recurrence_json -> 'event_tags' -> 0 = recurrence_json -> 'event_tag'
                THEN recurrence_json -> 'event_tags'
                WHEN jsonb_typeof(recurrence_json -> 'event_tag') = 'string'
                     AND btrim(recurrence_json ->> 'event_tag') <> ''
                THEN jsonb_build_array(btrim(recurrence_json ->> 'event_tag'))
                ELSE '[]'::jsonb
            END
        )
        WHERE recurrence_json ? 'event_tag'
        """
    )


def downgrade() -> None:
    # genau ein Tag oder keiner: zurück zum einzelnen Wert
    op.execute(
        """
        UPDATE task_package_item
        SET recurrence_json = CASE
            WHEN jsonb_array_length(recurrence_json -> 'event_tags') = 1
            THEN (recurrence_json - 'event_tags') || jsonb_build_object('event_tag', recurrence_json -> 'event_tags' -> 0)
            ELSE recurrence_json - 'event_tags'
        END
        WHERE jsonb_typeof(recurrence_json -> 'event_tags') = 'array'
          AND jsonb_array_length(recurrence_json -> 'event_tags') <= 1
        """
    )
    # mehrere Tags: erster Tag für den alten Code, Liste bleibt erhalten
    op.execute(
        """
        UPDATE task_package_item
        SET recurrence_json = recurrence_json || jsonb_build_object('event_tag', recurrence_json -> 'event_tags' -> 0)
        WHERE jsonb_typeof(recurrence_json -> 'event_tags') = 'array'
          AND jsonb_array_length(recurrence_json -> 'event_tags') > 1
        """
    )
