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
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claude_access.config_schema import effective_sources
from app.claude_access.constants import (
    IMAGE_JPEG_QUALITY,
    IMAGE_MAX_EDGE,
    IMAGE_MAX_PIXELS,
    IMAGE_SLOT_WAIT_SECONDS,
    IMAGE_SLOTS,
    ORIGINAL_MAX_BYTES,
)
from app.claude_access.policy import Busy, NotFound, Principal, ToolDenied, register_verifier
from app.models import Protocol, StoredFile
from app.models.entities import PhotoAlbum
from app.repositories.connector_scope import ConnectorPhotoScope
from app.services.access_service import FINAL_PROTOCOL_STATUS, AccessService, ProtocolReadScope

# Claude verarbeitet JPEG, PNG, GIF und WebP; Originale in anderen Formaten gehen als JPEG raus
_PASSTHROUGH_ORIGINAL_MIME = {"image/jpeg", "image/png", "image/webp"}
# Grenze je Bild für Claude [Annahme: 5 MB wie bei der Claude-API, beim Test mit echtem Claude prüfen]
ORIGINAL_OUTPUT_MAX_BYTES = 5 * 1024 * 1024
ORIGINAL_MAX_EDGE = 8000
_EXIF_ORIENTATION = 0x0112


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


def _connector_scope(db: Session, principal: Principal) -> ConnectorPhotoScope | None:
    from app.claude_access.sources.submissions import scope_for_sources

    photos = principal.config.photos
    if photos is None:
        raise ToolDenied("area_not_in_connection")
    # 1.11: ohne Freigabe (Alben, Einzelfotos oder «alle») zeigt der Bereich nichts
    if not photos.has_release():
        return None
    sources, assignment_ids = scope_for_sources(db, principal, effective_sources(photos))
    if not sources:
        return None
    return ConnectorPhotoScope(
        sources=sources, tags_any=tuple(photos.tags_any),
        # «alle» gibt alle eigenen Fotos frei; sonst nur die gewählten Alben/Fotos (ODER)
        album_ids=() if photos.all_photos else tuple(photos.album_ids), file_ids=() if photos.all_photos else tuple(photos.file_ids),
        submission_assignment_ids=assignment_ids, unrestricted=bool(photos.all_photos),
        exclude_cloud_imports=photos.exclude_cloud_imports,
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
    connector_scope = _connector_scope(db, principal)
    if connector_scope is None:
        return None
    return {
        "only_images": True,
        # Galerie-Videos (1.8) sind Galerie-Medien, Claude liest im ersten Inkrement nur Fotos
        "media_kind": "image",
        "tags": list(args.tags) or None,
        "album_id": args.album_id,
        "date_from": date_from,
        "date_to": date_to,
        "readable_assignment_ids": context_visibility_service.readable_assignment_ids(db, principal.user),
        "protocol_scope": protocol_scope(db, principal),
        "connector_scope": connector_scope,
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
    if photos is None or not photos.has_release():
        return []
    statement = select(PhotoAlbum).where(PhotoAlbum.tenant_id == principal.tenant_id).order_by(PhotoAlbum.name)
    if photos.album_ids and not photos.all_photos:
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


@dataclass(frozen=True)
class PhotoRef:
    """Alles, was nach dem Freigeben der DB-Verbindung zum Laden und Ausliefern nötig ist."""

    namespace: str
    storage_path: str
    mime: str
    original_name: str


def _ref(db: Session, stored_file: StoredFile) -> PhotoRef:
    from app.services.stored_file_location import namespace_for_stored_file

    # Einreichungen der Abgabebox (Quelle submission_upload) liegen im Namensraum «abgabebox», alles
    # andere in «main». Der Nur-Lese-Schlüssel (storage_active_config('photo-worker'), 0381) darf beide
    # Buckets lesen (infra/garage/bootstrap.py; externe Profile laut Betriebsdoku ebenso).
    return PhotoRef(namespace=namespace_for_stored_file(db, stored_file), storage_path=stored_file.storage_path,
                    mime=stored_file.mime_type or "", original_name=stored_file.original_name or "")


def _fetch(ref: PhotoRef) -> bytes:
    """Lädt das Objekt - ohne Session: die Verbindung der Anfrage ist zu diesem Zeitpunkt schon
    zurück im Pool (der Objektspeicher liest seine Konfiguration selbst kurz über den Pool)."""
    from app.core.objstore_client import ObjectTooLarge, StorageThrottled
    from app.core.storage import InvalidObjectKey, ObjectNotFound, get_object_store

    try:
        return get_object_store().get_bytes(ref.namespace, ref.storage_path, max_bytes=ORIGINAL_MAX_BYTES)
    except (ObjectNotFound, InvalidObjectKey):
        raise NotFound() from None
    except ObjectTooLarge:
        raise ToolDenied("image_too_large", "Dieses Bild ist zu gross für die Ausgabe.") from None
    except StorageThrottled:
        raise Busy() from None


# Höchstens IMAGE_SLOTS Bildaufträge gleichzeitig je Prozess, Laden eingeschlossen - vorher lagen die
# Rohdaten aller wartenden Aufrufe (je bis 25 MB) schon im Speicher (Security-Review 1.8, Fund 2;
# 1.10.2). Gemessen je Platz (1.10.2): 40-MP-JPEG mit 21 MB als Original neu kodiert ~450 MB,
# 40-MP-PNG als Vorschau ~330 MB über dem Grundbedarf - darum 2 Plätze bei mem_limit 1280m. Wer nach
# IMAGE_SLOT_WAIT_SECONDS keinen Platz hat, bekommt «ausgelastet» statt endlos zu warten.
_IMAGE_SLOTS = threading.BoundedSemaphore(IMAGE_SLOTS)


@contextmanager
def _image_slot() -> Iterator[None]:
    if not _IMAGE_SLOTS.acquire(timeout=IMAGE_SLOT_WAIT_SECONDS):
        raise Busy()
    try:
        yield
    finally:
        _IMAGE_SLOTS.release()


def _open(data: bytes) -> Image.Image:
    """Öffnet nur den Kopf (PIL dekodiert lazy) und lehnt zu viele Pixel ab, bevor dekodiert wird."""
    image = Image.open(io.BytesIO(data))
    width, height = image.size
    if width * height > IMAGE_MAX_PIXELS:
        image.close()
        raise ToolDenied("image_too_large", "Dieses Bild ist zu gross für die Ausgabe.")
    return image


def _scaled(image: Image.Image, max_edge: int) -> Image.Image:
    """Verkleinert vor dem Drehen (bei JPEG schon beim Dekodieren per draft) - so liegt nie eine
    zweite volle Kopie im Speicher. Die Ausrichtung kommt danach aus dem EXIF-Tag."""
    if image.format == "JPEG":
        image.draft("RGB", (max_edge, max_edge))
    image.thumbnail((max_edge, max_edge))
    if image.getexif().get(_EXIF_ORIENTATION, 1) == 1:
        # Nichts zu drehen: exif_transpose gäbe eine volle Kopie zurück (40 MP: +120 MB je Bildplatz)
        return image
    return ImageOps.exif_transpose(image)


def _encode_jpeg(image: Image.Image, *, quality: int) -> bytes:
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    # Ohne jegliche Metadaten: info leeren (EXIF, XMP, ICC, Kommentare) und leeres EXIF schreiben
    image.info = {}
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality, optimize=True, exif=b"")
    return buffer.getvalue()


def preview_bytes(data: bytes) -> bytes:
    """Längste Kante höchstens 1024 px, JPEG Q80, ohne Metadaten (Entscheid 7)."""
    try:
        with _open(data) as image:
            return _encode_jpeg(_scaled(image, IMAGE_MAX_EDGE), quality=IMAGE_JPEG_QUALITY)
    except ToolDenied:
        raise
    except Exception as exc:  # noqa: BLE001 - kaputtes Bild: nicht ausliefern
        raise ToolDenied("image_unreadable", "Dieses Bild lässt sich nicht lesen.") from exc


def original_bytes(data: bytes, mime: str) -> tuple[bytes, str, bool]:
    """Volle Auflösung ohne Standort, Seriennummer, Kamera und Besitzer (Entscheid 9). Liefert
    (Bytes, MIME, verkleinert?). Über ORIGINAL_OUTPUT_MAX_BYTES wird als JPEG neu kodiert und
    nötigenfalls verkleinert (ein Dekodieren, Verkleinern auf der dekodierten Kopie)."""
    from app.services.photo_metadata_privacy import ImageSanitizeError, MetadataPolicy, sanitize_image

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
        image = _open(data)
        current = _scaled(image, min(ORIGINAL_MAX_EDGE, max(width, height)))
        current.load()
        if current is not image:
            image.close()
        del image
        while True:
            encoded = _encode_jpeg(current, quality=90)
            edge = max(current.size)
            if len(encoded) <= ORIGINAL_OUTPUT_MAX_BYTES or edge <= IMAGE_MAX_EDGE:
                return encoded, "image/jpeg", edge < max(width, height)
            current = current.resize((max(1, int(current.width * 0.8)), max(1, int(current.height * 0.8))))
    except ToolDenied:
        raise
    except Exception as exc:  # noqa: BLE001 - kaputtes Bild: nicht ausliefern
        raise ToolDenied("image_unreadable", "Dieses Bild lässt sich nicht lesen.") from exc


def reserve_images(principal: Principal, *, original: bool) -> None:
    """Tageslimit für Bilder bzw. Originale VOR dem Laden prüfen und zählen (Security-Review 1.8).
    Die Reservierung bucht der Executor zurück, wenn der Aufruf nicht ausgeliefert wird (1.10.2)."""
    from app.claude_access import limits

    reservation = limits.consume(principal.connection.id, images=1, originals=1 if original else 0)
    if reservation is not None:
        principal.reservations.append(reservation)


def load_image(db: Session, principal: Principal, stored_file: StoredFile, *, original: bool) -> tuple[PhotoRef, bytes, str, bool]:
    """Bild für die Ausgabe: (PhotoRef, Bytes, MIME, verkleinert?). Alle DB-Arbeit (Felder,
    Namensraum) und die Limit-Reservierung kommen zuerst; danach geht die Verbindung per Commit
    zurück in den Pool (die Session liest nur und lädt bei Bedarf neu), bevor geladen und
    verarbeitet wird (Produktionsfund 1.10.0: 13 parallele Originale erschöpften den Pool, 1.10.2)."""
    ref = _ref(db, stored_file)
    reserve_images(principal, original=original)
    db.commit()
    with _image_slot():
        data = _fetch(ref)
        if original:
            output, mime, reduced = original_bytes(data, ref.mime)
        else:
            output, mime, reduced = preview_bytes(data), "image/jpeg", True
        del data
    return ref, output, mime, reduced


def attach_albums(db: Session, principal: Principal, items: list) -> None:
    """Alben je Foto - nur eigene Alben (Namen von Partner-Alben gehen nicht hinaus)."""
    if not items:
        return
    _file_service().attach_album_context(db, principal.tenant_id, items)
    album_ids = {album.id for item in items for album in (item.albums or [])}
    own = set(db.scalars(select(PhotoAlbum.id).where(PhotoAlbum.id.in_(album_ids), PhotoAlbum.tenant_id == principal.tenant_id))) if album_ids else set()
    for item in items:
        item.albums = [album for album in (item.albums or []) if album.id in own]
