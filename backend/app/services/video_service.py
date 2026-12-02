"""Galerie-Videos: Übersicht, Auslieferung, Begleitdateien und Caches (Migration 0337).

Auslieferung (nie ffmpeg im Request, alles Range-fähig):

- **Abspielen** (``/playback``): Abspielkopie (remux/transcode, ohne Daten-/Untertitelspuren und ohne
  Metadaten), sonst das Original, wenn es browsertauglich ist (``playback_mode='original'``). Hat
  das Original Telemetriespuren (GoPro/DJI/Sony) und darf die Person keinen Standort sehen, bekommt
  sie die bereinigte Fassung aus dem Cache - fehlt sie, wird sie per POST ``/video/prepare``
  angefordert und vom Media-Worker erzeugt.
- **Original herunterladen**: Standortberechtigte bekommen die gespeicherte Datei mit den beim
  Upload entfernten Standortbytes wieder eingesetzt (gleiche Stelle, gleiche Länge). Ohne
  Standortrecht: die gespeicherte Datei (Standort schon entfernt) bzw. bei Telemetrie die
  bereinigte Fassung.

Caches (lokal, regenerierbar, kein Kontingent, kein Backup): Standbilder in thumbnail_root
(``<id>.jpg`` 480 px, ``<id>-poster.jpg`` bis 1280 px) und bereinigte Fassungen in
video_cache_root (``<id>-clean.mp4``, 14 Tage nach dem letzten Abruf gelöscht).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import StoredFile
from app.models.video_entities import VideoAsset
from app.services.media_kind import is_video_mime

# Letzter Abruf der bereinigten Fassung höchstens so oft schreiben (nur Buchhaltung für den Verfall)
_ACCESS_TOUCH_INTERVAL = timedelta(hours=1)
STILL_KINDS = ("thumbnail", "poster")


# ── Pfade der Caches ─────────────────────────────────────────────────────────────────────────


def still_path(stored_file_id: int, kind: str, *, thumbnail_root: str | None = None) -> Path:
    root = Path(thumbnail_root or settings.thumbnail_root).resolve()
    name = f"{int(stored_file_id)}.jpg" if kind == "thumbnail" else f"{int(stored_file_id)}-poster.jpg"
    return root / name


def clean_cache_path(stored_file_id: int) -> Path:
    return Path(settings.video_cache_root).resolve() / f"{int(stored_file_id)}-clean.mp4"


def cache_paths(stored_file_id: int) -> list[Path]:
    """Alle lokalen Caches eines Videos (Löschen nach dem Commit, FileEraser)."""
    return [still_path(stored_file_id, "thumbnail"), still_path(stored_file_id, "poster"), clean_cache_path(stored_file_id)]


def cached_still(stored_file: StoredFile, kind: str, *, thumbnail_root: str | None = None) -> Path | None:
    """Vom Media-Worker erzeugtes Standbild oder None (nie im Request erzeugen)."""
    if kind not in STILL_KINDS:
        return None
    path = still_path(stored_file.id, kind, thumbnail_root=thumbnail_root)
    return path if path.is_file() else None


# ── Daten ────────────────────────────────────────────────────────────────────────────────────


def asset_for(db: Session, stored_file_id: int) -> VideoAsset | None:
    return db.scalar(select(VideoAsset).where(VideoAsset.stored_file_id == stored_file_id))


def is_gallery_video(db: Session, stored_file_id: int) -> bool:
    """Original eines Videos mit eigener Verarbeitung (Galerie oder Abgabebox) - nie ein Live-Clip
    oder eine Begleitdatei; ohne video_asset-Zeile wird so etwas nie roh bzw. per ffmpeg ausgeliefert."""
    from app.models.entities import GalleryImage, SubmissionUploadFile

    if db.scalar(select(GalleryImage.id).where(GalleryImage.stored_file_id == stored_file_id).limit(1)) is not None:
        return True
    return db.scalar(select(SubmissionUploadFile.id).where(SubmissionUploadFile.stored_file_id == stored_file_id).limit(1)) is not None


def companion_ids(db: Session, stored_file_id: int) -> list[int]:
    row = db.execute(
        select(VideoAsset.playback_stored_file_id, VideoAsset.preview_stored_file_id).where(VideoAsset.stored_file_id == stored_file_id)
    ).first()
    if row is None:
        return []
    return [file_id for file_id in row if file_id is not None]


def has_playback_copy(asset: VideoAsset) -> bool:
    return asset.playback_mode in ("remux", "transcode") and asset.playback_stored_file_id is not None


def is_playable(asset: VideoAsset | None) -> bool:
    """Gibt es eine Fassung, die im Browser läuft (Kopie oder browsertaugliches Original)?"""
    if asset is None or asset.state != "ready":
        return False
    return has_playback_copy(asset) or asset.playback_mode == "original"


# Herkünfte, deren Videos über video_asset verarbeitet werden: Galerie und Abgabebox (1.10)
VIDEO_SOURCES = ("gallery_upload", "submission_upload")


def attach_video_info(db: Session, rows, items) -> None:
    """Video-Felder der Dateiübersicht in einer Abfrage je Seite (Galerie- und Abgabebox-Videos)."""
    video_ids = [row.id for row in rows if row.source in VIDEO_SOURCES and is_video_mime(row.mime_type)]
    if not video_ids:
        return
    assets = {asset.stored_file_id: asset for asset in db.scalars(select(VideoAsset).where(VideoAsset.stored_file_id.in_(video_ids)))}
    for row, item in zip(rows, items):
        if row.source not in VIDEO_SOURCES or not is_video_mime(row.mime_type):
            continue
        asset = assets.get(row.id)
        base = f"/api/stored-files/{item.id}"
        item.is_image = False
        if asset is None:
            item.video_state = "failed"
            item.video_error = "unreadable"
            continue
        item.duration_ms = asset.duration_ms
        item.video_state = asset.state  # type: ignore[assignment]
        item.video_error = asset.error_code
        item.video_playback_mode = asset.playback_mode  # type: ignore[assignment]
        item.poster_url = f"{base}/poster" if asset.poster_state == "ready" else None
        if asset.poster_state != "ready":
            item.thumbnail_url = None
        item.playback_url = f"{base}/playback" if is_playable(asset) else None
        item.preview_url = f"{base}/preview" if asset.preview_stored_file_id is not None else None


def video_metadata(db: Session, stored_file: StoredFile):
    from app.schemas.files import VideoMetadataRead

    if not is_video_mime(stored_file.mime_type):
        return None
    asset = asset_for(db, stored_file.id)
    if asset is None:
        return None
    return VideoMetadataRead(
        duration_ms=asset.duration_ms, container=asset.container, video_codec=asset.video_codec, audio_codec=asset.audio_codec,
        frame_rate=asset.frame_rate, width=stored_file.width, height=stored_file.height, playback_mode=asset.playback_mode,
        state=asset.state, error_code=asset.error_code, has_telemetry=asset.has_telemetry,
    )


# ── Auswahl der Fassung ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Delivery:
    """Was ausgeliefert wird: kind = copy | original | clean | preparing | unavailable."""

    kind: str
    stored_file: StoredFile | None = None
    path: Path | None = None
    restore_location: bool = False
    # Öffentliche Links (1.10): Datum/Kamera ausblenden (Offset, Ersatzbytes; patch_chunks)
    patches: tuple[tuple[int, bytes], ...] = ()


def _clean_ready(asset: VideoAsset) -> Path | None:
    if asset.clean_state != "ready":
        return None
    path = clean_cache_path(asset.stored_file_id)
    return path if path.is_file() else None


def _companion(db: Session, stored_file_id: int | None) -> StoredFile | None:
    if stored_file_id is None:
        return None
    companion = db.get(StoredFile, stored_file_id)
    return companion if companion is not None and companion.scan_status == "clean" else None


def choose_playback(db: Session, stored_file: StoredFile, asset: VideoAsset | None, *, strips_location: bool) -> Delivery:
    if asset is None or asset.state != "ready":
        return Delivery("preparing" if asset is not None and asset.state in ("pending", "processing") else "unavailable")
    if has_playback_copy(asset):
        copy = _companion(db, asset.playback_stored_file_id)
        if copy is not None:
            return Delivery("copy", stored_file=copy)
    if asset.playback_mode != "original":
        return Delivery("unavailable")
    return _original_or_clean(stored_file, asset, strips_location=strips_location, restore=False)


def choose_original(db: Session, stored_file: StoredFile, asset: VideoAsset | None, *, strips_location: bool) -> Delivery:
    """Download «Original»: mit Standort für Berechtigte, sonst ohne Standort und ohne Telemetrie."""
    if asset is None:
        return Delivery("unavailable")
    return _original_or_clean(stored_file, asset, strips_location=strips_location, restore=not strips_location)


def location_withheld(asset: VideoAsset) -> bool:
    """«GPS nicht mitsenden» beim Upload: Telemetrie-/Metadatenspuren erhält dann niemand."""
    return bool((asset.meta_regions or {}).get("location_withheld"))


def _original_or_clean(stored_file: StoredFile, asset: VideoAsset, *, strips_location: bool, restore: bool) -> Delivery:
    strips_location = strips_location or location_withheld(asset)
    if strips_location and asset.has_telemetry:
        path = _clean_ready(asset)
        if path is None:
            return Delivery("preparing")
        return Delivery("clean", path=path)
    return Delivery("original", stored_file=stored_file, restore_location=restore)


# ── Öffentliche Freigabe-Links (1.10, WP6b) ──────────────────────────────────────────────────
# Entscheid 2026-11-29: im Link abspielbar über die abspielbare Fassung, Datum und Kamera nach der
# Link-Policy ausgeblendet, Standort nie (auch wenn der Link ihn bei Fotos teilt: im Video bleibt er
# entfernt, Telemetriespuren nur über die bereinigte Fassung).


def public_needs_clean(asset: VideoAsset, *, hide_date: bool, hide_camera: bool) -> bool:
    """Braucht der Link die bereinigte Fassung statt des (überlagerten) Originals?"""
    from app.services.video_container import overlay_patches

    if asset.has_telemetry:
        return True
    return overlay_patches((asset.meta_regions or {}).get("overlay"), hide_date=hide_date, hide_camera=hide_camera) is None


def _public_original(stored_file: StoredFile, asset: VideoAsset, *, hide_date: bool, hide_camera: bool) -> Delivery:
    from app.services.video_container import overlay_patches

    if not asset.has_telemetry:
        patches = overlay_patches((asset.meta_regions or {}).get("overlay"), hide_date=hide_date, hide_camera=hide_camera)
        if patches is not None:
            return Delivery("original", stored_file=stored_file, patches=tuple(patches))
    path = _clean_ready(asset)
    if path is not None:
        return Delivery("clean", path=path)
    if asset.clean_state == "failed" and asset.clean_attempts >= 3:
        return Delivery("unavailable")  # bereinigte Fassung liess sich nicht erzeugen
    return Delivery("preparing")


def choose_public(
    db: Session, stored_file: StoredFile, asset: VideoAsset | None, *, hide_date: bool, hide_camera: bool, play: bool
) -> Delivery:
    """Fassung für einen öffentlichen Link. ``play``: zum Abspielen (Kopie bevorzugt; ohne Kopie nur
    ein browsertaugliches Original), sonst zum Herunterladen (Original bzw. bereinigt, sonst Kopie)."""
    if asset is None or asset.state != "ready":
        return Delivery("preparing" if asset is not None and asset.state in ("pending", "processing") else "unavailable")
    copy = _companion(db, asset.playback_stored_file_id) if has_playback_copy(asset) else None
    if play and copy is not None:
        return Delivery("copy", stored_file=copy)
    if play and asset.playback_mode != "original":
        return Delivery("unavailable")
    delivery = _public_original(stored_file, asset, hide_date=hide_date, hide_camera=hide_camera)
    if delivery.kind == "preparing" and copy is not None:
        return Delivery("copy", stored_file=copy)
    return delivery


def location_patches(asset: VideoAsset) -> list[tuple[int, bytes]]:
    from app.services.video_container import regions_from_json

    return regions_from_json((asset.meta_regions or {}).get("location"))


# ── Bereinigte Fassung anfordern (POST /video/prepare) ─────────────────────────────────────


def request_clean(db: Session, asset: VideoAsset) -> str:
    """Legt einen Auftrag für die bereinigte Fassung an bzw. merkt den Abruf vor. Gibt den Zustand
    zurück: ready | preparing | failed."""
    now = datetime.now(UTC)
    if asset.clean_state == "ready" and clean_cache_path(asset.stored_file_id).is_file():
        if asset.clean_last_access_at is None or now - asset.clean_last_access_at > _ACCESS_TOUCH_INTERVAL:
            from app.core.tenant_scope import tenant_scope_suspended

            with tenant_scope_suspended(db):  # rls-ok: nur der Zeitpunkt des letzten Abrufs (Verfall des Caches)
                db.execute(update(VideoAsset).where(VideoAsset.id == asset.id).values(clean_last_access_at=now))
        return "ready"
    if asset.clean_state == "failed" and asset.clean_attempts >= 3:
        return "failed"
    if asset.clean_state not in ("requested", "processing"):
        from app.core.tenant_scope import tenant_scope_suspended

        # Auch für Partner geteilter Alben (lesen dürfen, schreiben nicht): nur die Anforderung des
        # Caches dieser einen, zuvor als lesbar geprüften Datei, keine Daten des Besitzers ändern
        with tenant_scope_suspended(db):  # rls-ok: Cache-Anforderung einer bereits lesbar geprüften Datei, gibt nichts zurück
            db.execute(
                update(VideoAsset)
                .where(VideoAsset.id == asset.id, VideoAsset.clean_state.not_in(["requested", "processing"]))
                .values(clean_state="requested", clean_requested_at=now, clean_last_access_at=now, updated_at=now)
            )
    return "preparing"


# ── Abspielkopien eines Vereins (Einstellung «Abspielkopien speichern») ─────────────────────


@dataclass(frozen=True)
class CopiesUsage:
    count: int
    bytes: int


def _companion_ids_for_tenant(tenant_id: int):
    from sqlalchemy import union

    return union(
        select(VideoAsset.playback_stored_file_id).where(VideoAsset.tenant_id == tenant_id, VideoAsset.playback_stored_file_id.is_not(None)),
        select(VideoAsset.preview_stored_file_id).where(VideoAsset.tenant_id == tenant_id, VideoAsset.preview_stored_file_id.is_not(None)),
    )


def copies_usage(db: Session, tenant_id: int) -> CopiesUsage:
    """Anzahl und Grösse der Abspielkopien und Vorschauen des Vereins (inkl. Papierkorb, sie zählen
    zum Kontingent) - für die Rückfrage beim Ausschalten."""
    from sqlalchemy import func

    row = db.execute(
        select(func.count(StoredFile.id), func.coalesce(func.sum(StoredFile.file_size_bytes), 0))
        .where(StoredFile.tenant_id == tenant_id, StoredFile.id.in_(_companion_ids_for_tenant(tenant_id)))
        .execution_options(include_trashed=True)
    ).one()
    return CopiesUsage(count=int(row[0] or 0), bytes=int(row[1] or 0))


def drop_tenant_copies(db: Session, tenant_id: int):
    """Entscheid 1.8: der Verein schaltet «Abspielkopien speichern» aus und lässt die vorhandenen
    Kopien löschen. Über den FileEraser (Objekt, Löschjournal, Caches), damit das Kontingent frei
    wird. Jedes Video bekommt ``copies_allowed = false``, damit der media-worker für bereits
    eingereihte Videos keine neuen anlegt (er prüft das vor dem Festhalten erneut). Videos, die nur
    mit Kopie liefen (transcode), sind danach nur noch zum Herunterladen da (wie bei einem Upload
    mit ausgeschalteter Einstellung: ``none``/``copies_disabled``); bei gleichen Codecs (remux) läuft
    das Original meist trotzdem. Gibt (freigegebene Belegung, Eraser) zurück; der Aufrufer committet und ruft danach
    ``eraser.after_commit(db)``."""
    from app.core.storage import MAIN
    from app.services.file_eraser import FileEraser

    usage = copies_usage(db, tenant_id)
    db.execute(update(VideoAsset).where(VideoAsset.tenant_id == tenant_id).values(copies_allowed=False))
    eraser = FileEraser()
    assets = db.scalars(
        select(VideoAsset)
        .where(
            VideoAsset.tenant_id == tenant_id,
            (VideoAsset.playback_stored_file_id.is_not(None)) | (VideoAsset.preview_stored_file_id.is_not(None)),
        )
        .order_by(VideoAsset.id)
        .with_for_update()
    ).all()
    companions: list[int] = []
    for asset in assets:
        companions += [file_id for file_id in (asset.playback_stored_file_id, asset.preview_stored_file_id) if file_id is not None]
        if asset.playback_mode == "remux":
            asset.playback_mode = "original"
        elif asset.playback_mode == "transcode":
            asset.playback_mode, asset.error_code = "none", "copies_disabled"
        asset.playback_stored_file_id = None
        asset.preview_stored_file_id = None
        asset.updated_at = datetime.now(UTC)
    db.flush()
    for companion_id in sorted(companions):
        companion = db.execute(
            select(StoredFile).where(StoredFile.id == companion_id, StoredFile.tenant_id == tenant_id).execution_options(include_trashed=True)
        ).scalar_one_or_none()
        if companion is not None:
            eraser.erase(db, companion, namespace=MAIN)
    return usage, eraser


def _without_copies_clause(tenant_id: int):
    # Videos, die wegen der Einstellung ohne Kopie/Vorschau dastehen (beim Upload aus oder gelöscht)
    return (VideoAsset.tenant_id == tenant_id) & (VideoAsset.copies_allowed.is_(False)) & (VideoAsset.state == "ready")


def count_without_copies(db: Session, tenant_id: int) -> int:
    from sqlalchemy import func

    return int(db.scalar(select(func.count(VideoAsset.id)).where(_without_copies_clause(tenant_id))) or 0)


def requeue_for_copies(db: Session, tenant_id: int) -> int:
    """Entscheid 1.8: der Verein schaltet «Abspielkopien speichern» wieder ein und lässt auch
    bestehende Videos nachholen. Alle Videos des Vereins dürfen wieder Kopien bekommen; die ohne
    Kopie (fertig verarbeitet) kommen erneut in die Warteschlange des media-workers - mit dessen
    Fairness (Mandant, der am längsten wartet, zuerst), Lease und Kontingentprüfung beim Ablegen
    (``_store_companion``: voll → Video bleibt ohne Kopie, Fehlercode quota). Videos in Arbeit
    holen die Einstellung beim Abschluss selbst nach. Gibt die Zahl der eingereihten Videos zurück;
    der Aufrufer committet."""
    from sqlalchemy import func

    # Zeit aus der Datenbank (wie claim_next): sofort fällig, unabhängig von der Uhr des Backends
    requeued = db.execute(
        update(VideoAsset)
        .where(_without_copies_clause(tenant_id))
        .values(
            copies_allowed=True, state="pending", attempts=0, error_code=None, next_attempt_at=func.now(),
            lease_owner=None, lease_expires_at=None, updated_at=func.now(),
        )
    ).rowcount
    db.execute(update(VideoAsset).where(VideoAsset.tenant_id == tenant_id, VideoAsset.copies_allowed.is_(False)).values(copies_allowed=True))
    return int(requeued or 0)
