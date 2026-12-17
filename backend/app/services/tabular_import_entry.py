"""Einstieg des isolierten Kindprozesses für den Tabellen-Import (siehe tabular_import.py).

Liest eine XLSX-Datei von stdin, gibt das erste Tabellenblatt mit Daten als JSON auf stdout aus
und schreibt nichts auf die Platte. Importiert bewusst nichts aus ``app`` (keine Konfiguration,
keine Datenbank, keine Secrets); gestartet wird mit ``python -I -B``, die Umgebung ist bereinigt,
Speicher, CPU-Zeit und Dateigrösse sind per rlimit begrenzt.

Zusätzlich (C-06, 1.17) wird vor dem Lesen der nicht vertrauenswürdigen Datei derselbe seccomp-
Filter wie im Parser-Dienst installiert (keine Sockets, kein ``execve``, kein Eingriff in andere
Prozesse). openpyxl dekodiert keine Bilder, läuft aber im Backend-Prozess, dessen Container Netz
hat - der Filter kappt Netz und Programmstart im Kind auch dort, kernelunabhängig und zusätzlich
zu Landlock (nur TCP) und den rlimits. Das BPF-Programm baut der Elternprozess
(``app/parser/seccomp.py::program_text``) und gibt es als letztes Argument mit; hier steht nur der
generische Einbau, keine zweite Kopie der Denylist.

    python -I -B tabular_import_entry.py <max_bytes> <max_rows> <max_columns> <max_sheets> <max_cell_chars> <max_total_chars> [seccomp_program]
"""

from __future__ import annotations

import io
import json
import sys
from datetime import date, datetime, time

# seccomp-Syscall je Architektur (asm/unistd_64.h bzw. asm-generic/unistd.h), wie app/parser/seccomp.py.
_SECCOMP_SYSCALL = {"x86_64": 317, "aarch64": 277, "arm64": 277}
_PR_SET_NO_NEW_PRIVS = 38
_SECCOMP_SET_MODE_FILTER = 1
_SECCOMP_FILTER_FLAG_TSYNC = 1


def _install_seccomp(program_text: str) -> None:
    """Wendet das vom Elternprozess gebaute BPF-Programm an (Denylist aus app/parser/seccomp.py).
    Best effort: ohne Programm (unbekannte Architektur) oder wenn der Kernel bzw. das Docker-seccomp-
    Profil die Installation ablehnt, bleibt der Prozess durch Landlock, rlimits und bereinigte
    Umgebung isoliert - der XLSX-Import darf auf solchen Hosts nicht ausfallen."""
    if not program_text:
        return
    import ctypes
    import platform

    number = _SECCOMP_SYSCALL.get(platform.machine().lower())
    if number is None:
        return

    class _SockFilter(ctypes.Structure):
        _fields_ = [("code", ctypes.c_uint16), ("jt", ctypes.c_uint8), ("jf", ctypes.c_uint8), ("k", ctypes.c_uint32)]

    class _SockFprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]

    rows = [tuple(int(field) for field in row.split(",")) for row in program_text.split(";")]
    instructions = (_SockFilter * len(rows))(*[_SockFilter(*row) for row in rows])
    fprog = _SockFprog(len(rows), ctypes.cast(instructions, ctypes.POINTER(_SockFilter)))
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        return
    # TSYNC: auch bereits gestartete Threads bekommen den Filter. Scheitert die Installation, läuft
    # der Import ohne diese zusätzliche Schicht weiter (Landlock und rlimits bleiben).
    libc.syscall(
        ctypes.c_long(number), ctypes.c_uint(_SECCOMP_SET_MODE_FILTER),
        ctypes.c_uint(_SECCOMP_FILTER_FLAG_TSYNC), ctypes.byref(fprog),
    )

# Nach so vielen gelesenen Zeilen (auch leeren, nur formatierten) hört das Lesen auf. Ohne diese
# Grenze liesse ein Blatt mit formatierten Zellen bis Zeile 1 048 576 den Prozess bis zum Timeout
# leere Zeilen zählen.
MAX_SCANNED_ROWS = 50_000


class LimitExceeded(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _cell(value, max_chars: int) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        text = "1" if value else "0"
    elif isinstance(value, datetime):
        text = value.date().isoformat() if not (value.hour or value.minute or value.second) else value.isoformat(sep=" ", timespec="minutes")
    elif isinstance(value, (date, time)):
        text = value.isoformat()
    elif isinstance(value, float) and value.is_integer():
        text = str(int(value))
    else:
        text = str(value)
    return text[:max_chars]


def read_xlsx(data: bytes, *, max_rows: int, max_columns: int, max_sheets: int, max_cell_chars: int, max_total_chars: int, seccomp_program: str = "") -> dict:
    from openpyxl import load_workbook

    # Nach dem Laden der Bibliothek (öffnet ihre C-Erweiterungen) und vor dem ersten Byte der nicht
    # vertrauenswürdigen Datei - wie im Parser-Dienst (app/parser/child.py).
    _install_seccomp(seccomp_program)
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        sheets = workbook.worksheets
        if len(sheets) > max_sheets:
            raise LimitExceeded("too_many_sheets")
        for sheet in sheets:
            rows: list[list[str]] = []
            pending_empty = 0
            total_chars = 0
            for scanned, row in enumerate(sheet.iter_rows(values_only=True)):
                if scanned >= MAX_SCANNED_ROWS:
                    break
                cells = [_cell(value, max_cell_chars) for value in row[:max_columns]]
                while cells and not cells[-1].strip():
                    cells.pop()
                if not cells:
                    if rows:
                        pending_empty += 1
                    else:
                        # Leere Zeilen vor der Kopfzeile zählen für die Zeilennummer mit.
                        rows.append([])
                    continue
                if pending_empty:
                    rows.extend([] for _ in range(pending_empty))
                    pending_empty = 0
                total_chars += sum(len(cell) for cell in cells)
                if total_chars > max_total_chars:
                    raise LimitExceeded("too_large")
                rows.append(cells)
                if len(rows) > max_rows:
                    raise LimitExceeded("too_many_rows")
            if any(rows):
                return {"rows": rows}
        return {"rows": []}
    finally:
        workbook.close()


def main(argv: list[str]) -> int:
    # Das seccomp-Programm (letztes Argument) ist optional: leer bzw. fehlend = ohne diese Schicht.
    if len(argv) not in (7, 8):
        print("usage: tabular_import_entry.py <max_bytes> <max_rows> <max_columns> <max_sheets> <max_cell_chars> <max_total_chars> [seccomp_program]", file=sys.stderr)
        return 2
    max_bytes, max_rows, max_columns, max_sheets, max_cell_chars, max_total_chars = (int(value) for value in argv[1:7])
    seccomp_program = argv[7] if len(argv) == 8 else ""
    data = sys.stdin.buffer.read(max_bytes + 1)
    if len(data) > max_bytes:
        print("LimitExceeded: too_large", file=sys.stderr)
        return 3
    try:
        result = read_xlsx(
            data,
            max_rows=max_rows,
            max_columns=max_columns,
            max_sheets=max_sheets,
            max_cell_chars=max_cell_chars,
            max_total_chars=max_total_chars,
            seccomp_program=seccomp_program,
        )
    except LimitExceeded as exc:
        print(f"LimitExceeded: {exc.code}", file=sys.stderr)
        return 3
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except MemoryError:
        print("LimitExceeded: too_large", file=sys.stderr)
        sys.exit(3)
    except Exception as exc:  # noqa: BLE001 - nur der Fehlertyp geht an den Webprozess, kein Dateiinhalt
        print(f"{type(exc).__name__}", file=sys.stderr)
        sys.exit(1)
