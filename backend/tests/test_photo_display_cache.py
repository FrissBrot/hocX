"""Ansichtsstufe der Galerie (1.12, services/photo_display_cache.py, GET /stored-files/{id}/display):
Rechte wie /content, keine Metadaten (auch kein GPS für Personen ohne Standortrecht), nie grösser als
das Original, LRU-Obergrenze, Single-Flight bei paralleler Erzeugung und Aufräumen beim Löschen."""

from __future__ import annotations

import io
import os
import threading
import time
import uuid

import pytest
from fastapi import HTTPException
from PIL import Image

from app.api.routes import files as files_routes
from app.core.config import settings
from app.core.storage import MAIN
from app.models.entities import StoredFile
from app.schemas.files import FileTrashAction
from app.services import photo_display_cache as cache
from app.services.file_eraser import FileEraser
from app.services.file_service import FileService
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.image_fixtures import jpeg
from tests.test_album_share_location import LATITUDE, LONGITUDE, _add, _photo, _shared_album
from tests.test_share_link_routes import _make_file

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


@pytest.fixture(autouse=True)
def _isolated_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "photo_display_cache_root", str(tmp_path / "photo-display"))
    monkeypatch.setattr(cache, "_last_prune", 0.0)
    monkeypatch.setattr(cache, "_written_since_prune", 0)


def _user(db, tenant_id: int, role: str = "writer"):
    account = make_app_user(db, email=f"display-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant_id, role_code=role)
    return make_current_user(tenant_id, role=role, user_id=account.id)


def _big_jpeg(size=(4000, 3000), **exif) -> bytes:
    from tests.image_fixtures import build_exif

    image = Image.new("RGB", size, (120, 80, 40))
    for x in range(0, size[0], 200):  # etwas Struktur, damit die Datei realistisch komprimiert
        image.paste((x % 255, 30, 200), (x, 0, x + 50, size[1]))
    buffer = io.BytesIO()
    exif_data = build_exif(**exif)
    image.save(buffer, format="JPEG", quality=92, exif=exif_data.tobytes() if len(exif_data) else b"")
    return buffer.getvalue()


def _decode(content: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(content))
    image.load()
    return image


def _assert_no_metadata(content: bytes) -> None:
    image = _decode(content)
    assert len(image.getexif()) == 0
    assert not image.info.get("exif")
    assert not image.info.get("xmp")
    assert not image.info.get("icc_profile")
    assert b"Exif\x00\x00" not in content
    assert b"GPS" not in content


# ── Erzeugung ─────────────────────────────────────────────────────────────────────────────


def test_render_downscales_applies_orientation_and_drops_all_metadata():
    original = _big_jpeg(latitude=LATITUDE, longitude=LONGITUDE, orientation=6, make="Kamera", model="X1")
    content = cache.render_display(original, 1280)
    assert content is not None
    image = _decode(content)
    assert image.format == cache.DISPLAY_FORMAT
    # Orientierung 6 = 90° gedreht: aus 4000x3000 wird hochkant, Breite höchstens 1280
    assert image.size[0] == 1280 and image.size[1] > image.size[0]
    _assert_no_metadata(content)
    assert len(content) < len(original) / 3


def test_render_never_upscales_small_images():
    small = jpeg(size=(800, 600), latitude=LATITUDE, longitude=LONGITUDE)
    content = cache.render_display(small, 2048)
    assert _decode(content).size == (800, 600)
    _assert_no_metadata(content)


def test_render_keeps_png_transparency_and_returns_none_for_garbage():
    buffer = io.BytesIO()
    Image.new("RGBA", (3000, 1000), (0, 0, 0, 0)).save(buffer, format="PNG")
    content = cache.render_display(buffer.getvalue(), 1280)
    assert _decode(content).size == (1280, 427)
    assert cache.render_display(b"\xff\xd8\xff kein Bild", 1280) is None
    with pytest.raises(ValueError):
        cache.render_display(buffer.getvalue(), 999)


# ── Route: Rechte, Header, Standort ─────────────────────────────────────────────────────────


def test_owner_gets_cacheable_display_and_foreign_tenant_gets_404(db):
    tenant, other = make_tenant(db), make_tenant(db)
    photo = _make_file(db, tenant.id, "gross.jpg", content=_big_jpeg(latitude=LATITUDE, longitude=LONGITUDE), mime_type="image/jpeg")
    photo.scan_status = "clean"
    db.flush()

    response = files_routes.get_stored_file_display(photo.public_id, w=2048, db=db, user=_user(db, tenant.id))
    assert response.status_code == 200
    assert response.media_type == cache.DISPLAY_MEDIA_TYPE
    # R-17 (1.15): Browser darf behalten, muss aber je Abruf nachfragen (ETag, 304 nach der Rechteprüfung)
    assert response.headers["cache-control"] == "private, no-cache" and response.headers["etag"]
    assert _decode(response.body).size[0] == 2048
    _assert_no_metadata(response.body)
    assert len(list((cache.cache_root()).glob("*.webp")) + list(cache.cache_root().glob("*.jpg"))) == 1

    with pytest.raises(HTTPException) as foreign:
        files_routes.get_stored_file_display(photo.public_id, w=1280, db=db, user=_user(db, other.id))
    assert foreign.value.status_code == 404
    with pytest.raises(HTTPException) as unknown:
        files_routes.get_stored_file_display(uuid.uuid4(), w=1280, db=db, user=_user(db, tenant.id))
    assert unknown.value.status_code == 404
    with pytest.raises(HTTPException) as bad_width:
        files_routes.get_stored_file_display(photo.public_id, w=999, db=db, user=_user(db, tenant.id))
    assert bad_width.value.status_code == 422


def test_scan_status_and_non_images_are_refused_like_content(db):
    tenant = make_tenant(db)
    user = _user(db, tenant.id)
    pending = _make_file(db, tenant.id, "pending.jpg", content=jpeg(size=(64, 48)), mime_type="image/jpeg")
    pending.scan_status = "pending"
    infected = _make_file(db, tenant.id, "infected.jpg", content=jpeg(size=(64, 48)), mime_type="image/jpeg")
    infected.scan_status = "infected"
    video = _make_file(db, tenant.id, "clip.mp4", content=b"\x00\x00\x00\x18ftypmp42", mime_type="video/mp4")
    db.flush()
    for stored, status in ((pending, 425), (infected, 403), (video, 404)):
        with pytest.raises(HTTPException) as exc:
            files_routes.get_stored_file_display(stored.public_id, w=1280, db=db, user=user)
        assert exc.value.status_code == status


def test_partner_without_location_gets_the_same_display_without_gps(db):
    owner, _partner, album, owner_user, partner_user = _shared_album(db, share_location=False)
    photo = _photo(db, owner.id, _big_jpeg(latitude=LATITUDE, longitude=LONGITUDE))
    _add(db, album, photo)
    assert files_routes._strips_location(db, partner_user, photo)

    partner = files_routes.get_stored_file_display(photo.public_id, w=1280, db=db, user=partner_user)
    _assert_no_metadata(partner.body)
    assert "no-store" not in partner.headers["cache-control"]
    owner_response = files_routes.get_stored_file_display(photo.public_id, w=1280, db=db, user=owner_user)
    assert owner_response.body == partner.body  # eine Fassung für alle


def test_reader_without_location_right_gets_no_gps_bytes(db):
    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "leser.jpg", content=_big_jpeg(latitude=LATITUDE, longitude=LONGITUDE), mime_type="image/jpeg")
    photo.scan_status = "clean"
    db.flush()
    from app.core.permissions import P

    # Nur Leserechte auf Fotos, kein files.manage/meetings.edit: kein Standortrecht
    reader = make_current_user(tenant.id, role="reader", user_id=999, permissions=frozenset({P.MEETINGS_READ, P.PHOTOS_READ}))
    assert files_routes._strips_location(db, reader, photo)
    response = files_routes.get_stored_file_display(photo.public_id, w=1280, db=db, user=reader)
    _assert_no_metadata(response.body)


def test_trashed_photo_is_404(db):
    from tests.test_file_trash import _trash

    tenant = make_tenant(db)
    user = _user(db, tenant.id)
    photo = _make_file(db, tenant.id, "weg.jpg", content=jpeg(size=(64, 48)), mime_type="image/jpeg")
    photo.scan_status = "clean"
    db.flush()
    photo_id = photo.public_id
    files_routes.get_stored_file_display(photo_id, w=1280, db=db, user=user)
    _trash(db, user, photo)
    with pytest.raises(HTTPException) as exc:
        files_routes.get_stored_file_display(photo_id, w=1280, db=db, user=user)
    assert exc.value.status_code == 404


# ── Cache: LRU, Single-Flight, Löschen ──────────────────────────────────────────────────────


def _fake_entry(stored_file_id: int, age_seconds: float, size: int = 1000) -> os.PathLike:
    root = cache.cache_root()
    root.mkdir(parents=True, exist_ok=True)
    path = root / cache.entry_name(stored_file_id, f"key-{stored_file_id}", 1280)
    path.write_bytes(b"x" * size)
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))
    return path


def test_prune_removes_least_recently_used_entries_down_to_90_percent():
    paths = [_fake_entry(index, age_seconds=1000 - index) for index in range(10)]  # 0 = ältester
    stale_tmp = cache.cache_root() / ".alt.webp.123.tmp"
    stale_tmp.write_bytes(b"x")
    os.utime(stale_tmp, (time.time() - 7200, time.time() - 7200))

    result = cache.prune(limit_bytes=5000)

    assert result.removed == 6 and result.bytes == 4000  # 90 % von 5000 = 4500 → 4 bleiben
    assert [path.exists() for path in paths] == [False] * 6 + [True] * 4
    assert not stale_tmp.exists()
    assert cache.cache_usage().bytes == 4000


def test_reading_an_entry_refreshes_its_lru_position():
    old = _fake_entry(1, age_seconds=5000)
    newer = _fake_entry(2, age_seconds=100)
    source = cache.DisplaySource(stored_file_id=1, storage_path="key-1", namespace=MAIN)
    assert cache.get_or_create(source, 1280) == b"x" * 1000
    cache.prune(limit_bytes=1500)
    assert old.exists() and not newer.exists()


def test_opportunistic_prune_keeps_the_limit_after_writes(db, monkeypatch):
    monkeypatch.setattr(settings, "photo_display_cache_max_mb", 64)
    for index in range(3):
        _fake_entry(100 + index, age_seconds=10_000, size=30 * 1024 * 1024)
    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "neu.jpg", content=jpeg(size=(64, 48)), mime_type="image/jpeg")
    photo.scan_status = "clean"
    db.flush()
    files_routes.get_stored_file_display(photo.public_id, w=1280, db=db, user=_user(db, tenant.id))
    assert cache.cache_usage().bytes <= 64 * 1024 * 1024


def test_parallel_requests_for_the_same_photo_generate_it_once(db, monkeypatch):
    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "parallel.jpg", content=_big_jpeg(size=(1600, 1200)), mime_type="image/jpeg")
    source = cache.DisplaySource(stored_file_id=photo.id, storage_path=photo.storage_path, namespace=MAIN)
    db.commit()
    calls = []
    real_render = cache.render_display

    def slow_render(content, width, **kwargs):
        calls.append(width)
        time.sleep(0.3)
        return real_render(content, width, **kwargs)

    monkeypatch.setattr(cache, "render_display", slow_render)
    results: list[bytes | None] = []
    threads = [threading.Thread(target=lambda: results.append(cache.get_or_create(source, 1280))) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert calls == [1280]
    assert len(results) == 4 and len(set(results)) == 1 and results[0]
    leftovers = [path.name for path in cache.cache_root().glob(".*") if path.name != ".prune.lock"]
    assert leftovers == []


def test_final_deletion_removes_display_entries(db):
    tenant = make_tenant(db)
    user = _user(db, tenant.id)
    photo = _make_file(db, tenant.id, "loeschen.jpg", content=jpeg(size=(64, 48)), mime_type="image/jpeg")
    photo.scan_status = "clean"
    db.flush()
    files_routes.get_stored_file_display(photo.public_id, w=1280, db=db, user=user)
    files_routes.get_stored_file_display(photo.public_id, w=2048, db=db, user=user)
    # Verweis lösen wie erasure_journal.erase_gallery_file, dann endgültig löschen
    from sqlalchemy import delete

    from app.models.entities import GalleryImage

    db.execute(delete(GalleryImage).where(GalleryImage.stored_file_id == photo.id))
    assert cache.cache_usage().files == 2

    stored = db.get(StoredFile, photo.id)
    eraser = FileEraser(FileService())
    assert eraser.erase(db, stored)
    db.commit()
    eraser.after_commit(db)
    assert cache.cache_usage().files == 0


def test_purge_from_trash_removes_display_entries(db):
    from tests.test_file_trash import _trash

    tenant = make_tenant(db)
    user = _user(db, tenant.id)
    photo = _make_file(db, tenant.id, "papierkorb.jpg", content=jpeg(size=(64, 48)), mime_type="image/jpeg")
    photo.scan_status = "clean"
    db.flush()
    photo_id = photo.public_id
    files_routes.get_stored_file_display(photo_id, w=1280, db=db, user=user)
    _trash(db, user, photo)
    assert cache.cache_usage().files == 1  # im Papierkorb noch wiederherstellbar
    files_routes.purge_from_trash(FileTrashAction(file_ids=[photo_id]), db, user)
    assert cache.cache_usage().files == 0


def test_cleanup_job_removes_entries_of_deleted_or_replaced_files(db):
    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "job.jpg", content=jpeg(size=(64, 48)), mime_type="image/jpeg")
    photo.scan_status = "clean"
    db.flush()
    files_routes.get_stored_file_display(photo.public_id, w=1280, db=db, user=_user(db, tenant.id))
    gone = _fake_entry(2_000_000_000, age_seconds=10)  # keine solche Datei
    replaced = cache.cache_root() / cache.entry_name(photo.id, "alter-schluessel", 2048)
    replaced.write_bytes(b"y")

    summary = cache.cleanup(db)

    assert summary["orphaned"] == 2
    assert not gone.exists() and not replaced.exists()
    assert cache.cache_usage().files == 1


def test_cleanup_job_is_registered_with_its_lock_id():
    from app.core.background_loops import BACKGROUND_LOCK_IDS
    from app.core.job_registry import JOBS_BY_NAME
    from app.core.loops import BACKEND_LOOPS, photo_display_cache_cleanup_loop

    assert BACKGROUND_LOCK_IDS["photo_display_cache_cleanup"] == 202600610
    assert JOBS_BY_NAME["photo_display_cache_cleanup"].service == "backend"
    assert photo_display_cache_cleanup_loop in BACKEND_LOOPS


def test_health_check_reports_cache_usage(monkeypatch):
    from app.services import system_health_service

    _fake_entry(1, age_seconds=1, size=3 * 1024 * 1024)
    check = system_health_service._check_photo_display_cache()
    assert check.key == "photo_display_cache" and check.status == "ok"
    assert check.params == {"usedMb": 3, "maxMb": settings.photo_display_cache_max_mb, "files": 1}
    monkeypatch.setattr(settings, "photo_display_cache_max_mb", 2)
    assert system_health_service._check_photo_display_cache().status == "warning"


def test_tiff_orientation_is_applied_like_jpeg():
    from tests.image_fixtures import build_exif

    buffer = io.BytesIO()
    Image.new("RGB", (3000, 2000), (10, 200, 30)).save(buffer, format="TIFF", exif=build_exif(orientation=6, latitude=LATITUDE, longitude=LONGITUDE).tobytes())
    content = cache.render_display(buffer.getvalue(), 1280)
    assert _decode(content).size == (1280, 1920)
    _assert_no_metadata(content)


def test_admission_limits_waiting_requests(monkeypatch):
    monkeypatch.setattr(cache, "_in_flight", cache.GENERATION_CONCURRENCY + cache.MAX_WAITING)
    source = cache.DisplaySource(stored_file_id=7, storage_path="nicht-im-cache", namespace=MAIN)
    with pytest.raises(cache.DisplayBusy):
        cache.get_or_create(source, 1280)


def test_undecodable_images_are_negatively_cached_for_an_hour(db, monkeypatch):
    tenant = make_tenant(db)
    broken = _make_file(db, tenant.id, "kaputt.jpg", content=b"\xff\xd8\xff kein Bild", mime_type="image/jpeg")
    source = cache.DisplaySource(stored_file_id=broken.id, storage_path=broken.storage_path, namespace=MAIN)
    db.commit()
    loads = []
    real_load = cache._load_original
    monkeypatch.setattr(cache, "_load_original", lambda src: loads.append(src) or real_load(src))

    assert cache.get_or_create(source, 1280) is None
    assert cache.get_or_create(source, 1280) is None
    assert len(loads) == 1  # zweiter Abruf lädt das Original nicht erneut
    marker = cache._bad_marker(cache.entry_path(broken.id, broken.storage_path, 1280))
    assert marker.exists()
    old = time.time() - cache.NEGATIVE_CACHE_SECONDS - 5
    os.utime(marker, (old, old))
    assert cache.get_or_create(source, 1280) is None
    assert len(loads) == 2  # nach Ablauf erneut versucht
    cache.prune(limit_bytes=10**9)
    os.utime(marker, (old, old))
    cache.prune(limit_bytes=10**9)
    assert not marker.exists()  # Aufräumer entfernt alte Marker


def test_non_jpeg_above_the_display_pixel_limit_is_refused_but_jpeg_is_not(monkeypatch):
    from app.parser.ops import images as parser_images  # Grenze gilt im Parser-Dienst (C-06)

    monkeypatch.setattr(parser_images, "NON_JPEG_PIXEL_LIMIT", 1_000_000)
    buffer = io.BytesIO()
    Image.new("RGB", (1500, 1000), (1, 2, 3)).save(buffer, format="PNG")
    assert cache.render_display(buffer.getvalue(), 1280) is None
    assert cache.render_display(jpeg(size=(1500, 1000)), 1280) is not None
