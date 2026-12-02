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
    # Alben und Einzelfotos mit ODER. Beide leer: nur mit ``unrestricted`` (Freigabe «alle») alles,
    # sonst nichts (1.11 Default-Deny, Security-Review 1.11 L2 - scheitert geschlossen, auch wenn ein
    # künftiger Aufrufer die Freigabe nicht vorher prüft)
    album_ids: tuple[uuid.UUID, ...] = ()
    file_ids: tuple[uuid.UUID, ...] = ()
    unrestricted: bool = False
    # Aus Cloud-Diensten (Google, Microsoft, Dropbox, WebDAV) importierte Dateien nie ausliefern:
    # die Datenschutzerklärung sagt für diese Importe «keine Weitergabe an Dritte, kein KI-Training»
    # zu (Plan 0.3/7.2, Google API Limited Use). ZIP-/Ordner-Importe sind eigene Uploads.
    exclude_cloud_imports: bool = True
    # Quelle «Abgabebox» nur aus diesen Aufträgen (interne IDs; die einzeln gewählten Abgaben der
    # Verbindung, Security-Review 1.10 M2). None = keine zusätzliche Einschränkung.
    submission_assignment_ids: tuple[int, ...] | None = None
