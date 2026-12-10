"""Excel-Arbeitsmappen für Exporte: eine Tabelle je Blatt, Kopfzeile fett und fixiert, Datumswerte
als echte Datumszellen (TT.MM.JJJJ), Beträge als Zahlen."""
from __future__ import annotations

import io
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter


def excel_text(value: object) -> object:
    """Steuerzeichen, die Excel/openpyxl ablehnen (IllegalCharacterError), aus Texten entfernen.
    Ein einzelnes Anliegen oder Listenfeld mit z. B. \\x0b (manueller Zeilenumbruch aus Word)
    liess sonst den ganzen Export scheitern; \\x0b/\\x0c werden zu Zeilenumbrüchen."""
    if not isinstance(value, str):
        return value
    return ILLEGAL_CHARACTERS_RE.sub("", value.replace("\x0b", "\n").replace("\x0c", "\n"))


@dataclass
class Sheet:
    title: str
    headers: Sequence[str]
    rows: list[Sequence[object]] = field(default_factory=list)


def sheet_title(value: str, used: set[str]) -> str:
    """Blattname, den Excel ohne Reparaturmeldung öffnet: höchstens 31 Zeichen, keine
    ``[]:*?/\\``, kein Apostroph am Anfang/Ende, nicht «History» (reserviert), eindeutig ohne
    Beachtung der Gross-/Kleinschreibung."""
    title = "".join(ch for ch in excel_text(value) if ch not in "[]:*?/\\\n")[:31].strip("'").strip() or "Tabelle"
    if title.lower() == "history":
        title = "Verlauf"
    base, counter = title, 2
    while title.lower() in used:
        title = f"{base[:28].rstrip().rstrip(chr(39))} {counter}"
        counter += 1
    used.add(title.lower())
    return title


def build(sheets: Iterable[Sheet]) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    used: set[str] = set()
    for sheet in sheets:
        ws = workbook.create_sheet(sheet_title(sheet.title, used))
        ws.append([excel_text(header) for header in sheet.headers])
        for cell in ws[1]:
            cell.font = Font(bold=True)
        ws.freeze_panes = "A2"
        widths = [len(str(header)) for header in sheet.headers]
        for row in sheet.rows:
            values = []
            for value in row:
                if isinstance(value, datetime) and value.tzinfo is not None:
                    value = value.replace(tzinfo=None)
                values.append(excel_text(value))
            ws.append(values)
            for index, value in enumerate(values[: len(widths)]):
                widths[index] = max(widths[index], min(len(str(value or "")), 60))
        for index, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(index)].width = width + 2
        for row in ws.iter_rows(min_row=1):
            for cell in row:
                # openpyxl speichert Strings mit führendem «=» als Formel; Inhalte stammen von
                # Mitgliedern (Anliegen, Listen, Namen) und bleiben immer Text (Formel-Injection).
                if isinstance(cell.value, str) and cell.data_type == "f":
                    cell.data_type = "s"
                elif isinstance(cell.value, datetime):
                    cell.number_format = "DD.MM.YYYY HH:MM"
                elif isinstance(cell.value, date):
                    cell.number_format = "DD.MM.YYYY"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
