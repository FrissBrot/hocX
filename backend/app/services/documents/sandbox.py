"""Isolierte Ausführung von Konvertierung, Parsern und OCR für nicht vertrauenswürdige Dokumente.

Jeder Aufruf ist ein eigener Kindprozess (eigene Prozessgruppe) mit
- Wanduhr-Timeout (danach SIGKILL an die ganze Prozessgruppe, auch an LibreOffice-Helfer),
- RLIMIT_CPU, RLIMIT_AS (Adressraum), RLIMIT_FSIZE (max. Dateigrösse), keine Core-Dumps,
- bereinigter Umgebung (keine DB-URLs, Secrets oder Speicher-Zugangsdaten) und
- einem eigenen, leeren Arbeitsordner, in dem nur die Eingabedatei liegt.

Dazu grenzt Landlock (landlock.py) den Kindprozess ein, wo der Kernel es kann: kein Zugriff auf
/run/secrets, die Speicherpfade und fremde Arbeitsordner, kein TCP (media-worker immer, document-
worker ab 1.9.1, ``document_confinement``). Mehr Isolation (eigener Netzwerk-Namespace, seccomp)
bräuchte Container-Rechte; sie kommt aus dem Deployment: document- und media-worker laufen
read_only, ohne Capabilities, in internen Netzen ohne Internetzugang (docker-compose*.yml).
Ausgaben des Kindprozesses werden nie mit Dokumentinhalt protokolliert - nur gekürzte stderr-
Zeilen für Fehlermeldungen."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from app.services.documents import landlock

STDERR_LIMIT = 2000


class SandboxError(Exception):
    """Kindprozess ist fehlgeschlagen (Exit-Code != 0)."""


class SandboxTimeout(SandboxError):
    """Kindprozess hat das Zeitlimit überschritten und wurde beendet."""


@dataclass(frozen=True)
class Confinement:
    """Landlock-Ausnahmen eines Aufrufs (landlock.build_ruleset): ``read_paths`` nur lesen,
    ``socket_dirs`` nur Unix-Sockets anlegen/entfernen. Ohne Angaben: Systempfade und Arbeitsordner."""

    read_paths: tuple[str, ...] = ()
    # wie Systempfade lesen und ausführen (Python-Installation ausserhalb von /usr, siehe unten)
    exec_paths: tuple[str, ...] = ()
    socket_dirs: tuple[str, ...] = ()


# Code-Ordner der App (/app/app im Image): die Python-Parser (sandbox_entry.py) importieren daraus.
# Nie /app selbst - darunter hängen die Speicherpfade (/app/storage, /app/storage-local, ...).
APP_PACKAGE_DIR = Path(__file__).resolve().parents[2]
# Werkzeuge ohne Zusatzbedarf (pdftoppm, tesseract, ffmpeg)
TOOL_CONFINEMENT = Confinement()
# LibreOffice legt seine Einzelinstanz-Pipe (Unix-Socket) fest unter /tmp an.
OFFICE_CONFINEMENT = Confinement(socket_dirs=("/tmp",))


def _interpreter_paths() -> tuple[str, ...]:
    """Installation des Python-Interpreters, falls sie nicht unter den Systempfaden liegt (im Image
    /usr/local, in der CI z. B. /opt/hostedtoolcache/Python/...): ohne sie kann der Parser-Prozess
    sys.executable und die Standardbibliothek nicht laden. Nie ein Vorfahre des Code-Ordners oder
    einer Speicherwurzel (sonst wären /app bzw. Speicherpfade lesbar) und nie die Wurzel."""
    from app.core.config import settings

    protected = [APP_PACKAGE_DIR]
    for name in ("storage_root", "export_root", "upload_root", "thumbnail_root", "abgabebox_storage_root",
                 "video_cache_root", "storage_work_root"):
        value = getattr(settings, name, "")
        if value:
            protected.append(Path(value).resolve())
    paths: list[str] = []
    for prefix in dict.fromkeys((sys.base_prefix, sys.prefix)):
        candidate = Path(prefix).resolve()
        if candidate == Path("/") or any(path.is_relative_to(candidate) for path in protected):
            continue
        if any(candidate.is_relative_to(system) for system in landlock.SYSTEM_READ_PATHS):
            continue
        paths.append(str(candidate))
    return tuple(paths)


PARSER_CONFINEMENT = Confinement(read_paths=(str(APP_PACKAGE_DIR),), exec_paths=_interpreter_paths())


def document_confinement(confinement: Confinement) -> Confinement | bool:
    """Dokument-Aufrufe (document-worker, Security-Audit 2026-11-28 C-01): mit Landlock
    eingegrenzt, wenn der Kernel es kann. Ohne Landlock (alter Kernel, nicht aktiviert) wie vor
    1.9.1 nur Limits, bereinigte Umgebung und eigener Arbeitsordner - die Dokumentverarbeitung
    fällt auf solchen Hosts nicht aus; der document-worker meldet das einmal im Fehlerprotokoll."""
    return confinement if landlock.available() else False


@dataclass(frozen=True)
class Limits:
    timeout_seconds: float
    memory_bytes: int
    file_size_bytes: int = 512 * 1024 * 1024
    # CPU-Sekunden; Standard Wanduhr + 5 s. Mehrere Threads (ffmpeg -threads 2) brauchen mehr.
    cpu_seconds: int | None = None


def _preexec(limits: Limits, landlock_fd: int | None = None):
    def apply() -> None:
        import resource

        cpu = limits.cpu_seconds or int(limits.timeout_seconds) + 5
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        resource.setrlimit(resource.RLIMIT_AS, (limits.memory_bytes, limits.memory_bytes))
        resource.setrlimit(resource.RLIMIT_FSIZE, (limits.file_size_bytes, limits.file_size_bytes))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if landlock_fd is not None:
            landlock.restrict_self(landlock_fd)

    return apply


def minimal_env(work_dir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin:/usr/lib/libreoffice/program",
        "HOME": str(work_dir),
        "TMPDIR": str(work_dir),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        # Kein Thread-Pool je CPU-Kern - der Worker hat ein festes CPU-Budget.
        "OMP_THREAD_LIMIT": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if extra:
        env.update(extra)
    return env


@dataclass(frozen=True)
class CaptureLimits:
    """Obergrenzen für das Mitlesen der Ausgaben (media-worker, Review N5): ffmpeg schreibt bei
    kaputten Videos je Bild eine Warnung nach stderr - ungebremst gesammelt, wüchse das im
    Worker-Speicher. stdout behält die ersten ``stdout_bytes``, stderr die letzten
    ``stderr_bytes``; der Rest wird gelesen und verworfen (sonst blockierte der Kindprozess)."""

    stdout_bytes: int
    stderr_bytes: int = 64 * 1024


def _drain(stream, limit: int, *, keep_tail: bool, sink: list[bytes]) -> None:
    kept = bytearray()
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            if keep_tail:
                kept += chunk
                if len(kept) > limit:
                    del kept[: len(kept) - limit]
            elif len(kept) < limit:
                kept += chunk[: limit - len(kept)]
    finally:
        stream.close()
        sink.append(bytes(kept))


def _run_bounded(process: subprocess.Popen, limits: Limits, capture: CaptureLimits) -> tuple[bytes, bytes]:
    import threading

    out: list[bytes] = []
    err: list[bytes] = []
    readers = [
        threading.Thread(target=_drain, args=(process.stdout, capture.stdout_bytes), kwargs={"keep_tail": False, "sink": out}, daemon=True),
        threading.Thread(target=_drain, args=(process.stderr, capture.stderr_bytes), kwargs={"keep_tail": True, "sink": err}, daemon=True),
    ]
    for reader in readers:
        reader.start()
    try:
        process.wait(timeout=limits.timeout_seconds)
    except subprocess.TimeoutExpired:
        _kill_group(process)
        process.wait()
        for reader in readers:
            reader.join(timeout=5)
        raise
    for reader in readers:
        reader.join()
    return (out[0] if out else b""), (err[0] if err else b"")


def run(
    args: list[str],
    *,
    work_dir: Path,
    limits: Limits,
    env: dict[str, str] | None = None,
    capture: CaptureLimits | None = None,
    confine: bool | Confinement = False,
) -> subprocess.CompletedProcess:
    """``confine``: Kindprozess per Landlock auf Systempfade (lesen) und ``work_dir`` eingrenzen,
    ohne Netz (landlock.py); eine ``Confinement`` nennt zusätzliche Ausnahmen. Fehlt Landlock,
    wirft das OSError statt ungeschützt zu starten."""
    landlock_fd = None
    if confine:
        rules = confine if isinstance(confine, Confinement) else Confinement()
        landlock_fd = landlock.build_ruleset(work_dir, read_paths=rules.read_paths, exec_paths=rules.exec_paths, socket_dirs=rules.socket_dirs)
    try:
        process = subprocess.Popen(
            args,
            cwd=work_dir,
            env=env if env is not None else minimal_env(work_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            preexec_fn=_preexec(limits, landlock_fd) if sys.platform != "win32" else None,
            close_fds=True,
            pass_fds=(landlock_fd,) if landlock_fd is not None else (),
        )
    finally:
        if landlock_fd is not None:
            os.close(landlock_fd)
    try:
        if capture is not None:
            stdout, stderr = _run_bounded(process, limits, capture)
        else:
            stdout, stderr = process.communicate(timeout=limits.timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        _kill_group(process)
        if capture is None:
            process.communicate()
        raise SandboxTimeout(f"Zeitlimit von {int(limits.timeout_seconds)} s überschritten") from exc
    finally:
        # Hängengebliebene Helfer (z. B. oosplash) der Gruppe nie überleben lassen.
        _kill_group(process, only_if_alive=False)
    if process.returncode != 0:
        message = (stderr or b"").decode("utf-8", "replace").strip()[-STDERR_LIMIT:]
        raise SandboxError(f"Exit-Code {process.returncode}: {message}" if message else f"Exit-Code {process.returncode}")
    return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def _kill_group(process: subprocess.Popen, *, only_if_alive: bool = True) -> None:
    if only_if_alive and process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def python_entry_args(*arguments: str) -> list[str]:
    """Aufruf von sandbox_entry.py im selben Interpreter im isolierten Modus (-I: keine
    Umgebungsvariablen PYTHON*, keine Benutzer-site-packages); den App-Pfad ergänzt das Skript
    selbst."""
    return [sys.executable, "-I", str(Path(__file__).with_name("sandbox_entry.py")), *arguments]
