"""Parser-Dienst (parser-worker, 1.14, Security-Register C-06): nimmt Anfragen über einen Unix-Socket
an und lässt jede Dekodierung in einem eingegrenzten Kindprozess laufen.

Schichten (von aussen nach innen):

1. Container (docker-compose*.yml): ``network_mode: none``, keine Datenbank, keine Secrets,
   read_only, ``cap_drop: ALL``, ``no-new-privileges``, pids-/Speicherlimit. Erreichbar nur über den
   Socket im gemeinsamen Verzeichnis (``PARSER_SOCKET_PATH``).
2. Dieser Prozess prüft jede Anfrage (Länge, Operation, Parameter) und jede Antwort (Schema), bevor
   sie weitergeht.
3. Kindprozesse (child.py): bereinigte Umgebung, eigener leerer Arbeitsordner, rlimits (Speicher,
   CPU, Dateigrösse, keine Core-Dumps), Landlock (nur Systempfade und Code lesen, kein TCP, keine
   Signale nach aussen) und seccomp (keine Sockets, kein exec). Ein Kind bearbeitet höchstens
   ``MAX_JOBS_PER_CHILD`` Aufträge und wird nach jedem Fehler, Zeitüberschreitung oder Absturz
   ersetzt (SIGKILL an die Prozessgruppe).

    python -m app.workers.parser_worker
"""

from __future__ import annotations

import logging
import os
import queue
import selectors
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from app.parser import memory, protocol

_logger = logging.getLogger("hocx.parser")

CHILD_SCRIPT = Path(__file__).with_name("child.py")
APP_PACKAGE_DIR = Path(__file__).resolve().parents[1]
MAX_JOBS_PER_CHILD = int(os.environ.get("PARSER_MAX_JOBS_PER_CHILD", "50"))
# Gewünschte Gleichzeitigkeit; serve() senkt sie, wenn das Container-Limit zu klein ist (memory.plan).
CONCURRENCY = max(1, int(os.environ.get("PARSER_CONCURRENCY", "2")))
# Höchstens so viele Verbindungen gleichzeitig in Bearbeitung (wartend + aktiv). 1.17: vorher 8 und
# sofort «busy» - bei sechs Aufrufer-Prozessen (Backend x2, job-worker, Connector, Abgabebox,
# Foto-Worker) mit je mehreren Threads lehnte der Dienst unter Last ganze Galerien ab («zu viele
# Verbindungen»). Seit 1.17 begrenzen die Aufrufer selbst (protocol.CLIENT_CONCURRENCY je Prozess),
# und eine Verbindung über dem Limit wartet bis CONNECTION_WAIT_SECONDS auf einen Platz, statt sofort
# abgelehnt zu werden. Wie viele so warten dürfen, begrenzt MAX_WAITING (Threads des Dienstes).
MAX_CONNECTIONS = max(CONCURRENCY, int(os.environ.get("PARSER_MAX_CONNECTIONS", "16")))
MAX_WAITING = max(0, int(os.environ.get("PARSER_MAX_WAITING", "32")))
CONNECTION_WAIT_SECONDS = float(os.environ.get("PARSER_CONNECTION_WAIT_SECONDS", "20"))
# Budget der Eingabe-Bytes, die der Dienst gerade liest oder hält (Speicher des Dienstes selbst); eine
# einzelne Datei darüber läuft allein. Den Dekodier-Speicher der Kinder begrenzt seit 1.15 das Budget
# nach geschätztem Bedarf (memory.py), nicht diese Zahl: ein kleines PNG kann dekodiert 600 MB belegen.
INFLIGHT_BYTES = int(os.environ.get("PARSER_INFLIGHT_MB", "48")) * 1024 * 1024
# Obergrenze des Adressraums je Kindprozess (RLIMIT_AS, virtuell). serve() senkt sie auf das, was im
# Container neben Dienst und übrigen Kindern frei ist (memory.plan): das Kind bekommt dann einen
# MemoryError («too_large»), bevor der cgroup-OOM den Container trifft.
CHILD_MEMORY_BYTES = int(os.environ.get("PARSER_CHILD_MEMORY_MB", "1536")) * 1024 * 1024
CHILD_CPU_SECONDS = 600
READ_TIMEOUT_SECONDS = 60.0
# Kindprozesse ohne Auftrag so lange behalten, danach beenden. Ein Kind, das nach einem Auftrag mehr
# als memory.CHILD_KEEP_BYTES belegt (glibc gibt Speicher grosser Fotos nicht zurück), wird sofort
# ersetzt (1.15).
CHILD_IDLE_SECONDS = float(os.environ.get("PARSER_CHILD_IDLE_SECONDS", "120"))
CHILD_START_TIMEOUT = 60.0


def _landlock_wanted() -> bool:
    return os.environ.get("PARSER_LANDLOCK", "1") != "0"


class ChildDied(Exception):
    pass


class ProbeInvalid(Exception):
    """probe-Antwort mit unerwartetem Fehler oder ausserhalb des Schemas: Kind nicht weiterverwenden."""


class ChildStartFailed(Exception):
    """Kindprozess startete nicht oder meldete sich nicht bereit - ein Problem des Dienstes (Kernel,
    Bibliotheken, Speicher), nie der Datei: der Aufrufer bekommt «busy» (= nicht verfügbar)."""


def child_ruleset(work_dir: Path) -> int:
    """Landlock-Regelsatz eines Kindes: Systempfade und Python lesen/ausführen, den Code-Ordner
    (/app/app) lesen, den eigenen Arbeitsordner lesen/schreiben - sonst nichts, kein TCP."""
    from app.services.documents import landlock, sandbox

    return landlock.build_ruleset(work_dir, read_paths=(str(APP_PACKAGE_DIR),), exec_paths=sandbox.PARSER_CONFINEMENT.exec_paths)


class Child:
    """Ein Kindprozess mit eigenem Arbeitsordner; spricht das Rahmenprotokoll über Pipes."""

    def __init__(self, work_root: Path, memory_bytes: int | None = None) -> None:
        from app.services.documents import landlock, sandbox

        self.work_dir = Path(tempfile.mkdtemp(prefix="child-", dir=work_root))
        self.jobs = 0
        self.last_used = time.monotonic()
        landlock_fd = None
        self.landlock = False
        if _landlock_wanted() and landlock.available():
            landlock_fd = child_ruleset(self.work_dir)
            self.landlock = True
        env = sandbox.minimal_env(self.work_dir, {
            "HOCX_PARSER_LANDLOCK": "1" if self.landlock else "0",
            "HOCX_PARSER_SECCOMP": os.environ.get("PARSER_SECCOMP", "1"),
            "OMP_NUM_THREADS": "1",
        })
        limits = sandbox.Limits(timeout_seconds=CHILD_CPU_SECONDS, memory_bytes=memory_bytes or CHILD_MEMORY_BYTES,
                                file_size_bytes=64 * 1024 * 1024, cpu_seconds=CHILD_CPU_SECONDS)
        preexec = sandbox._preexec(limits, landlock_fd)

        def apply() -> None:
            # Bei Speichermangel im Container zuerst das Kind beenden, nie den Dienst.
            try:
                fd = os.open("/proc/self/oom_score_adj", os.O_WRONLY)
                os.write(fd, b"1000")
                os.close(fd)
            except OSError:
                pass
            preexec()

        try:
            self.process = subprocess.Popen(
                [sys.executable, "-I", str(CHILD_SCRIPT)],
                cwd=self.work_dir,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=None,
                start_new_session=True,
                preexec_fn=apply,
                close_fds=True,
                pass_fds=(landlock_fd,) if landlock_fd is not None else (),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            shutil.rmtree(self.work_dir, ignore_errors=True)
            raise ChildStartFailed(type(exc).__name__) from exc
        finally:
            if landlock_fd is not None:
                os.close(landlock_fd)
        os.set_blocking(self.process.stdout.fileno(), False)
        os.set_blocking(self.process.stdin.fileno(), False)
        # Erst nach dem Laden der Bibliotheken und dem seccomp-Filter meldet das Kind «bereit»; die
        # Zeitgrenze einer Operation beginnt erst danach (ein langsamer Start ist nie Schuld der Datei).
        try:
            header, _blobs = self.exchange([], CHILD_START_TIMEOUT)
        except (TimeoutError, ChildDied, OSError, protocol.ProtocolError) as exc:
            self.kill()
            raise ChildStartFailed("Kindprozess meldete sich nicht bereit") from exc
        if header.get("ok") is not True or not (header.get("result") or {}).get("ready"):
            self.kill()
            raise ChildStartFailed("Kindprozess meldete sich nicht bereit")

    def died_from_sigkill(self) -> bool:
        """SIGKILL, den nicht der Dienst geschickt hat: cgroup-OOM des Containers - ein Problem des
        Dienstes, nicht der Datei (RLIMIT_AS liefert im Kind MemoryError statt SIGKILL). Kurz auf das
        Ende warten: die Pipe schliesst sich, bevor der Kernel den Exit-Status meldet (sonst galt ein
        OOM als «crashed», also als Fehler der Datei)."""
        try:
            return self.process.wait(timeout=2) == -signal.SIGKILL
        except subprocess.TimeoutExpired:
            return False

    def resident_bytes(self) -> int | None:
        return memory.resident_bytes(self.process.pid)

    def exchange(self, parts: list, timeout: float) -> tuple[dict[str, Any], list[bytes]]:
        """Rahmen (Kopf und Blöcke, ohne sie zusammenzukopieren) senden und Antwort lesen;
        TimeoutError bzw. ChildDied."""
        deadline = time.monotonic() + timeout
        out_fd = self.process.stdin.fileno()
        in_fd = self.process.stdout.fileno()
        pending_parts = [memoryview(part) for part in parts if len(part)]
        pending = pending_parts.pop(0) if pending_parts else None
        received = bytearray()
        needed: int | None = None
        selector = selectors.DefaultSelector()
        if pending is not None:
            selector.register(out_fd, selectors.EVENT_WRITE)
        selector.register(in_fd, selectors.EVENT_READ)
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                for key, _events in selector.select(min(remaining, 1.0)):
                    if key.fd == out_fd:
                        try:
                            written = os.write(out_fd, pending[: 1024 * 1024])
                        except BrokenPipeError as exc:
                            raise ChildDied from exc
                        pending = pending[written:]
                        if not pending:
                            if pending_parts:
                                pending = pending_parts.pop(0)
                            else:
                                selector.unregister(out_fd)
                    else:
                        chunk = os.read(in_fd, 1024 * 1024)
                        if not chunk:
                            raise ChildDied
                        received += chunk
                        if needed is None and len(received) >= 8:
                            needed = self._frame_length(received)
                        if needed is not None and len(received) >= needed:
                            if len(received) > needed:
                                raise ChildDied  # mehr als eine Antwort: Kind verhält sich falsch
                            view = memoryview(received)
                            position = 0

                            def reader(size: int) -> bytes:
                                nonlocal position
                                chunk_ = view[position: position + size]
                                position += len(chunk_)
                                return bytes(chunk_)

                            return protocol.read_frame(reader, max_header=protocol.MAX_RESPONSE_HEADER_BYTES, max_blob_total=protocol.MAX_OUTPUT_BYTES)
        finally:
            selector.close()

    @staticmethod
    def _frame_length(buffer: bytearray) -> int | None:
        """Gesamtlänge eines Antwortrahmens, sobald Kopf vollständig ist."""
        if buffer[:4] != protocol.MAGIC:
            raise ChildDied
        header_length = int.from_bytes(buffer[4:8], "big")
        if header_length > protocol.MAX_RESPONSE_HEADER_BYTES:
            raise ChildDied
        if len(buffer) < 8 + header_length:
            return None
        try:
            header, sizes = protocol._parse_header(bytes(buffer[8: 8 + header_length]), max_blob_total=protocol.MAX_OUTPUT_BYTES)
        except protocol.ProtocolError as exc:
            raise ChildDied from exc
        del header
        return 8 + header_length + sum(sizes)

    def kill(self) -> None:
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        for stream in (self.process.stdin, self.process.stdout):
            try:
                stream.close()
            except OSError:
                pass
        shutil.rmtree(self.work_dir, ignore_errors=True)


class Pool:
    """Feste Zahl Kindprozesse; ein Kind gehört während eines Auftrags genau einer Anfrage. Bildaufträge
    laufen erst, wenn ihr geschätzter Speicherbedarf ins Budget passt (memory.py)."""

    def __init__(self, size: int, work_root: Path, plan: memory.Plan | None = None) -> None:
        self.plan = plan or memory.plan(size, CHILD_MEMORY_BYTES, None)
        self.size = size
        self.work_root = work_root
        self.budget = memory.DecodeBudget(self.plan.budget_bytes)
        self.idle: queue.Queue[Child | None] = queue.Queue()
        for _ in range(size):
            self.idle.put(None)  # Platz; Kind entsteht bei Bedarf (kleiner Leerlauf-Speicher)
        self.stats = {"jobs": 0, "errors": 0, "timeouts": 0, "crashes": 0, "busy": 0, "start_failures": 0, "oom": 0, "replaced_large": 0}
        self._lock = threading.Lock()

    def _count(self, name: str) -> None:
        with self._lock:
            self.stats[name] += 1

    def _failure(self, child: Child, exc: BaseException, *, alone: bool = False) -> bytes:
        """Antwort nach Zeitüberschreitung oder Tod des Kindes (Kind wird ersetzt). Ein OOM-Kill ist
        «busy» (Dienst ausgelastet, später erneut), ausser der Auftrag lief allein: dann hat diese
        Datei den Speicher gesprengt - «crashed», damit Aufrufer sie nicht endlos wiederholen."""
        if isinstance(exc, TimeoutError):
            self._count("timeouts")
            child.kill()
            return protocol.encode_frame({"ok": False, "error": "timeout", "message": "Zeitlimit überschritten"})
        oom = child.died_from_sigkill()
        child.kill()
        if oom:
            self._count("oom")
            _logger.warning("Parser-Kindprozess vom Kernel beendet (Speicher des Containers%s)", ", Auftrag allein" if alone else "")
            if alone:
                return protocol.encode_frame({"ok": False, "error": "crashed", "message": "Speicher für diese Datei nicht ausreichend"})
            return protocol.encode_frame({"ok": False, "error": "busy", "message": "Speicher des Dienstes erschöpft"})
        self._count("crashes")
        return protocol.encode_frame({"ok": False, "error": "crashed", "message": "Verarbeitung abgebrochen"})

    def _estimate(self, child: Child, op: str, params: dict[str, Any], data: Any) -> int:
        """Speicherbedarf des Auftrags. Bildaufträge: zuerst ``probe`` im selben Kind (nur der Kopf,
        nie im Dienst selbst); ist die Datei kein lesbares Bild, gilt die Schätzung nach Bytes und der
        eigentliche Auftrag meldet den Fehler. Eine unerwartete oder ungültige probe-Antwort ist
        ProbeInvalid (Kind wird ersetzt, nie weiterverwendet). TimeoutError/ChildDied/OSError/
        ProtocolError gehen an den Aufrufer (wie beim Auftrag selbst)."""
        size = len(data)
        if op in memory.HEADER_ONLY_OPS:
            return memory.estimate(op, params, None, size)
        head = protocol.encode_head({"version": protocol.PROTOCOL_VERSION, "op": "probe", "params": {}}, [size])
        header, blobs = child.exchange([head, data], protocol.OP_TIMEOUTS["probe"])
        if header.get("ok") is not True:
            if header.get("error") not in protocol.EXPECTED_ERRORS:
                raise ProbeInvalid
            return memory.estimate(op, params, None, size)
        try:
            protocol.validate_result("probe", header.get("result"), blobs)
        except (protocol.ProtocolError, TypeError, ValueError) as exc:
            raise ProbeInvalid from exc
        return memory.estimate(op, params, header["result"], size)

    def handle(self, op: str, parts: list, params: dict[str, Any] | None = None) -> bytes:
        deadline = time.monotonic() + protocol.QUEUE_WAIT_SECONDS
        try:
            child = self.idle.get(timeout=protocol.QUEUE_WAIT_SECONDS)
        except queue.Empty:
            self._count("busy")
            return protocol.encode_frame({"ok": False, "error": "busy", "message": "Parser-Dienst ausgelastet"})
        keep: Child | None = None
        try:
            if child is None:
                try:
                    child = Child(self.work_root, self.plan.child_memory_bytes)
                except ChildStartFailed:
                    self._count("start_failures")
                    _logger.error("Parser-Kindprozess startet nicht")
                    return protocol.encode_frame({"ok": False, "error": "busy", "message": "Kindprozess startet nicht"})
            try:
                needed = self._estimate(child, op, params or {}, parts[-1] if len(parts) > 1 else b"")
            except (TimeoutError, ChildDied, OSError, protocol.ProtocolError) as exc:
                return self._failure(child, exc)
            except ProbeInvalid:
                self._count("errors")
                child.kill()  # nach unerwarteten Fehlern nie weiterverwenden
                return protocol.encode_frame({"ok": False, "error": "internal", "message": "Antwort des Kindprozesses ungültig"})
            if not self.budget.acquire(needed, deadline):
                self._count("busy")
                child.last_used = time.monotonic()
                keep = child
                return protocol.encode_frame({"ok": False, "error": "busy", "message": "Parser-Dienst ausgelastet (Speicher)"})
            alone = self.budget.running == 1
            try:
                header, blobs = child.exchange(parts, protocol.OP_TIMEOUTS[op])
            except (TimeoutError, ChildDied, OSError, protocol.ProtocolError) as exc:
                return self._failure(child, exc, alone=alone and self.budget.running == 1)
            finally:
                self.budget.release(needed)
            child.jobs += 1
            self._count("jobs")
            try:
                if header.get("ok") is True:
                    protocol.validate_result(op, header.get("result"), blobs)
                    response = protocol.encode_frame({"ok": True, "result": header["result"]}, blobs)
                else:
                    code = header.get("error") if header.get("error") in protocol.ERROR_CODES else "internal"
                    response = protocol.encode_frame({"ok": False, "error": code, "message": str(header.get("message") or "")[:200]})
            except (protocol.ProtocolError, TypeError, ValueError):
                self._count("errors")
                child.kill()
                return protocol.encode_frame({"ok": False, "error": "internal", "message": "Antwort des Kindprozesses ungültig"})
            del blobs
            resident = child.resident_bytes()
            if header.get("ok") is not True and header.get("error") not in protocol.EXPECTED_ERRORS:
                self._count("errors")
                child.kill()  # nach unerwarteten Fehlern nie weiterverwenden
            elif child.jobs >= MAX_JOBS_PER_CHILD:
                child.kill()
            elif resident is not None and resident > memory.CHILD_KEEP_BYTES:
                # Restspeicher eines grossen Bildes nicht im Leerlauf behalten (1.15)
                self._count("replaced_large")
                child.kill()
            else:
                child.last_used = time.monotonic()
                keep = child
            return response
        except Exception:
            if child is not None:
                child.kill()
            raise
        finally:
            self.idle.put(keep)

    def reap_idle(self) -> None:
        """Kinder beenden, die länger als CHILD_IDLE_SECONDS keinen Auftrag hatten."""
        now = time.monotonic()
        for _ in range(self.size):
            try:
                child = self.idle.get_nowait()
            except queue.Empty:
                return
            if child is not None and now - child.last_used > CHILD_IDLE_SECONDS:
                child.kill()
                child = None
            self.idle.put(child)

    def close(self) -> None:
        while True:
            try:
                child = self.idle.get_nowait()
            except queue.Empty:
                return
            if child is not None:
                child.kill()


class _Handler(socketserver.BaseRequestHandler):
    server: "ParserServer"

    def handle(self) -> None:
        connection: socket.socket = self.request
        if not self.server.acquire_connection():
            self._send(connection, protocol.encode_frame({"ok": False, "error": "busy", "message": "zu viele Verbindungen"}))
            return
        try:
            deadline = time.monotonic() + READ_TIMEOUT_SECONDS

            def receive(size: int) -> bytes:
                # Eine Frist für die ganze Anfrage (nicht je recv): ein langsamer Absender hält keinen Platz
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Anfrage zu langsam")
                connection.settimeout(remaining)
                return connection.recv(size)

            try:
                header, sizes = protocol.read_header(receive, max_header=protocol.MAX_REQUEST_HEADER_BYTES, max_blob_total=protocol.MAX_INPUT_BYTES)
            except (protocol.ProtocolError, OSError) as exc:
                self._send(connection, protocol.encode_frame({"ok": False, "error": "bad_request", "message": str(exc)[:200]}))
                return
            size = sum(sizes)
            if not self.server.reserve(size):
                self._send(connection, protocol.encode_frame({"ok": False, "error": "busy", "message": "Parser-Dienst ausgelastet"}))
                return
            try:
                try:
                    blobs = [protocol.read_exactly(receive, blob_size) for blob_size in sizes]
                    op, params, data = protocol.check_request(header, blobs)
                except (protocol.ProtocolError, OSError) as exc:
                    self._send(connection, protocol.encode_frame({"ok": False, "error": "bad_request", "message": str(exc)[:200]}))
                    return
                head = protocol.encode_head({"version": protocol.PROTOCOL_VERSION, "op": op, "params": params}, [len(data)])
                del blobs
                response = self.server.pool.handle(op, [head, data], params)
                del data
            finally:
                self.server.release(size)
            self._send(connection, response)
        except Exception:  # noqa: BLE001 - Dienst läuft weiter; nur Typ ins Log
            _logger.exception("Parser-Anfrage fehlgeschlagen")
            self._send(connection, protocol.encode_frame({"ok": False, "error": "internal", "message": "interner Fehler"}))
        finally:
            self.server.connections.release()

    @staticmethod
    def _send(connection: socket.socket, payload: bytes) -> None:
        try:
            connection.settimeout(READ_TIMEOUT_SECONDS)
            connection.sendall(payload)
        except OSError:
            pass


class ParserServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = False
    # listen()-Rückstau: Standard 5 - bei vielen gleichzeitigen Aufrufern scheiterte schon connect()
    request_queue_size = 64

    def __init__(self, path: str, pool: Pool) -> None:
        self.pool = pool
        self.connections = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._waiting = 0
        self._waiting_lock = threading.Lock()
        self._inflight = 0
        self._inflight_lock = threading.Condition()
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_socket() or target.exists():
            target.unlink()  # Rest eines früheren Laufs
        super().__init__(path, _Handler)
        os.chmod(path, 0o660)  # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- Socket: Clients der Container-Gruppe brauchen Schreibrecht zum Verbinden, Andere nichts


    def acquire_connection(self) -> bool:
        """Platz für eine Verbindung: sofort, sonst bis CONNECTION_WAIT_SECONDS warten (Warteschlange).
        Warten höchstens MAX_WAITING Verbindungen, bekommen die übrigen sofort «busy»."""
        if self.connections.acquire(blocking=False):
            return True
        with self._waiting_lock:
            if self._waiting >= MAX_WAITING:
                return False
            self._waiting += 1
        try:
            return self.connections.acquire(timeout=CONNECTION_WAIT_SECONDS)
        finally:
            with self._waiting_lock:
                self._waiting -= 1

    def reserve(self, size: int) -> bool:
        """Wartet höchstens QUEUE_WAIT_SECONDS auf Platz im Speicherbudget."""
        deadline = time.monotonic() + protocol.QUEUE_WAIT_SECONDS
        with self._inflight_lock:
            while self._inflight and self._inflight + size > INFLIGHT_BYTES:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._inflight_lock.wait(remaining)
            self._inflight += size
            return True

    def release(self, size: int) -> None:
        with self._inflight_lock:
            self._inflight -= size
            self._inflight_lock.notify_all()


def serve(path: str | None = None, *, ready: threading.Event | None = None, stop: threading.Event | None = None) -> None:
    """Startet den Dienst (blockiert). ``stop``: für Tests (sonst SIGTERM)."""
    path = path or protocol.socket_path()
    work_root = Path(tempfile.mkdtemp(prefix="hocx-parser-"))
    plan = memory.plan(CONCURRENCY, CHILD_MEMORY_BYTES, memory.container_limit_bytes())
    pool = Pool(plan.concurrency, work_root, plan)
    server = ParserServer(path, pool)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True)
    thread.start()
    _logger.info(
        "Parser-Dienst bereit auf %s (%d Plätze, Speicherlimit %s MB, Dekodier-Budget %d MB, Adressraum je Kind %d MB)",
        path, plan.concurrency, plan.limit_bytes // memory.MB if plan.limit_bytes else "-", plan.budget_bytes // memory.MB,
        plan.child_memory_bytes // memory.MB,
    )
    if plan.concurrency < CONCURRENCY:
        _logger.warning("Parser-Dienst: PARSER_CONCURRENCY=%d passt nicht ins Speicherlimit, %d Plätze", CONCURRENCY, plan.concurrency)
    if ready is not None:
        ready.set()
    finished = stop or threading.Event()
    if stop is None:
        signal.signal(signal.SIGTERM, lambda *_: finished.set())
        signal.signal(signal.SIGINT, lambda *_: finished.set())
    try:
        while not finished.wait(min(30.0, max(1.0, CHILD_IDLE_SECONDS / 4))):
            pool.reap_idle()
    finally:
        server.shutdown()
        server.server_close()
        pool.close()
        try:
            Path(path).unlink()
        except OSError:
            pass
        shutil.rmtree(work_root, ignore_errors=True)
