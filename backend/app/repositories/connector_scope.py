"""Filter einer Claude-Verbindung für die Files-Overview (app/claude_access/sources/photos.py)."""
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
