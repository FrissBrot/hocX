"""Blöcke im Protokoll-Editor: Herkunft und Anpassung je Block (hocX 1.16)

Im Editor lassen sich Blöcke hinzufügen, löschen, sortieren und einstellen (Design «Blöcke im
Protokoll-Editor»). Dafür braucht jeder Protokollblock:

- ``origin``: ``template`` (aus der Vorlage materialisiert) oder ``protocol`` (im Editor angelegt).
  Löschen geht nur bei ``protocol``; der Vorlagen-Abgleich löscht solche Blöcke nie.
- ``config_customized``: ein Vorlagen-Block wurde in diesem Protokoll angepasst (Titel, im PDF,
  Einstellungen). Der Abgleich überschreibt ihn dann nicht; beim Abschliessen lässt sich die
  Anpassung in die Vorlage übernehmen.
- ``template_config_snapshot``: Stand der Vorlage beim ersten Anpassen (für «Auf Vorlage
  zurücksetzen» und die Abweichung ``block_config``).

Keine neue Tabelle: die Spalten erben den Schutz von ``protocol_element_block`` (RLS über die
Elternkette, 0134).

Bestand: alles ``template``; die leeren Textblöcke der im Editor hinzugefügten Traktanden
(``agenda_custom_block``, Traktandum ohne Vorlagenbezug) sind ``protocol``.

Einmalige Bereinigung (Fehler «doppelter Titel», automatisch beim Update): diese Textblöcke trugen
den Titel des Traktandums; im PDF stand er doppelt. Der Blocktitel wird geleert, wenn er gleich dem
Traktandentitel ist - nur in nicht abgeschlossenen Protokollen (abgeschlossene PDFs sind signiert
und bleiben wie sie sind; der PDF-Aufbau blendet den doppelten Titel ohnehin aus).

Revision ID: 1320_protocol_block_origin
Revises: 1240_classification_protection
Create Date: 2026-12-13
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "1320_protocol_block_origin"
down_revision = "1240_classification_protection"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "protocol_element_block",
        sa.Column("origin", sa.Text(), nullable=False, server_default=sa.text("'template'")),
    )
    op.create_check_constraint(
        "ck_protocol_element_block_origin", "protocol_element_block", "origin IN ('template', 'protocol')"
    )
    op.add_column(
        "protocol_element_block",
        sa.Column("config_customized", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
    )
    op.add_column("protocol_element_block", sa.Column("template_config_snapshot", postgresql.JSONB(), nullable=True))
    # Bestand: Textblöcke der im Editor hinzugefügten Traktanden sind im Protokoll entstanden
    op.execute(
        """
        UPDATE protocol_element_block b
        SET origin = 'protocol'
        FROM protocol_element e
        WHERE e.id = b.protocol_element_id
          AND e.template_element_id IS NULL
          AND e.origin = 'protocol'
          AND (b.configuration_snapshot_json ->> 'agenda_custom_block') = 'true'
        """
    )
    # Doppelter Titel: nur offene Protokolle (abgeschlossene sind signiert)
    op.execute(
        """
        UPDATE protocol_element_block b
        SET title_snapshot = '', display_title_snapshot = NULL
        FROM protocol_element e, protocol p
        WHERE e.id = b.protocol_element_id
          AND p.id = e.protocol_id
          AND p.status <> 'abgeschlossen'
          AND (b.configuration_snapshot_json ->> 'agenda_custom_block') = 'true'
          AND NULLIF(btrim(COALESCE(b.block_title_snapshot, '')), '') IS NULL
          AND lower(btrim(b.title_snapshot)) = lower(btrim(COALESCE(e.element_title_snapshot, e.section_name_snapshot)))
        """
    )


def downgrade() -> None:
    # Geleerte Titel bleiben leer (der PDF-Aufbau vor 1.16 zeigt dann keinen Untertitel - wie gewollt)
    op.drop_column("protocol_element_block", "template_config_snapshot")
    op.drop_column("protocol_element_block", "config_customized")
    op.drop_constraint("ck_protocol_element_block_origin", "protocol_element_block", type_="check")
    op.drop_column("protocol_element_block", "origin")
