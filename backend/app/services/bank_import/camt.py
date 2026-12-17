"""camt.053/054-Import (F6, 1.18): liest einen hochgeladenen Kontoauszug im Webprozess, parst ihn
aber in einem **isolierten Kindprozess** (``bank_import_entry.py``) mit bereinigter Umgebung,
``python -I -B``, rlimits (Adressraum, CPU-Zeit, Dateigrösse 0), Wanduhr-Timeout mit SIGKILL an die
Prozessgruppe, Landlock und seccomp (Muster: ``services/tabular_import.py``, ``app/parser``).

Die Datei geht nur über stdin in den Kindprozess - **sie wird nie auf die Platte geschrieben** (der
Arbeitsordner hat RLIMIT_FSIZE 0 und bleibt leer). Gelesen wird mit ``defusedxml`` (keine DTD, keine
Entitäten, keine externen Verweise): XXE, «Billion Laughs» und externe DTDs sind damit ausgeschlossen.

Nur Namespaces ``camt.053.001.08`` und ``camt.054.001.08`` (SPS 2026); jede andere Version ergibt
den Fehler ``unsupported_version``. Alle erwarteten Ablehnungen sind ``CamtImportError``
(``ValueError`` -> keine Fehlerprotokoll-Zeile); die Route antwortet 400/503 mit ``{code, message}``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from app.parser import seccomp
from app.services.documents import landlock
from app.services.documents.sandbox import _interpreter_paths

if sys.platform != "win32":
    import resource

_logger = logging.getLogger(__name__)

MAX_CAMT_BYTES = 10 * 1024 * 1024          # ≤ 10 MB
MAX_ENTRIES = 20_000                       # ≤ 20'000 Buchungen
CAMT_TIMEOUT_SECONDS = 20.0
CAMT_MEMORY_LIMIT_BYTES = 512 * 1024 * 1024
CAMT_CPU_SECONDS = 25
# JSON-Ausgabe des Kindes: bis zu 20'000 Zeilen à ~1 KB; grosszügig begrenzt.
STDOUT_LIMIT = 32 * 1024 * 1024
STDERR_LIMIT = 4096
CHILD_MAX_OPEN_FILES = 64
MAX_CONCURRENT_PARSES = 2
SLOT_WAIT_SECONDS = 2.0

_ENTRY_SOURCE = Path(__file__).with_name("bank_import_entry.py").read_text(encoding="utf-8")
_STDERR_CODE = re.compile(r"^[A-Za-z_]+(: [a-z_]+)?$")
_parse_slots = threading.BoundedSemaphore(MAX_CONCURRENT_PARSES)


class CamtImportError(ValueError):
    """Erwartete Ablehnung einer Datei (ValueError-Konvention: kein Eintrag im Fehlerprotokoll)."""

    status_code = 400

    def __init__(self, code: str, message: str, **params: int | str) -> None:
        super().__init__(message)
        self.code = code
        self.params = params

    def detail(self) -> dict:
        return {"code": self.code, "message": str(self), "params": dict(self.params)}


class CamtBusy(CamtImportError):
    status_code = 503

    def __init__(self) -> None:
        super().__init__("camt_busy", "Server ist gerade ausgelastet - bitte in Kürze erneut versuchen.")


@dataclass(frozen=True)
class CamtStatement:
    format: str
    message_id: str | None
    account_ibans: list[str]
    period_from: str | None
    period_to: str | None
    lines: list[dict]


# ── Kindprozess ────────────────────────────────────────────────────────────────────────────


def _child_env(work_dir: str) -> dict[str, str]:
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": work_dir,
        "TMPDIR": work_dir,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_THREAD_LIMIT": "1",
    }


def _preexec(landlock_fd: int | None):
    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (CAMT_MEMORY_LIMIT_BYTES, CAMT_MEMORY_LIMIT_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (CAMT_CPU_SECONDS, CAMT_CPU_SECONDS))
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))  # schreibt keine Dateien
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_NOFILE, (CHILD_MAX_OPEN_FILES, CHILD_MAX_OPEN_FILES))
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
        if landlock_fd is not None:
            landlock.restrict_self(landlock_fd)

    return apply


_landlock_warned = False


def _landlock_ruleset(work_dir: Path) -> int | None:
    global _landlock_warned
    if landlock.available():
        return landlock.build_ruleset(work_dir, exec_paths=_interpreter_paths())
    if not _landlock_warned:
        _landlock_warned = True
        _logger.warning("camt-Import: Landlock nicht verfügbar, Kindprozess nur mit rlimits isoliert")
    return None


def _kill_group(process: subprocess.Popen) -> None:
    if process.returncode is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _read_bounded(stream, limit: int, sink: list[bytes], *, keep_tail: bool = False) -> None:
    kept = bytearray()
    overflow = False
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            if keep_tail:
                kept += chunk
                if len(kept) > limit:
                    del kept[: len(kept) - limit]
            elif len(kept) + len(chunk) > limit:
                overflow = True
                kept += chunk[: max(0, limit - len(kept))]
            else:
                kept += chunk
    finally:
        stream.close()
        sink.append(bytes(kept))
        if overflow:
            sink.append(b"")  # Marker: Ausgabe zu gross


def _write_stdin(stream, data: bytes) -> None:
    try:
        stream.write(data)
    except (BrokenPipeError, OSError):
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _run_child(data: bytes, *, timeout: float) -> dict:
    seccomp_program = seccomp.program_text() if seccomp.supported() else ""
    args = [
        sys.executable, "-I", "-B", "-W", "ignore", "-c", _ENTRY_SOURCE,
        str(MAX_CAMT_BYTES), str(MAX_ENTRIES), seccomp_program,
    ]
    with tempfile.TemporaryDirectory(prefix="hocx-camt-") as work_dir:
        landlock_fd = _landlock_ruleset(Path(work_dir))
        try:
            process = subprocess.Popen(
                args,
                cwd=work_dir,
                env=_child_env(work_dir),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                preexec_fn=_preexec(landlock_fd) if sys.platform != "win32" else None,
                close_fds=True,
                pass_fds=(landlock_fd,) if landlock_fd is not None else (),
            )
        finally:
            if landlock_fd is not None:
                os.close(landlock_fd)
        out: list[bytes] = []
        err: list[bytes] = []
        threads: list[threading.Thread] = []
        try:
            threads = [
                threading.Thread(target=_write_stdin, args=(process.stdin, data), daemon=True),
                threading.Thread(target=_read_bounded, args=(process.stdout, STDOUT_LIMIT, out), daemon=True),
                threading.Thread(target=_read_bounded, args=(process.stderr, STDERR_LIMIT, err), kwargs={"keep_tail": True}, daemon=True),
            ]
            for thread in threads:
                thread.start()
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                raise CamtImportError("camt_timeout", "Der Kontoauszug konnte nicht rechtzeitig gelesen werden (zu umfangreich oder beschädigt).") from exc
        finally:
            _kill_group(process)
            process.wait()
            for thread in threads:
                if thread.is_alive():
                    thread.join(timeout=5)

    stderr_lines = (err[0] if err else b"").decode("utf-8", "replace").strip().splitlines()
    stderr_code = stderr_lines[-1].strip() if stderr_lines else ""
    if not _STDERR_CODE.match(stderr_code):
        stderr_code = ""
    if len(out) > 1:
        raise CamtImportError("camt_too_large", "Der Kontoauszug ist zu umfangreich.")
    if process.returncode != 0:
        _map_failure(stderr_code, process.returncode)
    try:
        result = json.loads(out[0].decode("utf-8")) if out else None
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise CamtImportError("camt_invalid", "Der Kontoauszug ist beschädigt oder keine gültige camt-Datei.") from exc
    if not isinstance(result, dict) or not isinstance(result.get("lines"), list):
        raise CamtImportError("camt_invalid", "Der Kontoauszug ist beschädigt oder keine gültige camt-Datei.")
    return result


def _map_failure(stderr_code: str, returncode: int) -> None:
    if stderr_code == "LimitExceeded: too_many_entries":
        raise CamtImportError("camt_too_many_entries", "Der Kontoauszug hat zu viele Buchungen.", max=MAX_ENTRIES)
    if stderr_code in ("LimitExceeded: too_large", "MemoryError") or returncode < 0:
        # Negativer Code: vom Kernel beendet (RLIMIT_CPU/AS) - typisch für XML-Bomben.
        raise CamtImportError("camt_too_large", "Der Kontoauszug ist zu gross oder zu umfangreich.", max_mb=MAX_CAMT_BYTES // 1024 // 1024)
    if stderr_code == "ParseError: unsupported_version":
        raise CamtImportError("camt_unsupported_version", "Nur camt.053.001.08 und camt.054.001.08 werden unterstützt.")
    if stderr_code == "ParseError: forbidden_xml":
        raise CamtImportError("camt_forbidden_xml", "Die Datei enthält nicht erlaubte XML-Konstrukte (DTD/Entitäten/externe Verweise).")
    if stderr_code.startswith("ParseError"):
        raise CamtImportError("camt_invalid", "Der Kontoauszug ist beschädigt oder keine gültige camt-Datei.")
    _logger.info("camt-Import: Datei nicht lesbar (%s, Exit %s)", stderr_code or "unbekannt", returncode)
    raise CamtImportError("camt_invalid", "Der Kontoauszug ist beschädigt oder keine gültige camt-Datei.")


# ── Öffentliche API ──────────────────────────────────────────────────────────────────────────


def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_camt(data: bytes, *, timeout: float = CAMT_TIMEOUT_SECONDS) -> CamtStatement:
    """Parst eine camt.053/054-Datei im isolierten Kindprozess. Wirft ``CamtImportError`` bei zu
    grosser Datei, Timeout, unerlaubter Version oder beschädigtem XML; ``CamtBusy`` ohne freien Platz."""
    if not data or not data.strip():
        raise CamtImportError("camt_empty", "Die Datei ist leer.")
    if len(data) > MAX_CAMT_BYTES:
        raise CamtImportError("camt_too_large", "Die Datei ist zu gross.", max_mb=MAX_CAMT_BYTES // 1024 // 1024)
    if not _parse_slots.acquire(timeout=SLOT_WAIT_SECONDS):
        raise CamtBusy()
    try:
        result = _run_child(data, timeout=timeout)
    finally:
        _parse_slots.release()
    return CamtStatement(
        format=str(result.get("format") or ""),
        message_id=result.get("message_id"),
        account_ibans=[str(i) for i in (result.get("account_ibans") or []) if i],
        period_from=result.get("period_from"),
        period_to=result.get("period_to"),
        lines=[line for line in result["lines"] if isinstance(line, dict)],
    )
