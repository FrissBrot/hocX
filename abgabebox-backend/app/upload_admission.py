"""Frühe Uploadgrenzen vor Starlettes Multipart-Parser, auch ohne Reverse Proxy.

Concurrency-Audit CONC-007: Vorher galt höchstens ein aktiver POST je Worker für *alle* Pfade
unter /api/public/ (auch Captcha-Prüfung und Prüfseite), und ein zweiter Upload bekam sofort
503 - nachdem Traefik den ganzen Body schon gepuffert hatte. Jetzt zählen nur Upload-Pfade, die
Zahl ist konfigurierbar, und ein Upload wartet bis ``wait_seconds`` auf einen freien Platz.
Grössen- und Plattenprüfung gelten weiter für jeden POST unter ``path``; alle Nicht-Upload-POSTs
(Captcha, Prüfseite) dürfen höchstens ``small_max_bytes`` gross sein.
"""
import asyncio
import shutil
import tempfile

from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse


class UploadAdmissionMiddleware:
    def __init__(
        self, app, *, path: str, max_bytes: int, max_active: int = 1, wait_seconds: float = 0.0,
        path_suffix: str | None = None, small_max_bytes: int = 64 * 1024, staging_copies: int = 1,
        disk_reserve_bytes: int = 256 * 1024**2, idle_timeout_seconds: float | None = None,
    ):
        self.app = app
        # Wie oft ein Upload kurzzeitig auf der Platte liegt (1.10: Multipart-Datei + Staging-Kopie
        # der gerade verarbeiteten Datei) - so viel freier Platz wird vor der Annahme verlangt.
        self.staging_copies = max(1, staging_copies)
        # Platz, der immer frei bleiben muss (Platte des Hosts: auch Datenbank und Logs), und der von
        # laufenden Uploads dieses Prozesses schon zugesagte Platz (Security-Review 1.10, M1): sonst
        # bestehen mehrere gleichzeitige grosse Uploads dieselbe Platzprüfung.
        self.disk_reserve_bytes = disk_reserve_bytes
        self.reserved_bytes = 0
        # Abbruch, wenn ein Upload so lange keine Daten mehr schickt (Security-Review 1.10, M2): ohne
        # Traefik-Puffer hielte ein tröpfelnder Client sonst bis zu einer Stunde einen Platz.
        self.idle_timeout_seconds = idle_timeout_seconds
        self.small_max_bytes = small_max_bytes
        self.path = path
        self.path_suffix = path_suffix
        self.max_bytes = max_bytes
        self.max_active = max_active
        self.wait_seconds = wait_seconds
        self.active = 0
        self._slots: dict[int, asyncio.Semaphore] = {}

    def _semaphore(self) -> asyncio.Semaphore:
        loop_id = id(asyncio.get_running_loop())
        if loop_id not in self._slots:
            self._slots[loop_id] = asyncio.Semaphore(self.max_active)
        return self._slots[loop_id]

    def _applies(self, scope) -> bool:
        return scope["type"] == "http" and scope.get("method") == "POST" and scope["path"].startswith(self.path)

    def _is_upload(self, scope) -> bool:
        return self.path_suffix is None or scope["path"].rstrip("/").endswith(self.path_suffix)

    async def __call__(self, scope, receive, send):
        if not self._applies(scope):
            return await self.app(scope, receive, send)
        is_upload = self._is_upload(scope)
        max_bytes = self.max_bytes if is_upload else self.small_max_bytes
        headers = dict(scope.get("headers", []))
        try:
            length = int(headers.get(b"content-length", b"0"))
            if length < 0:
                raise ValueError
        except ValueError:
            return await JSONResponse({"detail": "Ungültige Uploadgrösse"}, 400)(scope, receive, send)
        if length > max_bytes:
            return await JSONResponse({"detail": "Upload insgesamt zu gross"}, 413)(scope, receive, send)
        if not is_upload:
            return await self._guarded(scope, receive, send, length, max_bytes)
        semaphore = self._semaphore()
        try:
            if self.wait_seconds:
                await asyncio.wait_for(semaphore.acquire(), timeout=self.wait_seconds)
            elif semaphore.locked():
                raise _SlotBusy()
            else:
                await semaphore.acquire()
        except (asyncio.TimeoutError, _SlotBusy):
            return await JSONResponse(
                {"detail": "Upload-Kapazität belegt – bitte kurz warten", "code": "upload_busy"}, 503, headers={"Retry-After": "10"}
            )(scope, receive, send)
        try:
            return await self._guarded(scope, receive, send, length, max_bytes)
        finally:
            semaphore.release()


    async def _guarded(self, scope, receive, send, length: int, max_bytes: int):
        """Platz- und Byteprüfung während des Empfangs (für jeden POST unter path)."""
        is_upload = max_bytes == self.max_bytes
        copies = self.staging_copies if is_upload else 1
        needed = length * copies
        reserve = self.disk_reserve_bytes if is_upload else 256 * 1024**2
        if shutil.disk_usage(tempfile.gettempdir()).free < self.reserved_bytes + needed + reserve:
            return await JSONResponse({"detail": "Zu wenig freier Speicher für den Upload"}, 507)(scope, receive, send)
        self.reserved_bytes += needed
        self.active += 1
        received = 0
        failure_status = None
        next_disk_check = 4 * 1024**2
        body_complete = False

        async def bounded_receive():
            nonlocal received, failure_status, next_disk_check, body_complete
            # Nur solange der Body noch läuft - danach wartet receive() bewusst auf das Trennen
            if self.idle_timeout_seconds and is_upload and not body_complete:
                try:
                    message = await asyncio.wait_for(receive(), timeout=self.idle_timeout_seconds)
                except asyncio.TimeoutError:
                    failure_status = 408
                    raise MultiPartException("Upload abgebrochen: keine Daten mehr empfangen") from None
            else:
                message = await receive()
            if message["type"] == "http.request":
                body_complete = not message.get("more_body", False)
                received += len(message.get("body", b""))
                if received > max_bytes:
                    failure_status = 413
                    raise MultiPartException("Upload insgesamt zu gross")
                if received >= next_disk_check:
                    next_disk_check = received + 4 * 1024**2
                    if shutil.disk_usage(tempfile.gettempdir()).free < min(reserve, 256 * 1024**2):
                        failure_status = 507
                        raise MultiPartException("Zu wenig freier Speicher für den Upload")
            return message

        async def bounded_send(message):
            if message["type"] == "http.response.start" and failure_status:
                message = {**message, "status": failure_status}
            await send(message)

        try:
            await self.app(scope, bounded_receive, bounded_send)
        finally:
            self.active -= 1
            self.reserved_bytes -= needed


class _SlotBusy(Exception):
    """Kein Platz frei und keine Wartezeit konfiguriert."""
