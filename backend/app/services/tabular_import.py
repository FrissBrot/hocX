"""Tabellen-Import (CSV und XLSX) für Mitglieder und Termine (hocX 1.11, Einrichtungs-Plan §5.1).

Liest eine hochgeladene Datei in Kopfzeile und Datenzeilen (nur Text). Die Datei wird nie
gespeichert, sie existiert nur im Speicher des Requests.

- CSV: UTF-8 (mit oder ohne BOM), Trennzeichen ``;``, ``,`` oder Tabulator aus der Kopfzeile.
- XLSX: Magic-Bytes (ZIP) und eine Vorprüfung des ZIP-Verzeichnisses (Einträge, deklarierte
  Grösse, Kompressionsrate gegen ZIP-Bomben) im Webprozess; gelesen wird mit openpyxl
  (``read_only``, nur Werte) in einem eigenen Kindprozess (``tabular_import_entry.py``) mit
  bereinigter Umgebung, ``python -I -B``, rlimits für Adressraum, CPU-Zeit und Dateigrösse,
  Wanduhr-Timeout mit SIGKILL an die Prozessgruppe und begrenzter Ausgabe. Muster:
  ``app/parser/server.py`` (Parser-Dienst) und ``services/documents/sandbox.py``.
- Höchstens ``MAX_CSV_IMPORT_ROWS`` Datenzeilen (``core/csv_limits.py``), ``MAX_COLUMNS`` Spalten,
  ``MAX_SHEETS`` Tabellenblätter (gelesen wird das erste Blatt mit Daten).

Alle erwarteten Ablehnungen sind ``ValueError`` (``TabularImportError`` mit Code, nicht im
Fehlerprotokoll); die Routen antworten mit 400 bzw. 503 und ``detail = {code, message, params}``.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import unicodedata
import zipfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fastapi import UploadFile

from app.core.csv_limits import MAX_CSV_IMPORT_ROWS, CsvTooManyRows, limit_csv_rows
from app.parser import seccomp
from app.services.documents import landlock

if sys.platform != "win32":
    # Auf Modulebene: im preexec_fn (nach fork in einem Prozess mit Threads) kein Import.
    import resource

_logger = logging.getLogger(__name__)

MAX_TABULAR_IMPORT_BYTES = 5 * 1024 * 1024  # 5 MB, wie der bisherige Mitglieder-CSV-Import
MAX_COLUMNS = 50
MAX_SHEETS = 20
MAX_CELL_CHARS = 1000
# Gesamter Text aller Zellen; begrenzt die JSON-Ausgabe des Kindprozesses (und den Speicher hier).
MAX_TOTAL_CHARS = 4_000_000
# Leere Zeilen vor der Kopfzeile, die noch übersprungen werden.
MAX_LEADING_EMPTY_ROWS = 20

# ZIP-Vorprüfung (vor dem Entpacken): Zahl der Einträge, deklarierte Gesamtgrösse entpackt und
# Kompressionsrate grosser Einträge. Eine echte Vereinsliste liegt weit darunter.
MAX_ZIP_ENTRIES = 1000
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_ZIP_RATIO = 200
ZIP_RATIO_MIN_BYTES = 1024 * 1024

XLSX_TIMEOUT_SECONDS = 15.0
XLSX_MEMORY_LIMIT_BYTES = 512 * 1024 * 1024
XLSX_CPU_SECONDS = 20
XLSX_STDOUT_LIMIT = 4 * MAX_TOTAL_CHARS + 1024 * 1024
STDERR_LIMIT = 4096
# Gleichzeitige XLSX-Kindprozesse je Webprozess; weitere warten nur kurz auf einen Platz (sonst 503),
# damit wartende Anfragen keine Threadpool-Plätze binden (Security-Review M1).
MAX_CONCURRENT_PARSES = 2
SLOT_WAIT_SECONDS = 2.0
# Kleine Obergrenze offener Dateien im Kindprozess (stdin/stdout/stderr, Python-Module, Landlock).
CHILD_MAX_OPEN_FILES = 64

_ZIP_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # altes .xls oder passwortgeschütztes .xlsx
_SPREADSHEET_SUFFIXES = (".xlsx", ".xlsm", ".xls", ".ods", ".numbers")
# Der Kindprozess bekommt den Quelltext per -c: unter Landlock ist /app nicht lesbar.
_ENTRY_SOURCE = Path(__file__).with_name("tabular_import_entry.py").read_text(encoding="utf-8")
_STDERR_CODE = re.compile(r"^[A-Za-z_]+(: [a-z_]+)?$")

_parse_slots = threading.BoundedSemaphore(MAX_CONCURRENT_PARSES)

TabularFormat = Literal["csv", "xlsx"]


class TabularImportError(ValueError):
    """Erwartete Ablehnung einer Datei (ValueError-Konvention: kein Eintrag im Fehlerprotokoll).
    Codes werden im Frontend unter ``common.csvImportErrors.<code>`` übersetzt."""

    status_code = 400

    def __init__(self, code: str, message: str, **params: int | str) -> None:
        super().__init__(message)
        self.code = code
        self.params = params

    def detail(self) -> dict:
        return {"code": self.code, "message": str(self), "params": dict(self.params)}


class TabularBusy(TabularImportError):
    status_code = 503

    def __init__(self) -> None:
        super().__init__("tabular_busy", "Server ist gerade ausgelastet - bitte in Kürze erneut versuchen.")


@dataclass(frozen=True)
class TabularData:
    """Kopfzeile und Datenzeilen als Text. ``header_row`` ist die 1-basierte Zeilennummer der
    Kopfzeile in der Datei; Datenzeile ``i`` (0-basiert) steht in Zeile ``header_row + 1 + i``.
    Leere Datenzeilen bleiben erhalten, damit die Zeilennummern stimmen."""

    format: TabularFormat
    headers: list[str]
    rows: list[list[str]]
    header_row: int = 1

    def row_number(self, index: int) -> int:
        return self.header_row + 1 + index

    def as_dicts(self) -> Iterable[dict[str, str]]:
        for row in self.rows:
            yield {header: (row[i] if i < len(row) else "") for i, header in enumerate(self.headers)}


# ── Upload lesen ─────────────────────────────────────────────────────────────────────────────


async def read_upload_limited(file: UploadFile, max_bytes: int = MAX_TABULAR_IMPORT_BYTES) -> bytes | None:  # loop-ok: nur über run_coroutine_in_thread (Import-Routen)
    """Liest höchstens ``max_bytes`` (plus ein Byte zur Erkennung); None, wenn die Datei grösser ist."""
    if file.size is not None and file.size > max_bytes:
        return None
    content = await file.read(max_bytes + 1)
    if len(content) > max_bytes:
        return None
    return content


IMPORT_RATE_LIMIT = 120  # Vorschau-/Import-Aufrufe je Konto und Fenster (jede Zuordnungsänderung = 1)
IMPORT_RATE_PERIOD_SECONDS = 600


def prepare_import(db, user) -> None:
    """Vor dem Lesen einer Datei: Rate-Limit je Konto und die DB-Verbindung freigeben. Das Lesen
    (XLSX im Kindprozess) dauert bis zu XLSX_TIMEOUT_SECONDS; sonst bliebe die Transaktion aus der
    Anmeldung so lange offen und belegte eine Pool-Verbindung (Security-Review M1). Bis hier hat
    die Route nur gelesen; commit beendet die Transaktion (gibt die Verbindung an den Pool zurück),
    die Mandantenbindung setzt der after_begin-Hook (core/tenant_scope.py) bei der nächsten Abfrage."""
    from app.core.rate_limit import enforce_rate_limit

    enforce_rate_limit(
        f"tabular-import:{user.user_id}", limit=IMPORT_RATE_LIMIT, period_seconds=IMPORT_RATE_PERIOD_SECONDS, fail_open=True
    )
    db.commit()


def parse_column_map(raw: str | None) -> dict[str, str] | None:
    """Form-Feld ``column_map`` (JSON-Objekt Zielfeld → Spaltenkopf). Leer = automatische Zuordnung."""
    if not raw:
        return None
    if len(raw) > 20_000:
        raise TabularImportError("column_map_invalid", "column_map ist zu lang")
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise TabularImportError("column_map_invalid", "column_map ist kein gültiges JSON") from exc
    if not isinstance(parsed, dict) or len(parsed) > 50:
        raise TabularImportError("column_map_invalid", "column_map muss ein Objekt sein")
    return {str(key)[:100]: str(value)[:MAX_CELL_CHARS] for key, value in parsed.items() if value is not None}


# ── Format erkennen und lesen ──────────────────────────────────────────────────────────────


def detect_format(data: bytes, filename: str | None = None) -> TabularFormat:
    """Entscheidet nur nach den Magic-Bytes. Ein Dateiname mit Tabellen-Endung, dessen Inhalt kein
    ZIP ist (altes .xls, verschlüsselte Datei, umbenannte Datei), wird abgelehnt statt als CSV
    gelesen."""
    if data.startswith(_ZIP_MAGIC):
        return "xlsx"
    if data.startswith(_OLE_MAGIC):
        raise TabularImportError(
            "tabular_xls_unsupported",
            "Alte Excel-Dateien (.xls) und Dateien mit Passwort werden nicht unterstützt. Bitte als .xlsx oder .csv speichern.",
        )
    name = (filename or "").strip().lower()
    if name.endswith(_SPREADSHEET_SUFFIXES):
        raise TabularImportError("tabular_unsupported_format", "Die Datei ist keine gültige Excel-Datei (.xlsx).")
    return "csv"


def parse_tabular(data: bytes, filename: str | None = None, *, fallback_encoding: str | None = None) -> TabularData:
    if not data or not data.strip():
        raise TabularImportError("tabular_empty", "Die Datei ist leer.")
    if detect_format(data, filename) == "xlsx":
        return parse_xlsx(data)
    return parse_csv_bytes(data, fallback_encoding=fallback_encoding)


def parse_csv_bytes(data: bytes, *, fallback_encoding: str | None = None) -> TabularData:
    """UTF-8 (mit oder ohne BOM). ``fallback_encoding`` (z. B. ``cp1252``, «CSV (Trennzeichen-
    getrennt)» aus Excel unter Windows) nur, wenn die Datei kein gültiges UTF-8 ist."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        if fallback_encoding:
            try:
                return parse_csv_text(data.decode(fallback_encoding))
            except UnicodeDecodeError:
                pass
        raise TabularImportError("tabular_encoding", "Die CSV-Datei ist nicht UTF-8-kodiert. Bitte als «CSV UTF-8» speichern.") from exc
    return parse_csv_text(text)


def _delimiter(first_line: str) -> str:
    counts = {delimiter: first_line.count(delimiter) for delimiter in (";", ",", "\t")}
    best = max(counts, key=lambda key: counts[key])
    return best if counts[best] > 0 else ","


def _delimiter_line(text: str) -> str:
    """Zeile, aus der das Trennzeichen bestimmt wird: die erste, die eines enthält (eine Titelzeile wie «Kasse 2019»
    über der Tabelle bestimmt sonst «,» für eine Datei mit «;», 1.19 B0). Nur die ersten Zeilen werden angeschaut."""
    lines = text.split("\n", MAX_LEADING_EMPTY_ROWS + 1)[: MAX_LEADING_EMPTY_ROWS + 1]
    return next((line for line in lines if any(d in line for d in (";", ",", "\t"))), lines[0] if lines else "")


def parse_csv_text(text: str) -> TabularData:
    normalized = text.lstrip("﻿")
    first_line = _delimiter_line(normalized)
    reader = csv.reader(io.StringIO(normalized), delimiter=_delimiter(first_line))
    try:
        raw_rows: list[list[str]] = []
        for row in reader:
            raw_rows.append(row)
            # Kopfzeile + Datenzeilen + führende Leerzeilen; danach entscheidet _build_table genau.
            if len(raw_rows) > MAX_CSV_IMPORT_ROWS + MAX_LEADING_EMPTY_ROWS + 1:
                break
    except csv.Error as exc:
        raise TabularImportError("tabular_unreadable", "Die CSV-Datei konnte nicht gelesen werden.") from exc
    return _build_table("csv", raw_rows)


def _build_table(fmt: TabularFormat, raw_rows: list[list[str]]) -> TabularData:
    header_index = next((i for i, row in enumerate(raw_rows) if any(cell.strip() for cell in row)), None)
    if header_index is None:
        raise TabularImportError("tabular_empty", "Die Datei enthält keine Daten.")
    if header_index > MAX_LEADING_EMPTY_ROWS:
        raise TabularImportError("tabular_empty", "Die Kopfzeile fehlt.")
    header_cells = raw_rows[header_index]
    while header_cells and not header_cells[-1].strip():
        header_cells = header_cells[:-1]
    if len(header_cells) > MAX_COLUMNS:
        raise TabularImportError("tabular_too_many_columns", "Die Datei hat zu viele Spalten.", max=MAX_COLUMNS)
    headers = _unique_headers(header_cells)
    body = raw_rows[header_index + 1 :]
    # Leere Zeilen am Ende zählen nicht gegen das Zeilenlimit.
    while body and not any(cell.strip() for cell in body[-1]):
        body.pop()
    width = len(headers)
    rows = [[(cell[:MAX_CELL_CHARS]) for cell in row[:width]] for row in limit_csv_rows(body)]
    return TabularData(format=fmt, headers=headers, rows=rows, header_row=header_index + 1)


def parse_grid(data: bytes, filename: str | None = None) -> list[list[str]]:
    """Alle Zeilen einer Datei als Raster, ohne Kopfzeilen-Annahme (1.19 I2, freie Terminlisten): Titel-
    und Monatszeilen über bzw. in der Tabelle bleiben erhalten. Gleiche Grenzen wie der Tabellen-Import
    (Magic-Bytes, Excel nur im Kindprozess, 2000 Zeilen, 50 Spalten, 1000 Zeichen je Zelle)."""
    if not data or not data.strip():
        raise TabularImportError("tabular_empty", "Die Datei ist leer.")
    if detect_format(data, filename) == "xlsx":
        if len(data) > MAX_TABULAR_IMPORT_BYTES:
            raise TabularImportError("tabular_too_large", "Die Datei ist zu gross.", max_mb=MAX_TABULAR_IMPORT_BYTES // 1024 // 1024)
        _check_zip(data)
        result = run_xlsx_child(data)
        raw_rows = [[str(cell) for cell in row[:MAX_COLUMNS]] for row in result["rows"] if isinstance(row, list)]
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise TabularImportError("tabular_encoding", "Die Datei ist nicht UTF-8-kodiert. Bitte als «CSV UTF-8» speichern.") from exc
        limit = MAX_CSV_IMPORT_ROWS + MAX_LEADING_EMPTY_ROWS
        if (filename or "").strip().lower().endswith(".txt"):
            # Vor dem Aufteilen zählen: eine Datei voller Zeilenumbrüche ergäbe Millionen Zeilen (Speicher)
            if text.count("\n") + text.count("\r") > 2 * (limit + 1):
                raise CsvTooManyRows(MAX_CSV_IMPORT_ROWS)
            raw_rows = [[line] for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
        else:
            first_line = _delimiter_line(text.lstrip("\ufeff"))
            raw_rows = []
            try:
                for row in csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=_delimiter(first_line)):
                    raw_rows.append(row)
                    if len(raw_rows) > limit + 1:
                        break
            except csv.Error as exc:
                raise TabularImportError("tabular_unreadable", "Die CSV-Datei konnte nicht gelesen werden.") from exc
    while raw_rows and not any(cell.strip() for cell in raw_rows[-1]):
        raw_rows.pop()
    if not any(any(cell.strip() for cell in row) for row in raw_rows):
        raise TabularImportError("tabular_empty", "Die Datei enthält keine Daten.")
    if len(raw_rows) > MAX_CSV_IMPORT_ROWS + MAX_LEADING_EMPTY_ROWS:
        raise CsvTooManyRows(MAX_CSV_IMPORT_ROWS)
    if any(len(row) > MAX_COLUMNS for row in raw_rows):
        raise TabularImportError("tabular_too_many_columns", "Die Datei hat zu viele Spalten.", max=MAX_COLUMNS)
    if any("\x00" in cell for row in raw_rows for cell in row):
        raise TabularImportError("tabular_unreadable", "Die Datei enthält ungültige Zeichen.")
    return [[cell[:MAX_CELL_CHARS] for cell in row] for row in raw_rows]


def _column_letter(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _unique_headers(cells: list[str]) -> list[str]:
    """Leere Spaltenköpfe heissen wie die Spalte in der Tabellenkalkulation (A, B, …); doppelte
    bekommen « (2)», « (3)» … - sonst wären sie in der Zuordnung nicht unterscheidbar."""
    headers: list[str] = []
    seen: set[str] = set()
    for index, cell in enumerate(cells):
        base = " ".join(cell.split())[:200] or _column_letter(index)
        name = base
        counter = 2
        while name in seen:
            name = f"{base} ({counter})"
            counter += 1
        seen.add(name)
        headers.append(name)
    return headers


# ── XLSX ─────────────────────────────────────────────────────────────────────────────────────


def _check_zip(data: bytes) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, EOFError) as exc:
        raise TabularImportError("tabular_invalid_xlsx", "Die Excel-Datei ist beschädigt oder keine .xlsx-Datei.") from exc
    with archive:
        entries = archive.infolist()
        if len(entries) > MAX_ZIP_ENTRIES:
            raise TabularImportError("tabular_xlsx_too_complex", "Die Excel-Datei ist zu umfangreich.")
        names = {entry.filename for entry in entries}
        if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
            raise TabularImportError("tabular_invalid_xlsx", "Die Excel-Datei ist beschädigt oder keine .xlsx-Datei.")
        total = 0
        for entry in entries:
            if entry.flag_bits & 0x1:
                raise TabularImportError(
                    "tabular_xls_unsupported", "Dateien mit Passwort werden nicht unterstützt. Bitte ohne Passwort speichern."
                )
            total += entry.file_size
            ratio = entry.file_size / max(entry.compress_size, 1)
            if total > MAX_ZIP_UNCOMPRESSED_BYTES or (entry.file_size > ZIP_RATIO_MIN_BYTES and ratio > MAX_ZIP_RATIO):
                raise TabularImportError("tabular_xlsx_too_complex", "Die Excel-Datei ist zu umfangreich.")


def _child_env(work_dir: str) -> dict[str, str]:
    # Bewusst keine Werte aus os.environ (DB-URL, Secrets): nur das Nötigste.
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
        resource.setrlimit(resource.RLIMIT_AS, (XLSX_MEMORY_LIMIT_BYTES, XLSX_MEMORY_LIMIT_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (XLSX_CPU_SECONDS, XLSX_CPU_SECONDS))
        # Der Kindprozess schreibt keine Dateien (Ausgabe über die Pipe) und startet keine Prozesse.
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_NOFILE, (CHILD_MAX_OPEN_FILES, CHILD_MAX_OPEN_FILES))
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
        if landlock_fd is not None:
            landlock.restrict_self(landlock_fd)

    return apply


_landlock_warned = False


def _landlock_ruleset(work_dir: Path) -> int | None:
    """Landlock wie im media-worker (documents/landlock.py): Systempfade nur lesen, nur der leere
    Arbeitsordner, kein Netz; /run/secrets, /app und /proc sind unerreichbar. Ohne Landlock (alter
    Kernel) läuft der Kindprozess nur mit rlimits und bereinigter Umgebung - einmal gewarnt."""
    global _landlock_warned
    if landlock.available():
        # Interpreter ausserhalb der Systempfade (CI: /opt/hostedtoolcache/...) lesen/ausführen,
        # wie der Dokument-Parser (documents/sandbox.py::_interpreter_paths)
        from app.services.documents.sandbox import _interpreter_paths

        return landlock.build_ruleset(work_dir, exec_paths=_interpreter_paths())
    if not _landlock_warned:
        _landlock_warned = True
        _logger.warning("XLSX-Import: Landlock nicht verfügbar, Kindprozess nur mit rlimits isoliert")
    return None


def _kill_group(process: subprocess.Popen) -> None:
    # Nur solange das Kind nicht eingesammelt ist: danach könnte die PID neu vergeben sein.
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


def run_xlsx_child(data: bytes, *, timeout: float = XLSX_TIMEOUT_SECONDS) -> dict:
    """Startet den Kindprozess und gibt sein JSON zurück. Wirft TabularImportError bei Timeout,
    Limit oder Lesefehler; TabularBusy, wenn kein Platz frei wird."""
    if not _parse_slots.acquire(timeout=SLOT_WAIT_SECONDS):
        raise TabularBusy()
    try:
        return _run_child(data, timeout=timeout)
    finally:
        _parse_slots.release()


def _run_child(data: bytes, *, timeout: float) -> dict:
    # Derselbe seccomp-Filter wie im Parser-Dienst (C-06): der Elternprozess baut das BPF-Programm
    # (Denylist allein in app/parser/seccomp.py), der Kindprozess wendet es vor dem Lesen an. Leer
    # bei unbekannter Architektur - dann greifen nur Landlock und die rlimits.
    seccomp_program = seccomp.program_text() if seccomp.supported() else ""
    args = [
        sys.executable, "-I", "-B", "-W", "ignore", "-c", _ENTRY_SOURCE,
        str(MAX_TABULAR_IMPORT_BYTES), str(MAX_CSV_IMPORT_ROWS + MAX_LEADING_EMPTY_ROWS + 1),
        str(MAX_COLUMNS), str(MAX_SHEETS), str(MAX_CELL_CHARS), str(MAX_TOTAL_CHARS), seccomp_program,
    ]
    # Leerer, eigener Arbeitsordner (wird nie beschrieben, RLIMIT_FSIZE=0); die Datei selbst geht
    # nur über stdin.
    with tempfile.TemporaryDirectory(prefix="hocx-tabular-") as work_dir:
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
                threading.Thread(target=_read_bounded, args=(process.stdout, XLSX_STDOUT_LIMIT, out), daemon=True),
                threading.Thread(target=_read_bounded, args=(process.stderr, STDERR_LIMIT, err), kwargs={"keep_tail": True}, daemon=True),
            ]
            for thread in threads:
                thread.start()
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                raise TabularImportError(
                    "tabular_xlsx_too_complex", "Die Excel-Datei konnte nicht rechtzeitig gelesen werden (zu umfangreich oder beschädigt)."
                ) from exc
        finally:
            # Auch bei Timeout oder wenn ein Thread nicht startet: Gruppe beenden, Kind einsammeln.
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
        raise TabularImportError("tabular_xlsx_too_complex", "Die Excel-Datei ist zu umfangreich.")
    if process.returncode != 0:
        if stderr_code == "LimitExceeded: too_many_rows":
            raise CsvTooManyRows(MAX_CSV_IMPORT_ROWS)
        if stderr_code == "LimitExceeded: too_many_sheets":
            raise TabularImportError("tabular_too_many_sheets", "Die Excel-Datei hat zu viele Tabellenblätter.", max=MAX_SHEETS)
        if stderr_code.startswith("LimitExceeded") or stderr_code == "MemoryError" or process.returncode < 0:
            # Negativer Code: vom Kernel beendet (RLIMIT_CPU/AS) - typisch für ZIP- oder XML-Bomben.
            raise TabularImportError("tabular_xlsx_too_complex", "Die Excel-Datei ist zu umfangreich.")
        # Nur der Fehlertyp (geprüftes Format, kein Dateiinhalt) im Log; die Datei ist ein Eingabefehler.
        _logger.info("XLSX-Import: Datei nicht lesbar (%s, Exit %s)", stderr_code or "unbekannt", process.returncode)
        raise TabularImportError("tabular_invalid_xlsx", "Die Excel-Datei ist beschädigt oder keine .xlsx-Datei.")
    try:
        result = json.loads(out[0].decode("utf-8")) if out else None
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise TabularImportError("tabular_invalid_xlsx", "Die Excel-Datei ist beschädigt oder keine .xlsx-Datei.") from exc
    if not isinstance(result, dict) or not isinstance(result.get("rows"), list):
        raise TabularImportError("tabular_invalid_xlsx", "Die Excel-Datei ist beschädigt oder keine .xlsx-Datei.")
    return result


def parse_xlsx(data: bytes) -> TabularData:
    if len(data) > MAX_TABULAR_IMPORT_BYTES:
        raise TabularImportError("tabular_too_large", "Die Datei ist zu gross.", max_mb=MAX_TABULAR_IMPORT_BYTES // 1024 // 1024)
    _check_zip(data)
    result = run_xlsx_child(data)
    raw_rows = [[str(cell) for cell in row[:MAX_COLUMNS]] for row in result["rows"] if isinstance(row, list)]
    return _build_table("xlsx", raw_rows)


# ── Zuordnung ──────────────────────────────────────────────────────────────────────────────


def normalize_header(value: str) -> str:
    """Vergleichsform eines Spaltenkopfs: ohne Akzente/Umlaute-Punkte, Gross-/Kleinschreibung,
    Leer- und Satzzeichen («Prénom» = «prenom», «E-Mail» = «email», «Übername» = «ubername»)."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if char.isalnum())


def matching_columns(headers: list[str], synonyms: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
    """Je Zielfeld alle Spalten, deren Kopf einem Synonym entspricht, in der Reihenfolge der
    Synonymliste. Eine Spalte gehört höchstens zu einem Feld (das erste Feld gewinnt)."""
    by_normalized: dict[str, str] = {}
    for header in headers:
        by_normalized.setdefault(normalize_header(header), header)
    used: set[str] = set()
    result: dict[str, list[str]] = {}
    for field, names in synonyms.items():
        columns: list[str] = []
        for name in names:
            header = by_normalized.get(normalize_header(name))
            if header and header not in used and header not in columns:
                columns.append(header)
        used.update(columns)
        if columns:
            result[field] = columns
    return result


def resolve_columns(
    headers: list[str], synonyms: Mapping[str, Iterable[str]], column_map: Mapping[str, str] | None
) -> dict[str, list[str]]:
    """Zielfeld → Spalten. Ohne ``column_map`` der Vorschlag aus den Synonymen (bei mehreren
    passenden Spalten gilt je Zeile die erste mit Wert, wie der bisherige CSV-Import). Mit
    ``column_map`` genau die gewählte Spalte; ein leerer oder unbekannter Wert heisst «nicht
    zuordnen»."""
    if column_map is None:
        return matching_columns(headers, synonyms)
    known = set(headers)
    return {field: [column_map[field]] for field in synonyms if column_map.get(field) in known}
