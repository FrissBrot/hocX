"""Fotos nicht mehr nach Uploaddatum automatisch mit Terminen verknüpfen (1.7).

Die automatische Termin-Zuordnung (app/services/photo_event_link_service.py) gilt neu nur noch für
Fotos mit echtem Aufnahmedatum (EXIF) oder von Hand gesetztem, korrigiertem Datum
(app/services/capture_date.py::auto_link_date). Das Uploaddatum sagt nichts darüber, wann ein Foto
entstand: wer Bilder Tage später hochlud, bekam sie dem Termin des Upload-Tags zugeordnet.

Diese Migration löst die bestehenden AUTOMATISCHEN Verknüpfungen solcher Fotos (ohne EXIF- und
ohne korrigiertes Datum). Von Hand gewählte Verknüpfungen (event_auto_linked = false) bleiben
unberührt; Fotos und Alben werden nicht verändert.

Downgrade: stellt die gelösten Verknüpfungen nicht wieder her (sie liessen sich nur über das
Uploaddatum neu berechnen; das übernimmt bei Bedarf das Speichern des Termins im alten Stand).

Revision ID: 0335_photo_event_link_no_upload
Revises: 0334_incident_privacy_breach
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0335_photo_event_link_no_upload"
down_revision = "0334_incident_privacy_breach"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE gallery_image AS g
           SET event_id = NULL, event_auto_linked = false
          FROM stored_file AS s
         WHERE s.id = g.stored_file_id
           AND g.event_auto_linked
           AND g.event_id IS NOT NULL
           AND s.exif_taken_at IS NULL
           AND s.capture_corrected_at IS NULL
        """
    )


def downgrade() -> None:
    pass
