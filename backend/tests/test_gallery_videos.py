"""Galerie-Videos Inkrement 1 (1.8.0): Direkt-Upload, Standort entfernen/wieder einsetzen, media-worker,
Auslieferung je Standortrecht, Begleitdateien im Lebenszyklus, fremde Mandanten. Mit Datenbank; die
Verarbeitungsschritte laufen mit echtem ffmpeg in der Sandbox."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from starlette.datastructures import Headers

from app import scanner
from app.api.routes import files as files_routes
from app.api.routes import media_settings as media_settings_routes
from app.core.config import settings
from app.core.storage import MAIN, get_object_store
from app.models import Tenant
from app.models.entities import GalleryImage, GalleryUploadJob, StoredFile
from app.models.video_entities import VideoAsset
from app.services import file_trash_service, media_processing_service as processing, video_service
from app.services.file_service import FileService
from app.services.storage_service import StorageService
from tests.factories import make_current_user, make_tenant
from tests.video_fixtures import LOCATION, apple_keys_mov, h264_mp4, hevc_mov, needs_ffmpeg, with_subtitle_track

pytestmark = needs_ffmpeg
service = FileService()
OWNER = "test-worker"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))
    monkeypatch.setattr(settings, "video_cache_root", str(tmp_path / "video-cache"))
    monkeypatch.setattr(settings, "storage_work_root", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "video_uploads_enabled", True)
    monkeypatch.setattr(scanner, "scan_large_file", lambda path, host, port=3310, wait_seconds=0: "clean")
    monkeypatch.setattr(scanner, "scan_many", _clean_many)


async def _clean_many(contents, host, port=3310):
    return ["clean" for _ in contents]


def _upload(path: Path, name: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(path.read_bytes()), filename=name, headers=Headers({"content-type": "video/quicktime"}))


def _ingest(db, user, files: list[tuple[Path, str]], *, include_gps: bool = True):
    queued = asyncio.run(
        files_routes.upload_gallery_images(
            files=[_upload(path, name) for path, name in files], tags=None, event_id=None, submission_assignment_id=None,
            submission_element_ref=None, cycle_config_id=None, include_gps=include_gps, db=db, user=user,
        )
    )
    service.process_pending_gallery_upload_jobs(db)
    return db.get(GalleryUploadJob, queued.id)


def _video(db, tenant_id: int) -> tuple[StoredFile, VideoAsset]:
    stored = db.scalars(
        select(StoredFile).join(GalleryImage, GalleryImage.stored_file_id == StoredFile.id).where(StoredFile.tenant_id == tenant_id)
    ).one()
    return stored, db.scalar(select(VideoAsset).where(VideoAsset.stored_file_id == stored.id))


def _process(db, asset: VideoAsset) -> processing.Outcome:
    db.commit()
    claimed = processing.claim_next(db, OWNER)
    assert claimed == asset.id
    try:
        return processing.process(db, claimed, OWNER)
    finally:
        # Der media-worker nimmt je Auftrag eine neue Session; hier bleibt sonst der Mandant gebunden
        from app.core.tenant_scope import bind_tenant_scope

        bind_tenant_scope(db, None)


def _body(response) -> bytes:
    if hasattr(response, "body_iterator"):
        async def collect():
            return b"".join([chunk async for chunk in response.body_iterator])
        return asyncio.run(collect())
    return Path(response.path).read_bytes()


def test_direct_upload_stores_video_without_location_and_queues_processing(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    job = _ingest(db, writer, [(apple_keys_mov(tmp_path / "src.mov"), "IMG_1234.MOV")])
    assert job.status == "done", job.errors
    assert job.file_results[0]["status"] == "uploaded"

    stored, asset = _video(db, tenant.id)
    assert stored.mime_type == "video/quicktime"
    assert stored.gps_latitude == pytest.approx(46.948)
    assert stored.exif_taken_at.replace(tzinfo=None).isoformat() == "2026-07-14T15:30:00"  # floating Kamerazeit
    assert stored.exif_taken_offset == "+02:00"
    assert (stored.width, stored.height) == (320, 240)
    assert stored.source_checksum_sha256 != stored.checksum_sha256
    assert asset.state == "pending"
    assert asset.meta_regions["location"][0]["original"]
    # Gespeichert ist die Datei ohne Standort (nur die erfassten Bytes sind ersetzt)
    assert LOCATION.encode() not in get_object_store().get_bytes(MAIN, stored.storage_path)
    assert list((Path(settings.upload_root) / "_staging" / "gallery").glob("*")) == []

    items = service.list_tenant_files(db, tenant.id, only_images=True, limit=10)
    assert [(item.media_kind, item.is_video, item.is_image, item.video_state) for item in items] == [("video", True, False, "pending")]
    assert items[0].playback_url is None  # erst nach dem media-worker
    assert service.list_tenant_files(db, tenant.id, only_images=True, media_kind="image", limit=10) == []
    assert len(service.list_tenant_files(db, tenant.id, only_images=True, media_kind="video", limit=10)) == 1
    assert service.list_tenant_files(db, tenant.id, exclude_images=True, limit=10) == []  # kein «Dokument»


def test_location_is_restored_only_for_location_viewers(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    original = apple_keys_mov(tmp_path / "src.mov").read_bytes()
    _ingest(db, writer, [(tmp_path / "src.mov", "IMG_1.MOV")])
    stored, asset = _video(db, tenant.id)

    with_location = files_routes.download_stored_file(stored.public_id, part="original", db=db, user=writer)
    assert _body(with_location) == original  # bitgleich mit dem Upload
    reader = make_current_user(tenant.id, role="reader", permissions=frozenset({"meetings.read", "photos.read"}))
    without = files_routes.download_stored_file(stored.public_id, part="original", db=db, user=reader)
    data = _body(without)
    assert LOCATION.encode() not in data and len(data) == len(original)


def test_without_gps_nothing_is_kept(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    _ingest(db, writer, [(apple_keys_mov(tmp_path / "src.mov"), "IMG_2.MOV")], include_gps=False)
    stored, asset = _video(db, tenant.id)
    assert stored.gps_latitude is None
    assert all("original" not in region for region in asset.meta_regions["location"])
    data = _body(files_routes.download_stored_file(stored.public_id, part="original", db=db, user=writer))
    assert LOCATION.encode() not in data


def test_hevc_is_transcoded_with_poster_preview_and_counted_separately(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    _ingest(db, writer, [(hevc_mov(tmp_path / "src.mov"), "IMG_3.MOV")])
    stored, asset = _video(db, tenant.id)
    outcome = _process(db, asset)
    db.refresh(asset)
    assert outcome.state == "ready", outcome
    assert asset.playback_mode == "transcode" and asset.video_codec == "hevc"
    assert asset.playback_stored_file_id and asset.preview_stored_file_id
    assert video_service.cached_still(stored, "poster") and video_service.cached_still(stored, "thumbnail")

    item = service.list_tenant_files(db, tenant.id, only_images=True, limit=5)[0]
    assert item.playback_url and item.poster_url and item.preview_url and item.duration_ms
    playback = files_routes.get_video_playback(stored.public_id, db=db, user=writer)
    assert playback.media_type == "video/mp4"
    assert _body(playback)[4:8] == b"ftyp"
    thumb = files_routes.get_stored_file_thumbnail(stored.public_id, db=db, user=writer)
    assert thumb.media_type == "image/jpeg"
    assert files_routes.download_stored_file(stored.public_id, part="playback", db=db, user=writer).media_type == "video/mp4"
    assert files_routes.prepare_video_playback(stored.public_id, db=db, user=writer).status == "ready"

    usage = {category.key: category.bytes for category in StorageService().breakdown_for_tenant(db, tenant.id).categories}
    assert usage["videos"] == stored.file_size_bytes
    assert usage["video_copies"] > 0
    # Begleitdateien erscheinen nicht als eigene Galerie-Einträge
    assert len(service.list_tenant_files(db, tenant.id, limit=50)) == 1


def test_copies_disabled_means_no_copy_and_no_preview(db, tmp_path):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    media_settings_routes.update_media_settings(media_settings_routes.MediaSettingsWrite(video_playback_copies=False), db=db, user=admin)
    assert db.get(Tenant, tenant.id).video_playback_copies is False
    _ingest(db, admin, [(hevc_mov(tmp_path / "src.mov"), "IMG_4.MOV")])
    stored, asset = _video(db, tenant.id)
    _process(db, asset)
    db.refresh(asset)
    assert (asset.state, asset.playback_mode, asset.error_code) == ("ready", "none", "copies_disabled")
    assert asset.playback_stored_file_id is None and asset.preview_stored_file_id is None
    assert asset.poster_state == "ready"  # Standbild ist Cache und bleibt
    assert files_routes.prepare_video_playback(stored.public_id, db=db, user=admin).status == "unavailable"
    with pytest.raises(HTTPException) as exc:
        files_routes.get_video_playback(stored.public_id, db=db, user=admin)
    assert exc.value.status_code == 404



def test_switching_off_can_delete_existing_copies_and_frees_quota(db, tmp_path):
    """Entscheid 1.8: beim Ausschalten fragt das Frontend; «Löschen» entfernt Abspielkopie und
    Vorschau über den FileEraser (Kontingent frei), das Video bleibt herunterladbar."""
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    _ingest(db, admin, [(hevc_mov(tmp_path / "src.mov"), "IMG_5.MOV")])
    stored, asset = _video(db, tenant.id)
    _process(db, asset)
    db.refresh(asset)
    companions = [asset.playback_stored_file_id, asset.preview_stored_file_id]
    assert all(companions)
    before = media_settings_routes.get_media_settings(db=db, user=admin)
    assert before.copies_count == 2 and before.copies_bytes > 0

    with pytest.raises(HTTPException) as exc:
        media_settings_routes.update_media_settings(
            media_settings_routes.MediaSettingsWrite(video_playback_copies=True, delete_existing_copies=True), db=db, user=admin
        )
    assert exc.value.status_code == 422

    result = media_settings_routes.update_media_settings(
        media_settings_routes.MediaSettingsWrite(video_playback_copies=False, delete_existing_copies=True), db=db, user=admin
    )
    assert result.video_playback_copies is False
    assert (result.copies_count, result.copies_bytes, result.freed_bytes) == (0, 0, before.copies_bytes)
    db.expire_all()
    asset = db.get(VideoAsset, asset.id)
    assert (asset.playback_mode, asset.error_code, asset.copies_allowed) == ("none", "copies_disabled", False)
    assert asset.playback_stored_file_id is None and asset.preview_stored_file_id is None
    remaining = db.execute(select(StoredFile.id).where(StoredFile.id.in_(companions)).execution_options(include_trashed=True)).all()
    assert remaining == []
    usage = {category.key: category.bytes for category in StorageService().breakdown_for_tenant(db, tenant.id).categories}
    assert usage.get("video_copies", 0) == 0
    assert files_routes.download_stored_file(stored.public_id, part="original", db=db, user=admin) is not None  # Original bleibt

    # Wiedereinschalten (Entscheid 1.8): Rückfrage kennt die Zahl; «Ja» reiht das Video neu ein
    assert media_settings_routes.get_media_settings(db=db, user=admin).videos_without_copies == 1
    with pytest.raises(HTTPException):
        media_settings_routes.update_media_settings(
            media_settings_routes.MediaSettingsWrite(video_playback_copies=False, regenerate_existing_copies=True), db=db, user=admin
        )
    on = media_settings_routes.update_media_settings(
        media_settings_routes.MediaSettingsWrite(video_playback_copies=True, regenerate_existing_copies=True), db=db, user=admin
    )
    assert (on.video_playback_copies, on.requeued_videos, on.videos_without_copies) == (True, 1, 0)
    db.expire_all()
    asset = db.get(VideoAsset, asset.id)
    assert (asset.state, asset.copies_allowed, asset.attempts) == ("pending", True, 0)
    assert _process(db, asset).state == "ready"
    db.refresh(asset)
    assert asset.playback_mode == "transcode" and asset.playback_stored_file_id and asset.preview_stored_file_id


def test_switching_on_without_regenerate_only_affects_new_uploads(db, tmp_path):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    media_settings_routes.update_media_settings(media_settings_routes.MediaSettingsWrite(video_playback_copies=False), db=db, user=admin)
    _ingest(db, admin, [(hevc_mov(tmp_path / "src.mov"), "IMG_7.MOV")])
    _, asset = _video(db, tenant.id)
    _process(db, asset)
    on = media_settings_routes.update_media_settings(media_settings_routes.MediaSettingsWrite(video_playback_copies=True), db=db, user=admin)
    assert on.requeued_videos is None and on.videos_without_copies == 1
    db.refresh(asset)
    assert (asset.state, asset.copies_allowed, asset.playback_mode) == ("ready", False, "none")


def test_switching_off_without_delete_keeps_copies(db, tmp_path):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    _ingest(db, admin, [(hevc_mov(tmp_path / "src.mov"), "IMG_6.MOV")])
    _, asset = _video(db, tenant.id)
    _process(db, asset)
    result = media_settings_routes.update_media_settings(
        media_settings_routes.MediaSettingsWrite(video_playback_copies=False), db=db, user=admin
    )
    assert result.copies_count == 2 and result.freed_bytes is None
    db.refresh(asset)
    assert asset.playback_stored_file_id is not None

def test_telemetry_track_needs_a_clean_version_for_readers(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    _ingest(db, writer, [(with_subtitle_track(tmp_path / "dji.mp4", tmp_path), "DJI_0001.MP4")])
    stored, asset = _video(db, tenant.id)
    _process(db, asset)
    db.refresh(asset)
    assert asset.has_telemetry and asset.playback_mode == "original"

    # Standortberechtigte bekommen das Original (mit Spur)
    assert b"GPS(" in _body(files_routes.get_video_playback(stored.public_id, db=db, user=writer))
    reader = make_current_user(tenant.id, role="reader", permissions=frozenset({"meetings.read", "photos.read"}))
    with pytest.raises(HTTPException) as exc:
        files_routes.get_video_playback(stored.public_id, db=db, user=reader)
    assert exc.value.status_code == 425
    assert files_routes.prepare_video_playback(stored.public_id, db=db, user=reader).status == "preparing"
    claimed = processing.claim_clean(db)
    assert processing.process_clean(db, claimed) == "ready"
    clean = files_routes.get_video_playback(stored.public_id, db=db, user=reader)
    assert b"GPS(" not in Path(clean.path).read_bytes()
    assert files_routes.prepare_video_playback(stored.public_id, db=db, user=reader).status == "ready"

    # Verfall 14 Tage nach dem letzten Abruf
    from datetime import UTC, datetime, timedelta

    db.refresh(asset)
    asset.clean_last_access_at = datetime.now(UTC) - timedelta(days=15)
    db.commit()
    assert processing.expire_clean_cache(db) == 1
    db.refresh(asset)
    assert asset.clean_state == "none" and not video_service.clean_cache_path(stored.id).exists()


def test_trash_and_purge_take_the_companions_along(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    _ingest(db, writer, [(hevc_mov(tmp_path / "src.mov"), "IMG_5.MOV")])
    stored, asset = _video(db, tenant.id)
    _process(db, asset)
    db.refresh(asset)
    companions = [asset.playback_stored_file_id, asset.preview_stored_file_id]
    poster = video_service.still_path(stored.id, "poster")
    assert poster.exists()

    file_trash_service.trash_files(db, writer, [stored.public_id])
    trashed = db.execute(
        select(StoredFile.id, StoredFile.deleted_at).where(StoredFile.id.in_(companions)).execution_options(include_trashed=True)
    ).all()
    assert len(trashed) == 2 and all(row.deleted_at is not None for row in trashed)

    file_trash_service.purge(db, writer, [stored.public_id])
    remaining = db.execute(
        select(StoredFile.id).where(StoredFile.id.in_([stored.id, *companions])).execution_options(include_trashed=True)
    ).all()
    assert remaining == []
    assert db.scalar(select(VideoAsset).where(VideoAsset.stored_file_id == stored.id)) is None
    assert not poster.exists()


def test_other_tenants_get_404_everywhere(db, tmp_path):
    tenant = make_tenant(db)
    other = make_tenant(db, "Anderer Verein")
    writer = make_current_user(tenant.id, role="writer")
    stranger = make_current_user(other.id, role="admin", user_id=2)
    _ingest(db, writer, [(h264_mp4(tmp_path / "a.mp4"), "a.mp4")])
    stored, asset = _video(db, tenant.id)
    _process(db, asset)
    calls = [
        lambda: files_routes.get_video_playback(stored.public_id, db=db, user=stranger),
        lambda: files_routes.prepare_video_playback(stored.public_id, db=db, user=stranger),
        lambda: files_routes.get_video_poster(stored.public_id, db=db, user=stranger),
        lambda: files_routes.get_video_preview(stored.public_id, db=db, user=stranger),
        lambda: files_routes.download_stored_file(stored.public_id, part="original", db=db, user=stranger),
        lambda: files_routes.get_stored_file_content(stored.public_id, db=db, user=stranger),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code in (403, 404)


def test_video_uploads_switch_off_rejects_with_code(db, tmp_path, monkeypatch):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    monkeypatch.setattr(settings, "video_uploads_enabled", False)
    job = _ingest(db, writer, [(h264_mp4(tmp_path / "a.mp4"), "a.mp4")])
    assert job.file_results[0]["code"] == "videos_disabled"
    assert db.scalar(select(VideoAsset).where(VideoAsset.tenant_id == tenant.id)) is None


def test_unreadable_video_is_rejected(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 500)
    job = _ingest(db, writer, [(bad, "bad.mp4")])
    assert job.file_results[0]["code"] == "unsupported_format"


def test_scan_pending_waits_without_counting_an_attempt(db, tmp_path, monkeypatch):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    monkeypatch.setattr(scanner, "scan_large_file", lambda path, host, port=3310, wait_seconds=0: "pending")
    _ingest(db, writer, [(h264_mp4(tmp_path / "a.mp4"), "a.mp4")])
    stored, asset = _video(db, tenant.id)
    assert stored.scan_status == "pending"
    outcome = _process(db, asset)
    db.refresh(asset)
    assert outcome.state == "pending" and asset.attempts == 0
    with pytest.raises(HTTPException) as exc:
        files_routes.get_video_playback(stored.public_id, db=db, user=writer)
    assert exc.value.status_code == 425


def _share_with_partner(db, owner_tenant, stored: StoredFile):
    from app.models.entities import PhotoAlbum, PhotoAlbumItem, PhotoAlbumTenantShare

    partner = make_tenant(db, "Partnerverein")
    album = PhotoAlbum(tenant_id=owner_tenant.id, name="Lager")
    db.add(album)
    db.flush()
    db.add(PhotoAlbumItem(album_id=album.id, file_id=stored.public_id))
    # Partner ohne Standortfreigabe
    db.add(PhotoAlbumTenantShare(album_id=album.id, tenant_id=partner.id, status="accepted", share_location=False))
    db.commit()
    return partner


def test_partner_sees_video_asset_under_rls_and_gets_clean_version(db, tmp_path):
    """Security-Review H1: Partner geteilter Alben lesen video_asset (RLS-Lesepolicy) und bekommen
    ohne Standortfreigabe nie das Original mit Telemetrie - auch nicht über /content."""
    from sqlalchemy import text

    from tests.test_tenant_rls import as_app

    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    _ingest(db, writer, [(with_subtitle_track(tmp_path / "dji.mp4", tmp_path), "DJI_0002.MP4")])
    stored, asset = _video(db, tenant.id)
    _process(db, asset)
    partner = _share_with_partner(db, tenant, stored)
    with as_app(db, partner.id):
        assert db.scalar(text("SELECT count(*) FROM video_asset WHERE id = :id"), {"id": asset.id}) == 1
        assert db.execute(text("UPDATE video_asset SET attempts = 9 WHERE id = :id"), {"id": asset.id}).rowcount == 0
    partner_user = make_current_user(partner.id, role="writer", user_id=3)
    for call in (
        lambda: files_routes.get_video_playback(stored.public_id, db=db, user=partner_user),
        lambda: files_routes.get_stored_file_content(stored.public_id, db=db, user=partner_user),
        lambda: files_routes.download_stored_file(stored.public_id, part="original", db=db, user=partner_user),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 425
    assert files_routes.prepare_video_playback(stored.public_id, db=db, user=partner_user).status == "preparing"
    assert processing.process_clean(db, processing.claim_clean(db)) == "ready"
    clean = files_routes.get_stored_file_content(stored.public_id, db=db, user=partner_user)
    assert b"GPS(" not in Path(clean.path).read_bytes()


def test_gallery_video_without_asset_never_falls_back_to_live_clip_path(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    _ingest(db, writer, [(h264_mp4(tmp_path / "a.mp4"), "a.mp4")])
    stored, asset = _video(db, tenant.id)
    db.delete(asset)
    db.commit()
    for call in (
        lambda: files_routes.get_stored_file_content(stored.public_id, db=db, user=writer),
        lambda: files_routes.download_stored_file(stored.public_id, db=db, user=writer),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404


def test_without_gps_telemetry_goes_to_nobody(db, tmp_path):
    """Security-Review M1: «GPS nicht mitsenden» und Telemetriespur → auch Standortberechtigte nur bereinigt."""
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    _ingest(db, writer, [(with_subtitle_track(tmp_path / "dji.mp4", tmp_path), "DJI_0003.MP4")], include_gps=False)
    stored, asset = _video(db, tenant.id)
    _process(db, asset)
    db.refresh(asset)
    assert asset.meta_regions.get("location_withheld") is True
    with pytest.raises(HTTPException) as exc:
        files_routes.get_video_playback(stored.public_id, db=db, user=writer)
    assert exc.value.status_code == 425
