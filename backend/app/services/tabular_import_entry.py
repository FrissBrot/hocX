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

    python -I -B tabular_import_entry.py <max_bytes> <max_rows> <max_columns> <max_sheets> <max_cell_chars> <max_total_chars> <sheet> [seccomp_program]

``sheet``: Nummer des gewünschten Tabellenblatts (0-basiert) oder -1 = erstes Blatt mit Daten. Seit 1.20 (T2,
Konzept Dokument-Editor §14.3.2) gibt der Prozess zusätzlich Namen und Grösse aller Blätter und **Zähler** je
Spalte des gelesenen Blatts zurück - Formelzellen, Formeln ohne gespeichertes Ergebnis, verbundene Bereiche,
Prozent- und Währungsformat -, nie Inhalte (Formeln selbst, Kommentare oder Formate verlassen den Prozess nicht).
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


# Verbundene Zellen stehen im Blatt-XML nach den Daten (``<mergeCell ref="A1:B3"/>``); gezählt wird gestreamt.
MAX_MERGES_COUNTED = 10_000
_MERGE_REF = None  # re.Pattern, beim ersten Gebrauch gebaut (Modulimporte bleiben klein)


def _column_index(letters: str) -> int:
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - 64)
    return index - 1


def _merged_ranges(sheet) -> list[tuple[int, int, int, int]]:
    """(erste Zeile, letzte Zeile, erste Spalte, letzte Spalte), 0-basiert, aus dem Blatt-XML (read_only kennt keine
    ``merged_cells``). Gestreamt in Blöcken; höchstens ``MAX_MERGES_COUNTED`` Bereiche."""
    import re

    global _MERGE_REF
    if _MERGE_REF is None:
        _MERGE_REF = re.compile(rb'<(?:\w+:)?mergeCell\b[^>]*\bref="([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})"')
    try:
        source = sheet._get_source()
    except Exception:  # noqa: BLE001 - ohne Quelle keine Zählung (Hinweis entfällt)
        return []
    ranges: list[tuple[int, int, int, int]] = []
    tail = b""
    try:
        while len(ranges) < MAX_MERGES_COUNTED:
            chunk = source.read(1 << 20)
            if not chunk:
                break
            buffer = tail + chunk
            last_end = 0
            for match in _MERGE_REF.finditer(buffer):
                first_col, first_row, last_col, last_row = match.groups()
                ranges.append((int(first_row) - 1, int(last_row) - 1, _column_index(first_col.decode()), _column_index(last_col.decode())))
                last_end = match.end()
                if len(ranges) >= MAX_MERGES_COUNTED:
                    break
            # Ein Tag kann über die Blockgrenze gehen: Rest hinter dem letzten Treffer (höchstens 200 Byte) mitnehmen
            tail = buffer[max(last_end, len(buffer) - 200):]
    finally:
        try:
            source.close()
        except Exception:  # noqa: BLE001
            pass
    return ranges


def _sheet_info(sheet, max_chars: int) -> dict:
    """Name und Grösse eines Blatts aus der Dimensionsangabe (ohne die Daten zu lesen; kann fehlen)."""
    try:
        rows, columns = sheet.max_row, sheet.max_column
    except Exception:  # noqa: BLE001 - Dimensionsangabe ist freiwillig
        rows = columns = None
    return {"name": str(sheet.title or "")[:max_chars], "rows": rows if isinstance(rows, int) else None,
            "columns": columns if isinstance(columns, int) else None}


_PERCENT = "%"
_CURRENCY_MARKS = ("[$", "chf", "fr.", "eur", "€", "$", "£", "usd")


def _format_kind(number_format) -> str | None:
    text = str(number_format or "").casefold()
    if not text or text == "general":
        return None
    # Text in Anführungszeichen (\"Stk.\") zählt nicht als Prozent/Währung
    bare = text
    while '"' in bare:
        start = bare.index('"')
        end = bare.find('"', start + 1)
        bare = bare[:start] + bare[end + 1:] if end > start else bare[:start]
    if _PERCENT in bare:
        return "percent"
    if any(mark in text for mark in _CURRENCY_MARKS):
        return "currency"
    return None


def _formula_positions(data: bytes, index: int, *, max_rows: int, max_columns: int) -> set[tuple[int, int]]:
    """Zellen mit Formel (Zeile, Spalte) des Blatts ``index`` - zweites Laden ohne ``data_only``; nur Positionen."""
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        sheet = workbook.worksheets[index]
        found: set[tuple[int, int]] = set()
        for row_index, row in enumerate(sheet.iter_rows(max_col=max_columns)):
            if row_index >= min(max_rows, MAX_SCANNED_ROWS):
                break
            for column_index, cell in enumerate(row):
                if getattr(cell, "data_type", None) == "f":
                    found.add((row_index, column_index))
        return found
    finally:
        workbook.close()


def _read_sheet(sheet, *, max_rows: int, max_columns: int, max_cell_chars: int, max_total_chars: int,
                formulas: set[tuple[int, int]] | None) -> tuple[list[list[str]], dict]:
    rows: list[list[str]] = []
    pending_empty = 0
    total_chars = 0
    counters: dict[str, dict[int, int]] = {"percent": {}, "currency": {}, "formulas": {}, "formulas_empty": {}}
    for scanned, row in enumerate(sheet.iter_rows(max_col=max_columns)):
        if scanned >= MAX_SCANNED_ROWS:
            break
        cells = []
        for column_index, cell in enumerate(row[:max_columns]):
            value = getattr(cell, "value", None)
            cells.append(_cell(value, max_cell_chars))
            if formulas is not None and (scanned, column_index) in formulas:
                key = "formulas" if value is not None else "formulas_empty"
                counters[key][column_index] = counters[key].get(column_index, 0) + 1
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                kind = _format_kind(getattr(cell, "number_format", None))
                if kind:
                    counters[kind][column_index] = counters[kind].get(column_index, 0) + 1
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
    return rows, counters


def read_xlsx(data: bytes, *, max_rows: int, max_columns: int, max_sheets: int, max_cell_chars: int, max_total_chars: int,
              seccomp_program: str = "", sheet_index: int = -1) -> dict:
    """Ein Blatt lesen (``sheet_index``, -1 = erstes mit Daten) und dazu die Liste aller Blätter (Name, Grösse) sowie
    Zähler je Spalte des gelesenen Blatts (``meta``). Ausgabe nur Text der Zellwerte und Zahlen."""
    from openpyxl import load_workbook

    # Nach dem Laden der Bibliothek (öffnet ihre C-Erweiterungen) und vor dem ersten Byte der nicht
    # vertrauenswürdigen Datei - wie im Parser-Dienst (app/parser/child.py).
    _install_seccomp(seccomp_program)
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        sheets = workbook.worksheets
        if len(sheets) > max_sheets:
            raise LimitExceeded("too_many_sheets")
        infos = [_sheet_info(sheet, 100) for sheet in sheets]
        if sheet_index >= len(sheets):
            raise LimitExceeded("no_such_sheet")
        candidates = [sheet_index] if sheet_index >= 0 else list(range(len(sheets)))
        for index in candidates:
            rows, _counters = _read_sheet(sheets[index], max_rows=max_rows, max_columns=max_columns, max_cell_chars=max_cell_chars,
                                          max_total_chars=max_total_chars, formulas=None)
            if any(rows) or sheet_index >= 0:
                break
        else:
            return {"rows": [], "sheets": infos, "sheet_index": 0, "meta": {}}
        chosen = index
        if not any(rows):
            return {"rows": [], "sheets": infos, "sheet_index": chosen, "meta": {}}
        merged = _merged_ranges(sheets[chosen])
    finally:
        workbook.close()
    # Zähler nur für das gewählte Blatt: Formelpositionen (zweites Laden ohne data_only), dann die Werte erneut mit Format
    formulas = _formula_positions(data, chosen, max_rows=max_rows, max_columns=max_columns)
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        rows, counters = _read_sheet(workbook.worksheets[chosen], max_rows=max_rows, max_columns=max_columns,
                                     max_cell_chars=max_cell_chars, max_total_chars=max_total_chars, formulas=formulas)
    finally:
        workbook.close()
    merged_columns: dict[int, int] = {}
    vertical = 0
    for first_row, last_row, first_col, last_col in merged:
        if last_row > first_row:
            vertical += 1
        for column in range(first_col, min(last_col, max_columns - 1) + 1):
            merged_columns[column] = merged_columns.get(column, 0) + 1
    meta = {key: {str(column): count for column, count in values.items()} for key, values in counters.items() if values}
    if merged:
        meta["merged"] = {"ranges": len(merged), "vertical": vertical, "columns": {str(column): count for column, count in merged_columns.items()}}
    return {"rows": rows, "sheets": infos, "sheet_index": chosen, "meta": meta}


def main(argv: list[str]) -> int:
    # Das seccomp-Programm (letztes Argument) ist optional: leer bzw. fehlend = ohne diese Schicht.
    if len(argv) not in (8, 9):
        print("usage: tabular_import_entry.py <max_bytes> <max_rows> <max_columns> <max_sheets> <max_cell_chars> <max_total_chars> <sheet> [seccomp_program]", file=sys.stderr)
        return 2
    max_bytes, max_rows, max_columns, max_sheets, max_cell_chars, max_total_chars, sheet_index = (int(value) for value in argv[1:8])
    seccomp_program = argv[8] if len(argv) == 9 else ""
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
            sheet_index=sheet_index,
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
