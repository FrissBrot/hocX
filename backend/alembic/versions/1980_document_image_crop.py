"""Zuschnitt-Vorschlag für Bilder mit Texterkennung (hocX 1.19, Paket B+)

``document_extraction.crop`` (JSONB, NULL = kein Bild bzw. noch nicht verarbeitet): erkannter Rand
(``detected``: vier Ecken relativ 0..1, ``confidence``), tatsächlich angewendete Ecken
(``applied``) und die Entscheidung der Person (``status``: ``proposed`` | ``accepted`` |
``rejected`` | ``adjusted``, ``decided_at``). Das Original bleibt immer unverändert; das Bild des
Zuschnitts ist eine erzeugte Datei mit Rolle ``preview``. Keine neue Tabelle: die Zeile hängt per
RLS an ``document_version`` (0134), die Stufen-Policies (1660) gelten für die ganze Zeile.

Revision ID: 1970_document_image_crop
Revises: 1960_document_text_search
Create Date: 2026-12-22
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "1970_document_image_crop"
down_revision = "1960_document_text_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_extraction", sa.Column("crop", JSONB(), nullable=True))
    op.create_check_constraint(
        "ck_document_extraction_crop_status", "document_extraction",
        "crop IS NULL OR crop->>'status' IN ('proposed', 'accepted', 'rejected', 'adjusted')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_document_extraction_crop_status", "document_extraction", type_="check")
    op.drop_column("document_extraction", "crop")
