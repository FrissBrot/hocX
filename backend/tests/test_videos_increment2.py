"""Videos Inkrement 2 (1.10.0): öffentliche Freigabe-Links (Datum/Kamera nach Policy überlagert, nie
Standort, Range, ZIP-Grenze), Live-Clips über die Sandbox des media-workers und Videos im
Datei-Import (ZIP). Mit Datenbank und echtem ffmpeg."""

from __future__ import annotations

import asyncio
import io
import subprocess
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import cloud_import as import_routes
from app.api.routes import files as files_routes
from app.api.routes import public_share as public_share_routes
from app.api.routes import share_links as share_links_routes
from app.core.config import settings
from app.core.storage import MAIN, get_object_store
from app.models.entities import GalleryImage, StoredFile
from app.models.import_entities import ImportItem
from app.models.video_entities import LiveClipJob, VideoAsset
from app.schemas.files import ShareLinkCreate
from app.services import live_clip_service, media_processing_service as processing
from app.services.cloud_import import jobs as import_jobs
from app.services.cloud_import import paths as import_paths
from app.services.cloud_import import worker as import_worker
from app.services.video_container import overlay_patches, parse_video_file, patch_chunks
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_gallery_videos import _body, _ingest, _isolated, _process, _video  # noqa: F401  (Fixture)
from tests.video_fixtures import LOCATION, _ffmpeg, _source, h264_mp4, needs_ffmpeg, process_live_clips, with_subtitle_track

pytestmark = needs_ffmpeg
OWNER = "test-worker"


class _FakeRequest:
    def __init__(self, range_header: str | None = None) -> None:
        self.client = SimpleNamespace(host=f"198.51.100.{uuid.uuid4().int % 250}")
        self.headers = {"range": range_header} if range_header else {}


def apple_mp4(target: Path) -> Path:
    """H.264-MP4 (browsertauglich: playback_mode original) mit Apple-Keys für Datum, Kamera, Standort."""
    _ffmpeg(*_source(), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-movflags", "use_metadata_tags+faststart", "-metadata", "creation_time=2026-07-14T13:30:00Z",
            "-metadata", f"com.apple.quicktime.location.ISO6709={LOCATION}",
            "-metadata", "com.apple.quicktime.creationdate=2026-07-14T15:30:00+0200",
            "-metadata", "com.apple.quicktime.make=Apple", "-metadata", "com.apple.quicktime.model=iPhone 15",
            "-f", "mp4", str(target))
    return target


def _token(created) -> str:
    return created.url.removeprefix("/share/")


def _link(db, user, file_ids, *, date: bool, camera: bool):
    return share_links_routes.create_share_link(
        ShareLinkCreate(name="Lager", file_ids=file_ids, share_capture_date=date, share_camera=camera, share_location=True), db, user
    )


# ── Parser: Bereiche für die Überlagerung ─────────────────────────────────────────────────────


def test_overlay_regions_hide_date_and_camera_but_nothing_else(tmp_path):
    source = apple_mp4(tmp_path / "a.mp4")
    info = parse_video_file(source)
    assert info.camera_model == "iPhone 15" and info.taken_at is not None
    data = info.overlay_json()
    assert data["complete"] is True and data["date"] and data["camera"]
    raw = source.read_bytes()

    patches = overlay_patches(data, hide_date=True, hide_camera=True)
    patched = b"".join(patch_chunks([raw[i:i + 1000] for i in range(0, len(raw), 1000)], 0, patches))
    assert len(patched) == len(raw)
    assert b"iPhone 15" not in patched and b"Apple" not in patched.replace(b"com.apple", b"")
    assert b"2026-07-14T15:30" not in patched
    out = tmp_path / "patched.mp4"
    out.write_bytes(patched)
    reparsed = parse_video_file(out)
    assert reparsed.taken_at is None and reparsed.camera_make is None and reparsed.camera_model is None
    assert reparsed.duration_ms == info.duration_ms  # Datei bleibt lesbar

    only_camera = overlay_patches(data, hide_date=False, hide_camera=True)
    kept = bytearray(raw)
    for offset, value in only_camera:
        kept[offset:offset + len(value)] = value
    assert b"iPhone 15" not in kept and b"2026-07-14T15:30" in kept
    assert overlay_patches(data, hide_date=False, hide_camera=False) == []
    # Ohne Bereiche (vor 1.10 gespeichert) oder nicht eingeordnet: keine Überlagerung möglich
    assert overlay_patches(None, hide_date=True, hide_camera=False) is None
    assert overlay_patches({**data, "complete": False}, hide_date=True, hide_camera=False) is None


# ── Öffentliche Links ─────────────────────────────────────────────────────────────────────────


def _ready_video(db, tmp_path, maker, name):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    _ingest(db, writer, [(maker(tmp_path / name), name)])
    stored, asset = _video(db, tenant.id)
    assert _process(db, asset).state == "ready"
    db.refresh(asset)
    return tenant, writer, stored, asset


def test_public_link_plays_original_with_date_and_camera_hidden_by_policy(db, tmp_path):
    tenant, writer, stored, asset = _ready_video(db, tmp_path, apple_mp4, "IMG_1.MP4")
    assert asset.playback_mode == "original" and asset.meta_regions["overlay"]["complete"] is True

    hidden = _link(db, writer, [stored.public_id], date=False, camera=False)
    page = public_share_routes.get_public_share(_token(hidden), _FakeRequest(), db)
    entry = page.files[0]
    assert entry.is_video and entry.video_state == "ready" and entry.duration_ms
    assert entry.view_url.endswith("/view") and entry.taken_at is None
    body = _body(public_share_routes.view_public_share_file(_token(hidden), stored.public_id, _FakeRequest(), db))
    assert b"iPhone 15" not in body and b"2026-07-14T15:30" not in body
    assert LOCATION.encode() not in body  # Standort nie (beim Upload entfernt)

    # Range: 206 mit denselben Bytes wie die ganze (überlagerte) Fassung
    ranged = public_share_routes.view_public_share_file(_token(hidden), stored.public_id, _FakeRequest("bytes=0-99"), db)
    assert ranged.status_code == 206 and _body(ranged) == body[:100]

    shown = _link(db, writer, [stored.public_id], date=True, camera=True)
    body_shown = _body(public_share_routes.view_public_share_file(_token(shown), stored.public_id, _FakeRequest(), db))
    assert b"iPhone 15" in body_shown and LOCATION.encode() not in body_shown

    download = public_share_routes.download_public_share_file(_token(hidden), stored.public_id, _FakeRequest(), db)
    assert download.headers["content-disposition"].startswith("attachment")
    assert b"iPhone 15" not in _body(download)


def test_public_link_serves_telemetry_videos_only_cleaned(db, tmp_path):
    tenant, writer, stored, asset = _ready_video(db, tmp_path, lambda p: with_subtitle_track(p, tmp_path), "DJI_1.MP4")
    assert asset.has_telemetry
    created = _link(db, writer, [stored.public_id], date=True, camera=True)
    db.refresh(asset)
    assert asset.clean_state == "requested"  # beim Anlegen des Links vorbereitet
    page = public_share_routes.get_public_share(_token(created), _FakeRequest(), db)
    assert page.files[0].video_state == "preparing" and page.files[0].view_url is None
    with pytest.raises(HTTPException) as exc:
        public_share_routes.view_public_share_file(_token(created), stored.public_id, _FakeRequest(), db)
    assert exc.value.status_code == 425

    assert processing.process_clean(db, processing.claim_clean(db)) == "ready"
    assert public_share_routes.get_public_share(_token(created), _FakeRequest(), db).files[0].video_state == "ready"
    body = _body(public_share_routes.view_public_share_file(_token(created), stored.public_id, _FakeRequest(), db))
    assert b"GPS(" not in body


def test_public_zip_includes_videos_up_to_the_limit(db, tmp_path, monkeypatch):
    tenant, writer, stored, _asset = _ready_video(db, tmp_path, h264_mp4, "clip.mp4")
    created = _link(db, writer, [stored.public_id], date=False, camera=False)
    response = public_share_routes.download_public_share_all(_token(created), _FakeRequest(), db)
    with zipfile.ZipFile(response.path) as archive:
        assert archive.namelist() == ["clip.mp4"]
    assert public_share_routes.get_public_share(_token(created), _FakeRequest(), db).zip_omits_videos is False

    monkeypatch.setattr(public_share_routes, "SHARE_ZIP_VIDEO_BUDGET_BYTES", 10)
    assert public_share_routes.get_public_share(_token(created), _FakeRequest(), db).zip_omits_videos is True
    with pytest.raises(HTTPException) as exc:
        public_share_routes.download_public_share_all(_token(created), _FakeRequest(), db)
    assert exc.value.status_code == 404  # nur ein (zu grosses) Video: nichts fürs ZIP


def test_public_link_never_serves_a_raw_live_clip(db, tmp_path):
    """Eine Datei ohne video_asset (Live-Clip, Kopie) liefert der Link nie aus."""
    tenant = make_tenant(db)
    clip = StoredFile(tenant_id=tenant.id, original_name="c.mov", mime_type="video/quicktime", storage_path="x/c.mov", scan_status="clean")
    db.add(clip)
    db.flush()
    from app.services import share_link_service

    link = share_link_service.create_for_files(db, tenant_id=tenant.id, name="X", file_ids=[clip.public_id], expires_at=None, created_by=None)
    db.commit()
    created = SimpleNamespace(url=f"/share/{link.token}")
    page = public_share_routes.get_public_share(_token(created), _FakeRequest(), db)
    assert page.files == []
    for route in (public_share_routes.view_public_share_file, public_share_routes.download_public_share_file):
        with pytest.raises(HTTPException) as exc:
            route(_token(created), clip.public_id, _FakeRequest(), db)
        assert exc.value.status_code == 404


# ── Live-Clips im media-worker ────────────────────────────────────────────────────────────────


def _hevc_clip() -> bytes:
    return subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=15:duration=1",
         "-c:v", "libx265", "-pix_fmt", "yuv420p", "-tag:v", "hvc1", "-metadata", "make=Apple", "-f", "mov",
         "-movflags", "frag_keyframe+empty_moov", "pipe:1"],
        capture_output=True, check=True,
    ).stdout


def _jpeg() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (48, 36), (20, 120, 200)).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_live_clip_is_stored_raw_and_transcoded_by_the_media_worker(db):
    from app.services.file_service import FileService

    service = FileService()
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    items, errors = asyncio.run(service.save_gallery_uploads(
        db, tenant_id=tenant.id, files=[("IMG_1.JPG", _jpeg())], tags=[], created_by=None, live_clips={"IMG_1.JPG": _hevc_clip()},
    ))
    assert errors == []
    image = db.scalar(select(GalleryImage).where(GalleryImage.tenant_id == tenant.id))
    raw = db.get(StoredFile, image.live_video_stored_file_id)
    job = db.scalar(select(LiveClipJob).where(LiveClipJob.source_stored_file_id == raw.id))
    assert job is not None and job.mode == "transcode"
    # Roh: weder in der Galerie noch über die Inhalts-Route
    assert service.list_tenant_files(db, tenant.id, limit=10)[0].live_video_url is None
    with pytest.raises(HTTPException) as exc:
        files_routes.get_stored_file_content(raw.public_id, db=db, user=writer)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException):
        files_routes.download_stored_file(items[0].id, part="video", db=db, user=writer)

    assert process_live_clips(db) == ["done"]
    db.expire_all()
    image = db.get(GalleryImage, image.id)
    clip = db.get(StoredFile, image.live_video_stored_file_id)
    assert clip.id != raw.id and clip.mime_type == "video/mp4"
    assert db.get(StoredFile, raw.id) is None  # roher Clip gelöscht
    data = get_object_store().get_bytes(MAIN, clip.storage_path)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name:format_tags", "-of", "json", "-"],
                           input=data, capture_output=True, check=True).stdout.decode()
    assert '"h264"' in probe and "Apple" not in probe
    assert service.list_tenant_files(db, tenant.id, limit=10)[0].live_video_url is not None
    assert files_routes.get_stored_file_content(clip.public_id, db=db, user=writer).media_type == "video/mp4"


def test_unreadable_live_clip_leaves_a_plain_photo(db):
    from app.services.file_service import FileService

    service = FileService()
    tenant = make_tenant(db)
    asyncio.run(service.save_gallery_uploads(
        db, tenant_id=tenant.id, files=[("IMG_2.JPG", _jpeg())], tags=[], created_by=None,
        live_clips={"IMG_2.JPG": b"\x00\x00\x00\x14ftypqt  " + b"kein echtes video"},
    ))
    assert process_live_clips(db)[-1] == "dropped"
    db.expire_all()
    image = db.scalar(select(GalleryImage).where(GalleryImage.tenant_id == tenant.id))
    assert image.live_video_stored_file_id is None
    assert db.scalar(select(LiveClipJob).where(LiveClipJob.tenant_id == tenant.id)) is None
    assert db.query(StoredFile).filter_by(tenant_id=tenant.id).count() == 1


def test_legacy_clip_reaches_readers_without_location_only_after_sanitizing(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    source = tmp_path / "legacy.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=red:s=32x32:d=1", "-metadata", "location=+47.3769+008.5417/",
            "-metadata", "make=OldPhone", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source))
    key = f"tenant-{tenant.id}/gallery/{uuid.uuid4().hex}.mp4"
    get_object_store().put_bytes(db, MAIN, key, source.read_bytes())
    photo = StoredFile(tenant_id=tenant.id, original_name="IMG_3.jpg", mime_type="image/jpeg", storage_path=f"tenant-{tenant.id}/gallery/p.jpg", scan_status="clean")
    clip = StoredFile(tenant_id=tenant.id, original_name="IMG_3.mp4", mime_type="video/mp4", storage_path=key, scan_status="clean",
                      file_size_bytes=source.stat().st_size, checksum_sha256=uuid.uuid4().hex)
    db.add_all([photo, clip])
    db.flush()
    image = GalleryImage(tenant_id=tenant.id, stored_file_id=photo.id, live_video_stored_file_id=clip.id)
    db.add(image)
    db.flush()
    live_clip_service.enqueue(db, tenant_id=tenant.id, gallery_image_id=image.id, clip_id=clip.id, mode="sanitize")  # wie Migration 0400
    db.commit()

    assert live_clip_service.clip_servable(db, clip.id, strips_location=False)
    assert not live_clip_service.clip_servable(db, clip.id, strips_location=True)
    assert files_routes.get_stored_file_content(clip.public_id, db=db, user=writer).media_type == "video/mp4"

    assert process_live_clips(db) == ["done"]
    db.expire_all()
    new_clip = db.get(StoredFile, db.get(GalleryImage, image.id).live_video_stored_file_id)
    data = get_object_store().get_bytes(MAIN, new_clip.storage_path)
    assert b"+47.3769" not in data and b"OldPhone" not in data
    assert live_clip_service.clip_servable(db, new_clip.id, strips_location=True)


# ── Datei-Import mit Videos ───────────────────────────────────────────────────────────────────


@pytest.fixture
def _import_env(monkeypatch):
    monkeypatch.setattr(import_jobs.shutil, "disk_usage", lambda _path: SimpleNamespace(total=100 * 1024**3, used=0, free=100 * 1024**3))
    monkeypatch.setattr(import_routes, "enforce_rate_limit", lambda *args, **kwargs: None)


def _zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_zip_import_takes_videos_and_skips_live_photo_clips(db, tmp_path, _import_env):
    from fastapi import UploadFile
    from starlette.datastructures import Headers

    tenant = make_tenant(db)
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code="admin")
    owner = make_current_user(tenant.id, role="admin", user_id=account.id)
    video = h264_mp4(tmp_path / "v.mp4").read_bytes()
    content = _zip({"Lager/VID_1.mp4": video, "Lager/IMG_2.jpg": _jpeg(), "Lager/IMG_2.MOV": video, "Lager/kaputt.mov": b"kein video"})
    job = import_routes.create_import_job(import_routes.ImportJobCreate(source="zip"), db=db, user=owner)
    upload = UploadFile(file=io.BytesIO(content), filename="export.zip", size=len(content), headers=Headers({"content-type": "application/zip"}))
    asyncio.run(import_routes._upload_archive_impl(job_id=job.id, file=upload, db=db, user=owner))
    import_routes.finish_import_listing(job.id, db=db, user=owner)

    rules = [{"id": "date", "match": {"folder": "Lager"}, "action": {"type": "set_date", "date": "2019-07-15"}}]
    preview = import_routes.preview_import_job(
        job.id, import_routes.PreviewRequest(rules=[import_routes.RuleIn.model_validate(r) for r in rules], type_filter="media"), db=db, user=owner,
    )
    assert preview.summary.videos == 2 and preview.summary.images == 1
    assert preview.summary.skipped == {"live_photo_clip": 1}
    import_routes.start_import_job(job.id, db=db, user=owner)
    for _ in range(8):
        import_worker.process_pending(db)

    items = {item.path: item for item in db.scalars(select(ImportItem).where(ImportItem.job_id == job.id))}
    assert items["Lager/VID_1.mp4"].kind == import_paths.KIND_VIDEO
    assert items["Lager/VID_1.mp4"].status == "imported", items["Lager/VID_1.mp4"].result_code
    assert items["Lager/IMG_2.MOV"].result_code == "live_photo_clip"
    assert items["Lager/kaputt.mov"].status == "failed" and items["Lager/kaputt.mov"].result_code == "unsupported_format"
    stored = db.get(StoredFile, items["Lager/VID_1.mp4"].stored_file_id)
    asset = db.scalar(select(VideoAsset).where(VideoAsset.stored_file_id == stored.id))
    assert asset is not None and asset.state == "pending"
    assert stored.estimated_taken_on.isoformat() == "2019-07-15"  # Regel-Datum gilt auch für Videos
    assert list(import_jobs.staging_dir(job.id).glob("zip-*")) == []


def test_import_limits_and_type_filters(db):
    assert import_paths.kind_for_name("a.MOV") == import_paths.KIND_VIDEO
    assert import_paths.listing_code(import_paths.KIND_VIDEO, 1024**3) is None
    assert import_paths.listing_code(import_paths.KIND_VIDEO, 1024**3 + 1) == "video_too_large"
    assert import_jobs._type_filtered("images", import_paths.KIND_VIDEO)  # Bestandsschutz: «images» = nur Fotos
    assert not import_jobs._type_filtered("media", import_paths.KIND_VIDEO)
    assert import_jobs._type_filtered("videos", import_paths.KIND_IMAGE)
    assert import_paths.live_photo_clip_ids([(1, "a/IMG_1.HEIC", "image"), (2, "a/img_1.mov", "video"), (3, "b/IMG_1.mov", "video")]) == {2}
