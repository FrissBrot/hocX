"""Excel-Grenzen im Tabellenexport des Document Studio.

Excel lehnt Blattnamen mit führendem/abschliessendem Apostroph und den reservierten Namen
«History» ab, und eine Zelle fasst höchstens 32767 Zeichen. openpyxl prüft das nicht: die
Datei wird geschrieben, Excel meldet beim Öffnen «Die Datei ist beschädigt» und repariert sie."""
from __future__ import annotations

import io

from openpyxl import load_workbook

from app.documents import exports

EXCEL_MAX_CELL = 32767


def _sheet_names(content: bytes) -> list[str]:
    return load_workbook(io.BytesIO(content)).sheetnames


def test_sheet_name_has_no_apostrophe_at_edges():
    content = exports.to_xlsx([("'Vorstand'", [["a"]]), ("Mitglieder'", [["a"]]), ("'", [["a"]])])
    for name in _sheet_names(content):
        assert name and not name.startswith("'") and not name.endswith("'"), name


def test_sheet_name_history_is_not_reserved():
    content = exports.to_xlsx([("History", [["a"]]), ("history", [["a"]])])
    assert all(name.lower() != "history" for name in _sheet_names(content))


def test_cell_over_excel_limit_is_cut():
    content = exports.to_xlsx([("Liste", [["Titel"], ["x" * 40_000]])])
    sheet = load_workbook(io.BytesIO(content)).active
    assert len(sheet.cell(row=2, column=1).value) <= EXCEL_MAX_CELL
