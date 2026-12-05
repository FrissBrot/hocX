"""Galerie-Multipart direkt auf dem Upload-Datenträger statt in mehreren Puffern."""
import errno
import logging
import uuid
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import HTTPException, Request
from fastapi.routing import APIRoute
from starlette.datastructures import UploadFile
from starlette.concurrency import run_in_threadpool
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from app.core.config import settings

_logger = logging.getLogger(__name__)


class GalleryTemporaryFile:
    """Besitzt genau eine Datei; close löscht sie, adopt übergibt sie an den Ingest-Job."""
    _rolled = True  # UploadFile schreibt/liest über den Threadpool.

    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self._file = NamedTemporaryFile(dir=directory, prefix="upload-", delete=False)
        self.path: Path | None = Path(self._file.name)

    def __getattr__(self, name):
        return getattr(self._file, name)

    def close(self):
        self._file.close()
        if self.path is not None:
            self.path.unlink(missing_ok=True)
            self.path = None

    def adopt(self, target: Path) -> Path:
        """Gleiches Dateisystem, deshalb atomarer Rename ohne zweite 10-GiB-Kopie."""
        self._file.close()
        assert self.path is not None
        self.path.replace(target)
        self.path = None
        return target


class GalleryMultipartParser(MultiPartParser):
    def on_headers_finished(self) -> None:
        super().on_headers_finished()
        if self._current_part.file is None:
            return
        # Super prüft Header und Zähler. Noch wurden keine Dateibytes geschrieben.
        old = self._current_part.file
        old.file.close()
        target = GalleryTemporaryFile(Path(settings.upload_root) / "_multipart")
        self._files_to_close_on_error.append(target)
        self._current_part.file = UploadFile(target, size=0, filename=old.filename, headers=old.headers)


def _parsed_field(parser: MultiPartParser, name: str) -> str | None:
    """Bis zum Abbruch schon gelesenes Formularfeld (Textfeld, kein Datei-Teil)."""
    return next((value for key, value in parser.items if key == name and isinstance(value, str)), None)


def close_gallery_job_after_disconnect(request: Request, raw_job_id: str | None) -> None:
    """Browser hat den Galerie-Upload abgebrochen (Netz weg, Fenster zu): den Vorgang im
    Upload-Verlauf abschliessen, statt ihn 24 h offen zu lassen (upload_job_service.close_stale).
    Ohne gespeicherte Datei endet er als «abgebrochen». Nur der eigene, offene Vorgang
    (upload_job_service.attach); jeder Fehler hier ist egal - close_stale holt es nach."""
    if not raw_job_id:
        return
    try:
        job_id = uuid.UUID(raw_job_id)
    except ValueError:
        return
    from app.core.db import SessionLocal
    from app.core.permissions import P
    from app.core.security import get_current_user, get_optional_current_user
    from app.services import upload_job_service

    try:
        with SessionLocal() as db:
            user = get_current_user(request, get_optional_current_user(request, db=db, session_cookie=None))
            if not user.can(P.PHOTOS_MANAGE) or user.current_tenant_id is None:
                return
            upload_job_service.close_after_disconnect(db, user, job_id)
            db.commit()
    except HTTPException:
        return  # Vorgang fremd/zu/unbekannt oder Sitzung abgelaufen
    except Exception:  # noqa: BLE001 - best effort, close_stale schliesst nach 24 h
        _logger.warning("Upload-Vorgang nach Abbruch nicht abgeschlossen", exc_info=True)


def authorize_gallery_upload(request: Request) -> None:
    # Vor dem ersten Dateibyte prüfen; die normalen Dependencies prüfen am Ende erneut.
    from app.core.db import SessionLocal
    from app.core.permissions import P
    from app.core.security import get_current_user, get_optional_current_user, require_permission
    with SessionLocal() as db:
        require_permission(get_current_user(request, get_optional_current_user(request, db=db, session_cookie=None)), P.PHOTOS_MANAGE)


class GalleryUploadRoute(APIRoute):
    """Streamt Multipart-Dateien direkt auf den Upload-Datenträger (ein Temp-File je Datei, später
    per Rename übernommen). Unterklassen setzen Pfad-Erkennung, Berechtigung und Dateianzahl."""

    max_files = 50

    def is_streaming_upload(self, path: str) -> bool:
        return path.rstrip('/').endswith('/files/gallery-uploads')

    def authorize(self, request: Request) -> None:
        authorize_gallery_upload(request)

    def on_client_disconnect(self, request: Request, parser: MultiPartParser) -> None:
        close_gallery_job_after_disconnect(request, _parsed_field(parser, "upload_job_id"))

    def get_route_handler(self):
        original = super().get_route_handler()
        async def handler(request: Request):
            if request.method != "POST" or not self.is_streaming_upload(request.url.path):
                return await original(request)
            await run_in_threadpool(self.authorize, request)
            parser = GalleryMultipartParser(request.headers, request.stream(), max_files=self.max_files, max_fields=20)
            form = None
            try:
                form = await parser.parse()
                request._form = form
                return await original(request)
            except OSError as exc:
                if exc.errno in (errno.ENOSPC, errno.EDQUOT):
                    raise HTTPException(507, "Zu wenig freier Speicher für den Upload") from exc
                raise
            except MultiPartException as exc:
                raise HTTPException(400, exc.message) from exc
            except ClientDisconnect:
                # Browser weg: kein Programmfehler. main.py antwortet 499 ohne Fehlerprotokoll;
                # die Teil-Dateien löscht der finally-Block.
                await run_in_threadpool(self.on_client_disconnect, request, parser)
                raise
            finally:
                # Auch CancelledError, Plattenfehler oder abgelehnte Authentifizierung
                # dürfen keine temporären Dateien zurücklassen.
                if form is not None:
                    await form.close()
                else:
                    for handle in parser._files_to_close_on_error:
                        handle.close()
        return handler


class ImportUploadRoute(GalleryUploadRoute):
    """Datei-Import: ZIP-Archive und Ordner-Dateien (POST /api/cloud-import/uploads/...)."""

    max_files = 100

    def is_streaming_upload(self, path: str) -> bool:
        return "/cloud-import/uploads/" in path

    def authorize(self, request: Request) -> None:
        # Vor dem ersten Byte: Recht, eigener Auftrag, Status, Grenzen, Kontingent, Plattenreserve.
        from app.api.routes.cloud_import import authorize_import_upload

        authorize_import_upload(request)

    def on_client_disconnect(self, request: Request, parser: MultiPartParser) -> None:
        """Datei-Import: der Auftrag bleibt offen, der Browser setzt den Upload fort."""
