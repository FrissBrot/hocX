"""Frühe Uploadgrenzen vor Starlettes Multipart-Parser, auch ohne Reverse Proxy.

Concurrency-Audit CONC-007: Vorher galt höchstens ein aktiver POST je Worker für *alle* Pfade
unter /api/public/ (auch Captcha-Prüfung und Prüfseite), und ein zweiter Upload bekam sofort
503 - nachdem Traefik den ganzen Body schon gepuffert hatte. Jetzt zählen nur Upload-Pfade, die
Zahl ist konfigurierbar, und ein Upload wartet bis ``wait_seconds`` auf einen freien Platz.
Grössen- und Plattenprüfung gelten weiter für jeden POST unter ``path``; alle Nicht-Upload-POSTs
(Captcha, Prüfseite) dürfen höchstens ``small_max_bytes`` gross sein.

Security-Review 1.10 (Abgabebox-Schutz), Reihenfolge für einen Upload - alles vor dem ersten Byte
des Bodys:

1. ``Content-Length`` ist Pflicht (sonst 411), höchstens ``max_bytes`` (413).
2. ``precheck``: Link-Token und Captcha-Sitzung (Header ``X-Abgabebox-Captcha-Session``) - ohne
   gültigen Link und gelösten Sicherheitscheck belegt niemand einen Platz oder Plattenspeicher.
3. Höchstens ``slots_per_source`` Uploads je Absender (IPv4 / IPv6-/64), ``slots_per_link`` je
   Abgabe-Link und ``max_receiving`` insgesamt, plattformweit über alle Worker (``UploadRegistry``),
   sonst 503 ``upload_busy`` mit Retry-After.
4. Optional ein Platz im Worker (``max_active``, Wartezeit ``wait_seconds``). Im Betrieb aus: die
   knappen Plätze gelten nur der Verarbeitung nach dem Empfang (routes/public.py::upload), damit
   langsame Absender die Verarbeitung anderer nicht blockieren.
5. Platzreserve auf der Platte über alle Worker: ``Content-Length × staging_copies`` zusätzlich zu
   allen Zusagen der anderen Uploads, ``disk_reserve_bytes`` bleibt frei (sonst 507).
6. Während des Empfangs: Gesamtfrist ``max_seconds``, Mindestrate ``min_bytes_per_second`` (nach
   ``rate_grace_seconds``) und Leerlauf ``idle_timeout_seconds`` - sonst 408 ``upload_timeout``.
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
from collections.abc import Awaitable, Callable

from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse

from app.upload_registry import UploadRegistry

TIMEOUT_BODY = {"detail": "Upload abgebrochen: Daten kamen zu langsam an", "code": "upload_timeout", "params": {}}
STORAGE_BODY = {"detail": "Zu wenig freier Speicher für den Upload", "code": "insufficient_storage", "params": {}}
TOO_LARGE_BODY = {"detail": "Upload insgesamt zu gross", "code": "upload_too_large", "params": {}}
BUSY_BODY = {"detail": "Upload-Kapazität belegt – bitte kurz warten", "code": "upload_busy", "params": {}}

Precheck = Callable[[dict], Awaitable[JSONResponse | None]]


class UploadAdmissionMiddleware:
    def __init__(
        self, app, *, path: str, max_bytes: int, max_active: int | None = None, wait_seconds: float = 0.0,
        path_suffix: str | None = None, small_max_bytes: int = 64 * 1024, staging_copies: int = 1,
        disk_reserve_bytes: int = 256 * 1024**2, idle_timeout_seconds: float | None = None,
        registry: UploadRegistry | None = None, slots_per_source: int | None = None,
        source_of: Callable[[dict], str] | None = None, precheck: Precheck | None = None,
        link_of: Callable[[dict], str | None] | None = None, slots_per_link: int | None = None, max_receiving: int | None = None,
        max_seconds: float | None = None, min_bytes_per_second: int | None = None, rate_grace_seconds: float = 60.0,
    ):
        self.app = app
        # Wie oft ein Upload kurzzeitig auf der Platte liegt (1.10: Multipart-Datei + Staging-Kopie
        # der gerade verarbeiteten Datei) - so viel freier Platz wird vor der Annahme verlangt.
        self.staging_copies = max(1, staging_copies)
        # Platz, der immer frei bleiben muss (Platte des Hosts: auch Datenbank und Logs), und der von
        # laufenden Uploads schon zugesagte Platz (Security-Review 1.10, M1): sonst bestehen mehrere
        # gleichzeitige grosse Uploads dieselbe Platzprüfung. Mit ``registry`` über alle Worker,
        # sonst nur in diesem Prozess (reserved_bytes).
        self.disk_reserve_bytes = disk_reserve_bytes
        self.reserved_bytes = 0
        self.registry = registry
        self.slots_per_source = slots_per_source
        self.source_of = source_of
        self.precheck = precheck
        self.link_of = link_of
        self.slots_per_link = slots_per_link
        self.max_receiving = max_receiving
        # Abbruch, wenn ein Upload so lange keine Daten mehr schickt (Security-Review 1.10, M2): ohne
        # Traefik-Puffer hielte ein tröpfelnder Client sonst bis zu einer Stunde einen Platz.
        self.idle_timeout_seconds = idle_timeout_seconds
        self.max_seconds = max_seconds
        self.min_bytes_per_second = min_bytes_per_second
        self.rate_grace_seconds = rate_grace_seconds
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
        raw_length = headers.get(b"content-length")
        if raw_length is None and is_upload:
            # Ohne angekündigte Grösse lässt sich weder Platz zusagen noch eine Mindestrate prüfen
            # (Chunked-Upload); Browser senden FormData immer mit Content-Length.
            return await JSONResponse({"detail": "Content-Length fehlt"}, 411)(scope, receive, send)
        try:
            length = int(raw_length or b"0")
            if length < 0:
                raise ValueError
        except ValueError:
            return await JSONResponse({"detail": "Ungültige Uploadgrösse"}, 400)(scope, receive, send)
        if length > max_bytes:
            return await JSONResponse(TOO_LARGE_BODY, 413)(scope, receive, send)
        if not is_upload:
            return await self._guarded(scope, receive, send, length, max_bytes, entry_id=None)
        if self.precheck is not None:
            rejection = await self.precheck(scope)
            if rejection is not None:
                return await rejection(scope, receive, send)
        entry_id = None
        if self.registry is not None:
            registry = self.registry

            def register() -> str | None:
                # Absenderquelle im Thread: kann einen DNS-Lookup auslösen (TRUSTED_PROXY_HOSTS)
                source = self.source_of(scope) if self.source_of is not None else ""
                link = self.link_of(scope) if self.link_of is not None else None
                return registry.register(source, per_source_max=self.slots_per_source, link=link,
                                         per_link_max=self.slots_per_link, total_max=self.max_receiving)

            task = asyncio.ensure_future(asyncio.to_thread(register))
            try:
                entry_id = await asyncio.shield(task)
            except asyncio.CancelledError:
                # Abbruch während der Anmeldung: den im Thread angelegten Eintrag trotzdem freigeben
                task.add_done_callback(lambda done: done.exception() is None and done.result() and registry.release(done.result()))
                raise
            if entry_id is None:
                return await self._busy(scope, receive, send)
        try:
            if self.max_active is None:
                # Empfang ohne knappe Plätze (Security-Review 1.10, M1): begrenzt über die Registry
                # (je Absender, je Link, plattformweit) und die Platzreserve; die knappen Plätze
                # gelten nur noch der Verarbeitung (routes/public.py::upload)
                return await self._guarded(scope, receive, send, length, max_bytes, entry_id=entry_id)
            semaphore = self._semaphore()
            try:
                if self.wait_seconds:
                    await asyncio.wait_for(semaphore.acquire(), timeout=self.wait_seconds)
                elif semaphore.locked():
                    raise _SlotBusy()
                else:
                    await semaphore.acquire()
            except (asyncio.TimeoutError, _SlotBusy):
                return await self._busy(scope, receive, send)
            try:
                return await self._guarded(scope, receive, send, length, max_bytes, entry_id=entry_id)
            finally:
                semaphore.release()
        finally:
            if entry_id is not None:
                await asyncio.to_thread(self.registry.release_safely, entry_id)

    @staticmethod
    async def _busy(scope, receive, send):
        return await JSONResponse(BUSY_BODY, 503, headers={"Retry-After": "10"})(scope, receive, send)

    async def _reserve(self, entry_id: str | None, needed: int, reserve: int) -> bool:
        """Platz zusagen: plattformweit über die Registry, sonst nur in diesem Prozess."""
        def free() -> int:
            return shutil.disk_usage(tempfile.gettempdir()).free

        if self.registry is not None and entry_id is not None:
            return await asyncio.to_thread(self.registry.reserve, entry_id, needed, free_bytes=free, keep_free=reserve)
        if free() < self.reserved_bytes + needed + reserve:
            return False
        self.reserved_bytes += needed
        return True

    async def _guarded(self, scope, receive, send, length: int, max_bytes: int, *, entry_id: str | None):
        """Platz- und Byteprüfung während des Empfangs (für jeden POST unter path)."""
        is_upload = max_bytes == self.max_bytes
        copies = self.staging_copies if is_upload else 1
        needed = length * copies
        reserve = self.disk_reserve_bytes if is_upload else 256 * 1024**2
        if not await self._reserve(entry_id, needed, reserve):
            return await JSONResponse(STORAGE_BODY, 507)(scope, receive, send)
        local_reservation = needed if (self.registry is None or entry_id is None) else 0
        self.active += 1
        received = 0
        failure: tuple[int, dict] | None = None
        next_disk_check = 4 * 1024**2
        body_complete = False
        started = time.monotonic()
        timed = is_upload and (self.idle_timeout_seconds or self.max_seconds or self.min_bytes_per_second)

        def _timeout() -> MultiPartException:
            nonlocal failure
            failure = (408, TIMEOUT_BODY)
            return MultiPartException("Upload abgebrochen: Daten kamen zu langsam an")

        async def bounded_receive():
            nonlocal received, failure, next_disk_check, body_complete
            # Nur solange der Body noch läuft - danach wartet receive() bewusst auf das Trennen
            if timed and not body_complete:
                limits = [self.idle_timeout_seconds] if self.idle_timeout_seconds else []
                if self.max_seconds:
                    limits.append(self.max_seconds - (time.monotonic() - started))
                try:
                    if limits:
                        if min(limits) <= 0:
                            raise asyncio.TimeoutError
                        message = await asyncio.wait_for(receive(), timeout=min(limits))
                    else:
                        message = await receive()
                except asyncio.TimeoutError:
                    raise _timeout() from None
            else:
                message = await receive()
            if message["type"] == "http.request":
                body_complete = not message.get("more_body", False)
                received += len(message.get("body", b""))
                if received > max_bytes:
                    failure = (413, TOO_LARGE_BODY)
                    raise MultiPartException("Upload insgesamt zu gross")
                if timed and not body_complete and self.min_bytes_per_second:
                    # Mindestrate über die ganze bisherige Dauer (nach einer Anlaufzeit): ein
                    # tröpfelnder Client hält sonst mit einem Byte je Leerlauf-Frist einen Platz.
                    late = time.monotonic() - started - self.rate_grace_seconds
                    if late > 0 and received < self.min_bytes_per_second * late:
                        raise _timeout()
                if received >= next_disk_check:
                    next_disk_check = received + 4 * 1024**2
                    if shutil.disk_usage(tempfile.gettempdir()).free < min(reserve, 256 * 1024**2):
                        failure = (507, STORAGE_BODY)
                        raise MultiPartException("Zu wenig freier Speicher für den Upload")
            return message

        replaced = False

        async def bounded_send(message):
            nonlocal replaced
            if failure is None:
                await send(message)
                return
            # Abbruch beim Empfang: eigene Antwort mit stabilem Code statt der 400 des Parsers
            if message["type"] == "http.response.start":
                response = JSONResponse(failure[1], failure[0])
                await send({"type": "http.response.start", "status": failure[0], "headers": response.raw_headers})
            elif message["type"] == "http.response.body" and not replaced:
                replaced = True
                await send({"type": "http.response.body", "body": JSONResponse(failure[1]).body, "more_body": False})

        try:
            await self.app(scope, bounded_receive, bounded_send)
        finally:
            self.active -= 1
            self.reserved_bytes -= local_reservation


class _SlotBusy(Exception):
    """Kein Platz frei und keine Wartezeit konfiguriert."""
