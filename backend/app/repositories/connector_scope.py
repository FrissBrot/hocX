"""Filter einer Claude-Verbindung für die Files-Overview (app/claude_access/sources/photos.py, files.py)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class ConnectorPhotoScope:
    # Quellen der Overview (gallery_upload, protocol_image, submission_upload)
    sources: tuple[str, ...]
    # Tags mit ODER (leer = keine Einschränkung)
    tags_any: tuple[str, ...] = ()
    # Alben und Einzelfotos mit ODER (beide leer = keine Einschränkung)
    album_ids: tuple[uuid.UUID, ...] = ()
    file_ids: tuple[uuid.UUID, ...] = ()
    # Aus Cloud-Diensten (Google, Microsoft, Dropbox, WebDAV) importierte Dateien ausschliessen:
    # Standard blockiert; die Verbindung kann sie ausdrücklich freigeben (Fotos/Dateien, 1.10.2;
    # Datenschutzerklärung, Google API Limited Use). ZIP-/Ordner-Importe sind eigene Uploads.
    exclude_cloud_imports: bool = True
    # Quelle «Abgabebox» nur aus diesen Aufträgen (interne IDs; die einzeln gewählten Abgaben der
    # Verbindung, Security-Review 1.10 M2). None = keine zusätzliche Einschränkung.
    submission_assignment_ids: tuple[int, ...] | None = None
