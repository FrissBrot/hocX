"""Test-Videos zur Laufzeit erzeugen (ffmpeg lavfi), damit kein Binär-Fixture im Repo liegt.

Alle Fixtures sind klein (1-2 s, 160-320 px) und in wenigen Sekunden erzeugt. Tests, die sie
brauchen, markieren sich mit ``needs_ffmpeg`` (übersprungen, wenn ffmpeg fehlt).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg fehlt")

LOCATION = "+46.9480+007.4474+540.000/"


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args], check=True, timeout=120)


def _source(seconds: float = 1.0, size: str = "320x240") -> list[str]:
    return ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate=25:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}"]


def h264_mp4(target: Path, *, seconds: float = 1.0, size: str = "320x240") -> Path:
    _ffmpeg(*_source(seconds, size), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-movflags", "+faststart", str(target))
    return target


def h264_mov_with_location(target: Path, *, location: str = LOCATION) -> Path:
    """QuickTime mit ©xyz in udta (wie Android/ältere iPhones)."""
    _ffmpeg(*_source(), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-metadata", f"location={location}", "-metadata", "make=TestCam", "-metadata", "model=Model 7", "-f", "mov", str(target))
    return target


def apple_keys_mov(target: Path, *, location: str = LOCATION, created: str = "2026-07-14T15:30:00+0200") -> Path:
    """QuickTime mit mdta-Keys (com.apple.quicktime.*), wie iPhone-Videos."""
    _ffmpeg(*_source(), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-movflags", "use_metadata_tags",
            "-metadata", f"com.apple.quicktime.location.ISO6709={location}",
            "-metadata", f"com.apple.quicktime.creationdate={created}",
            "-metadata", "com.apple.quicktime.make=Apple", "-metadata", "com.apple.quicktime.model=iPhone 15",
            "-f", "mov", str(target))
    return target


def hevc_mov(target: Path, *, ten_bit: bool = False) -> Path:
    _ffmpeg(*_source(size="320x240"), "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error",
            "-pix_fmt", "yuv420p10le" if ten_bit else "yuv420p", "-tag:v", "hvc1", "-c:a", "aac", "-f", "mov", str(target))
    return target


def rotated_mp4(target: Path, source: Path, degrees: int = 90) -> Path:
    _ffmpeg("-display_rotation", str(degrees), "-i", str(source), "-c", "copy", str(target))
    return target


def with_subtitle_track(target: Path, work: Path) -> Path:
    """MP4 mit Text-Untertitelspur (wie DJI-Telemetrie als Untertitel)."""
    srt = work / "telemetry.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nGPS(7.4474,46.9480,540)\n", encoding="utf-8")
    _ffmpeg(*_source(), "-i", str(srt), "-map", "0:v", "-map", "1:a", "-map", "2:s", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-c:s", "mov_text", str(target))
    return target


def process_live_clips(db, owner: str = "test-worker") -> list[str]:
    """Live-Clip-Aufträge des media-workers abarbeiten (1.10), Backoff übersprungen."""
    from sqlalchemy import text

    from app.core.tenant_scope import bind_tenant_scope
    from app.services import media_processing_service as processing

    results = []
    for mode in ("transcode", "sanitize"):
        for _ in range(10):
            db.execute(text("UPDATE live_clip_job SET next_attempt_at = NOW() - interval '1 second' WHERE state = 'pending'"))
            db.commit()
            job_id = processing.claim_live_clip(db, owner, mode)
            if job_id is None:
                break
            results.append(processing.process_live_clip(db, job_id, owner))
            # Der media-worker nimmt je Auftrag eine neue Session (system_session); hier dieselbe -
            # die Mandantenbindung des Auftrags darf den nächsten Testschritt nicht einschränken.
            bind_tenant_scope(db, None)
    return results
