"""Videos in der Abgabebox (1.10): Endung + Signatur, Grenze je Abgabe (max_video_size_mb, höchstens
1 GiB), Standort immer an Ort und Stelle entfernt (Originalwerte nur mit «GPS mitsenden», nur in der
DB), Übergabe an den media-worker (video_asset über abgabebox_register_video), Staging wird immer
gelöscht. Die Testvideos sind synthetische MP4/MOV-Boxen (kein ffmpeg im Test-Image)."""
from __future__ import annotations

import asyncio
import io
import struct
from contextlib import nullcontext
from pathlib import Path

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile
from starlette.requests import Request

from app.config import settings
from app.routes import public

LOCATION = b"+46.9480+007.4474+540.000/"


def _box(kind: bytes, payload: bytes = b"") -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def _video(*, brand: bytes = b"isom", location: bytes | None = LOCATION, mdat_bytes: int = 256) -> bytes:
    mvhd = _box(b"mvhd", b"\x00\x00\x00\x00" + struct.pack(">IIII", 3_800_000_000, 0, 1000, 2500) + b"\x00" * 80)
    matrix = struct.pack(">9i", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    tkhd = _box(b"tkhd", b"\x00\x00\x00\x03" + b"\x00" * 20 + b"\x00" * 16 + matrix + struct.pack(">II", 320 << 16, 240 << 16))
    hdlr = _box(b"hdlr", b"\x00" * 8 + b"vide" + b"\x00" * 13)
    trak = _box(b"trak", tkhd + _box(b"mdia", hdlr))
    udta = _box(b"udta", _box(b"\xa9xyz", struct.pack(">HH", len(location), 0x15C7) + location)) if location else b""
    ftyp = _box(b"ftyp", brand + b"\x00\x00\x02\x00" + brand + b"mp41")
    return ftyp + _box(b"moov", mvhd + trak + udta) + _box(b"mdat", b"\x11" * mdat_bytes)


def _setup(monkeypatch, *, allowed=("mp4", "mov", "m4v"), max_video_mb=1024, saved=None, scans=None):
    saved = saved if saved is not None else []
    monkeypatch.setattr(settings, "video_uploads_enabled", True)
    monkeypatch.setattr(public, "_get_tenant_or_404", lambda *a: {"id": 1, "link_id": 1})
    monkeypatch.setattr(public, "_get_assignment_or_404", lambda *a: {
        "id": 1, "title": "Videos", "max_files_per_element": None, "allowed_file_types": list(allowed),
        "max_file_size_mb": 20, "max_video_size_mb": max_video_mb})
    monkeypatch.setattr(public.element_resolver, "resolve_single_element", lambda *a: {"event_id": 1, "list_entry_id": None, "label": "Lager"})
    monkeypatch.setattr(public, "verify_captcha_session_token", lambda *a, **k: True)
    monkeypatch.setattr(public.repository, "insert_upload_log", lambda *a, **k: None)
    monkeypatch.setattr(public.repository, "insert_file_logs", lambda *a, **k: None)
    monkeypatch.setattr(public.repository, "list_checksums_for_element", lambda *a, **k: set())
    monkeypatch.setattr(public, "tenant_upload_lock", lambda *a: nullcontext())
    monkeypatch.setattr(public, "tenant_storage_bytes", lambda *a: 0)
    monkeypatch.setattr(public.repository, "get_tenant_storage_quota_bytes", lambda *a, **k: None)
    monkeypatch.setattr(public.repository, "get_tenant_storage_usage_bytes", lambda *a, **k: 0)
    monkeypatch.setattr(public.repository, "list_assignment_image_hashes", lambda *a, **k: [])
    monkeypatch.setattr(public.repository, "count_files_by_element", lambda *a, **k: {})
    monkeypatch.setattr(public.repository, "latest_status_by_element", lambda *a, **k: {})

    def save(db, path, **kwargs):
        saved.append(("bytes", Path(path).read_bytes(), kwargs))
        return "quarantine/tenant-1/assignment-1/x.mp4", kwargs.get("sha256")

    monkeypatch.setattr(public, "save_to_quarantine", save)
    monkeypatch.setattr(public, "move_from_quarantine", lambda *a: "tenant-1/assignment-1/x.mp4")
    monkeypatch.setattr(public.repository, "insert_full_upload", lambda *a, **k: saved.append(("files", k["files"])) or 7)

    async def scan(paths):
        if scans is not None:
            scans.append([Path(path).stat().st_size for path in paths])
        return ["clean"] * len(paths)

    monkeypatch.setattr(public, "_scan_files", scan)
    return saved


def _upload(files: list[tuple[str, bytes]], *, include_gps: bool = True):
    return asyncio.run(public.upload(
        Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1)}),
        "token", "videos", "event-1", captcha_session_token="token", include_gps=include_gps, db=object(),
        files=[UploadFile(io.BytesIO(data), filename=name, size=len(data)) for name, data in files]))


def _stored(saved):
    content = next(item[1] for item in saved if item[0] == "bytes")
    files = next(item[1] for item in saved if item[0] == "files")
    return content, files


def test_video_is_stored_without_location_and_handed_to_the_media_worker(monkeypatch):
    saved = _setup(monkeypatch)
    original = _video()

    assert _upload([("IMG_0001.MOV", original)], include_gps=True).ok

    content, [row] = _stored(saved)
    assert LOCATION not in content and len(content) == len(original)  # gleiche Länge, an Ort und Stelle
    assert content.endswith(b"\x11" * 256)  # Mediendaten unverändert
    assert row["mime_type"] == "video/mp4"  # aus der Signatur (ftyp isom), nicht aus der Endung .MOV
    assert row["original_name"].endswith(".mov")
    assert row["file_size_bytes"] == len(original) and row["scan_status"] == "clean"
    video = row["video"]
    assert video["duration_ms"] == 2500 and (video["width"], video["height"]) == (320, 240)
    [region] = video["meta_regions"]["location"]
    assert "original" in region  # «GPS mitsenden»: Originalwerte nur für Standortberechtigte (DB)
    assert "location_withheld" not in video["meta_regions"]
    assert row["image_metadata"]["gps_latitude"] == pytest.approx(46.948)
    assert row["image_metadata"]["exif_taken_source"] == "server"


def test_video_without_gps_keeps_no_location_at_all(monkeypatch):
    saved = _setup(monkeypatch)

    assert _upload([("clip.mp4", _video())], include_gps=False).ok

    content, [row] = _stored(saved)
    assert LOCATION not in content
    [region] = row["video"]["meta_regions"]["location"]
    assert "original" not in region
    assert row["video"]["meta_regions"]["location_withheld"] is True
    assert not any(key.startswith("gps_") for key in row["image_metadata"])


def test_quicktime_signature_gives_quicktime_mime(monkeypatch):
    saved = _setup(monkeypatch)
    assert _upload([("clip.mov", _video(brand=b"qt  ", location=None))]).ok
    _content, [row] = _stored(saved)
    assert row["mime_type"] == "video/quicktime" and "location" not in row["video"]["meta_regions"]


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("fake.mp4", b"%PDF-1.7\nkein Video\n", "content_mismatch"),
        ("kaputt.mp4", struct.pack(">I", 20) + b"ftypisom\x00\x00\x02\x00isom" + b"\x00" * 64, "video_unreadable"),
    ],
)
def test_videos_need_a_readable_video_signature(monkeypatch, name, data, code):
    saved = _setup(monkeypatch)
    with pytest.raises(HTTPException) as caught:
        _upload([(name, data)])
    assert caught.value.status_code == 400 and caught.value.code == code
    assert saved == []


def test_video_limit_of_the_assignment_applies(monkeypatch):
    saved = _setup(monkeypatch, max_video_mb=1)
    with pytest.raises(HTTPException) as caught:
        _upload([("gross.mp4", _video(mdat_bytes=1024 * 1024 + 1))])
    assert caught.value.code == "file_too_large" and caught.value.params == {"maxMb": 1}
    assert saved == []


def test_video_extension_must_be_allowed(monkeypatch):
    _setup(monkeypatch, allowed=("pdf",))
    with pytest.raises(HTTPException) as caught:
        _upload([("clip.mp4", _video())])
    assert caught.value.code == "file_type_not_allowed"


def test_existing_assignment_without_video_switch_rejects_videos_even_for_all_types(monkeypatch):
    saved = _setup(monkeypatch, allowed=(), max_video_mb=None)
    with pytest.raises(HTTPException) as caught:
        _upload([("clip.mp4", _video())])
    assert caught.value.code == "videos_disabled"
    assert saved == []


def test_operator_switch_turns_videos_off(monkeypatch):
    saved = _setup(monkeypatch)
    monkeypatch.setattr(settings, "video_uploads_enabled", False)
    with pytest.raises(HTTPException) as caught:
        _upload([("clip.mp4", _video())])
    assert caught.value.code == "videos_disabled"
    assert saved == []


def test_staging_is_removed_after_success_and_after_rejection(monkeypatch, tmp_path):
    monkeypatch.setattr(public.tempfile, "gettempdir", lambda: str(tmp_path))
    _setup(monkeypatch)
    assert _upload([("clip.mp4", _video())]).ok
    with pytest.raises(HTTPException):
        _upload([("fake.mp4", b"%PDF-1.7\n")])
    assert list((tmp_path / "abgabebox-staging").iterdir()) == []


def test_scan_runs_from_the_staged_file(monkeypatch):
    scans: list = []
    _setup(monkeypatch, scans=scans)
    data = _video()
    assert _upload([("clip.mp4", data), ("doc.mp4", _video(location=None))]).ok
    assert scans == [[len(data), len(_video(location=None))]]


def test_video_limit_helper_caps_at_one_gib_and_follows_the_switch(monkeypatch):
    monkeypatch.setattr(settings, "video_uploads_enabled", True)
    assert public._video_limit_mb({"max_video_size_mb": 5000, "max_file_size_mb": 20}) == 1024
    assert public._video_limit_mb({"max_video_size_mb": 300, "max_file_size_mb": 20}) == 300
    # Bestand vor 1.10 (NULL) bzw. Spalte fehlt: keine Videos, bis ein Admin sie einschaltet
    assert public._video_limit_mb({"max_video_size_mb": None, "max_file_size_mb": 20}) == 0
    assert public._video_limit_mb({"max_file_size_mb": 20}) == 0
    monkeypatch.setattr(settings, "video_uploads_enabled", False)
    assert public._video_limit_mb({"max_video_size_mb": 300, "max_file_size_mb": 20}) == 0


def test_assignment_detail_reports_the_video_limit(monkeypatch):
    monkeypatch.setattr(settings, "video_uploads_enabled", True)
    monkeypatch.setattr(public, "_get_tenant_or_404", lambda *a: {"id": 1})
    monkeypatch.setattr(public, "_get_assignment_or_404", lambda *a: {
        "public_slug": "v", "title": "V", "description": None, "allowed_file_types": [], "max_files_per_element": None,
        "max_file_size_mb": 20, "max_video_size_mb": 500})
    monkeypatch.setattr(public.repository, "get_privacy_notice", lambda db: {})
    assert public.get_assignment("token", "v", db=object()).max_video_size_mb == 500


def test_register_video_passes_json_regions():
    calls = []

    class Db:
        def execute(self, statement, params):
            calls.append((str(statement), params))

    from app import repository

    repository.register_video(Db(), stored_file_id=9, video={
        "duration_ms": 1, "rotation": 90, "width": 2, "height": 3, "has_telemetry": False, "meta_regions": {"location_withheld": True}})
    [(sql, params)] = calls
    assert "abgabebox_register_video" in sql and params["meta_regions"] == '{"location_withheld": true}'
    assert params["stored_file_id"] == 9 and params["rotation"] == 90
