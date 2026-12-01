"""media-worker erzwingt den MOV/MP4-Demuxer (Review 1.10): eine präparierte Datei mit Video-Endung,
die in Wahrheit eine HLS-Playlist, ein concat-Skript oder ein anderer Container ist, wird von
ffprobe/ffmpeg abgelehnt statt mit einem anderen Demuxer geöffnet."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.services import apple_media, media_processing_service as processing
from tests.video_fixtures import _ffmpeg, h264_mp4, needs_ffmpeg

pytestmark = needs_ffmpeg


def _probe(work: Path, name: str) -> subprocess.CompletedProcess:
    return subprocess.run(processing.ffprobe_args(name), cwd=work, capture_output=True, timeout=60)


def test_every_media_worker_call_forces_the_mov_demuxer():
    probe = processing.Probe(1000, "mov", None, "h264", "high", "yuv420p", 320, 240, 0, 25.0, None, None, None, False, False, None)
    calls = [
        processing.ffprobe_args("in"), processing.transcode_args("in", "out", probe), processing.remux_args("in", "out"),
        processing.poster_args("in", "out", probe), processing.preview_args("in", "out", probe),
        apple_media.live_clip_transcode_args("in", "out"), apple_media.live_clip_sanitize_args("in", "out"),
    ]
    for args in calls:
        position = args.index("-i") if "-i" in args else len(args) - 1
        before = args[:position]
        assert before[before.index("-f") + 1] == "mov"
        assert "-format_whitelist" in before and "-protocol_whitelist" in before


def test_real_mp4_still_probes(tmp_path):
    (tmp_path / "ok.video").write_bytes(h264_mp4(tmp_path / "ok.mp4").read_bytes())
    result = _probe(tmp_path, "ok.video")
    assert result.returncode == 0, result.stderr
    assert processing.parse_probe(result.stdout).video_codec == "h264"


@pytest.mark.parametrize("kind", ["hls", "concat", "matroska"])
def test_other_containers_with_video_extension_are_rejected(tmp_path, kind):
    target = tmp_path / "input.video"
    if kind == "hls":
        target.write_text("#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nsegment.ts\n#EXT-X-ENDLIST\n", encoding="utf-8")
    elif kind == "concat":
        (tmp_path / "other.mp4").write_bytes(h264_mp4(tmp_path / "x.mp4").read_bytes())
        target.write_text("ffconcat version 1.0\nfile other.mp4\n", encoding="utf-8")
    else:
        _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x120:rate=25:duration=1", "-c:v", "libx264", "-preset", "ultrafast",
                "-f", "matroska", str(target))
    assert _probe(tmp_path, target.name).returncode != 0
