"""Live Photos 1.12: Foto und Clip gehören über die Apple-Kennung zusammen, nicht nur über den Namen.

Befund: Ein Live Photo spielte im Viewer ein schmaleres Hochformat-Video mit anderem Inhalt ab.
Die Zuordnung lief nur über den Dateinamen (IMG_2239.jpeg ↔ IMG_2239.MOV); ein gleichnamiges
normales Video (zweites iPhone, Nummern-Überlauf IMG_9999 → IMG_0001, zwei Ordner im selben Upload)
wurde als Live-Clip angehängt. Seit 1.12 prüft die Paarung die ContentIdentifier-Kennung aus der
MakerNote des Fotos gegen com.apple.quicktime.content.identifier des Clips.
"""

from __future__ import annotations

import asyncio
import io
import json
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest
from fastapi import UploadFile
from PIL import Image
from starlette.datastructures import Headers

from app.api.routes import files as files_routes
from app.core.config import settings
from app.models.entities import GalleryImage, GalleryUploadJob
from app.services import apple_media, file_service as file_service_module
from app.services.file_service import FileService
from app.services.upload_pipeline import GalleryZipClip, GalleryZipVideo, iter_gallery_zip_entries
from app.services.video_container import clip_content_identifier
from tests.factories import make_current_user, make_tenant
from tests.video_fixtures import needs_ffmpeg, process_live_clips

service = FileService()

ID_A = "3C1B5E7A-0F7B-4D7E-9C3A-6E2A1B7C8D9E"
ID_B = "9A8B7C6D-5E4F-4A3B-8C2D-1E0F9A8B7C6D"


@pytest.fixture(autouse=True)
def _isolated_storage_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(file_service_module.scanner, "scan_bytes", lambda content, host, port=3310: "clean")
    monkeypatch.setattr(settings, "storage_work_root", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "video_cache_root", str(tmp_path / "video-cache"))


# --- Testdaten ----------------------------------------------------------------------------


def _apple_makernote(identifier: str | None, *, extra_tags: int = 1) -> bytes:
    """Apple-MakerNote wie vom iPhone: "Apple iOS\\0", Version 1, "MM", IFD ab Byte 14, Werte
    relativ zum Anfang der MakerNote."""
    entries: list[tuple[int, int, int, bytes]] = []
    for number in range(extra_tags):
        entries.append((0x0001 + number, 9, 1, struct.pack(">i", 14)))  # SLONG inline
    if identifier is not None:
        entries.append((0x0011, 2, len(identifier) + 1, identifier.encode("ascii") + b"\x00"))
    header = b"Apple iOS\x00" + b"\x00\x01" + b"MM"
    ifd_size = 2 + 12 * len(entries) + 4
    data_offset = len(header) + ifd_size
    ifd = struct.pack(">H", len(entries))
    data = b""
    for tag, kind, count, value in entries:
        if len(value) <= 4:
            ifd += struct.pack(">HHI", tag, kind, count) + value.ljust(4, b"\x00")
        else:
            ifd += struct.pack(">HHII", tag, kind, count, data_offset + len(data))
            data += value
    ifd += b"\x00\x00\x00\x00"
    return header + ifd + data


def _photo(identifier: str | None, *, fmt: str = "JPEG", size=(48, 64), color=(200, 40, 40)) -> bytes:
    image = Image.new("RGB", size, color=color)
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    if identifier is not None:
        exif.get_ifd(0x8769)[0x927C] = _apple_makernote(identifier)
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, exif=exif.tobytes())
    return buffer.getvalue()


def _clip(tmp_path: Path, identifier: str | None, *, size: str = "320x240", rotation: int | None = None, name: str = "clip") -> bytes:
    """Kleiner QuickTime-Clip; mit Kennung wie ein Live-Photo-Clip, ohne wie ein normales Video."""
    target = tmp_path / f"{name}.mov"
    args = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=15:duration=1",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if identifier is not None:
        args += ["-movflags", "use_metadata_tags", "-metadata", f"com.apple.quicktime.content.identifier={identifier}"]
    args += ["-f", "mov", str(target)]
    subprocess.run(args, check=True, timeout=120)
    if rotation is not None:
        rotated = tmp_path / f"{name}-rot.mov"
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-display_rotation", str(rotation), "-i", str(target),
                        "-c", "copy", "-movflags", "use_metadata_tags", "-f", "mov", str(rotated)], check=True, timeout=120)
        target = rotated
    return target.read_bytes()


def _upload_file(content: bytes, filename: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(content), filename=filename, headers=Headers({"content-type": "application/octet-stream"}))


def _upload(db, user, files):
    return asyncio.run(files_routes.upload_gallery_images(
        files=files, tags=None, event_id=None, submission_assignment_id=None, submission_element_ref=None,
        cycle_config_id=None, db=db, user=user,
    ))


# --- Kennung lesen ------------------------------------------------------------------------


def test_reads_the_content_identifier_from_the_apple_makernote():
    from app.parser.ops.images import _makernote_content_identifier

    assert apple_media.image_content_identifier(_photo(ID_A)) == ID_A
    assert apple_media.image_content_identifier(_photo(None)) is None
    # Kaputte oder fremde MakerNotes ergeben None statt eines Fehlers
    assert _makernote_content_identifier(b"Apple iOS\x00\x00\x01MM\xff\xff") is None
    assert _makernote_content_identifier(b"Nikon\x00" + b"\x00" * 40) is None
    assert apple_media.image_content_identifier(b"kein bild") is None
    # PNG wird nicht ausgewertet (getexif() würde dort alle Pixel dekodieren)
    png = io.BytesIO()
    Image.new("RGB", (8, 8)).save(png, format="PNG")
    assert apple_media.image_content_identifier(png.getvalue()) is None


def test_heic_keeps_its_identifier_through_the_jpeg_conversion():
    heic = _photo(ID_A, fmt="HEIF")
    assert apple_media.image_content_identifier(heic) == ID_A
    assert apple_media.image_content_identifier(apple_media.convert_heic_to_jpeg(heic)) == ID_A


@needs_ffmpeg
def test_reads_the_content_identifier_of_a_quicktime_clip(tmp_path):
    assert clip_content_identifier(_clip(tmp_path, ID_A, name="a")) == ID_A
    assert clip_content_identifier(_clip(tmp_path, None, name="b")) is None
    assert clip_content_identifier(b"\x00\x00\x00\x14ftypqt  kaputt") is None


# --- Paarung ------------------------------------------------------------------------------


def test_pairing_rejects_a_clip_with_another_or_without_identifier():
    names = ["IMG_2239.jpeg", "IMG_2239.MOV"]
    assert apple_media.pair_live_clips(names, [ID_A, ID_A]) == {0: 1}
    assert apple_media.pair_live_clips(names, [ID_A.lower(), ID_A]) == {0: 1}
    assert apple_media.pair_live_clips(names, [ID_A, ID_B]) == {}
    # Bild mit Kennung, Video ohne: ein normales Video mit gleicher Nummer
    assert apple_media.pair_live_clips(names, [ID_A, None]) == {}
    # Bild ohne Kennung (bearbeiteter Export, Fremdkamera): Name entscheidet wie bisher
    assert apple_media.pair_live_clips(names, [None, ID_B]) == {0: 1}
    assert apple_media.pair_live_clips(names, [None, None]) == {0: 1}


def test_same_named_live_photos_in_one_upload_get_their_own_clips():
    # Zwei Ordner im selben Upload, der Browser schickt nur den Dateinamen
    names = ["IMG_0001.HEIC", "IMG_0001.HEIC", "IMG_0001.MOV", "IMG_0001.MOV"]
    assert apple_media.pair_live_clips(names, [ID_A, ID_B, ID_B, ID_A]) == {0: 3, 1: 2}
    # Ohne Kennung: in Reihenfolge, nicht mehr alle Bilder auf den ersten Clip
    assert apple_media.pair_live_clips(names) == {0: 2, 1: 3}
    # Nur ein Clip passt: das andere Bild bleibt ein Foto
    assert apple_media.pair_live_clips(names[:3], [ID_A, ID_B, ID_B]) == {1: 2}


def test_pair_candidates_are_only_names_that_occur_as_image_and_clip():
    names = ["a.jpg", "a.mov", "b.jpg", "c.mov", "d/a.jpg"]
    assert apple_media.live_pair_candidates(names) == {0, 1}


# --- Upload (Route + Job) -----------------------------------------------------------------


@needs_ffmpeg
def test_upload_does_not_attach_a_same_named_ordinary_video(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")

    queued = _upload(db, writer, [
        _upload_file(_photo(ID_A), "IMG_2239.jpeg"),
        _upload_file(_clip(tmp_path, None, size="180x320"), "IMG_2239.MOV"),
    ])
    service.process_pending_gallery_upload_jobs(db)

    job = db.get(GalleryUploadJob, queued.id)
    assert job.status == "done"
    row = db.query(GalleryImage).filter_by(tenant_id=tenant.id).filter(GalleryImage.live_video_stored_file_id.is_not(None)).first()
    assert row is None
    # Das Video ist eine eigene Datei, keine verlorene: Fortschritt zählt es mit
    assert job.total_files == 2
    assert job.processed_files == job.total_files


@needs_ffmpeg
def test_upload_pairs_same_named_live_photos_by_identifier(db, tmp_path):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    photo_a, photo_b = _photo(ID_A, color=(200, 10, 10)), _photo(ID_B, color=(10, 10, 200))
    clip_a, clip_b = _clip(tmp_path, ID_A, name="a"), _clip(tmp_path, ID_B, name="b")

    queued = _upload(db, writer, [
        _upload_file(photo_a, "IMG_0001.HEIC"), _upload_file(clip_b, "IMG_0001.MOV"),
        _upload_file(photo_b, "IMG_0001.jpg"), _upload_file(clip_a, "IMG_0001.mov"),
    ])
    service.process_pending_gallery_upload_jobs(db)
    job = db.get(GalleryUploadJob, queued.id)
    assert job.status == "done", job.errors

    rows = db.query(GalleryImage).filter_by(tenant_id=tenant.id).all()
    assert len(rows) == 2 and all(row.live_video_stored_file_id is not None for row in rows)
    from app.core.storage import MAIN, get_object_store
    from app.models.entities import StoredFile

    for row in rows:
        photo = db.get(StoredFile, row.stored_file_id)
        clip = db.get(StoredFile, row.live_video_stored_file_id)
        photo_id = apple_media.image_content_identifier(get_object_store().get_bytes(MAIN, photo.storage_path))
        assert clip_content_identifier(get_object_store().get_bytes(MAIN, clip.storage_path)) == photo_id


# --- ZIP ----------------------------------------------------------------------------------


@needs_ffmpeg
def test_zip_treats_a_foreign_same_named_clip_as_its_own_video(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "video_uploads_enabled", True)
    zip_path = tmp_path / "export.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("IMG_1.jpg", _photo(ID_A))
        archive.writestr("IMG_1.MOV", _clip(tmp_path, ID_B, name="b"))
        archive.writestr("IMG_2.jpg", _photo(ID_A))
        archive.writestr("IMG_2.MOV", _clip(tmp_path, ID_A, name="a"))

    items = list(iter_gallery_zip_entries(zip_path))

    assert [type(item) for item in items] == [tuple, GalleryZipVideo, tuple, GalleryZipClip]
    assert items[1].name == "IMG_1.MOV"
    assert items[3].image_name == "IMG_2.jpg"


# --- Darstellung: Drehung beim Umwandeln --------------------------------------------------


def _probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,sample_aspect_ratio:stream_side_data",
         "-of", "json", str(path)],
        capture_output=True, check=True, timeout=60,
    ).stdout
    return json.loads(out)["streams"][0]


@needs_ffmpeg
def test_transcode_applies_the_iphone_rotation_and_keeps_square_pixels(tmp_path):
    # iPhone-Hochformat-Clip: 1920x1440 gespeichert, Display-Matrix 90° (hier verkleinert 4:3)
    source = tmp_path / "input.video"
    source.write_bytes(_clip(tmp_path, ID_A, size="400x300", rotation=90))
    assert _probe(source)["width"] == 400

    subprocess.run(apple_media.live_clip_transcode_args("input.video", "clip.mp4"), cwd=tmp_path, check=True, timeout=120)

    stream = _probe(tmp_path / "clip.mp4")
    assert (stream["width"], stream["height"]) == (300, 400)  # Hochformat wie das Foto
    assert stream.get("sample_aspect_ratio", "1:1") in ("1:1", "0:1")
    # Keine Display-Matrix mehr: der Browser dreht nicht noch einmal
    assert not any("rotation" in side for side in stream.get("side_data_list", []) if side.get("rotation"))


@needs_ffmpeg
def test_media_worker_clip_matches_the_portrait_photo(db, tmp_path):
    """Ganzer Weg: Upload → media-worker → das ausgelieferte MP4 hat das Seitenverhältnis des Fotos."""
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    queued = _upload(db, writer, [
        _upload_file(_photo(ID_A, size=(300, 400)), "IMG_0042.jpeg"),
        _upload_file(_clip(tmp_path, ID_A, size="400x300", rotation=90), "IMG_0042.MOV"),
    ])
    service.process_pending_gallery_upload_jobs(db)
    assert db.get(GalleryUploadJob, queued.id).status == "done"
    assert process_live_clips(db) == ["done"]

    from app.core.storage import MAIN, get_object_store
    from app.models.entities import StoredFile

    row = db.query(GalleryImage).filter_by(tenant_id=tenant.id).one()
    clip = db.get(StoredFile, row.live_video_stored_file_id)
    out = tmp_path / "served.mp4"
    out.write_bytes(get_object_store().get_bytes(MAIN, clip.storage_path))
    stream = _probe(out)
    assert stream["width"] * 4 == stream["height"] * 3
