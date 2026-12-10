"""Plattformweite Upload-Plätze der Abgabebox: Platzreserve und Plätze je Absender über alle Worker.

Security-Review 1.10 (Folgerunde): ``UploadAdmissionMiddleware`` zählte den zugesagten Platz nur im
eigenen Prozess - zwei uvicorn-Worker sahen die Reservierungen des anderen nicht, und eine Grenze je
Absender gab es gar nicht. Die Abgabebox hat kein Redis (nur Postgres, und eine DB-Verbindung je
Upload-Annahme wäre bei erschöpftem Pool selbst ein Engpass); beide Worker teilen sich aber das
/tmp-Volume (``abgabebox_upload_tmp``). Der Zustand liegt deshalb als kleine JSON-Datei dort,
geschützt mit ``fcntl.flock``.

Jeder Eintrag trägt PID und Startzeit seines Prozesses (``/proc/<pid>/stat``, Feld 22): stirbt ein
Worker mitten im Upload (OOM-Kill, Neustart), räumt die nächste Annahme seine Einträge weg - auch
wenn nach einem Container-Neustart dieselbe PID wieder vergeben ist. Zusätzlich verfällt jeder
Eintrag nach ``max_age_seconds`` (Rückfallebene, falls /proc nicht lesbar ist).

Die Absenderquelle wird nur als gekürzter SHA-256 gespeichert, nie als IP-Adresse (Datenschutz).
Alle Methoden blockieren kurz (Datei-Sperre) und laufen deshalb über ``asyncio.to_thread``.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import secrets
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

_STATE_FILE = "state.json"
_LOCK_FILE = "state.lock"


def source_fingerprint(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8", "replace")).hexdigest()[:32]


def _process_start(pid: int) -> str | None:
    """Startzeit des Prozesses in Ticks seit dem Systemstart, None wenn er nicht (mehr) existiert."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    # comm (Feld 2) kann Leerzeichen und Klammern enthalten: ab der letzten ")" zählen (Feld 3 = Index 0)
    fields = data[data.rfind(b")") + 2:].split()
    return fields[19].decode("ascii", "replace") if len(fields) > 19 else None


def _process_alive(pid: int, start: str | None) -> bool:
    # Startzeit nur vergleichen, wenn sie lesbar ist (sonst z. B. /proc mit hidepid: jeder Eintrag
    # gälte als tot und die Grenzen griffen nie) - dann os.kill plus max_age_seconds
    if start is not None and Path("/proc/self/stat").exists():
        return _process_start(pid) == start
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class UploadRegistry:
    def __init__(self, directory: str | Path, *, max_age_seconds: float):
        self.directory = Path(directory)
        self.max_age_seconds = max_age_seconds
        self._identity: tuple[int, str | None] | None = None
        self._pending_release: set[str] = set()

    def _me(self) -> tuple[int, str | None]:
        pid = os.getpid()
        if self._identity is None or self._identity[0] != pid:
            self._identity = (pid, _process_start(pid))
        return self._identity

    @contextmanager
    def _locked(self) -> Iterator[dict]:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(self.directory / _LOCK_FILE, "a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                entries = self._load()
                before = len(entries)
                self._prune(entries)
                snapshot = json.dumps(entries, sort_keys=True)
                yield entries
                if len(entries) != before or json.dumps(entries, sort_keys=True) != snapshot:
                    self._save(entries)
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def _load(self) -> dict:
        try:
            data = json.loads((self.directory / _STATE_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, entries: dict) -> None:
        target = self.directory / _STATE_FILE
        temporary = self.directory / f"{_STATE_FILE}.{os.getpid()}.tmp"
        temporary.write_text(json.dumps(entries), encoding="utf-8")
        os.replace(temporary, target)

    def _prune(self, entries: dict) -> None:
        now = time.time()
        alive: dict[tuple[int, str | None], bool] = {}
        for entry_id, entry in list(entries.items()):
            if not isinstance(entry, dict):
                del entries[entry_id]
                continue
            key = (int(entry.get("pid", 0)), entry.get("start"))
            if key not in alive:
                alive[key] = _process_alive(*key)
            if not alive[key] or now - float(entry.get("created", 0)) > self.max_age_seconds:
                del entries[entry_id]

    def register(
        self, source: str, *, per_source_max: int | None, link: str | None = None, per_link_max: int | None = None,
        total_max: int | None = None,
    ) -> str | None:
        """Neuer Platz für ``source`` (Rohschlüssel, wird hier gehasht); None, wenn der Absender schon
        ``per_source_max``, der Abgabe-Link (``link``, ebenfalls gehasht) schon ``per_link_max`` oder
        die Plattform schon ``total_max`` Uploads annimmt."""
        fingerprint = source_fingerprint(source)
        link_fingerprint = source_fingerprint(f"link:{link}") if link else ""
        pid, start = self._me()
        entry_id: str | None = None
        with self._locked() as entries:
            drained = self._drain_pending(entries)
            if total_max is not None and len(entries) >= total_max:
                pass
            elif per_source_max is not None and sum(1 for e in entries.values() if e.get("source") == fingerprint) >= per_source_max:
                pass
            elif link_fingerprint and per_link_max is not None and sum(
                1 for e in entries.values() if e.get("link") == link_fingerprint
            ) >= per_link_max:
                pass
            else:
                entry_id = secrets.token_hex(8)
                entries[entry_id] = {"pid": pid, "start": start, "source": fingerprint, "link": link_fingerprint, "bytes": 0,
                                     "created": time.time()}
        self._pending_release -= drained  # erst nach erfolgreichem Speichern vergessen
        return entry_id

    def _drain_pending(self, entries: dict) -> set[str]:
        """Vorgemerkte Freigaben (release_safely) aus dem Zustand nehmen. Rückgabe: genau diese IDs -
        der Aufrufer vergisst sie erst, wenn der Zustand gespeichert ist; eine inzwischen (anderer
        Thread) neu vorgemerkte ID bleibt so erhalten."""
        drained = set(self._pending_release)
        for pending in drained:
            entries.pop(pending, None)
        return drained

    def reserve(self, entry_id: str, needed: int, *, free_bytes: Callable[[], int], keep_free: int) -> bool:
        """Sagt ``needed`` Bytes zu, wenn nach allen Zusagen (aller Worker) ``keep_free`` frei bleibt."""
        with self._locked() as entries:
            others = sum(int(e.get("bytes", 0)) for key, e in entries.items() if key != entry_id)
            if free_bytes() < others + needed + keep_free:
                return False
            if entry_id not in entries:
                # Eintrag verfallen (max_age_seconds): neu anlegen, damit die Zusage zählt
                pid, start = self._me()
                entries[entry_id] = {"pid": pid, "start": start, "source": "", "bytes": 0, "created": time.time()}
            entries[entry_id]["bytes"] = needed
            return True

    def release(self, entry_id: str) -> None:
        with self._locked() as entries:
            drained = self._drain_pending(entries)
            entries.pop(entry_id, None)
        self._pending_release -= drained

    def release_safely(self, entry_id: str) -> None:
        """Freigeben; scheitert das Schreiben (z. B. Platte voll), bleibt die ID vorgemerkt und wird
        mit der nächsten Änderung entfernt, statt den Absender bis max_age_seconds zu sperren."""
        try:
            self.release(entry_id)
        except OSError:
            self._pending_release.add(entry_id)
            raise

    def reserved_bytes(self) -> int:
        with self._locked() as entries:
            return sum(int(e.get("bytes", 0)) for e in entries.values())

    def active_entries(self) -> int:
        with self._locked() as entries:
            return len(entries)
