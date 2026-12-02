"""Regression tests for H11 (2026-08-12 audit): the public Abgabebox upload endpoint had no
size limit anywhere before `content = await upload_file.read()` unconditionally buffered the
whole request body into memory.

Seit 1.10 (Videos bis 1 GiB) zwei Schichten:

  1. UploadAdmissionMiddleware (app/upload_admission.py) weist zu grosse Anfragen vor dem
     Multipart-Parser ab (Content-Length und mitgezählte Bytes, MAX_UPLOAD_BODY_BYTES) - der
     frühere Traefik-Puffer (buffering, 151 MiB) ist weg, er hätte jede Anfrage vollständig in
     Traefik zwischengespeichert. Diese Datei prüft, dass er in keiner Compose-Datei zurückkommt.
  2. routes/public.py's _stage_upload(): jede Datei blockweise aufs Staging, Abbruch bei der
     Grenze der Datei - nie die ganze Datei im Speicher.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

from app.main import app
from app.routes.public import MAX_UPLOAD_BODY_BYTES, MAX_UPLOAD_REQUEST_BYTES, MAX_VIDEO_BYTES, _stage_upload
from app.upload_admission import UploadAdmissionMiddleware

REPO_ROOT = Path(__file__).resolve().parents[2]
# Audit A2 (2026-08-16): docker-compose.yml (dev) und docker-compose.release.yml (deploy.sh) beide.
COMPOSE_PATHS = [REPO_ROOT / "docker-compose.yml", REPO_ROOT / "docker-compose.release.yml"]


def test_stage_upload_stops_at_the_limit(tmp_path):
    target = tmp_path / "x"
    assert _stage_upload(io.BytesIO(b"x" * 2000), target, max_bytes=1000) is None


def test_stage_upload_copies_a_file_within_the_limit_and_exactly_at_it(tmp_path):
    for data in (b"y" * 500, b"z" * 1000):
        target = tmp_path / f"f{len(data)}"
        assert _stage_upload(io.BytesIO(data), target, max_bytes=1000) == len(data)
        assert target.read_bytes() == data


def test_stage_upload_reads_in_blocks_not_the_whole_file(tmp_path):
    """Speicher konstant: höchstens ein Block (1 MiB) je read(), nie read() ohne Grenze."""
    sizes = []

    class Source(io.BytesIO):
        def read(self, size=-1):
            sizes.append(size)
            return super().read(size)

    _stage_upload(Source(b"a" * (3 * 1024 * 1024)), tmp_path / "big", max_bytes=10 * 1024 * 1024)
    assert sizes and all(0 < size <= 1024 * 1024 for size in sizes)


def test_request_limit_covers_videos():
    assert MAX_VIDEO_BYTES == 1024**3
    assert MAX_UPLOAD_REQUEST_BYTES >= MAX_VIDEO_BYTES
    assert MAX_UPLOAD_BODY_BYTES > MAX_UPLOAD_REQUEST_BYTES


def test_admission_middleware_enforces_the_body_limit_for_uploads():
    middleware = next(m for m in app.user_middleware if m.cls is UploadAdmissionMiddleware)
    assert middleware.kwargs["max_bytes"] == MAX_UPLOAD_BODY_BYTES
    assert middleware.kwargs["path_suffix"] == "/upload"
    assert middleware.kwargs["staging_copies"] == 2


def test_upload_router_has_no_traefik_buffering():
    """Kein buffering-Middleware mehr am Upload-Router (würde bis 2 GiB in Traefik puffern)."""
    prefix = r"(?:\$\{ROUTER_PREFIX:-hocx\}-)?"
    for compose_path in COMPOSE_PATHS:
        text = compose_path.read_text()
        assert not re.search(rf"middlewares\.{prefix}abgabebox-upload-body-limit\.buffering", text), compose_path.name
        middlewares = re.search(rf"routers\.{prefix}abgabebox-upload\.middlewares=([^\"]+)", text)
        assert middlewares and "body-limit" not in middlewares.group(1), compose_path.name
        assert "abgabebox-upload-ratelimit" in middlewares.group(1), compose_path.name


def test_verify_router_has_its_own_small_limits_and_wins_over_the_upload_router():
    """POST /api/public/verify würde sonst vom Upload-Router (POST /api/public, 151-MiB-Body,
    In-Flight 2) gematcht. In jeder Compose-Datei: eigener Router mit höherer Priorität, 4 KiB
    Body-Limit und eigenem Rate-Limit."""
    prefix = r"(?:\$\{ROUTER_PREFIX:-hocx\}-)?"
    for compose_path in COMPOSE_PATHS:
        text = compose_path.read_text()
        verify_priority = re.search(rf"traefik\.http\.routers\.{prefix}abgabebox-verify\.priority=(\d+)", text)
        upload_priority = re.search(rf"traefik\.http\.routers\.{prefix}abgabebox-upload\.priority=(\d+)", text)
        assert verify_priority and upload_priority, compose_path.name
        assert int(verify_priority.group(1)) > int(upload_priority.group(1)), compose_path.name
        assert re.search(rf"routers\.{prefix}abgabebox-verify\.rule=.*Path\(`/api/public/verify`\) && Method\(`POST`\)", text), compose_path.name
        body = re.search(rf"middlewares\.{prefix}abgabebox-verify-body-limit\.buffering\.maxRequestBodyBytes=(\d+)", text)
        assert body and int(body.group(1)) <= 4096, compose_path.name
        assert re.search(rf"middlewares\.{prefix}abgabebox-verify-ratelimit\.ratelimit\.average=30", text), compose_path.name
