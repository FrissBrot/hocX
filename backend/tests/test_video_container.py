"""Box-Parser für MP4/MOV (services/video_container.py): Metadaten, Standort-Bereiche, Entfernen und
Wiedereinsetzen des Standorts, Grenzen und kaputte Dateien. DB-frei; Fixtures per ffmpeg."""

from __future__ import annotations

import hashlib
import random
import struct
import subprocess
from pathlib import Path

import pytest

from app.services import video_container as vc
from tests.video_fixtures import (
    LOCATION,
    apple_keys_mov,
    h264_mov_with_location,
    h264_mp4,
    hevc_mov,
    needs_ffmpeg,
    rotated_mp4,
    with_subtitle_track,
)


def _box(kind: bytes, payload: bytes = b"") -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


# ── Erkennen ──────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (_box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2"), "video/mp4"),
        (_box(b"ftyp", b"mp42\x00\x00\x00\x00mp42"), "video/mp4"),
        (_box(b"ftyp", b"qt  \x00\x00\x02\x00qt  "), "video/quicktime"),
        (_box(b"ftyp", b"heic\x00\x00\x00\x00mif1heic"), None),  # HEIC-Bild ist kein Video
        (_box(b"wide") + _box(b"mdat", b"x" * 8), "video/quicktime"),  # altes QuickTime ohne ftyp
        (b"\xff\xd8\xff\xe0" + b"\x00" * 20, None),
        (b"PK\x03\x04" + b"\x00" * 20, None),
        (b"", None),
    ],
)
def test_sniff_video_mime(head, expected):
    assert vc.sniff_video_mime(head) == expected


# ── Metadaten echter Dateien ────────────────────────────────────────────────────────────────


@needs_ffmpeg
def test_h264_mp4_basics(tmp_path):
    info = vc.parse_video_file(h264_mp4(tmp_path / "a.mp4", seconds=2))
    assert info.mime_type == "video/mp4"
    assert 1900 <= (info.duration_ms or 0) <= 2100
    assert (info.width, info.height, info.rotation) == (320, 240, 0)
    assert info.location_regions == []
    assert info.has_telemetry is False


@needs_ffmpeg
def test_quicktime_location_is_found_and_stripped_in_place(tmp_path):
    path = h264_mov_with_location(tmp_path / "loc.mov")
    info = vc.parse_video_file(path)
    assert info.mime_type == "video/quicktime"
    assert info.latitude == pytest.approx(46.948)
    assert info.longitude == pytest.approx(7.4474)
    assert info.camera_make == "TestCam"
    assert info.location_regions, "Standortbereich muss erfasst sein"
    before = path.read_bytes()
    assert LOCATION.encode() in before

    vc.strip_location_in_place(path, info.location_regions)
    after = path.read_bytes()
    assert len(after) == len(before)
    assert LOCATION.encode() not in after
    # Nur die erfassten Bytes ändern sich; alles andere (mdat!) bleibt bitgleich
    mask = bytearray(before)
    for region in info.location_regions:
        assert after[region.offset:region.offset + region.length] == b" " * region.length
        mask[region.offset:region.offset + region.length] = b" " * region.length
    assert hashlib.sha256(after).digest() == hashlib.sha256(bytes(mask)).digest()
    again = vc.parse_video_file(path)
    assert again.latitude is None
    # Datei bleibt abspielbar/lesbar
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_format", str(path)], capture_output=True, timeout=30)
    assert probe.returncode == 0


@needs_ffmpeg
def test_apple_keys_date_offset_camera_and_location(tmp_path):
    path = apple_keys_mov(tmp_path / "iphone.mov")
    info = vc.parse_video_file(path)
    assert info.taken_at is not None
    assert info.taken_at.isoformat() == "2026-07-14T15:30:00"
    assert info.taken_offset == "+02:00"
    assert info.camera_make == "Apple"
    assert info.camera_model == "iPhone 15"
    assert info.latitude == pytest.approx(46.948)
    assert any(region.original.startswith(b"+46.9480") for region in info.location_regions)


@needs_ffmpeg
def test_location_restore_patches_give_back_original_bytes(tmp_path):
    path = apple_keys_mov(tmp_path / "iphone.mov")
    original = path.read_bytes()
    info = vc.parse_video_file(path)
    stored = [region.as_json(keep_original=True) for region in info.location_regions]
    vc.strip_location_in_place(path, info.location_regions)
    stripped = path.read_bytes()
    patches = vc.regions_from_json(stored)
    assert patches
    for chunk_size in (1, 7, 4096, len(stripped)):
        chunks = [stripped[i:i + chunk_size] for i in range(0, len(stripped), chunk_size)]
        assert b"".join(vc.patch_chunks(iter(chunks), 0, patches)) == original
    # Range mitten in einen Bereich hinein
    offset = patches[0][0] + 3
    tail = stripped[offset:offset + 50]
    assert b"".join(vc.patch_chunks(iter([tail]), offset, patches)) == original[offset:offset + 50]
    # Ohne gespeichertes Original (include_gps aus) gibt es nichts einzusetzen
    assert vc.regions_from_json([region.as_json(keep_original=False) for region in info.location_regions]) == []


@needs_ffmpeg
def test_strip_refuses_changed_region(tmp_path):
    path = h264_mov_with_location(tmp_path / "loc.mov")
    info = vc.parse_video_file(path)
    region = info.location_regions[0]
    wrong = vc.Region(offset=region.offset, length=region.length, original=b"X" * region.length)
    with pytest.raises(vc.ContainerError):
        vc.strip_location_in_place(path, [wrong])
    assert LOCATION.encode() in path.read_bytes()


@needs_ffmpeg
def test_rotation_swaps_dimensions(tmp_path):
    source = h264_mp4(tmp_path / "a.mp4")
    info = vc.parse_video_file(rotated_mp4(tmp_path / "r.mp4", source, 90))
    assert info.rotation in (90, 270)
    assert (info.width, info.height) == (240, 320)


@needs_ffmpeg
def test_subtitle_track_counts_as_telemetry(tmp_path):
    info = vc.parse_video_file(with_subtitle_track(tmp_path / "dji.mp4", tmp_path))
    assert info.has_telemetry is True


@needs_ffmpeg
def test_hevc_mov_is_parsed(tmp_path):
    info = vc.parse_video_file(hevc_mov(tmp_path / "h.mov"))
    assert info.mime_type == "video/quicktime"
    assert (info.width, info.height) == (320, 240)


def test_iso6709_and_dates():
    assert vc._parse_iso6709("+46.9480+007.4474+540.000/") == (46.948, 7.4474, 540.0)
    assert vc._parse_iso6709("+00.0000+000.0000/") is None  # «Null Island» ist kein Standort
    assert vc._parse_iso6709("    ") is None
    local, offset = vc._parse_local_datetime("2026-07-14T15:30:00Z")
    assert (local.isoformat(), offset) == ("2026-07-14T17:30:00", "+02:00")  # UTC → Zürich (Sommerzeit)
    assert vc._parse_local_datetime("2026-01-05 08:00:00+0100")[1] == "+01:00"
    assert vc._parse_local_datetime("kein Datum") is None


# ── Kaputte und bösartige Dateien ───────────────────────────────────────────────────────────


def _write(tmp_path: Path, data: bytes, name: str = "x.mp4") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_rejects_missing_moov_and_bad_sizes(tmp_path):
    ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isom")
    with pytest.raises(vc.ContainerError):
        vc.parse_video_file(_write(tmp_path, ftyp + _box(b"mdat", b"\x00" * 32)))
    # Box grösser als die Datei
    with pytest.raises(vc.ContainerError):
        vc.parse_video_file(_write(tmp_path, ftyp + struct.pack(">I", 10_000) + b"moov" + b"\x00" * 16))
    # Grösse < Kopf
    with pytest.raises(vc.ContainerError):
        vc.parse_video_file(_write(tmp_path, ftyp + struct.pack(">I", 4) + b"moov"))
    # 64-Bit-Grösse abgeschnitten
    with pytest.raises(vc.ContainerError):
        vc.parse_video_file(_write(tmp_path, ftyp + struct.pack(">I", 1) + b"moov" + b"\x00\x00"))
    # moov ohne Videospur
    with pytest.raises(vc.ContainerError):
        vc.parse_video_file(_write(tmp_path, ftyp + _box(b"moov", _box(b"udta"))))


def test_rejects_oversized_moov_without_reading_it(tmp_path):
    path = tmp_path / "sparse.mp4"
    ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isom")
    size = vc.MAX_MOOV_BYTES + 1024
    with path.open("wb") as handle:
        handle.write(ftyp + struct.pack(">I", size) + b"moov")
        handle.truncate(len(ftyp) + size)  # Sparse-Datei, belegt keinen Platz
    with pytest.raises(vc.ContainerError, match="moov zu gross"):
        vc.parse_video_file(path)


def test_deep_nesting_and_box_flood_are_bounded(tmp_path):
    ftyp = _box(b"ftyp", b"isom\x00\x00\x02\x00isom")
    nested = b""
    for _ in range(vc.MAX_DEPTH + 5):
        nested = _box(b"udta", nested)
    with pytest.raises(vc.ContainerError):
        vc.parse_video_file(_write(tmp_path, ftyp + _box(b"moov", nested)))
    flood = b"".join(_box(b"free") for _ in range(vc.MAX_BOXES + 10))
    with pytest.raises(vc.ContainerError):
        vc.parse_video_file(_write(tmp_path, ftyp + _box(b"moov", flood)))


@needs_ffmpeg
def test_fuzzed_files_never_crash(tmp_path):
    """Zufällig verfälschte und abgeschnittene echte Dateien: Ergebnis oder ContainerError, nie
    eine andere Ausnahme."""
    base = apple_keys_mov(tmp_path / "base.mov").read_bytes()
    moov_at = base.find(b"moov") - 4
    rng = random.Random(20261129)
    for round_ in range(300):
        data = bytearray(base)
        for _ in range(rng.randint(1, 12)):
            position = rng.randrange(max(moov_at, 0), len(data))
            data[position] = rng.randrange(256)
        if round_ % 5 == 0:
            data = data[: rng.randrange(12, len(data))]
        path = _write(tmp_path, bytes(data), "fuzz.mov")
        try:
            vc.parse_video_file(path)
        except vc.ContainerError:
            pass


def test_extreme_dates_are_unreadable_not_a_crash(tmp_path):
    """Security-Review N1: ein Datum im Jahr 9999 darf den Galerie-Job nicht abbrechen."""
    path = tmp_path / "x.mov"
    ftyp = _box(b"ftyp", b"qt  \x00\x00\x02\x00qt  ")
    text_value = b"9999-12-31T23:59:59Z"
    day = _box(b"\xa9day", struct.pack(">HH", len(text_value), 0) + text_value)
    tkhd = _box(b"tkhd", b"\x00" * 40 + struct.pack(">9i", 65536, 0, 0, 0, 65536, 0, 0, 0, 1 << 30) + struct.pack(">II", 320 << 16, 240 << 16))
    hdlr = _box(b"hdlr", b"\x00" * 8 + b"vide" + b"\x00" * 12)
    trak = _box(b"trak", tkhd + _box(b"mdia", hdlr))
    path.write_bytes(ftyp + _box(b"moov", trak + _box(b"udta", day)))
    try:
        info = vc.parse_video_file(path)
    except vc.ContainerError:
        return
    assert info.taken_at is None


@needs_ffmpeg
def test_unhandled_location_formats_force_the_clean_version(tmp_path):
    """Security-Review M2: 3GPP loci / XMP / Metadaten auf Spurebene → wie Telemetrie behandeln."""
    base = h264_mp4(tmp_path / "a.mp4").read_bytes()
    loci = _box(b"loci", b"\x00" * 30)
    for extra in (_box(b"uuid", b"\xbe\x7a\xcf\xcb" + b"\x00" * 28), _box(b"meta", b"\x00" * 16)):
        info = vc.parse_video_file(_write(tmp_path, base + extra, "top.mp4"))
        assert info.has_telemetry is True
    moov_at = base.find(b"moov") - 4
    size = struct.unpack(">I", base[moov_at:moov_at + 4])[0]
    udta = _box(b"udta", loci)
    patched = base[:moov_at] + struct.pack(">I", size + len(udta)) + base[moov_at + 4:moov_at + size] + udta + base[moov_at + size:]
    # Offsets hinter moov verschieben sich (faststart: mdat liegt dahinter) - für den Parser egal
    info = vc.parse_video_file(_write(tmp_path, patched, "loci.mp4"))
    assert info.has_telemetry is True


@needs_ffmpeg
def test_oversized_or_unreadable_location_forces_the_clean_version(tmp_path):
    """Security-Review 1.10: ©xyz über 4 KiB (bzw. ohne lesbare data-Box) bleibt nie stehen."""
    base = h264_mp4(tmp_path / "a.mp4").read_bytes()
    moov_at = base.find(b"moov") - 4
    size = struct.unpack(">I", base[moov_at:moov_at + 4])[0]
    oversized = b"+46.9480+007.4474/" + b"0" * 5000
    variants = (
        _box(b"\xa9xyz", _box(b"data", b"\x00\x00\x00\x01\x00\x00\x00\x00" + oversized)),  # iTunes-Stil, zu gross
        _box(b"\xa9xyz", b"\xff\xff\x00\x00"),  # klassisch mit unmöglicher Länge, keine data-Box
    )
    for index, xyz in enumerate(variants):
        udta = _box(b"udta", xyz)
        patched = base[:moov_at] + struct.pack(">I", size + len(udta)) + base[moov_at + 4:moov_at + size] + udta + base[moov_at + size:]
        info = vc.parse_video_file(_write(tmp_path, patched, f"big{index}.mp4"))
        assert info.has_telemetry is True
