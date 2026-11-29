"""Fotos für den Claude-Zugriff (Plan 2.3, 4.1, 8; Entscheide 7, 9, 10).

Grundlage ist die Fotoliste der App (``FileService.list_tenant_files``) mit dem gekürzten Benutzer:
gleiche Reichweite («nur zugewiesene» Abgaben), gleiche Protokollregel - zusätzlich nur
abgeschlossene Protokolle (Entscheid 11), nur Fotos des eigenen Mandanten (Partner-Alben und
Partnerfotos nie: der Partner hat nicht zugestimmt), nur Bilder, und die Filter der Verbindung
(``ConnectorPhotoScope``). Keine Standortdaten, keine Umkreissuche, keine Kamera/Seriennummer.

Bildausgabe: Vorschau mit längster Kante 1024 px, JPEG Q80, neu kodiert ohne jegliche Metadaten.
Originale (eigener Schalter, Vereins-Obergrenze, eigenes Tageslimit): volle Auflösung ohne Standort,
Seriennummer, Kamera und Besitzer (``MetadataPolicy(location=False, capture_date=True, camera=False)``).
"""
from __future__ import annotations

import io
import uuid
from dataclasses import dataclass
from datetime import date

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claude_access.config_schema import effective_sources
from app.claude_access.constants import IMAGE_JPEG_QUALITY, IMAGE_MAX_EDGE, IMAGE_MAX_PIXELS, ORIGINAL_MAX_BYTES
from app.claude_access.policy import NotFound, Principal, ToolDenied, register_verifier
from app.models import Protocol, StoredFile
from app.models.entities import PhotoAlbum
from app.repositories.connector_scope import ConnectorPhotoScope
from app.services.access_service import FINAL_PROTOCOL_STATUS, AccessService, ProtocolReadScope

# Claude verarbeitet JPEG, PNG, GIF und WebP; Originale in anderen Formaten gehen als JPEG raus
_PASSTHROUGH_ORIGINAL_MIME = {"image/jpeg", "image/png", "image/webp"}
# Grenze je Bild für Claude [Annahme: 5 MB wie bei der Claude-API, beim Test mit echtem Claude prüfen]
ORIGINAL_OUTPUT_MAX_BYTES = 5 * 1024 * 1024
ORIGINAL_MAX_EDGE = 8000


@dataclass(frozen=True)
class SearchArgs:
    query: str | None = None
    album_id: uuid.UUID | None = None
    tags: tuple[str, ...] = ()
    date_from: date | None = None
    date_to: date | None = None


def _file_service():
    from app.services.file_service import FileService

    return FileService()


def protocol_scope(db: Session, principal: Principal) -> ProtocolReadScope:
    return protocol_scope_for_user(db, principal.user)


def protocol_scope_for_user(db: Session, user) -> ProtocolReadScope:
    """Protokollregel der App, verschärft auf abgeschlossene Protokolle (auch für eingeschränkte
    Leser, die sonst zugewiesene Entwürfe sähen). ``user``: gekürzter Benutzer."""
    scope = AccessService().protocol_read_scope(db, user)
    tenant_id = user.current_tenant_id
    if scope is None or scope.mode == "final":
        return ProtocolReadScope(tenant_id=tenant_id, mode="final")
    if scope.mode == "assigned" and scope.protocol_ids:
        final_ids = set(db.scalars(select(Protocol.id).where(
            Protocol.id.in_(sorted(scope.protocol_ids)), Protocol.tenant_id == tenant_id, Protocol.status == FINAL_PROTOCOL_STATUS)))
        return ProtocolReadScope(tenant_id=tenant_id, mode="assigned", protocol_ids=frozenset(final_ids))
    return ProtocolReadScope(tenant_id=tenant_id, mode="none")


def _connector_scope(principal: Principal) -> ConnectorPhotoScope:
    photos = principal.config.photos
    if photos is None:
        raise ToolDenied("area_not_in_connection")
    return ConnectorPhotoScope(
        sources=effective_sources(photos), tags_any=tuple(photos.tags_any), album_ids=tuple(photos.album_ids), file_ids=tuple(photos.file_ids),
    )


def _range(principal: Principal, date_from: date | None, date_to: date | None) -> tuple[date | None, date | None]:
    photos = principal.config.photos
    froms = [value for value in (photos.date_from if photos else None, date_from) if value is not None]
    tos = [value for value in (photos.date_to if photos else None, date_to) if value is not None]
    return (max(froms) if froms else None), (min(tos) if tos else None)


def _own_album(db: Session, principal: Principal, album_id: uuid.UUID) -> bool:
    return db.scalar(select(PhotoAlbum.id).where(PhotoAlbum.id == album_id, PhotoAlbum.tenant_id == principal.tenant_id)) is not None


def _filters(db: Session, principal: Principal, args: SearchArgs) -> dict | None:
    from app.services import context_visibility_service

    if args.album_id is not None and not _own_album(db, principal, args.album_id):
        return None
    date_from, date_to = _range(principal, args.date_from, args.date_to)
    if date_from and date_to and date_from > date_to:
        return None
    return {
        "only_images": True,
        "tags": list(args.tags) or None,
        "album_id": args.album_id,
        "date_from": date_from,
        "date_to": date_to,
        "readable_assignment_ids": context_visibility_service.readable_assignment_ids(db, principal.user),
        "protocol_scope": protocol_scope(db, principal),
        "connector_scope": _connector_scope(principal),
    }


def search(db: Session, principal: Principal, args: SearchArgs, *, offset: int, limit: int) -> list:
    filters = _filters(db, principal, args)
    if filters is None:
        return []
    return _file_service().list_tenant_files(
        db, principal.tenant_id, skip=offset, limit=limit, search=args.query, sort_by="group_date", sort_dir="desc", **filters,
    )


def count(db: Session, principal: Principal, args: SearchArgs | None = None) -> int:
    from app.repositories.file_repository import StoredFileRepository

    filters = _filters(db, principal, args or SearchArgs())
    if filters is None:
        return 0
    return StoredFileRepository().count_tenant_files(db, principal.tenant_id, **filters)


def albums(db: Session, principal: Principal) -> list[tuple[PhotoAlbum, int]]:
    """Eigene Alben (nie Partner-Alben) mit der Zahl der über die Verbindung sichtbaren Fotos."""
    photos = principal.config.photos
    statement = select(PhotoAlbum).where(PhotoAlbum.tenant_id == principal.tenant_id).order_by(PhotoAlbum.name)
    if photos is not None and photos.album_ids:
        statement = statement.where(PhotoAlbum.id.in_(photos.album_ids))
    result = []
    for album in db.scalars(statement.limit(200)):
        visible = count(db, principal, SearchArgs(album_id=album.id))
        if visible:
            result.append((album, visible))
    return result


def verify(db: Session, principal: Principal, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Teilmenge von ``ids``, die die Verbindung gerade zeigt (Nachprüfung in policy.emit)."""
    if not ids or principal.area_denial("photos") is not None:
        return set()
    filters = _filters(db, principal, SearchArgs())
    if filters is None:
        return set()
    unique = list(dict.fromkeys(ids))
    items = _file_service().list_tenant_files(db, principal.tenant_id, skip=0, limit=len(unique), file_ids=unique, **filters)
    return {item.id for item in items}


register_verifier("photos", verify)


def get_photo(db: Session, principal: Principal, photo_id: uuid.UUID) -> StoredFile:
    """Foto der Verbindung oder NotFound (fremd, unbekannt, ausgefiltert, nicht freigegeben -
    dieselbe Antwort)."""
    if photo_id not in verify(db, principal, [photo_id]):
        raise NotFound()
    stored_file = db.scalar(select(StoredFile).where(StoredFile.public_id == photo_id, StoredFile.tenant_id == principal.tenant_id))
    if stored_file is None or not (stored_file.mime_type or "").startswith("image/"):
        raise NotFound()
    if stored_file.scan_status != "clean":
        # Gesperrte oder noch ungeprüfte Dateien nie ausliefern (files.py, Virenscan)
        raise NotFound()
    return stored_file


def _load(stored_file: StoredFile) -> bytes:
    from app.core.objstore_client import ObjectTooLarge
    from app.core.storage import MAIN, InvalidObjectKey, ObjectNotFound, get_object_store

    try:
        return get_object_store().get_bytes(MAIN, stored_file.storage_path, max_bytes=ORIGINAL_MAX_BYTES)
    except (ObjectNotFound, InvalidObjectKey):
        raise NotFound() from None
    except ObjectTooLarge:
        raise ToolDenied("image_too_large", "Dieses Bild ist zu gross für die Ausgabe.") from None


def _open(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    width, height = image.size
    if width * height > IMAGE_MAX_PIXELS:
        raise ToolDenied("image_too_large", "Dieses Bild ist zu gross für die Ausgabe.")
    return image


def _encode_jpeg(image: Image.Image, *, max_edge: int, quality: int) -> bytes:
    image = ImageOps.exif_transpose(image)
    image.thumbnail((max_edge, max_edge))
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    buffer = io.BytesIO()
    # Ohne exif=/icc_profile=: PIL schreibt keine Metadaten in die neue Datei
    image.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def preview_bytes(stored_file: StoredFile) -> bytes:
    """Längste Kante höchstens 1024 px, JPEG Q80, ohne Metadaten (Entscheid 7)."""
    data = _load(stored_file)
    try:
        with _open(data) as image:
            return _encode_jpeg(image, max_edge=IMAGE_MAX_EDGE, quality=IMAGE_JPEG_QUALITY)
    except ToolDenied:
        raise
    except Exception as exc:  # noqa: BLE001 - kaputtes Bild: nicht ausliefern
        raise ToolDenied("image_unreadable", "Dieses Bild lässt sich nicht lesen.") from exc


def original_bytes(stored_file: StoredFile) -> tuple[bytes, str, bool]:
    """Volle Auflösung ohne Standort, Seriennummer, Kamera und Besitzer (Entscheid 9). Liefert
    (Bytes, MIME, verkleinert?). Über ORIGINAL_OUTPUT_MAX_BYTES wird als JPEG neu kodiert und
    nötigenfalls verkleinert."""
    from app.services.photo_metadata_privacy import ImageSanitizeError, MetadataPolicy, sanitize_image

    data = _load(stored_file)
    mime = stored_file.mime_type or ""
    try:
        with _open(data) as probe:
            width, height = probe.size
        if mime in _PASSTHROUGH_ORIGINAL_MIME and max(width, height) <= ORIGINAL_MAX_EDGE:
            try:
                cleaned = sanitize_image(data, mime, MetadataPolicy(location=False, capture_date=True, camera=False))
            except ImageSanitizeError:
                cleaned = b""
            if cleaned and len(cleaned) <= ORIGINAL_OUTPUT_MAX_BYTES:
                return cleaned, mime, False
        edge = min(ORIGINAL_MAX_EDGE, max(width, height))
        while True:
            with _open(data) as image:
                encoded = _encode_jpeg(image, max_edge=edge, quality=90)
            if len(encoded) <= ORIGINAL_OUTPUT_MAX_BYTES or edge <= IMAGE_MAX_EDGE:
                return encoded, "image/jpeg", edge < max(width, height)
            edge = int(edge * 0.8)
    except ToolDenied:
        raise
    except Exception as exc:  # noqa: BLE001 - kaputtes Bild: nicht ausliefern
        raise ToolDenied("image_unreadable", "Dieses Bild lässt sich nicht lesen.") from exc


def attach_albums(db: Session, principal: Principal, items: list) -> None:
    """Alben je Foto - nur eigene Alben (Namen von Partner-Alben gehen nicht hinaus)."""
    if not items:
        return
    _file_service().attach_album_context(db, principal.tenant_id, items)
    album_ids = {album.id for item in items for album in (item.albums or [])}
    own = set(db.scalars(select(PhotoAlbum.id).where(PhotoAlbum.id.in_(album_ids), PhotoAlbum.tenant_id == principal.tenant_id))) if album_ids else set()
    for item in items:
        item.albums = [album for album in (item.albums or []) if album.id in own]
