"""Termin: Herkunft aus Protokoll (hocX 1.17, «Termin direkt im Protokoll-Block anlegen»)

Ein Termin, der im Protokoll-Editor über «Termin verknüpfen › Neuen Termin erstellen» entsteht,
merkt sich sein Protokoll. Der Termin-Dialog zeigt «Angelegt in Protokoll …» (mit Link nur für
Personen, die das Protokoll lesen dürfen; Route ``GET /events/{id}/origin``).

- ``event.origin_protocol_id``: Protokoll, in dem der Termin angelegt wurde; NULL für alle übrigen
  Termine (Kalender, Import, Quellen). ON DELETE SET NULL: löscht jemand das Protokoll, bleibt der
  Termin im Kalender, nur ohne Herkunft.
- Keine neue Tabelle: die Spalte erbt RLS und Grants von ``event``. Dass Protokoll und Termin zum
  selben Mandanten gehören, prüft die Route (Protokoll über den Mandanten der Sitzung); Klon und
  Import leeren die Spalte (``tenant_clone_service``, ``tenant_import_service``).
- Bestand: keine Datenänderung (alle NULL), daher kein Deploy-Datentest.

Revision ID: 1410_event_origin_protocol
Revises: 1350_document_language_merge
Create Date: 2026-12-14
"""

import sqlalchemy as sa
from alembic import op

revision = "1410_event_origin_protocol"
down_revision = "1350_document_language_merge"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "event",
        sa.Column(
            "origin_protocol_id",
            sa.BigInteger(),
            sa.ForeignKey("protocol.id", ondelete="SET NULL", name="fk_event_origin_protocol"),
            nullable=True,
        ),
    )
    # Für ON DELETE SET NULL beim Löschen eines Protokolls (sonst Vollscan von event)
    op.create_index(
        "ix_event_origin_protocol_id", "event", ["origin_protocol_id"],
        postgresql_where=sa.text("origin_protocol_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_event_origin_protocol_id", table_name="event")
    op.drop_column("event", "origin_protocol_id")
