"""Einstieg des isolierten Kindprozesses für den Tabellen-Import (siehe tabular_import.py).

Liest eine XLSX-Datei von stdin, gibt das erste Tabellenblatt mit Daten als JSON auf stdout aus
und schreibt nichts auf die Platte. Importiert bewusst nichts aus ``app`` (keine Konfiguration,
keine Datenbank, keine Secrets); gestartet wird mit ``python -I -B``, die Umgebung ist bereinigt,
Speicher, CPU-Zeit und Dateigrösse sind per rlimit begrenzt.

    python -I -B tabular_import_entry.py <max_bytes> <max_rows> <max_columns> <max_sheets> <max_cell_chars> <max_total_chars>
"""

from __future__ import annotations

import io
import json
import sys
from datetime import date, datetime, time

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


def read_xlsx(data: bytes, *, max_rows: int, max_columns: int, max_sheets: int, max_cell_chars: int, max_total_chars: int) -> dict:
    from openpyxl import load_workbook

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
    if len(argv) != 7:
        print("usage: tabular_import_entry.py <max_bytes> <max_rows> <max_columns> <max_sheets> <max_cell_chars> <max_total_chars>", file=sys.stderr)
        return 2
    max_bytes, max_rows, max_columns, max_sheets, max_cell_chars, max_total_chars = (int(value) for value in argv[1:])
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
