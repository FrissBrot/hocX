"""Listen-Feldtypen in Protokoll, PDF und Export (1.17, Paket L3).

- PDF/Document Studio (``list_table``): Zahl rechtsbündig (``amount``), Ja/Nein als Haken, Datum
  und Auswahl als Text, typisierte Sortierung, Filter über die Option bzw. Ja/Nein, Summenzeile per
  Schalter (Entscheid F4), bei Gruppierung Summe je Gruppe; eingefrorener Snapshot behält den
  Optionstext.
- CSV/Excel: Zahl als Zahl, Datum als Datum, Ja/Nein als Wort der Dokumentsprache; Formelschutz.
- Block-Einstellungen im Protokoll: neue Schlüssel streng geprüft.
- Inhalts-Hash bestehender Protokolle bleibt gleich (Exportwerte werden nie serialisiert).
"""
from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.api.routes.protocol_elements import _list_display_values
from app.documents import exports
from app.documents.context import BuildContext
from app.documents.model import Cell, CellExport, TableColumn, TableData, TableGroup, TableRow
from app.documents.providers import lists as list_provider
from app.documents.strings import strings_for
from app.models import ListColumn
from app.services import element_config, list_snapshot_service
from app.services.protocol_block_service import BlockError
from app.core.element_types import element_type_id_for_code
from tests.factories import make_list_definition, make_list_entry, make_tenant

OPTIONS = [{"id": "optJung", "label": "Jungschar"}, {"id": "optLeit", "label": "Leitung"}]


def _typed_list(db, tenant_id):
    """Material: Name (Text) · Betrag (Zahl, 2 Stellen, CHF) · Datum · Gruppe (Auswahl) · Bezahlt (Ja/Nein)."""
    definition = make_list_definition(db, tenant_id, name="Material", first_title="Name", second_title=None)
    for index, (title, value_type, config) in enumerate((
        ("Betrag", "number", {"decimals": 2, "unit": "CHF"}),
        ("Datum", "date", {}),
        ("Gruppe", "choice", {"options": OPTIONS}),
        ("Bezahlt", "boolean", {}),
    ), start=2):
        definition.columns.append(ListColumn(key=f"k{index}", title=title, value_type=value_type, sort_index=index * 10, config_json=config))
    db.flush()
    rows = [
        ("Zelt", 10, "2026-03-01", "optLeit", True),
        ("Kocher", 9.5, "2026-01-15", "optJung", False),
        ("Seil", 1234.5, None, "optJung", True),
    ]
    for index, (name, amount, day, option, paid) in enumerate(rows):
        values = {"k1": {"text_value": name}, "k2": {"number_value": amount}, "k4": {"option_id": option}}
        if day:
            values["k3"] = {"date_value": day}
        if paid:
            values["k5"] = {"bool_value": True}
        make_list_entry(db, definition.id, sort_index=index, values=values)
    return definition


def _rows(table):
    return [row.cells for group in table.groups for row in group.rows]


@pytest.fixture
def setup(db):
    tenant = make_tenant(db, "Feldtypen Ausgabe")
    definition = _typed_list(db, tenant.id)
    return BuildContext(db=db, tenant_id=tenant.id, language="de"), definition


def test_pdf_cells_by_type_and_alignment(setup):
    ctx, definition = setup
    table = list_provider.list_table(ctx, definition.id, {})
    assert [column.align for column in table.columns] == ["left", "right", "left", "left", "center"]
    first = _rows(table)[0]
    assert (first[1].k, first[1].v) == ("amount", "10.00 CHF")
    assert first[1].export == CellExport(kind="number", value="10", decimals=2)
    assert (first[2].v, first[2].export.kind, first[2].export.value) == ("01.03.2026", "date", "2026-03-01")
    assert first[3].v == "Leitung"
    assert first[4].k == "check" and first[4].checked is True
    assert _rows(table)[1][4].checked is False
    assert _rows(table)[2][1].v == "1’234.50 CHF"
    # Ohne Schalter keine Summenzeile
    assert table.totals is None


def test_pdf_sort_numeric_and_by_option_order(setup):
    ctx, definition = setup
    by_amount = list_provider.list_table(ctx, definition.id, {"linked_list_sort_by": "k2", "linked_list_sort_direction": "desc"})
    assert [row[0].v for row in _rows(by_amount)] == ["Seil", "Zelt", "Kocher"]
    by_option = list_provider.list_table(ctx, definition.id, {"linked_list_sort_by": "k4"})
    # Optionsreihenfolge (Jungschar vor Leitung), nicht alphabetisch nach Name
    assert [row[3].v for row in _rows(by_option)] == ["Jungschar", "Jungschar", "Leitung"]


def test_pdf_filter_by_option_and_yes_no(setup):
    ctx, definition = setup
    jung = list_provider.list_table(ctx, definition.id, {"linked_list_filter_column": "k4", "linked_list_filter_option_id": "optJung"})
    assert [row[0].v for row in _rows(jung)] == ["Kocher", "Seil"]
    unpaid = list_provider.list_table(ctx, definition.id, {"linked_list_filter_column": "k5", "linked_list_filter_bool": False})
    assert [row[0].v for row in _rows(unpaid)] == ["Kocher"]
    paid = list_provider.list_table(ctx, definition.id, {"linked_list_filter_column": "k5", "linked_list_filter_bool": True})
    assert [row[0].v for row in _rows(paid)] == ["Zelt", "Seil"]
    # Text-Filter auf eine Zahlspalte: auf dem angezeigten Wert
    text = list_provider.list_table(ctx, definition.id, {"linked_list_filter_column": "k2", "linked_list_filter_text": "1’234"})
    assert [row[0].v for row in _rows(text)] == ["Seil"]


def test_pdf_totals_with_switch_and_per_group(setup):
    ctx, definition = setup
    table = list_provider.list_table(ctx, definition.id, {"linked_list_show_totals": True})
    assert [cell.v for cell in table.totals] == ["Total", "1’254.00 CHF", "", "", ""]
    assert table.totals[1].export.value == "1254.0"
    filtered = list_provider.list_table(ctx, definition.id, {
        "linked_list_show_totals": True, "linked_list_filter_column": "k4", "linked_list_filter_option_id": "optJung",
    })
    assert filtered.totals[1].v == "1’244.00 CHF"
    grouped = list_provider.list_table(ctx, definition.id, {"linked_list_show_totals": True, "linked_list_group_by": "k4"})
    by_group = {row[3].v: row[1].v for row in _rows(grouped)}
    assert by_group == {"Leitung": "10.00 CHF", "Jungschar": "1’244.00 CHF"}


def test_pdf_snapshot_keeps_option_text_after_rename(db, setup):
    ctx, definition = setup
    snapshot = list_snapshot_service.compute_whole_list_snapshot(db, definition.id, tenant_id=definition.tenant_id)
    column = next(c for c in definition.columns if c.key == "k4")
    column.config_json = {"options": [{"id": "optJung", "label": "Junge"}, {"id": "optLeit", "label": "Leitung"}]}
    db.flush()
    frozen = list_provider.list_table(ctx, definition.id, {"list_snapshot": snapshot, "linked_list_filter_column": "k4",
                                                            "linked_list_filter_option_id": "optJung", "linked_list_show_totals": True})
    assert [row[3].v for row in _rows(frozen)] == ["Jungschar", "Jungschar"]
    assert frozen.totals[1].v == "1’244.00 CHF"
    live = list_provider.list_table(ctx, definition.id, {"linked_list_filter_column": "k4", "linked_list_filter_option_id": "optJung"})
    assert {row[3].v for row in _rows(live)} == {"Junge"}


def test_document_studio_params_map_to_block_config(setup):
    from app.documents.catalog import ListTableParams

    params = ListTableParams(filter_column="k5", filter_bool="no", show_totals=True, filter_option_id="optJung")
    assert params.filter_bool == "no"
    with pytest.raises(ValueError):
        ListTableParams(filter_bool="vielleicht")
    with pytest.raises(ValueError):
        ListTableParams(filter_option_id="x" * 40)


# ── CSV / Excel ─────────────────────────────────────────────────────────────────────────────


def _export_rows(ctx, definition, config=None):
    table = list_provider.list_table(ctx, definition.id, {"linked_list_show_totals": True, **(config or {})})
    return [("Material", exports.table_rows(table, strings_for("de")))]


def test_csv_writes_plain_numbers_swiss_dates_and_yes_no(setup):
    ctx, definition = setup
    content = exports.to_csv(_export_rows(ctx, definition)).decode("utf-8").lstrip("﻿")
    rows = list(csv.reader(io.StringIO(content), delimiter=";"))
    assert rows[0] == ["Name", "Betrag", "Datum", "Gruppe", "Bezahlt"]
    assert rows[1] == ["Zelt", "10.00", "01.03.2026", "Leitung", "Ja"]
    assert rows[2] == ["Kocher", "9.50", "15.01.2026", "Jungschar", "Nein"]
    assert rows[3][1] == "1234.50" and rows[3][2] == ""
    assert rows[4][:2] == ["Total", "1254.00"]


@pytest.mark.parametrize("language, yes, no", [("en", "Yes", "No"), ("fr", "Oui", "Non"), ("it", "Sì", "No")])
def test_yes_no_in_document_language(setup, language, yes, no):
    ctx, definition = setup
    table = list_provider.list_table(ctx, definition.id, {})
    rows = exports.table_rows(table, strings_for(language))
    assert [str(row[4]) for row in rows[1:]] == [yes, no, yes]


def test_csv_negative_numbers_get_no_apostrophe_but_formulas_do():
    table = TableData(
        columns=[TableColumn(key="a"), TableColumn(key="b")],
        groups=[TableGroup(rows=[TableRow(cells=[
            Cell(k="amount", v="-12.50", export=CellExport(kind="number", value="-12.5", decimals=2)),
            Cell(k="text", v="=HYPERLINK(\"x\")"),
        ])])],
    )
    content = exports.to_csv([("T", exports.table_rows(table, {}))]).decode("utf-8")
    assert '-12.50;"\'=HYPERLINK' in content


def test_xlsx_has_real_number_and_date_cells(setup):
    ctx, definition = setup
    workbook = load_workbook(io.BytesIO(exports.to_xlsx(_export_rows(ctx, definition))))
    sheet = workbook.active
    assert sheet["B2"].value == 10 and sheet["B2"].data_type == "n" and sheet["B2"].number_format == "#,##0.00"
    assert sheet["B4"].value == Decimal("1234.50") or sheet["B4"].value == 1234.5
    assert sheet["C2"].value.date() == date(2026, 3, 1) and sheet["C2"].number_format == "DD.MM.YYYY"
    assert sheet["D2"].value == "Leitung" and sheet["E2"].value == "Ja" and sheet["E3"].value == "Nein"
    assert sheet["A5"].value == "Total" and float(sheet["B5"].value) == 1254.0


def test_export_values_are_never_serialized():
    """Typst-Daten und Inhalts-Hash (hashing.canonical_content) bleiben für bestehende Protokolle gleich."""
    cell = Cell(k="text", v="x", export=CellExport(kind="date", value="2026-01-01"))
    assert "export" not in cell.model_dump(mode="json")
    assert Cell(k="text", v="x").model_dump(mode="json") == cell.model_dump(mode="json")


# ── Block-Einstellungen ────────────────────────────────────────────────────────────────────


def test_block_settings_accept_new_keys_strictly():
    values = _list_display_values({"filter_column": "k4", "filter_option_id": "optJung", "filter_bool": None, "show_totals": True})
    assert values == {"linked_list_filter_column": "k4", "linked_list_filter_option_id": "optJung", "linked_list_filter_bool": None,
                      "linked_list_show_totals": True}
    assert _list_display_values({"filter_option_id": ""}) == {"linked_list_filter_option_id": None}
    for bad in ({"filter_option_id": "x y"}, {"filter_option_id": 5}, {"filter_bool": "ja"}, {"show_totals": None}, {"totals": True}):
        with pytest.raises(BlockError):
            _list_display_values(bad)


def test_template_block_config_knows_the_new_keys():
    form_type = element_type_id_for_code("form")
    element_config.validate_block_config(form_type, {
        "linked_list_filter_option_id": "optJung", "linked_list_filter_bool": False, "linked_list_show_totals": True,
    })
    with pytest.raises(ValueError):
        element_config.validate_block_config(form_type, {"linked_list_show_totals": "ja"})
