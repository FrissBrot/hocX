"""Prod-Fehlerprotokoll 1.12.x: POST /api/files/gallery-uploads -> 500 ClientDisconnect. Bricht der
Browser eine Anfrage mitten im Body ab (Netz weg, Fenster zu), ist das kein Programmfehler: 499,
kein Eintrag im Fehlerprotokoll, keine liegengebliebenen Teil-Dateien, und der Galerie-Vorgang im
Upload-Verlauf endet «abgebrochen» statt 24 h offen zu bleiben."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import APIRouter, FastAPI, File, Form, UploadFile
from starlette.requests import ClientDisconnect

from app.core.config import settings
from app.services import upload_job_service
from tests.factories import make_app_user, make_current_user, make_tenant


@pytest.fixture
def upload_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "upload_root", tmp_path / "uploads")
    return tmp_path / "uploads"


def _app(route_class=None) -> FastAPI:
    """Mini-App mit den echten Fehler-Handlern aus app.main."""
    from app import main

    app = FastAPI()
    app.add_exception_handler(ClientDisconnect, main.client_disconnect_handler)
    app.add_exception_handler(main.StarletteHTTPException, main.starlette_http_exception_handler)
    app.add_exception_handler(main.HTTPException, main.logged_http_exception_handler)
    app.add_exception_handler(Exception, main.unhandled_exception_handler)
    router = APIRouter(route_class=route_class) if route_class else APIRouter()

    @router.post("/api/files/gallery-uploads")
    async def upload(files: list[UploadFile] = File(...), upload_job_id: str | None = Form(default=None)):
        raise AssertionError("Handler darf nach Abbruch nicht laufen")

    @router.post("/api/plain-upload")
    async def plain(file: UploadFile = File(...)):
        raise AssertionError("Handler darf nach Abbruch nicht laufen")

    app.include_router(router)
    return app


def _send_then_disconnect(app: FastAPI, path: str, chunks: list[bytes]) -> list[dict]:
    messages: list[dict] = []

    async def run():
        pending = list(chunks)

        async def receive():
            if pending:
                return {"type": "http.request", "body": pending.pop(0), "more_body": True}
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        await app({
            "type": "http", "method": "POST", "path": path, "query_string": b"", "root_path": "",
            "headers": [(b"content-type", b"multipart/form-data; boundary=b")],
            "server": ("test", 80), "client": ("test", 1), "scheme": "http",
        }, receive, send)

    asyncio.run(run())
    return messages


def _partial_body(job_id: str | None, field: str = "files") -> list[bytes]:
    parts = []
    if job_id:
        parts.append(f'--b\r\nContent-Disposition: form-data; name="upload_job_id"\r\n\r\n{job_id}\r\n'.encode())
    parts.append(f'--b\r\nContent-Disposition: form-data; name="{field}"; filename="a.jpg"\r\n\r\n'.encode())
    parts.append(b"x" * 4096)
    return parts


def test_gallery_disconnect_is_499_without_error_log_and_removes_partial_files(monkeypatch, upload_root):
    from app import gallery_upload_route as module
    from app import main

    recorded = []

    async def record(*args, **kwargs):
        recorded.append(args)

    monkeypatch.setattr(main, "record_request_error", record)
    monkeypatch.setattr(module, "authorize_gallery_upload", lambda request: None)
    closed = []
    monkeypatch.setattr(module, "close_gallery_job_after_disconnect", lambda request, raw: closed.append(raw))
    job_id = str(uuid.uuid4())
    messages = _send_then_disconnect(_app(module.GalleryUploadRoute), "/api/files/gallery-uploads", _partial_body(job_id))
    assert messages[0]["status"] == 499
    assert recorded == []
    # Teil-Datei auf dem Upload-Datenträger gelöscht
    assert not list((upload_root / "_multipart").iterdir())
    # Der Vorgang (vor den Dateien gesendet) wird abgeschlossen
    assert closed == [job_id]


def test_body_disconnect_on_ordinary_route_is_499_without_error_log(monkeypatch):
    """FastAPI verpackt ClientDisconnect beim Body-Lesen als HTTPException(400) from exc - auch das
    ist kein Fehler für das Protokoll (gilt für alle Upload-/Body-Routen)."""
    from app import main

    recorded = []

    async def record(*args, **kwargs):
        recorded.append(args)

    monkeypatch.setattr(main, "record_request_error", record)
    messages = _send_then_disconnect(_app(), "/api/plain-upload", _partial_body(None, field="file"))
    assert messages[0]["status"] == 499
    assert recorded == []


def test_framework_http_errors_keep_their_status():
    """Der neue Starlette-Handler ändert nur den Abbruch-Fall: 404/405 des Routings bleiben."""
    from fastapi.testclient import TestClient

    with TestClient(_app()) as client:
        assert client.get("/api/unknown").status_code == 404
        assert client.get("/api/plain-upload").status_code == 405


def test_disconnected_gallery_job_ends_cancelled(db):
    tenant = make_tenant(db)
    row = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code="writer")
    user = make_current_user(tenant.id, role="writer", user_id=row.id)
    job = upload_job_service.open_job(db, tenant_id=tenant.id, channel="gallery", created_by=user.user_id)
    upload_job_service.close_after_disconnect(db, user, job.id)
    db.flush()
    db.refresh(job)
    assert job.status == "cancelled" and job.client_closed_at is not None
    # Fremder Vorgang: dieselbe 404 wie attach, nichts geändert
    other_tenant = make_tenant(db)
    other_row = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=other_tenant.id, role_code="writer")
    other = make_current_user(other_tenant.id, role="writer", user_id=other_row.id)
    foreign = upload_job_service.open_job(db, tenant_id=tenant.id, channel="gallery", created_by=user.user_id)
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as denied:
        upload_job_service.close_after_disconnect(db, other, foreign.id)
    assert denied.value.status_code == 404
    db.refresh(foreign)
    assert foreign.status == "open"

