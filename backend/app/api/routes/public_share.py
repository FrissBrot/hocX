"""Oeffentliche (unauthentifizierte) Downloadseite eines Freigabe-Links: der Token IST die
Authentifizierung (siehe share_link_service.py), es gibt hier bewusst kein CurrentUser/
get_current_user. Reiner Lesezugriff (Download), daher im normalen Haupt-Backend statt einem
separaten, restricted Service wie Abgabebox - trotzdem IP-Rate-Limitiert gegen Enumeration,
gleiches Muster wie auth.py's tenant_by_domain."""

from __future__ import annotations

import hashlib
import shutil
import threading
import time
import uuid
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.services.media_kind import is_video_mime, video_sql
from app.core.config import settings
from app.core.client_ip import rate_limit_source
from app.core.db import get_db, release_for_stream, system_scope_dependency
from app.core.tenant_scope import bind_tenant_scope
from app.core.rate_limit import enforce_rate_limit
from app.models.document_entities import FILE_ROLE_ORIGINAL, FILE_ROLE_PREVIEW, Document, DocumentExtraction, DocumentFile, DocumentVersion
from app.models.entities import PhotoAlbum, ShareLink, StoredFile, Tenant
from app.models.video_entities import VideoAsset
from app.schemas.files import PublicShareFile, PublicShareRead
from app.services import photo_album_share_service, share_link_service, video_service
from app.services.video_container import patch_chunks
from app.services.upload_pipeline import safe_entry_name
from app.core.http_cache import REVALIDATE, not_modified, revalidated_file_response
from app.core.storage import ABGABEBOX, MAIN, get_object_store, object_response, read_bytes_or_404, safe_suffix, write_object_to_zip
from app.services.file_service import FileService
from app.services.stored_file_location import abgabebox_stored_file_ids, namespace_for_stored_file
from app.services import image_export_service
from app.services.capture_date import effective_capture_moment
from app.services.photo_metadata_privacy import SANITIZABLE_MIME_TYPES, ImageSanitizeError, ImageSanitizeUnavailable, MetadataPolicy, sanitize_image

# Der Token in der URL ist die Zugangsberechtigung: nie in einen Suchindex (ein anderswo geposteter
# Link würde sonst trotz robots.txt als URL indexiert) und nie als Referer an Dritte
# (Datenschutz-Audit 2026-11-28, ABG-004). Die Seite /share/<token> setzt dasselbe in next.config.mjs.
NO_INDEX_HEADERS = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer"}


def _no_index(response: Response) -> None:
    """JSON-Antworten: FastAPI übernimmt diese Header. Datei-Antworten (eigene Response-Objekte)
    tragen sie über ihre headers=-Angabe."""
    response.headers.update(NO_INDEX_HEADERS)


# Öffentliche Freigabelinks: Token statt Konto. Die Token-Suche läuft im Systemkontext (M8), danach
# bindet _resolve_link_or_404 den Mandanten des Links (1.14); Dateien von Partner-Mandanten geteilter
# Alben bleiben über die Album-Policies sichtbar, wie für angemeldete Partner. Zusätzlich begrenzt der
# Link die Abfragen im Code (_clean_stored_files_for_link).
router = APIRouter(dependencies=[Depends(_no_index), Depends(system_scope_dependency("public_link:share"))])
service = FileService()


def _enforce_rate_limit(request: Request, scope: str, *, limit: int) -> None:
    """Eigener Zaehler pro Endpunkt-Art: ein gemeinsamer Zaehler liess die Vorschaubilder einer
    groesseren Galerie (je ein Request) das niedrige ZIP-Limit schon beim Seitenaufruf aufbrauchen -
    "Alle herunterladen" lieferte dann ein 429-JSON statt des ZIPs."""
    enforce_rate_limit(f"public-share:{scope}:{rate_limit_source(request)}", limit=limit, period_seconds=60)


def _resolve_link_or_404(db: Session, token: str) -> ShareLink:
    link = share_link_service.resolve_active(db, token)
    if link is None:
        # Same 404 whether the token never existed, was revoked, or expired - a guesser
        # can't learn which.
        raise HTTPException(status_code=404, detail="Link ungültig oder abgelaufen")
    # Nur die Token-Suche läuft im Systemkontext (Router); ab hier sieht die Anfrage nur noch den
    # Mandanten des Links (RLS fail-closed, 1.14) - Album-Links zusätzlich die Fotos der
    # Album-Partner über die Policies geteilter Alben (0132), nie andere Mandanten.
    bind_tenant_scope(db, link.tenant_id)
    return link


def _gallery_video_or_other():
    """Videos nur als Galerie-Video mit Verarbeitungszeile (keine Live-Clips, Kopien, Anhänge)."""
    return or_(~video_sql(StoredFile.mime_type), StoredFile.id.in_(select(VideoAsset.stored_file_id)))


def _clean_stored_files_for_link(db: Session, link: ShareLink) -> list[StoredFile]:
    file_ids = share_link_service.file_ids_for_link(db, link)
    if not file_ids:
        return []
    # Videos (1.10): nur über video_service.choose_public (abspielbare Fassung, Datum/Kamera nach
    # Policy ausgeblendet, nie Standort); Dateien ohne video_asset (Live-Clips) liefert das nie aus.
    statement = select(StoredFile).where(StoredFile.public_id.in_(file_ids), StoredFile.scan_status == "clean", _gallery_video_or_other())
    if link.album_id is None:
        # Dateilinks enthalten nur eigene Dateien (beim Anlegen geprüft). Öffentliche Sessions haben
        # keinen RLS-Kontext - die Bindung an den Link-Mandanten hier ist das Netz dafür, dass ein
        # verwaister Eintrag nie eine fremde Datei mit derselben public_id ausliefert (PRIV-016).
        # Album-Links (auch geteilte Partner-Alben) prüft file_ids_for_link selbst.
        statement = statement.where(StoredFile.tenant_id == link.tenant_id)
    rows = {row.public_id: row for row in db.scalars(statement)}
    # Preserve the link's own file order (album order / selection order), not the id-set's.
    return [rows[file_id] for file_id in file_ids if file_id in rows]


# Nur Formate, die jeder Browser sicher inline darstellt - bewusst kein SVG (Script-faehig)
# und kein HEIC (in den meisten Browsern nicht darstellbar, dort bleibt die Vorschau).
_INLINE_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})


def _resolve_file_or_404(db: Session, link: ShareLink, file_id: uuid.UUID) -> StoredFile:
    """Eine Datei des Links - gezielte Abfrage statt der ganzen Liste (Audit Dateien/Fotos: jede
    Vorschau eines grossen Albums lud vorher alle Einträge, O(n²) aus einem anonymen Endpunkt).
    Gleiche Regeln wie _clean_stored_files_for_link."""
    if not share_link_service.link_contains_file(db, link, file_id):
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    statement = select(StoredFile).where(StoredFile.public_id == file_id, StoredFile.scan_status == "clean", _gallery_video_or_other())
    if link.album_id is None:
        statement = statement.where(StoredFile.tenant_id == link.tenant_id)  # PRIV-016, siehe oben
    stored_file = db.scalar(statement)
    if stored_file is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    return stored_file


def _document_previews(db: Session, stored_files: list[StoredFile]) -> dict[int, tuple[StoredFile | None, int | None]]:
    """stored_file.id -> (Vorschaubild der ersten Seite, Seitenzahl) für Dokumente des Links
    (PDF, Word, …), die die Dokument-Pipeline bereits verarbeitet hat. Nur die Fassung genau
    dieser Datei (ihre eigene Dokumentversion), nur das selbst erzeugte, saubere PNG desselben
    Mandanten - öffentliche Sessions haben keinen RLS-Kontext, die Bindung hier ist das Netz.
    Bilder haben ihre eigene Vorschau (ensure_thumbnail) und tauchen hier nicht auf."""
    candidates = {f.id: f for f in stored_files if not (f.mime_type or "").startswith("image/") and not is_video_mime(f.mime_type)}
    if not candidates:
        return {}
    originals = db.execute(
        select(DocumentFile.stored_file_id, DocumentFile.document_version_id, Document.tenant_id)
        .join(DocumentVersion, DocumentVersion.id == DocumentFile.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(DocumentFile.stored_file_id.in_(candidates), DocumentFile.role == FILE_ROLE_ORIGINAL)
    ).all()
    version_by_file = {
        stored_file_id: version_id
        for stored_file_id, version_id, tenant_id in originals
        if tenant_id == candidates[stored_file_id].tenant_id
    }
    if not version_by_file:
        return {}
    version_ids = list(version_by_file.values())
    previews = {
        version_id: preview
        for version_id, preview in db.execute(
            select(DocumentFile.document_version_id, StoredFile)
            .join(StoredFile, StoredFile.id == DocumentFile.stored_file_id)
            .where(
                DocumentFile.document_version_id.in_(version_ids),
                DocumentFile.role == FILE_ROLE_PREVIEW,
                StoredFile.scan_status == "clean",
                StoredFile.mime_type == "image/png",
            )
        ).all()
    }
    page_counts = dict(
        db.execute(
            select(DocumentExtraction.document_version_id, DocumentExtraction.page_count).where(
                DocumentExtraction.document_version_id.in_(version_ids)
            )
        ).all()
    )
    result: dict[int, tuple[StoredFile | None, int | None]] = {}
    for stored_file_id, version_id in version_by_file.items():
        preview = previews.get(version_id)
        if preview is not None and preview.tenant_id != candidates[stored_file_id].tenant_id:
            preview = None
        result[stored_file_id] = (preview, page_counts.get(version_id))
    return result


def _policy_for(db: Session, link: ShareLink, stored_file: StoredFile) -> MetadataPolicy:
    """Metadaten-Policy des Links für eine einzelne Datei. Den Standort gibt der Link nur weiter,
    wenn der anlegende Mandant ihn auch intern sehen darf (Security-Audit SEC-002): bei Fotos
    eines anderen Mandanten in einem geteilten Album entscheidet dessen Standort-Freigabe
    (photo_album_share_service.location_shared_with, gleiche Regel wie im Innenbereich,
    IMGMETA-007) - der Link kann sie nicht aufheben."""
    policy = share_link_service.metadata_policy_for(link)
    if policy.location and not photo_album_share_service.location_shared_with(db, link.tenant_id, stored_file.id, stored_file.tenant_id):
        return replace(policy, location=False)
    return policy


def _needs_sanitizing(policy: MetadataPolicy, stored_file: StoredFile) -> bool:
    """Muss die Datei fuer den Abruf umgeschrieben werden - Metadaten entfernen, die der Link
    nicht teilt, oder ein geschaetztes Aufnahmedatum eintragen (image_export_service)?"""
    sanitize = stored_file.mime_type in SANITIZABLE_MIME_TYPES and not policy.keeps_everything
    return sanitize or image_export_service.needs_export_processing(stored_file)


def _public_file_bytes(policy: MetadataPolicy, stored_file: StoredFile, namespace: str = MAIN) -> bytes:
    """Dateiinhalt fuer den oeffentlichen Abruf - erst die Exportfassung (geschaetztes Datum,
    GPS aus der Datenbank), dann ohne die Metadaten, die der Link nicht teilt
    (Standort/Aufnahmedatum/Kamera, siehe photo_metadata_privacy.py). Die Reihenfolge stellt
    sicher, dass nichts eingetragen wird, was der Link anschliessend nicht teilen darf."""
    original = read_bytes_or_404(namespace, stored_file.storage_path, detail="File missing on filesystem")
    content = image_export_service.export_bytes(stored_file, original) or original
    return sanitize_image(content, stored_file.mime_type, policy)


def _public_file_response(
    request: Request, db: Session, link: ShareLink, stored_file: StoredFile, *, attachment: bool, headers: dict[str, str]
):
    policy = _policy_for(db, link, stored_file)
    if not _needs_sanitizing(policy, stored_file):
        return object_response(
            request, namespace_for_stored_file(db, stored_file), stored_file.storage_path, media_type=stored_file.mime_type,
            filename=stored_file.original_name if attachment else None, attachment=attachment, headers=headers,
            not_found_detail="File missing on filesystem",
        )
    # Prüfung je Abruf (R-17) ohne erneutes Bereinigen: ETag aus der Speicherfassung und der Policy des
    # Links; Link und Datei sind hier schon geprüft (resolve_active, link_contains_file)
    namespace = namespace_for_stored_file(db, stored_file)
    info = get_object_store().head(namespace, stored_file.storage_path)
    etag = f'"{info.etag}-pub{int(policy.capture_date)}{int(policy.camera)}{int(policy.location)}"' if info is not None and info.etag else None
    unchanged = not_modified(request, etag, headers)
    if unchanged is not None:
        return unchanged
    if etag is not None:
        headers = {**headers, "ETag": etag}
    disposition = {"filename": stored_file.original_name, "content_disposition_type": "attachment"} if attachment else {}
    # Gefilterte Kopie auf der Platte statt Response(bytes), damit FileResponse weiterhin
    # Content-Disposition (inkl. Umlaut-Dateinamen) und Range-Requests uebernimmt.
    work_dir = Path(settings.upload_root) / "_staging" / "download"
    work_dir.mkdir(parents=True, exist_ok=True)
    clean_path = work_dir / f"{uuid.uuid4().hex}{safe_suffix(stored_file.storage_path)}"
    try:
        clean_bytes = _public_file_bytes(policy, stored_file, namespace_for_stored_file(db, stored_file))
    except ImageSanitizeError:
        # Beschädigtes Bild, das sich nicht ohne die ausgeschlossenen Metadaten schreiben lässt:
        # nie ungefiltert ausliefern; erwarteter Datenfehler, kein Fehlerprotokoll
        raise HTTPException(status_code=422, detail="Diese Datei ist beschädigt und kann nicht angezeigt werden") from None
    except ImageSanitizeUnavailable as exc:
        # Parser-Dienst nicht erreichbar (C-06): sichtbar scheitern statt ungefiltert ausliefern
        raise HTTPException(status_code=503, detail="Fotos können gerade nicht ohne die ausgeschlossenen Metadaten vorbereitet werden - bitte in einigen Minuten erneut versuchen", headers={"Retry-After": "120"}) from exc
    clean_path.write_bytes(clean_bytes)
    return FileResponse(
        path=clean_path,
        media_type=stored_file.mime_type,
        headers=headers,
        background=BackgroundTask(clean_path.unlink, missing_ok=True),
        **disposition,
    )


# ── Videos (1.10, WP6b) ────────────────────────────────────────────────────────────────────────
# Abspielen im Link über die abspielbare Fassung (Kopie bzw. browsertaugliches Original), Datum und
# Kamera nach Link-Policy überlagert (patch_chunks, Range-tauglich), Standort nie. Fehlt die
# bereinigte Fassung (Telemetrie, nicht einzuordnende Metadaten), bereitet der media-worker sie vor.
VIDEO_HEADERS = {**NO_INDEX_HEADERS, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
# Range-Anfragen eines Players: viele kleine Requests je Video
VIDEO_RATE_LIMIT = 2000
VIDEO_START_RATE_LIMIT = 120
# Eine Range bis zu dieser Grösse ist eine «Folge-Range» eines Players (grosser Zähler); alles
# Grössere oder Offene (``bytes=N-``) liefert praktisch das ganze Video und zählt als Start
VIDEO_FOLLOW_RANGE_MAX_BYTES = 8 * 1024 * 1024


def counts_as_video_start(range_header: str | None) -> bool:
    """Ganze Fassung, offene Range (auch ``bytes=1-``) oder grosse Range: zählt im kleinen Zähler
    «video-start» (Security-Review 1.10: ``bytes=1-`` umging ihn bisher)."""
    value = (range_header or "").replace(" ", "").lower()
    if not value.startswith("bytes=") or "," in value:
        return True
    start, _, end = value[len("bytes="):].partition("-")
    # ASCII und begrenzt: isdigit() lässt auch «²» zu (int() wirft), ab 4300 Ziffern wirft int() ebenfalls
    if not (start.isascii() and start.isdigit() and len(start) <= 18 and end.isascii() and end.isdigit() and len(end) <= 18):
        return True
    return int(end) - int(start) + 1 > VIDEO_FOLLOW_RANGE_MAX_BYTES


# «Alle herunterladen»: Videos nur, solange das ZIP höchstens so gross wird (Entscheid 2026-11-29)
SHARE_ZIP_VIDEO_BUDGET_BYTES = 2 * 1024**3
# Je Seitenaufruf höchstens so viele bereinigte Fassungen anfordern
_PREPARE_PER_REQUEST = 25


def _hidden(link: ShareLink) -> tuple[bool, bool]:
    policy = share_link_service.metadata_policy_for(link)
    return (not policy.capture_date, not policy.camera)


def _assets_for(db: Session, stored_files: list[StoredFile]) -> dict[int, VideoAsset]:
    ids = [f.id for f in stored_files if is_video_mime(f.mime_type)]
    if not ids:
        return {}
    return {asset.stored_file_id: asset for asset in db.scalars(select(VideoAsset).where(VideoAsset.stored_file_id.in_(ids)))}


def _video_delivery(db: Session, link: ShareLink, stored_file: StoredFile, asset: VideoAsset | None, *, play: bool):
    hide_date, hide_camera = _hidden(link)
    return video_service.choose_public(db, stored_file, asset, hide_date=hide_date, hide_camera=hide_camera, play=play)


def _request_clean_if_needed(db: Session, link: ShareLink, asset: VideoAsset | None) -> None:
    """Bereinigte Fassung anfordern (Cache des media-workers, ändert keine Daten des Vereins)."""
    if asset is None or asset.state != "ready":
        return
    hide_date, hide_camera = _hidden(link)
    if video_service.public_needs_clean(asset, hide_date=hide_date, hide_camera=hide_camera):
        video_service.request_clean(db, asset)


def prepare_link_videos(db: Session, link: ShareLink) -> int:
    """Beim Anlegen eines Links: bereinigte Fassungen schon vorbereiten (Entscheid 2026-11-29)."""
    stored_files = _clean_stored_files_for_link(db, link)
    count = 0
    for asset in _assets_for(db, stored_files).values():
        if count >= _PREPARE_PER_REQUEST * 8:
            break
        _request_clean_if_needed(db, link, asset)
        count += 1
    return count


def _mp4_name(name: str | None) -> str:
    return str(Path(name or "video").with_suffix(".mp4"))


def _serve_public_video(request: Request, db: Session, link: ShareLink, stored_file: StoredFile, *, play: bool):
    asset = video_service.asset_for(db, stored_file.id)
    delivery = _video_delivery(db, link, stored_file, asset, play=play)
    if delivery.kind == "preparing":
        _request_clean_if_needed(db, link, asset)
        db.commit()
        raise HTTPException(status_code=425, detail="Video wird vorbereitet, bitte in Kürze erneut versuchen", headers={"Retry-After": "15"})
    if delivery.kind == "unavailable":
        raise HTTPException(status_code=404, detail="Video ist in dieser Fassung nicht verfügbar")
    attachment = not play
    if delivery.kind == "clean":
        video_service.request_clean(db, asset)  # letzter Abruf (Verfall nach 14 Tagen)
        return release_for_stream(db, FileResponse(
            path=delivery.path, media_type="video/mp4", filename=_mp4_name(stored_file.original_name),
            content_disposition_type="attachment" if attachment else "inline", headers=VIDEO_HEADERS,
        ))
    if delivery.kind == "copy":
        return release_for_stream(db, object_response(
            request, MAIN, delivery.stored_file.storage_path, media_type="video/mp4",
            filename=_mp4_name(stored_file.original_name), attachment=attachment, headers=VIDEO_HEADERS,
            not_found_detail="File missing on filesystem",
        ))
    patches = list(delivery.patches)
    hide_date, hide_camera = _hidden(link)
    return release_for_stream(db, object_response(
        request, namespace_for_stored_file(db, stored_file), stored_file.storage_path, media_type=stored_file.mime_type, filename=stored_file.original_name,
        attachment=attachment, headers=VIDEO_HEADERS, not_found_detail="File missing on filesystem",
        transform=(lambda chunks, start: patch_chunks(chunks, start, patches)) if patches else None,
        etag_suffix=f"-pub{int(hide_date)}{int(hide_camera)}",
    ))


def _video_zip_size(delivery, stored_file: StoredFile) -> int | None:
    """Grösse der Fassung im ZIP oder None (nicht bereit)."""
    if delivery.kind == "copy":
        return int(delivery.stored_file.file_size_bytes or 0)
    if delivery.kind == "clean":
        try:
            return delivery.path.stat().st_size
        except OSError:
            return None
    if delivery.kind == "original":
        return int(stored_file.file_size_bytes or 0)
    return None


def _zip_plan(db: Session, link: ShareLink, stored_files: list[StoredFile]) -> tuple[list[StoredFile], dict[int, object], bool]:
    """(Dateien fürs ZIP, Video-Fassungen je Datei, Videos ausgelassen?). Bilder und Dokumente immer;
    Videos in Reihenfolge, solange das ZIP SHARE_ZIP_VIDEO_BUDGET_BYTES nicht übersteigt."""
    assets = _assets_for(db, stored_files)
    total = sum(f.file_size_bytes or 0 for f in stored_files if not is_video_mime(f.mime_type))
    chosen: list[StoredFile] = []
    deliveries: dict[int, object] = {}
    omitted = False
    for stored_file in stored_files:
        if not is_video_mime(stored_file.mime_type):
            chosen.append(stored_file)
            continue
        delivery = _video_delivery(db, link, stored_file, assets.get(stored_file.id), play=False)
        size = _video_zip_size(delivery, stored_file)
        if size is None or total + size > SHARE_ZIP_VIDEO_BUDGET_BYTES:
            omitted = True
            continue
        total += size
        chosen.append(stored_file)
        deliveries[stored_file.id] = delivery
    return chosen, deliveries, omitted


def _write_video_to_zip(archive, stored_file: StoredFile, delivery, name: str, namespace: str = MAIN) -> None:
    if delivery.kind == "clean":
        archive.write(delivery.path, arcname=name)
        return
    if delivery.kind == "copy":
        write_object_to_zip(archive, MAIN, delivery.stored_file.storage_path, name)
        return
    chunks = get_object_store().iter_bytes(namespace, stored_file.storage_path)
    patches = list(delivery.patches)
    with archive.open(name, "w", force_zip64=True) as target:
        for chunk in patch_chunks(chunks, 0, patches) if patches else chunks:
            target.write(chunk)


@router.get("/public/share/{token}", response_model=PublicShareRead)
def get_public_share(token: str, request: Request, db: Session = Depends(get_db)):
    _enforce_rate_limit(request, "page", limit=60)
    link = _resolve_link_or_404(db, token)
    if link.album_id is None and not share_link_service.file_ids_for_link(db, link):
        # Alle Dateien des Links liegen im Papierkorb: wie ein unbekannter Link (kein Orakel).
        raise HTTPException(status_code=404, detail="Link ungültig oder abgelaufen")
    stored_files = _clean_stored_files_for_link(db, link)
    base = f"/api/public/share/{token}"
    documents = _document_previews(db, stored_files)
    assets = _assets_for(db, stored_files)
    prepared = 0
    files = []
    for stored_file in stored_files:
        mime_type = stored_file.mime_type or ""
        is_image = mime_type.startswith("image/")
        if is_video_mime(mime_type):
            asset = assets.get(stored_file.id)
            delivery = _video_delivery(db, link, stored_file, asset, play=True)
            if delivery.kind == "preparing" and prepared < _PREPARE_PER_REQUEST:
                # Wie die Vorschaubilder: der Cache entsteht beim ersten Abruf (nur die bereinigte
                # Fassung dieses einen Videos, keine Daten des Vereins)
                _request_clean_if_needed(db, link, asset)
                prepared += 1
            state = {"copy": "ready", "original": "ready", "clean": "ready", "preparing": "preparing"}.get(delivery.kind, "unavailable")
            has_still = asset is not None and asset.poster_state == "ready"
            files.append(
                PublicShareFile(
                    id=stored_file.public_id, original_name=stored_file.original_name, mime_type=stored_file.mime_type,
                    file_size_bytes=stored_file.file_size_bytes, is_image=False, is_video=True,
                    width=stored_file.width, height=stored_file.height,
                    taken_at=effective_capture_moment(stored_file) if link.share_capture_date else None,
                    thumbnail_url=f"{base}/files/{stored_file.public_id}/thumbnail" if has_still else None,
                    poster_url=f"{base}/files/{stored_file.public_id}/poster" if has_still else None,
                    view_url=f"{base}/files/{stored_file.public_id}/view" if state == "ready" else None,
                    duration_ms=asset.duration_ms if asset is not None else None,
                    video_state=state,
                    download_url=f"{base}/files/{stored_file.public_id}/download",
                )
            )
            continue
        document_preview, page_count = documents.get(stored_file.id, (None, None))
        has_thumbnail = is_image or document_preview is not None
        thumbnail_url = f"{base}/files/{stored_file.public_id}/thumbnail" if has_thumbnail else None
        files.append(
            PublicShareFile(
                id=stored_file.public_id,
                original_name=stored_file.original_name,
                mime_type=stored_file.mime_type,
                file_size_bytes=stored_file.file_size_bytes,
                is_image=is_image,
                width=stored_file.width,
                height=stored_file.height,
                # Korrigiertes Aufnahmedatum vor EXIF (capture_date.py), nur wenn der Link das Datum teilt.
                taken_at=effective_capture_moment(stored_file) if link.share_capture_date else None,
                thumbnail_url=thumbnail_url,
                view_url=f"{base}/files/{stored_file.public_id}/view" if mime_type in _INLINE_IMAGE_TYPES else (thumbnail_url if is_image else None),
                page_count=page_count,
                download_url=f"{base}/files/{stored_file.public_id}/download",
            )
        )
    if prepared:
        db.commit()  # angeforderte bereinigte Fassungen festhalten (get_db committet nicht)
    taken_dates = (
        [moment for moment in (effective_capture_moment(f) for f in stored_files) if moment is not None]
        if link.share_capture_date
        else []
    )
    album_name = db.scalar(select(PhotoAlbum.name).where(PhotoAlbum.id == link.album_id)) if link.album_id is not None else None
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == link.tenant_id)) or ""
    return PublicShareRead(
        name=link.name,
        context=album_name if album_name and album_name != link.name else None,
        is_album=link.album_id is not None,
        tenant_name=tenant_name,
        expires_at=link.expires_at,
        total_size_bytes=sum(f.file_size_bytes or 0 for f in stored_files),
        date_from=min(taken_dates) if taken_dates else None,
        date_to=max(taken_dates) if taken_dates else None,
        files=files,
        download_all_url=f"{base}/download" if files else None,
        zip_omits_videos=_zip_plan(db, link, stored_files)[2] if assets else False,
    )


@router.get("/public/share/{token}/files/{file_id}/thumbnail")
def get_public_share_thumbnail(token: str, file_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    # Ein Request pro Vorschaubild: Alben haben keine Obergrenze, und schnelles Scrollen laedt
    # trotz loading="lazy" schnell einige hundert. Gegen Token-Raten schuetzt das Limit hier
    # ohnehin nicht (192 Bit), es bremst nur Missbrauch - daher grosszuegig.
    _enforce_rate_limit(request, "thumbnail", limit=3000)
    link = _resolve_link_or_404(db, token)
    stored_file = _resolve_file_or_404(db, link, file_id)
    if is_video_mime(stored_file.mime_type):
        return _video_still(db, stored_file, "thumbnail", request)
    if not (stored_file.mime_type or "").startswith("image/"):
        # Dokumente: erste Seite aus der Dokument-Pipeline (selbst erzeugtes PNG), sonst 404.
        preview, _page_count = _document_previews(db, [stored_file]).get(stored_file.id, (None, None))
        if preview is None:
            raise HTTPException(status_code=404, detail="Keine Vorschau verfügbar")
        return release_for_stream(db, object_response(
            request, namespace_for_stored_file(db, preview), preview.storage_path, media_type="image/png",
            headers={**NO_INDEX_HEADERS, "X-Content-Type-Options": "nosniff", "Cache-Control": REVALIDATE},
            not_found_detail="Keine Vorschau verfügbar",
        ))
    thumbnail_path = service.ensure_thumbnail(db, stored_file, settings.storage_root)
    if thumbnail_path is None:
        raise HTTPException(status_code=404, detail="Keine Vorschau verfügbar")
    # Prüfung je Abruf (R-17, K4): widerrufene Links und hochgestufte Dateien wirken sofort, auch im
    # Browser-Cache; unverändert antwortet der Server mit 304 ohne Inhalt
    return release_for_stream(db, revalidated_file_response(
        request, thumbnail_path, media_type="image/jpeg", headers={**NO_INDEX_HEADERS, "X-Content-Type-Options": "nosniff"},
    ))


def _video_still(db: Session, stored_file: StoredFile, kind: str, request: Request | None = None):
    """Standbild eines Videos aus dem Cache des media-workers (ohne Metadaten), nie im Request erzeugt."""
    path = video_service.cached_still(stored_file, kind)
    if path is None:
        raise HTTPException(status_code=404, detail="Keine Vorschau verfügbar")
    return release_for_stream(db, revalidated_file_response(
        request, path, media_type="image/jpeg", headers={**NO_INDEX_HEADERS, "X-Content-Type-Options": "nosniff"},
    ))


@router.get("/public/share/{token}/files/{file_id}/poster")
def get_public_share_poster(token: str, file_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    """Grosses Standbild eines Videos für den Player in der Lightbox."""
    _enforce_rate_limit(request, "thumbnail", limit=3000)
    link = _resolve_link_or_404(db, token)
    stored_file = _resolve_file_or_404(db, link, file_id)
    if not is_video_mime(stored_file.mime_type):
        raise HTTPException(status_code=404, detail="Keine Vorschau verfügbar")
    return _video_still(db, stored_file, "poster", request)


@router.get("/public/share/{token}/files/{file_id}/view")
def view_public_share_file(token: str, file_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    """Original inline fuer die Lightbox (die Vorschau ist nur 480 px gross) - nur fuer
    _INLINE_IMAGE_TYPES und Videos (abspielbare Fassung, Range), alles andere laeuft ueber
    /download als Attachment."""
    # Videos (1.10): ein Player holt ein Video in vielen Range-Anfragen - eigener, grösserer Zähler;
    # Bilder zählen zusätzlich im bisherigen Zähler «view»
    _enforce_rate_limit(request, "media", limit=VIDEO_RATE_LIMIT)
    link = _resolve_link_or_404(db, token)
    stored_file = _resolve_file_or_404(db, link, file_id)
    if is_video_mime(stored_file.mime_type):
        # Ganze Fassung bzw. Start ab Byte 0 (bis 1 GiB je Antwort): eigener, kleiner Zähler; nur
        # Folge-Ranges eines laufenden Players zählen allein im grossen (Review 1.10 L3)
        if counts_as_video_start(request.headers.get("range")):
            _enforce_rate_limit(request, "video-start", limit=VIDEO_START_RATE_LIMIT)
        return _serve_public_video(request, db, link, stored_file, play=True)
    _enforce_rate_limit(request, "view", limit=300)
    if stored_file.mime_type not in _INLINE_IMAGE_TYPES:
        raise HTTPException(status_code=404, detail="Keine Ansicht verfügbar")
    return release_for_stream(db, _public_file_response(
        request, db, link, stored_file, attachment=False, headers={**NO_INDEX_HEADERS, "X-Content-Type-Options": "nosniff", "Cache-Control": REVALIDATE}
    ))


@router.get("/public/share/{token}/files/{file_id}/download")
def download_public_share_file(token: str, file_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    _enforce_rate_limit(request, "file", limit=60)
    link = _resolve_link_or_404(db, token)
    stored_file = _resolve_file_or_404(db, link, file_id)
    if is_video_mime(stored_file.mime_type):
        return _serve_public_video(request, db, link, stored_file, play=False)
    return release_for_stream(db, _public_file_response(
        request, db, link, stored_file, attachment=True, headers={**NO_INDEX_HEADERS, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
    ))


@router.get("/public/share/{token}/download")
def download_public_share_all(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
    ids: Annotated[str | None, Query(max_length=20000)] = None,
    exclude: Annotated[str | None, Query(max_length=20000)] = None,
):
    """Alle Dateien des Links (oder mit ?ids=<uuid>,<uuid> nur die Auswahl, mit ?exclude=<uuid>,...
    alle ausser den Abgewählten - kürzer, wenn fast alles gewählt ist) - immer als ZIP,
    auch bei einer einzelnen Datei, damit "Alle herunterladen" sich verlaesslich gleich
    verhaelt. Gebaut auf der Platte, nicht im Speicher - wie files.py's
    download_stored_file(part="both")."""
    _enforce_rate_limit(request, "zip", limit=20)
    link = _resolve_link_or_404(db, token)
    stored_files = _clean_stored_files_for_link(db, link)
    try:
        if ids is not None:
            wanted = {uuid.UUID(part.strip()) for part in ids.split(",") if part.strip()}
            stored_files = [f for f in stored_files if f.public_id in wanted]
        if exclude is not None:
            unwanted = {uuid.UUID(part.strip()) for part in exclude.split(",") if part.strip()}
            stored_files = [f for f in stored_files if f.public_id not in unwanted]
    except ValueError:
        raise HTTPException(status_code=422, detail="Ungültige Auswahl") from None
    if not stored_files:
        raise HTTPException(status_code=404, detail="Keine Dateien verfügbar")
    headers = {**NO_INDEX_HEADERS, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
    # Videos nur bis zur ZIP-Grenze und nur in einer fertigen Fassung (Rest: einzeln herunterladen)
    stored_files, video_deliveries, _omitted = _zip_plan(db, link, stored_files)
    if not stored_files:
        raise HTTPException(status_code=404, detail="Keine Dateien verfügbar")
    policies = {stored_file.id: _policy_for(db, link, stored_file) for stored_file in stored_files}
    # Nur das komplette Album wird zwischengespeichert; Teilauswahlen (?ids=) entstehen je Anfrage
    # und werden nach der Auslieferung gelöscht - sonst liesse sich der Datenträger mit vielen
    # verschiedenen Auswahlen füllen (Security-Review Paket 7).
    abgabebox_ids = abgabebox_stored_file_ids(db, [stored_file.id for stored_file in stored_files])
    zip_path = _cached_share_zip(
        link, stored_files, policies, cache=ids is None and exclude is None, videos=video_deliveries,
        namespaces={file_id: ABGABEBOX for file_id in abgabebox_ids},
    )
    return release_for_stream(db, FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=f"{link.name}.zip",
        content_disposition_type="attachment",
        headers=headers,
        background=None if ids is None and exclude is None else BackgroundTask(zip_path.unlink, missing_ok=True),
    ))


# Öffentliche Album-ZIPs (Concurrency-Audit CONC-009): vorher baute jede Anfrage - anonym, 20/min je
# IP - eine vollständige Kopie auf dem Upload-Datenträger, ohne globale Grenze. Jetzt teilen sich
# gleiche Auswahlen eine Datei für SHARE_ZIP_TTL_SECONDS, höchstens _SHARE_ZIP_SLOTS Builds laufen
# je Prozess gleichzeitig, und vor dem Bau wird freier Platz geprüft.
SHARE_ZIP_TTL_SECONDS = 600
_SHARE_ZIP_SLOTS = threading.BoundedSemaphore(2)
_SHARE_ZIP_SLOT_WAIT_SECONDS = 20
_SHARE_ZIP_FREE_RESERVE_BYTES = 1024**3


def _share_zip_dir() -> Path:
    directory = Path(settings.upload_root) / "_staging" / "download" / "share-zip"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


# Alles, was den Inhalt einer Datei im ZIP bestimmt (image_export_service: geschätztes Datum, GPS;
# Policy des Links und Standortfreigabe des Partners über policy).
_SHARE_ZIP_FILE_FIELDS = (
    "id", "checksum_sha256", "source_checksum_sha256", "original_name", "mime_type",
    "exif_taken_at", "estimated_taken_on", "capture_corrected_at", "capture_corrected_has_time", "gps_latitude", "gps_longitude", "gps_source",
)


def _share_zip_key(
    link: ShareLink, stored_files: list[StoredFile], policies: dict[int, MetadataPolicy], videos: dict[int, object] | None = None
) -> str:
    parts = [str(link.id), str(link.name)]
    for stored_file in sorted(stored_files, key=lambda item: item.id):
        fields = ":".join(str(getattr(stored_file, name, "")) for name in _SHARE_ZIP_FILE_FIELDS)
        # Videos: welche Fassung (Kopie, bereinigt, Original mit welcher Überlagerung)
        video = (videos or {}).get(stored_file.id)
        variant = f":{video.kind}:{getattr(video.stored_file, 'id', '')}:{len(video.patches)}" if video is not None else ""
        parts.append(f"{fields}:{policies[stored_file.id]!r}{variant}")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _purge_expired_share_zips(directory: Path) -> None:
    # Erst nach doppelter Frist löschen: eine Datei, die gerade noch wiederverwendet werden durfte,
    # wird nie gelöscht, während ein anderer Request sie ausliefert.
    cutoff = time.time() - 2 * SHARE_ZIP_TTL_SECONDS
    for candidate in directory.glob("*.zip"):
        try:
            if candidate.stat().st_mtime < cutoff:
                candidate.unlink(missing_ok=True)
        except OSError:
            continue


def _cached_share_zip(
    link: ShareLink, stored_files: list[StoredFile], policies: dict[int, MetadataPolicy], *, cache: bool = True,
    videos: dict[int, object] | None = None, namespaces: dict[int, str] | None = None,
) -> Path:
    videos = videos or {}
    # Abgabebox-Dateien (auch Videos aus der Abgabebox) liegen im eigenen Namensraum
    namespaces = namespaces or {}
    directory = _share_zip_dir()
    _purge_expired_share_zips(directory)
    name = _share_zip_key(link, stored_files, policies, videos) if cache else f"once-{uuid.uuid4().hex}"
    target = directory / f"{name}.zip"

    def reusable() -> bool:
        try:
            return time.time() - target.stat().st_mtime < SHARE_ZIP_TTL_SECONDS
        except FileNotFoundError:
            return False

    if reusable():
        return target
    if not _SHARE_ZIP_SLOTS.acquire(timeout=_SHARE_ZIP_SLOT_WAIT_SECONDS):
        raise HTTPException(status_code=503, detail="Gerade werden viele Downloads vorbereitet - bitte gleich erneut versuchen", headers={"Retry-After": "30"})
    try:
        if reusable():  # ein paralleler Request hat dieselbe Auswahl inzwischen gebaut
            return target
        estimated = sum(stored_file.file_size_bytes or 0 for stored_file in stored_files)
        if shutil.disk_usage(directory).free < estimated + _SHARE_ZIP_FREE_RESERVE_BYTES:
            raise HTTPException(status_code=507, detail="Zu wenig freier Speicher für den Download")
        store = get_object_store()
        partial = directory / f".{uuid.uuid4().hex}.partial"
        used_names: set[str] = set()
        try:
            with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_STORED) as archive:
                for stored_file in stored_files:
                    namespace = namespaces.get(stored_file.id, MAIN)
                    if not store.exists(namespace, stored_file.storage_path):
                        continue
                    name = safe_entry_name(stored_file.original_name) or "datei"
                    video = videos.get(stored_file.id)
                    if video is not None and video.kind in ("copy", "clean"):
                        name = _mp4_name(name)
                    if name in used_names:
                        name = f"{stored_file.public_id.hex[:8]}_{name}"
                    used_names.add(name)
                    if video is not None:
                        _write_video_to_zip(archive, stored_file, video, name, namespace)
                        continue
                    policy = policies[stored_file.id]
                    if _needs_sanitizing(policy, stored_file):
                        try:
                            clean_bytes = _public_file_bytes(policy, stored_file, namespace)
                        except ImageSanitizeError:
                            # Ein beschädigtes Bild fehlt im ZIP, statt den Download des ganzen
                            # Albums abzubrechen (Nachtlauf 2026-11-25); nie ungefiltert
                            used_names.discard(name)
                            continue
                        except ImageSanitizeUnavailable as exc:
                            # Parser-Dienst nicht erreichbar (C-06): nie ein unvollständiges ZIP ohne
                            # Hinweis und nie ungefiltert - der Download scheitert sichtbar (503, Fehler-
                            # protokoll über «from exc»), nichts wird zwischengespeichert.
                            raise HTTPException(status_code=503, detail="Fotos können gerade nicht ohne die ausgeschlossenen Metadaten vorbereitet werden - bitte in einigen Minuten erneut versuchen", headers={"Retry-After": "120"}) from exc
                        archive.writestr(name, clean_bytes)
                    else:
                        write_object_to_zip(archive, namespace, stored_file.storage_path, name)
            if not used_names:
                raise HTTPException(status_code=404, detail="Keine Dateien verfügbar")
            partial.replace(target)  # überschreibt eine abgelaufene Fassung atomar
        finally:
            partial.unlink(missing_ok=True)
        return target
    finally:
        _SHARE_ZIP_SLOTS.release()


