"""media-worker ohne Datenbank: ffprobe auswerten, Entscheid original/remux/transcode/none, und die
ffmpeg-Aufrufe echt in der Sandbox (Kopie ohne Daten-/Untertitelspuren, Standbild, Vorschau)."""

from __future__ import annotations

import json
import subprocess

import pytest

from app.services import media_processing_service as mp
from app.services.documents import sandbox
from tests.video_fixtures import apple_keys_mov, h264_mp4, hevc_mov, needs_ffmpeg, with_subtitle_track


def _probe(**overrides) -> mp.Probe:
    base = dict(
        duration_ms=10_000, format_name="mov,mp4,m4a,3gp,3g2,mj2", major_brand="isom", video_codec="h264", video_profile="High",
        pix_fmt="yuv420p", width=1920, height=1080, rotation=0, frame_rate=30.0, color_transfer=None, audio_codec="aac",
        audio_profile="LC", has_audio=True, has_telemetry=False, creation_time=None,
    )
    base.update(overrides)
    return mp.Probe(**base)


@pytest.mark.parametrize(
    ("overrides", "brand", "copies", "expected"),
    [
        ({}, "isom", True, ("original", None)),
        ({}, "qt  ", True, ("remux", None)),  # H.264 im MOV
        ({}, "qt  ", False, ("original", None)),
        ({"video_codec": "hevc", "video_profile": "Main"}, "qt  ", True, ("transcode", None)),  # iPhone-HEVC
        ({"video_codec": "hevc"}, "qt  ", False, ("none", "copies_disabled")),
        ({"pix_fmt": "yuv420p10le"}, "isom", True, ("transcode", None)),  # 10 Bit
        ({"color_transfer": "arib-std-b67"}, "isom", True, ("transcode", None)),  # HDR (HLG)
        ({"audio_codec": "pcm_s16le", "audio_profile": None}, "isom", True, ("transcode", None)),
        ({"has_audio": False, "audio_codec": None}, "isom", True, ("original", None)),
        ({"video_codec": "hevc", "duration_ms": 31 * 60 * 1000}, "qt  ", True, ("none", "too_long")),
        ({"video_codec": "hevc", "duration_ms": 30 * 60 * 1000}, "qt  ", True, ("transcode", None)),
        ({"video_profile": "High 4:4:4 Predictive"}, "isom", True, ("transcode", None)),
    ],
)
def test_decide_matrix(overrides, brand, copies, expected):
    assert mp.decide(_probe(**overrides), brand=brand, copies_allowed=copies) == expected


def test_transcode_timeout_bounds():
    assert mp.transcode_timeout_seconds(None) == 600
    assert mp.transcode_timeout_seconds(60_000) == 600
    assert mp.transcode_timeout_seconds(10 * 60_000) == 2400
    assert mp.transcode_timeout_seconds(30 * 60_000) == 7200
    assert mp.transcode_timeout_seconds(10 * 60 * 60_000) == 150 * 60


def test_hdr_is_downscaled_before_the_float_tone_mapping():
    """1.15 («media-worker almost out of memory»): die HDR-Umrechnung (32-Bit-Gleitkomma je Kanal)
    läuft auf der verkleinerten Fassung - der erste zscale verkleinert schon (4K-HDR: Spitze ~1.3 GB
    -> ~1.0 GB). SDR bleibt unverändert."""
    hdr = mp._video_filter(_probe(color_transfer="arib-std-b67", width=3840, height=2160), mp.PLAYBACK_MAX_EDGE)
    first = hdr.split(",format=gbrpf32le")[0]
    assert first.startswith("zscale=w=") and "t=linear" in first and f"min({mp.PLAYBACK_MAX_EDGE},iw)" in first
    assert hdr.index("zscale=w=") < hdr.index("tonemap=")
    sdr = mp._video_filter(_probe(), mp.PLAYBACK_MAX_EDGE)
    assert "zscale" not in sdr and sdr.startswith("scale=")


def test_parse_probe_rotation_telemetry_and_no_video():
    raw = json.dumps({
        "format": {"format_name": "mov,mp4", "duration": "12.5", "tags": {"major_brand": "qt  ", "creation_time": "2026-07-14T13:30:00.000000Z"}},
        "streams": [
            {"codec_type": "video", "codec_name": "hevc", "width": 1920, "height": 1080, "pix_fmt": "yuv420p10le",
             "avg_frame_rate": "30000/1001", "side_data_list": [{"rotation": -90}]},
            {"codec_type": "audio", "codec_name": "aac", "profile": "LC"},
            {"codec_type": "data", "codec_tag_string": "gpmd"},
        ],
    }).encode()
    probe = mp.parse_probe(raw)
    assert (probe.width, probe.height, probe.rotation) == (1080, 1920, 270)
    assert probe.duration_ms == 12_500
    assert probe.frame_rate == pytest.approx(29.97, abs=0.01)
    assert probe.has_telemetry is True
    assert probe.creation_time.isoformat().startswith("2026-07-14T13:30:00")
    with pytest.raises(ValueError):
        mp.parse_probe(json.dumps({"streams": [{"codec_type": "audio"}]}).encode())


# ── Echte Aufrufe in der Sandbox ───────────────────────────────────────────────────────────


def _probe_file(work, name):
    return mp.parse_probe(mp._run(mp.ffprobe_args(name), work, mp.PROBE_LIMITS))


def _streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         capture_output=True, check=True, timeout=60).stdout
    return json.loads(out)


@needs_ffmpeg
def test_hevc_is_transcoded_to_browser_h264(tmp_path):
    hevc_mov(tmp_path / "in.mov", ten_bit=True)
    probe = _probe_file(tmp_path, "in.mov")
    assert probe.video_codec == "hevc"
    assert mp.decide(probe, brand="qt  ", copies_allowed=True)[0] == "transcode"
    mp._run(mp.transcode_args("in.mov", "out.mp4", probe), tmp_path, mp._limits(120))
    out = mp.parse_probe(mp._run(mp.ffprobe_args("out.mp4"), tmp_path, mp.PROBE_LIMITS))
    assert mp.browser_compatible_codecs(out)
    assert mp.decide(out, brand="isom", copies_allowed=True)[0] == "original"


@needs_ffmpeg
def test_remux_removes_metadata_and_data_tracks(tmp_path):
    apple_keys_mov(tmp_path / "in.mov")
    mp._run(mp.remux_args("in.mov", "out.mp4"), tmp_path, mp._limits(60))
    data = (tmp_path / "out.mp4").read_bytes()
    assert b"+46.9480" not in data and b"com.apple.quicktime" not in data
    with_subtitle_track(tmp_path / "dji.mp4", tmp_path)
    mp._run(mp.remux_args("dji.mp4", "clean.mp4", all_streams=True), tmp_path, mp._limits(60))
    kinds = [stream["codec_type"] for stream in _streams(tmp_path / "clean.mp4")["streams"]]
    assert "subtitle" not in kinds and "data" not in kinds
    assert "video" in kinds and "audio" in kinds
    assert b"GPS(" not in (tmp_path / "clean.mp4").read_bytes()


@needs_ffmpeg
def test_poster_and_preview(tmp_path):
    h264_mp4(tmp_path / "in.mp4", seconds=2, size="640x360")
    probe = _probe_file(tmp_path, "in.mp4")
    mp._run(mp.poster_args("in.mp4", "poster.jpg", probe), tmp_path, mp.STILL_LIMITS)
    assert (tmp_path / "poster.jpg").read_bytes()[:3] == b"\xff\xd8\xff"
    mp._run(mp.preview_args("in.mp4", "preview.mp4", probe), tmp_path, mp._limits(60))
    info = _streams(tmp_path / "preview.mp4")
    assert [stream["codec_type"] for stream in info["streams"]] == ["video"]  # stumm
    assert max(info["streams"][0]["width"], info["streams"][0]["height"]) <= mp.THUMB_MAX_EDGE
    assert float(info["format"]["duration"]) <= mp.PREVIEW_SECONDS + 0.5


@needs_ffmpeg
def test_unreadable_input_and_timeout(tmp_path):
    (tmp_path / "bad.mp4").write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 200)
    with pytest.raises((sandbox.SandboxError, ValueError)):
        _probe_file(tmp_path, "bad.mp4")
    h264_mp4(tmp_path / "in.mp4", seconds=2)
    probe = _probe_file(tmp_path, "in.mp4")
    with pytest.raises(sandbox.SandboxTimeout):
        mp._run(mp.transcode_args("in.mp4", "out.mp4", probe), tmp_path, sandbox.Limits(timeout_seconds=0.05, memory_bytes=1536 * 1024**2))
