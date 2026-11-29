"""Einteilung gespeicherter Dateien in Foto, Video und Dokument - die eine Stelle dafür.

Ein Galerie-Video ist ein **Galerie-Medium** neben dem Foto, keine Unterart von «Bild»:

- ``is_photo_mime``: nur Bilder. Alles, was Pixel eines Fotos braucht (pHash, Qualität, Gesichter,
  EXIF schreiben, Bilder bereinigen, Ähnlichkeit, Metadaten-Backfill), bleibt hierauf beschränkt.
- ``is_video_mime``: Videos. Achtung: Live-Photo-Clips, Abspielkopien und Hover-Vorschauen sind
  ebenfalls ``video/*``, haben aber nie eine ``gallery_image``-Zeile. Eine Abfrage direkt über
  ``stored_file`` (Speicherübersicht, Statistik, Backfills) muss deshalb über die Herkunft joinen
  (``gallery_video_sql``), sonst zählen Begleitdateien mit. In der Dateiübersicht
  (StoredFileRepository._files_overview_branches) erscheinen nur Herkunftszeilen, dort genügt der Typ.
- ``is_gallery_media_mime``: Fotos und Videos (Listen, Alben, Rechte photos.*, Papierkorb, Suche).

Jedes ``LIKE 'image/%'`` ausserhalb dieses Moduls ist eine bewusste «nur Foto»-Stelle; neue Stellen
meldet tests/test_media_kind_inventory.py.
"""

from __future__ import annotations

from sqlalchemy import and_, or_, select
from sqlalchemy.sql.elements import ColumnElement

PHOTO_MIME_PATTERN = "image/%"
VIDEO_MIME_PATTERN = "video/%"

# Galerie-Videos, die der Direkt-Upload annimmt (Inkrement 1: ISO-BMFF/QuickTime). Den gespeicherten
# MIME-Typ legt immer der Server fest (services/video_container.sniff_video_mime).
GALLERY_VIDEO_EXTENSIONS = (".mp4", ".m4v", ".mov")
GALLERY_VIDEO_MIME_TYPES = frozenset({"video/mp4", "video/quicktime"})


def is_photo_mime(mime_type: str | None) -> bool:
    return bool(mime_type) and mime_type.startswith("image/")


def is_video_mime(mime_type: str | None) -> bool:
    return bool(mime_type) and mime_type.startswith("video/")


def is_gallery_media_mime(mime_type: str | None) -> bool:
    return is_photo_mime(mime_type) or is_video_mime(mime_type)


def media_kind_for(mime_type: str | None) -> str | None:
    """'image' | 'video' | None (Dokument) - Feld media_kind der Dateiübersicht."""
    if is_photo_mime(mime_type):
        return "image"
    if is_video_mime(mime_type):
        return "video"
    return None


def is_gallery_video_name(filename: str | None) -> bool:
    return bool(filename) and filename.lower().endswith(GALLERY_VIDEO_EXTENSIONS)


# ── SQL-Gegenstücke ─────────────────────────────────────────────────────────────────────────


def photo_sql(mime_column) -> ColumnElement[bool]:
    return mime_column.like(PHOTO_MIME_PATTERN)


def video_sql(mime_column) -> ColumnElement[bool]:
    return mime_column.like(VIDEO_MIME_PATTERN)


def gallery_media_sql(mime_column) -> ColumnElement[bool]:
    return or_(mime_column.like(PHOTO_MIME_PATTERN), mime_column.like(VIDEO_MIME_PATTERN))


def not_gallery_media_sql(mime_column) -> ColumnElement[bool]:
    return or_(mime_column.is_(None), and_(mime_column.notlike(PHOTO_MIME_PATTERN), mime_column.notlike(VIDEO_MIME_PATTERN)))


def media_kind_sql(mime_column, media_kind: str | None) -> ColumnElement[bool]:
    """Filter «Fotos | Videos | Alle» der Galerie (None = beide)."""
    if media_kind == "image":
        return photo_sql(mime_column)
    if media_kind == "video":
        return video_sql(mime_column)
    return gallery_media_sql(mime_column)


def gallery_video_sql(stored_file_model) -> ColumnElement[bool]:
    """Ein Galerie-Video über stored_file direkt: video/* UND gallery_image-Herkunft (keine Clips,
    keine Abspielkopien, keine Vorschauen)."""
    from app.models.entities import GalleryImage

    return and_(
        video_sql(stored_file_model.mime_type),
        stored_file_model.id.in_(select(GalleryImage.stored_file_id)),
    )


def video_companion_ids_sql():
    """stored_file-IDs der Abspielkopien und Vorschauen (Begleitdateien eines Galerie-Videos)."""
    from sqlalchemy import union

    from app.models.video_entities import VideoAsset

    return union(
        select(VideoAsset.playback_stored_file_id).where(VideoAsset.playback_stored_file_id.is_not(None)),
        select(VideoAsset.preview_stored_file_id).where(VideoAsset.preview_stored_file_id.is_not(None)),
    )
