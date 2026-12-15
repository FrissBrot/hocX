"""Listen 1.17, L4 und L5: Spalten umwandeln (Vorschau, «Umwandeln und Unpassende leeren», Audit,
Lesekreis-Sperre) und Import mit Feldtypen (Erkennung, ungültige Zellen, Pflicht, neue Optionen,
Fehlerzeilen-Download mit Formelschutz)."""
from __future__ import annotations

import asyncio
import csv
import io
import json

import pytest
from fastapi import HTTPException, UploadFile
from openpyxl import Workbook, load_workbook
from sqlalchemy import select, text
from starlette.datastructures import Headers

from app.api.routes import lists as list_routes
from app.models import ListColumn, ListDefinition, ListEntry
from app.schemas.list_definition import ListColumnConvertRequest, ListColumnUpdate
from app.services import field_values, list_from_file_service, tabular_import
from app.services.field_values import convert
from tests.factories import make_app_user, make_current_user, make_list_definition, make_list_entry, make_tenant


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    """prepare_import beendet die Transaktion vor dem Lesen; im db-Fixture nur flushen."""
    real = tabular_import.prepare_import

    class _NoCommit:
        def __init__(self, inner):
            self._db = inner

        def commit(self):
            self._db.flush()

    monkeypatch.setattr(tabular_import, "prepare_import", lambda session, user: real(_NoCommit(session), user))
    monkeypatch.setattr(db, "rollback", lambda: None)


def _writer(db, tenant, email="writer@example.org"):
    account = make_app_user(db, email, tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=account.id)


def _text_list(db, tenant_id, values: list[str | None]):
    definition = make_list_definition(db, tenant_id, first_title="Name", second_title="Wert")
    for index, value in enumerate(values):
        make_list_entry(
            db, definition.id, sort_index=index * 10, first_value={"text_value": f"Zeile {index}"},
            second_value={"text_value": value} if value is not None else None,
        )
    return definition


def _values(db, definition, key="k2"):
    entries = db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.sort_index)).all()
    for entry in entries:
        db.refresh(entry)
    return [(entry.values_json or {}).get(key) for entry in entries]


def _column(db, definition, key="k2") -> ListColumn:
    return db.scalar(select(ListColumn).where(ListColumn.list_definition_id == definition.id, ListColumn.key == key))


# ── Umwandlung ohne Datenbank ──────────────────────────────────────────────────────────────


def test_conversion_plan_number_respects_comma_column_and_leading_zero():
    texts = [{"text_value": v} for v in ("1.234,50", "12", "08000", "abc")]
    plan = convert.plan(field_values.Field("text"), "number", {}, texts)
    assert plan.comma_decimal
    assert plan.convert(texts[0]) == {"number_value": 1234.5}
    assert plan.convert(texts[1]) == {"number_value": 12}
    for bad in texts[2:]:
        with pytest.raises(field_values.FieldValueError):
            plan.convert(bad)


def test_conversion_plan_date_boolean_choice_and_back_to_text():
    date_plan = convert.plan(field_values.Field("text"), "date", None, [])
    assert date_plan.convert({"text_value": "1.2.2026"}) == {"date_value": "2026-02-01"}
    with pytest.raises(field_values.FieldValueError):
        date_plan.convert({"text_value": "45000"})  # Excel-Seriennummer in einer Textspalte ist kein Datum
    bool_plan = convert.plan(field_values.Field("text"), "boolean", None, [])
    assert bool_plan.convert({"text_value": "Oui"}) == {"bool_value": True}
    assert bool_plan.convert({"text_value": "nein"}) == {}
    values = [{"text_value": v} for v in ("Leiter", "leiter ", "Kind", "Kind")]
    choice_plan = convert.plan(field_values.Field("text"), "choice", {"options": [{"label": "egal"}]}, values)
    assert [o["label"] for o in field_values.options_of(choice_plan.target.config)] == ["Leiter", "Kind"]
    assert choice_plan.convert(values[1]) == choice_plan.convert(values[0])
    too_many = convert.plan(field_values.Field("text"), "choice", None, [{"text_value": f"W{i}"} for i in range(51)])
    assert too_many.too_many_options
    back = convert.plan(field_values.Field("number", {"decimals": 2, "unit": "kg"}), "text", None, [])
    assert back.convert({"number_value": 1234.5}) == {"text_value": "1’234.50 kg"}
    assert convert.plan(field_values.Field("boolean"), "text", None, [], yes="Oui").convert({"bool_value": True}) == {"text_value": "Oui"}
    with pytest.raises(field_values.FieldValueError):
        convert.plan(field_values.Field("participant"), "number", None, [])


# ── Umwandlung über die API ────────────────────────────────────────────────────────────────


def test_conversion_preview_counts_and_does_not_write(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = _text_list(db, tenant.id, ["12", "1’200.50", "n/a", None, "08000"])
    version = definition.content_version
    preview = list_routes.preview_column_conversion(
        definition.public_id, "k2", ListColumnConvertRequest(value_type="number"), db=db, user=user,
    )
    assert (preview["total"], preview["filled"], preview["convertible"], preview["failing"], preview["empty"]) == (5, 4, 2, 2, 1)
    assert preview["failing_examples"] == ["n/a", "08000"]
    assert preview["examples"][1] == {"text": "1’200.50", "result": "1’200.5"}
    assert preview["locked"] is False
    db.refresh(definition)
    assert definition.content_version == version
    assert _values(db, definition)[0] == {"text_value": "12"}
    assert _column(db, definition).value_type == "text"


def test_convert_and_clear_failing_in_one_transaction_with_audit(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = _text_list(db, tenant.id, ["12", "n/a", "3,5", None])
    list_routes.patch_column(
        definition.public_id, "k2", ListColumnUpdate(value_type="number", convert="clear_failing"), db=db, user=user,
    )
    assert _column(db, definition).value_type == "number"
    assert _values(db, definition) == [{"number_value": 12}, None, {"number_value": 3.5}, None]
    # Andere Spalten bleiben unberührt
    assert _values(db, definition, "k1")[1] == {"text_value": "Zeile 1"}
    audit = db.execute(
        text("SELECT details_json FROM audit_log WHERE action = 'list.column_converted' AND entity_id = :id"), {"id": definition.id}
    ).scalar_one()
    assert audit["converted"] == 2 and audit["cleared"] == 1 and audit["to"] == "number"
    assert "n/a" not in json.dumps(audit)


def test_convert_strict_refuses_when_values_do_not_fit(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = _text_list(db, tenant.id, ["12", "n/a"])
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_column(definition.public_id, "k2", ListColumnUpdate(value_type="number", convert="strict"), db=db, user=user)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "list_convert_failing"


def test_convert_text_to_choice_builds_options_from_values(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = _text_list(db, tenant.id, ["Leiter", "Kind", "kind", None])
    list_routes.patch_column(
        definition.public_id, "k2", ListColumnUpdate(value_type="choice", config={"options": []}, convert="clear_failing"), db=db, user=user,
    )
    column = _column(db, definition)
    options = field_values.options_of(column.config_json)
    assert [option["label"] for option in options] == ["Leiter", "Kind"]
    values = _values(db, definition)
    assert values[0] == {"option_id": options[0]["id"]} and values[1] == values[2] == {"option_id": options[1]["id"]}


def test_convert_number_back_to_text_and_unsupported_pairs(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = make_list_definition(db, tenant.id, second_title="Betrag", second_type="number")
    _column(db, definition).config_json = {"decimals": 2}
    make_list_entry(db, definition.id, second_value={"number_value": 1234.5})
    db.flush()
    list_routes.patch_column(definition.public_id, "k2", ListColumnUpdate(value_type="text", convert="clear_failing"), db=db, user=user)
    assert _values(db, definition) == [{"text_value": "1’234.50"}]
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_column(definition.public_id, "k2", ListColumnUpdate(value_type="participant", convert="clear_failing"), db=db, user=user)
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "list_convert_unsupported"


def test_conversion_is_tenant_scoped(db):
    tenant, other = make_tenant(db, "Eigen"), make_tenant(db, "Fremd")
    definition = _text_list(db, tenant.id, ["12"])
    stranger = _writer(db, other, "fremd@example.org")
    with pytest.raises(HTTPException) as exc:
        list_routes.preview_column_conversion(definition.public_id, "k2", ListColumnConvertRequest(value_type="number"), db=db, user=stranger)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_column(definition.public_id, "k2", ListColumnUpdate(value_type="number", convert="clear_failing"), db=db, user=stranger)
    assert exc.value.status_code == 404


# ── Erkennung «Liste aus Datei» ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "values, header, expected",
    [
        (["14.12.2026", "1.2.26", "2026-01-31"], "Datum", "date"),
        (["12", "1’200.50", "-3,5"], "Betrag", "number"),
        (["8000", "3011"], "PLZ", None),
        (["0791234567", "0441234567"], "Kontakt", None),
        (["Ja", "nein", "x", "Oui", "sì"], "Bezahlt", "boolean"),
        (["1", "0"], "Anzahl", "number"),
        (["45000"], "Wert", "number"),
        (["Zürich", "Bern"], "Ort", None),
    ],
)
def test_scalar_type_detection(values, header, expected):
    assert list_from_file_service.scalar_type(values, header) == expected


def test_choice_detection_needs_few_distinct_values():
    assert list_from_file_service.looks_like_choice(["Leiter", "Kind", "Kind", "Leiter", "Kind", "Kind"])
    assert not list_from_file_service.looks_like_choice(["Leiter", "Kind", "Kind"])  # zu wenige Zeilen
    assert not list_from_file_service.looks_like_choice([f"Wert {i}" for i in range(20)])


# ── Import mit Feldtypen ───────────────────────────────────────────────────────────────────


def _upload(data: bytes, filename: str = "liste.csv") -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename, headers=Headers({"content-type": "text/csv"}))


def _typed_list(db, tenant_id):
    definition = make_list_definition(
        db, tenant_id, first_title="Name", second_title="Betrag", second_type="number",
        extra_columns=[("Datum", "date"), ("Gruppe", "choice"), ("Bezahlt", "boolean")],
    )
    columns = {column.title: column for column in definition.columns}
    columns["Name"].is_required = True
    columns["Gruppe"].config_json = {"options": [{"id": "opt-leiter", "label": "Leiter"}]}
    db.flush()
    return definition


CSV = (
    "Name;Betrag;Datum;Gruppe;Bezahlt\n"
    "Anna;12,50;14.12.2026;Leiter;ja\n"
    "Ben;viel;2026-01-31;Kind;nein\n"
    ";5;;;\n"
    "=HYPERLINK(\"x\");7;31.02.2026;Leiter;oui\n"
).encode()


def _preview(db, user, definition, data, options=None):
    return asyncio.run(list_routes._preview_list_import_impl(
        list_definition_id=definition.public_id, file=_upload(data), column_map="", options=json.dumps(options or {}), db=db, user=user,
    ))


def _import(db, user, definition, data, options=None):
    return asyncio.run(list_routes._import_list_impl(
        list_definition_id=definition.public_id, file=_upload(data), column_map="", options=json.dumps(options or {}), db=db, user=user,
    ))


def test_import_preview_reports_invalid_cells_new_options_and_missing_required(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = _typed_list(db, tenant.id)
    preview = _preview(db, user, definition, CSV)
    keys = {column.title: column.key for column in definition.columns}
    rows = {row.row_number: row for row in preview.rows}
    betrag = next(cell for cell in rows[3].cells if cell.column_id == keys["Betrag"])
    assert betrag.tokens[0].status == "invalid" and betrag.tokens[0].reason == "notNumber"
    gruppe = next(cell for cell in rows[3].cells if cell.column_id == keys["Gruppe"])
    assert gruppe.tokens[0].status == "newOption"
    assert rows[4].missing_required == [keys["Name"]]
    datum = next(cell for cell in rows[5].cells if cell.column_id == keys["Datum"])
    assert datum.tokens[0].reason == "notDate"
    assert preview.skip_count == 1 and preview.invalid_count == 2


def test_import_skips_rows_without_required_value_and_imports_rest(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = _typed_list(db, tenant.id)
    result = _import(db, user, definition, CSV)
    assert (result.created, result.skipped, result.invalid, result.options_created) == (3, 1, 2, 1)
    keys = {column.title: column.key for column in definition.columns}
    entries = db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.sort_index)).all()
    first, second, third = (entry.values_json for entry in entries)
    assert first[keys["Betrag"]] == {"number_value": 12.5}
    assert first[keys["Datum"]] == {"date_value": "2026-12-14"}
    assert first[keys["Gruppe"]] == {"option_id": "opt-leiter"}
    assert first[keys["Bezahlt"]] == {"bool_value": True}
    assert keys["Betrag"] not in second and keys["Bezahlt"] not in second
    db.refresh(definition)
    gruppe = next(column for column in definition.columns if column.key == keys["Gruppe"])
    options = field_values.options_of(gruppe.config_json)
    assert [option["label"] for option in options] == ["Leiter", "Kind"]
    assert second[keys["Gruppe"]] == {"option_id": options[1]["id"]}
    assert keys["Datum"] not in third  # 31.02. ungültig, Zelle leer


def test_import_without_new_options_reports_unknown_option(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = _typed_list(db, tenant.id)
    preview = _preview(db, user, definition, CSV, {"create_missing_options": False})
    keys = {column.title: column.key for column in definition.columns}
    gruppe = next(cell for row in preview.rows for cell in row.cells if cell.column_id == keys["Gruppe"] and cell.text == "Kind")
    assert gruppe.tokens[0].reason == "unknownOption"


def _errors(db, user, definition, data, fmt):
    response = asyncio.run(list_routes._list_import_errors_impl(
        list_definition_id=definition.public_id, file=_upload(data), column_map="", options="{}", format=fmt, db=db, user=user,
    ))
    return response


def test_error_download_csv_lists_reasons_and_is_injection_safe(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = _typed_list(db, tenant.id)
    response = _errors(db, user, definition, CSV, "csv")
    assert response.headers["content-disposition"].endswith('-errors.csv"')
    rows = list(csv.reader(io.StringIO(response.body.decode("utf-8-sig")), delimiter=";"))
    assert rows[0] == ["Zeile", "Name", "Betrag", "Datum", "Gruppe", "Bezahlt", "Grund"]
    by_row = {row[0]: row for row in rows[1:]}
    assert set(by_row) == {"3", "4", "5"}
    assert "keine Zahl" in by_row["3"][-1]
    assert "Pflichtwert fehlt" in by_row["4"][-1]
    assert by_row["5"][1].startswith("'=")  # Formelschutz
    audit = db.execute(
        text("SELECT details_json FROM audit_log WHERE action = 'list.import_errors_downloaded' AND entity_id = :id"), {"id": definition.id}
    ).scalar_one()
    assert audit == {"format": "csv", "rows": 3}
    db.refresh(definition)
    assert db.scalar(select(ListEntry.id).where(ListEntry.list_definition_id == definition.id)) is None  # schreibt nichts


def test_error_download_xlsx_keeps_formula_as_text(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    definition = _typed_list(db, tenant.id)
    response = _errors(db, user, definition, CSV, "xlsx")
    sheet = load_workbook(io.BytesIO(response.body)).active
    values = [[cell.value for cell in row] for row in sheet.iter_rows()]
    formula_cell = next(row[1] for row in values[1:] if row[0] == "5")
    cell = next(c for row in sheet.iter_rows() for c in row if c.value == formula_cell)
    assert cell.data_type == "s"


def test_error_download_is_tenant_scoped(db):
    tenant, other = make_tenant(db, "Eigen"), make_tenant(db, "Fremd")
    definition = _typed_list(db, tenant.id)
    stranger = _writer(db, other, "fremd@example.org")
    with pytest.raises(HTTPException) as exc:
        _errors(db, stranger, definition, CSV, "csv")
    assert exc.value.status_code == 404


def _xlsx(rows):
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_list_from_file_suggests_types_and_creates_choice_options(db):
    from datetime import date

    tenant = make_tenant(db)
    user = _writer(db, tenant)
    rows = [["Name", "Betrag", "Datum", "Bezahlt", "Gruppe", "PLZ"]]
    for index in range(8):
        rows.append([f"Person {index}", 10 + index, date(2026, 1, index + 1), "ja" if index % 2 else "nein", "Kind" if index % 3 else "Leiter", "8000"])
    data = _xlsx(rows)
    preview = asyncio.run(list_routes._preview_list_from_file_impl(
        file=_upload(data, "liste.xlsx"), spec="", db=db, user=user,
    ))
    types = {column.source: column.value_type for column in preview.columns}
    assert types == {"Name": "text", "Betrag": "number", "Datum": "date", "Bezahlt": "boolean", "Gruppe": "choice", "PLZ": "text"}
    spec = {"name": "Neu", "columns": [{"source": c.source, "title": c.title, "value_type": c.value_type, "include": True} for c in preview.columns]}
    result = asyncio.run(list_routes._create_list_from_file_impl(file=_upload(data, "liste.xlsx"), spec=json.dumps(spec), db=db, user=user))
    assert result.created == 8 and result.invalid == 0
    definition = db.scalar(select(ListDefinition).where(ListDefinition.public_id == result.list_id))
    gruppe = next(column for column in definition.columns if column.title == "Gruppe")
    assert sorted(option["label"] for option in field_values.options_of(gruppe.config_json)) == ["Kind", "Leiter"]
    datum = next(column for column in definition.columns if column.title == "Datum")
    entry = db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.sort_index)).first()
    assert entry.values_json[datum.key] == {"date_value": "2026-01-01"}


def test_list_from_file_error_download(db):
    tenant = make_tenant(db)
    user = _writer(db, tenant)
    data = "Name;Betrag\nAnna;12\nBen;viel\n".encode()
    spec = {"columns": [{"source": "Name", "title": "Name", "value_type": "text"}, {"source": "Betrag", "title": "Betrag", "value_type": "number"}]}
    response = asyncio.run(list_routes._list_from_file_errors_impl(file=_upload(data), spec=json.dumps(spec), format="csv", db=db, user=user))
    rows = list(csv.reader(io.StringIO(response.body.decode("utf-8-sig")), delimiter=";"))
    assert len(rows) == 2 and rows[1][:3] == ["3", "Ben", "viel"]
