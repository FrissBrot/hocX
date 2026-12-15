"""Listen-Feldtypen Zahl, Datum, Auswahl, Ja/Nein, Spalten-Einstellungen und Pflicht (1.17, L1).

Feldwerte-Modul (Prüfen, Anzeigen, Sortieren, Summen, Parsen) und die Listen-API darauf:
Spalten-CRUD mit Typ/Config/Pflicht, typisierte Werte, Pflicht hart beim Anlegen und Leeren,
Bestand markiert, Summen, Option in Verwendung, Mandantentrennung, Export/Import/Klon.
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import lists as lists_route
from app.models import ListDefinition, ListEntry
from app.schemas.list_definition import ListColumnCreate, ListColumnUpdate, ListDefinitionCreate, ListEntryCreate, ListEntryUpdate
from app.services import field_values, list_columns, list_snapshot_service, public_id_service
from app.services.list_service import ListService, OptionInUseError, RequiredMissingError
from app.services.tenant_import_service import validated_column_row
from tests.factories import make_current_user, make_list_definition, make_list_entry, make_tenant

service = ListService()


# ── Feldwerte-Modul (ohne Datenbank) ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1234", "1234"), ("1234.5", "1234.5"), ("1234,5", "1234.5"), ("1'234.50", "1234.50"), ("1’234.50", "1234.50"),
        ("1 234,50", "1234.50"), ("-12", "-12"), ("0.5", "0.5"), ("'-12", "-12"),
    ],
)
def test_parse_number_accepts_swiss_and_common_forms(text, expected):
    assert field_values.parse_number(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["0791234567", "08000", "+41 79", "12%", "12 kg", "1e5", "1234567890123456", "abc", "", "1,2,3"])
def test_parse_number_rejects_phone_numbers_units_and_text(text):
    with pytest.raises(ValueError):
        field_values.parse_number(text)


def test_number_values_and_swiss_format():
    field = field_values.Field("number", {"decimals": 2, "unit": "CHF"})
    assert field_values.normalize_scalar(field, {"number_value": 1234.5}) == {"number_value": 1234.5}
    assert field_values.normalize_scalar(field, {"number_value": "1’234.5"}) == {"number_value": 1234.5}
    assert field_values.normalize_scalar(field, {"number_value": 7}) == {"number_value": 7}
    assert field_values.display_text(field, {"number_value": 1234.5}) == "1’234.50 CHF"
    assert field_values.display_text(field_values.Field("number"), {"number_value": -1234567.125}) == "-1’234’567.125"
    for bad in (10**12, 1.23456, float("nan"), True, "x", [1]):
        with pytest.raises(field_values.FieldValueError):
            field_values.normalize_scalar(field, {"number_value": bad})


def test_date_choice_boolean_and_text_values():
    assert field_values.normalize_scalar(field_values.Field("date"), {"date_value": "2026-12-14"}) == {"date_value": "2026-12-14"}
    assert field_values.display_text(field_values.Field("date"), {"date_value": "2026-02-01"}) == "01.02.2026"
    for bad in ("14.12.2026", "1899-12-31", "2026-02-30", 20261214):
        with pytest.raises(field_values.FieldValueError):
            field_values.normalize_scalar(field_values.Field("date"), {"date_value": bad})
    choice = field_values.Field("choice", {"options": [{"id": "aaaa1", "label": "A"}]})
    assert field_values.normalize_scalar(choice, {"option_id": "aaaa1"}) == {"option_id": "aaaa1"}
    with pytest.raises(field_values.FieldValueError):
        field_values.normalize_scalar(choice, {"option_id": "A"})  # nie der Text
    boolean = field_values.Field("boolean")
    assert field_values.normalize_scalar(boolean, {"bool_value": True}) == {"bool_value": True}
    assert field_values.normalize_scalar(boolean, {"bool_value": False}) == {}  # leer = Nein
    with pytest.raises(field_values.FieldValueError):
        field_values.normalize_scalar(boolean, {"bool_value": "ja"})
    assert field_values.display_text(boolean, {}, yes="Ja", no="Nein") == "Nein"
    with pytest.raises(field_values.FieldValueError) as exc:
        field_values.normalize_scalar(field_values.Field("text"), {"text_value": "x" * (field_values.MAX_TEXT_LENGTH + 1)})
    assert exc.value.code == "field_value_too_long"


def test_old_client_sending_text_into_a_number_column_is_rejected():
    with pytest.raises(field_values.FieldValueError) as exc:
        field_values.normalize_scalar(field_values.Field("number"), {"text_value": "12"})
    assert exc.value.code == "field_value_type_mismatch"


def test_config_validation_and_server_side_option_ids():
    config = field_values.normalize_config("choice", {"options": [{"label": " A "}, {"id": "client-choice", "label": "B"}]}, previous={})
    ids = [option["id"] for option in config["options"]]
    assert [option["label"] for option in config["options"]] == ["A", "B"]
    assert "client-choice" not in ids and len(set(ids)) == 2  # Client wählt keine IDs
    kept = field_values.normalize_config("choice", {"options": [{"id": ids[0], "label": "A neu"}]}, previous=config)
    assert kept["options"] == [{"id": ids[0], "label": "A neu"}]
    for bad in (
        {"options": [{"label": "A"}, {"label": "a "}]},
        {"options": [{"label": ""}]},
        {"options": [{"label": "x" * 101}]},
        {"options": [{"label": str(i)} for i in range(51)]},
        {"options": "A,B"},
        {"colors": True},
    ):
        with pytest.raises(field_values.FieldConfigError):
            field_values.normalize_config("choice", bad, previous={})
    assert field_values.normalize_config("number", {"decimals": 2, "unit": " kg "}) == {"decimals": 2, "unit": "kg"}
    for bad in ({"decimals": 5}, {"decimals": True}, {"unit": "x" * 13}, {"options": []}):
        with pytest.raises(field_values.FieldConfigError):
            field_values.normalize_config("number", bad)
    # Nachsichtig (Mandanten-Import): Unpassendes fällt weg statt abgelehnt
    assert field_values.normalize_config("number", {"decimals": 9, "unit": "kg", "evil": 1}, strict=False) == {"unit": "kg"}


def test_sort_key_is_typed_and_empty_goes_last():
    number = field_values.Field("number")
    values = [{"number_value": 10}, {}, {"number_value": 9}, {"number_value": -1}]
    assert sorted(values, key=lambda v: field_values.sort_key(number, v)) == [{"number_value": -1}, {"number_value": 9}, {"number_value": 10}, {}]
    choice = field_values.Field("choice", {"options": [{"id": "zzzz", "label": "Z"}, {"id": "aaaa", "label": "A"}]})
    ordered = sorted([{"option_id": "aaaa"}, {"option_id": "zzzz"}], key=lambda v: field_values.sort_key(choice, v))
    assert ordered == [{"option_id": "zzzz"}, {"option_id": "aaaa"}]  # Optionsreihenfolge, nicht alphabetisch
    boolean = field_values.Field("boolean")
    assert field_values.sort_key(boolean, {"bool_value": True}) < field_values.sort_key(boolean, {})


def test_totals_are_exact():
    number = field_values.Field("number", {"decimals": 2})
    total, count = field_values.total(number, [{"number_value": 0.1}, {"number_value": 0.2}, {}, None])
    assert total == Decimal("0.3") and count == 2
    assert field_values.format_total(number, Decimal("1234.5")) == "1’234.50"
    assert field_values.total(field_values.Field("text"), []) is None


# ── Listen-API ─────────────────────────────────────────────────────────────────────────────


def _typed_list(db, tenant_id):
    created = service.create_definition(
        db,
        ListDefinitionCreate(
            name="Material",
            columns=[
                ListColumnCreate(title="Name", is_required=True),
                ListColumnCreate(title="Gewicht", value_type="number", config={"decimals": 1, "unit": "kg"}),
                ListColumnCreate(title="Bis", value_type="date"),
                ListColumnCreate(title="Gruppe", value_type="choice", config={"options": [{"label": "Pfadi"}, {"label": "Wölfe"}]}),
                ListColumnCreate(title="Bezahlt", value_type="boolean"),
            ],
        ),
        tenant_id=tenant_id,
    )
    definition = public_id_service.get_by_public_id(db, ListDefinition, created.id, tenant_id=tenant_id)
    keys = {column.title: column.key for column in list_columns.columns_of(definition)}
    return created, definition, keys


def test_create_columns_with_types_config_and_required(db):
    tenant = make_tenant(db)
    created, definition, keys = _typed_list(db, tenant.id)
    columns = {column.title: column for column in created.columns}
    assert columns["Name"].is_required is True
    assert columns["Gewicht"].config == {"decimals": 1, "unit": "kg"}
    options = columns["Gruppe"].config["options"]
    assert [option["label"] for option in options] == ["Pfadi", "Wölfe"] and all(option["id"] for option in options)
    # Snapshot (Protokoll) friert Einstellungen und Pflicht mit ein
    frozen = list_snapshot_service._structure(definition)
    assert {c["id"]: c["config"] for c in frozen["columns"]}[keys["Gruppe"]]["options"] == options
    assert {c["id"]: c["required"] for c in frozen["columns"]}[keys["Name"]] is True


def test_write_typed_values_and_read_them_back(db):
    tenant = make_tenant(db)
    created, definition, keys = _typed_list(db, tenant.id)
    option_id = next(c for c in created.columns if c.title == "Gruppe").config["options"][1]["id"]
    entry = service.create_entry(db, definition.id, ListEntryCreate(values={
        keys["Name"]: {"text_value": "Zelt"},
        keys["Gewicht"]: {"number_value": "12.5"},
        keys["Bis"]: {"date_value": "2026-12-14"},
        keys["Gruppe"]: {"option_id": option_id},
        keys["Bezahlt"]: {"bool_value": True},
    }))
    assert entry.values[keys["Gewicht"]] == {"number_value": 12.5}
    assert entry.values[keys["Gruppe"]] == {"option_id": option_id}
    assert entry.missing_required == []
    stored = db.get(ListEntry, db.scalar(select(ListEntry.id).where(ListEntry.public_id == entry.id)))
    assert stored.values_json[keys["Bis"]] == {"date_value": "2026-12-14"}
    # Ja -> Nein löscht den Wert (zweiwertig)
    updated = service.update_entry(db, stored.id, ListEntryUpdate(values={keys["Bezahlt"]: {"bool_value": False}}))
    assert keys["Bezahlt"] not in updated.values
    for bad in ({keys["Gewicht"]: {"text_value": "12"}}, {keys["Gruppe"]: {"option_id": "fremd"}}, {keys["Bis"]: {"date_value": "14.12.2026"}}):
        with pytest.raises(field_values.FieldValueError):
            service.update_entry(db, stored.id, ListEntryUpdate(values=bad))


def test_required_is_hard_on_create_and_clear_but_marks_the_existing_data(db):
    tenant = make_tenant(db)
    _created, definition, keys = _typed_list(db, tenant.id)
    with pytest.raises(RequiredMissingError) as exc:
        service.create_entry(db, definition.id, ListEntryCreate(values={keys["Gewicht"]: {"number_value": 1}}))
    assert exc.value.keys == [keys["Name"]] and exc.value.detail()["code"] == "list_required_missing"
    entry = service.create_entry(db, definition.id, ListEntryCreate(values={keys["Name"]: {"text_value": "Zelt"}}))
    internal = db.scalar(select(ListEntry.id).where(ListEntry.public_id == entry.id))
    with pytest.raises(RequiredMissingError):
        service.update_entry(db, internal, ListEntryUpdate(values={keys["Name"]: {}}))
    # Bestand: leere Pflichtzelle blockiert andere Zellen nicht, wird aber markiert und gezählt
    legacy = make_list_entry(db, definition.id, values={keys["Gewicht"]: {"number_value": 2}})
    read = service.update_entry(db, legacy.id, ListEntryUpdate(values={keys["Gewicht"]: {"number_value": 3}}))
    assert read.missing_required == [keys["Name"]]
    listed = {c.title: c for c in service.list_definitions(db, user=make_current_user(tenant.id, "admin"))[0].columns}
    assert listed["Name"].missing_count == 1
    assert listed["Gewicht"].total == "3"


def test_column_can_become_required_and_answer_counts_incomplete(db):
    tenant = make_tenant(db)
    definition = make_list_definition(db, tenant.id)
    make_list_entry(db, definition.id, first_value={"text_value": "a"})
    make_list_entry(db, definition.id, second_value={"text_value": "b"})
    column = list_columns.columns_of(definition)[1]
    read = service.update_column(db, definition, column, ListColumnUpdate(is_required=True))
    assert {c.id: c.missing_count for c in read.columns}[column.key] == 1


def test_boolean_cannot_be_required_and_type_change_resets_config(db):
    tenant = make_tenant(db)
    _created, definition, keys = _typed_list(db, tenant.id)
    bezahlt = list_columns.resolve_column(definition, keys["Bezahlt"])
    with pytest.raises(field_values.FieldConfigError):
        service.update_column(db, definition, bezahlt, ListColumnUpdate(is_required=True))
    gewicht = list_columns.resolve_column(definition, keys["Gewicht"])
    service.update_column(db, definition, gewicht, ListColumnUpdate(value_type="date"))
    assert gewicht.value_type == "date" and gewicht.config_json == {}
    name = list_columns.resolve_column(definition, keys["Name"])
    service.update_column(db, definition, name, ListColumnUpdate(value_type="boolean"))
    assert name.is_required is False


def test_option_rename_keeps_values_and_removing_a_used_option_is_refused(db):
    tenant = make_tenant(db)
    created, definition, keys = _typed_list(db, tenant.id)
    options = next(c for c in created.columns if c.title == "Gruppe").config["options"]
    service.create_entry(db, definition.id, ListEntryCreate(values={keys["Name"]: {"text_value": "x"}, keys["Gruppe"]: {"option_id": options[0]["id"]}}))
    gruppe = list_columns.resolve_column(definition, keys["Gruppe"])
    renamed = service.update_column(db, definition, gruppe, ListColumnUpdate(config={"options": [{"id": options[0]["id"], "label": "Pfadistufe"}, options[1]]}))
    assert next(c for c in renamed.columns if c.id == keys["Gruppe"]).config["options"][0] == {"id": options[0]["id"], "label": "Pfadistufe"}
    # Unbenutzte Option fällt weg
    service.update_column(db, definition, gruppe, ListColumnUpdate(config={"options": [{"id": options[0]["id"], "label": "Pfadistufe"}]}))
    with pytest.raises(OptionInUseError):
        service.update_column(db, definition, gruppe, ListColumnUpdate(config={"options": [{"label": "Neu"}]}))
    user = make_current_user(tenant.id, role="admin")
    with pytest.raises(HTTPException) as exc:
        lists_route.patch_column(definition.public_id, gruppe.key, ListColumnUpdate(config={"options": []}), db=db, user=user)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "list_option_in_use"


def test_api_errors_carry_codes(db):
    tenant = make_tenant(db)
    _created, definition, keys = _typed_list(db, tenant.id)
    user = make_current_user(tenant.id, role="admin")
    with pytest.raises(HTTPException) as exc:
        lists_route.create_entry(definition.public_id, ListEntryCreate(values={keys["Gewicht"]: {"number_value": 1}}), db=db, user=user)
    assert exc.value.status_code == 400 and exc.value.detail["code"] == "list_required_missing"
    assert exc.value.detail["columns"] == [keys["Name"]]


def test_api_rejects_invalid_column_config_with_code(db):
    tenant = make_tenant(db)
    definition = make_list_definition(db, tenant.id)
    user = make_current_user(tenant.id, role="admin")
    with pytest.raises(HTTPException) as exc:
        lists_route.create_column(definition.public_id, ListColumnCreate(title="X", value_type="number", config={"decimals": 9}), db=db, user=user)
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "field_config_invalid"


def test_foreign_tenant_cannot_change_typed_columns(db):
    tenant, other = make_tenant(db, "Eigen"), make_tenant(db, "Fremd")
    _created, definition, keys = _typed_list(db, tenant.id)
    stranger = make_current_user(other.id, role="admin")
    with pytest.raises(HTTPException) as exc:
        lists_route.patch_column(definition.public_id, keys["Gruppe"], ListColumnUpdate(config={"options": []}), db=db, user=stranger)
    assert exc.value.status_code == 404


def test_tenant_import_validates_column_settings():
    row = validated_column_row({
        "key": "0193f3a0-0000-7000-8000-000000000001", "title": "Gruppe", "value_type": "choice", "sort_index": 10,
        "config_json": {"options": [{"id": "abcd1", "label": "A"}, {"id": "abcd1", "label": "B"}, {"label": "C" * 500}], "x": 1},
        "is_required": True,
    })
    assert row["config_json"]["options"][0] == {"id": "abcd1", "label": "A"}
    assert all(len(option["label"]) <= 100 for option in row["config_json"]["options"])
    assert len({option["id"] for option in row["config_json"]["options"]}) == len(row["config_json"]["options"])
    assert row["is_required"] is True
    boolean = validated_column_row({"key": "0193f3a0-0000-7000-8000-000000000002", "title": "B", "value_type": "boolean", "is_required": True})
    assert boolean["is_required"] is False
    old = validated_column_row({"key": "0193f3a0-0000-7000-8000-000000000003", "title": "Alt", "value_type": "text"})
    assert old["config_json"] == {} and old["is_required"] is False


def test_tenant_transfer_drops_invalid_typed_values():
    from app.services.tenant_transfer_common import remap_list_value

    options = {"options": [{"id": "abcd1", "label": "A"}]}
    assert remap_list_value("choice", {"option_id": "fremd"}, {}, {}, config=options) == {}
    assert remap_list_value("number", {"number_value": "1e999"}, {}, {}) == {}
    assert remap_list_value("number", {"number_value": 5, "evil": 1}, {}, {}) == {"number_value": 5}
    assert remap_list_value("text", {"text_value": "a"}, {}, {}) == {"text_value": "a"}
    assert remap_list_value("participant", {"participant_id": 9}, {}, {}) == {}


def test_tenant_data_export_and_import_format_show_typed_values(db):
    from datetime import date

    from app.documents.strings import strings_for
    from app.services.data_export import tenant as tenant_export
    from app.services.data_export import workbook
    from app.services.list_import_service import ImportScope, ListImportService

    tenant = make_tenant(db)
    created, definition, keys = _typed_list(db, tenant.id)
    option_id = next(c for c in created.columns if c.title == "Gruppe").config["options"][0]["id"]
    service.create_entry(db, definition.id, ListEntryCreate(values={
        keys["Name"]: {"text_value": "Zelt"}, keys["Gewicht"]: {"number_value": 12.5}, keys["Bis"]: {"date_value": "2026-12-14"},
        keys["Gruppe"]: {"option_id": option_id}, keys["Bezahlt"]: {"bool_value": True},
    }))
    (_name, sheet), = tenant_export._lists(db, tenant.id, "de", {})
    assert sheet.rows[0][:4] == ["Zelt", Decimal("12.5"), date(2026, 12, 14), "Pfadi"]
    assert sheet.rows[0][4]  # Ja-Wort der Sprache
    assert workbook.build([sheet])  # echte Zahl-/Datumszellen lassen sich schreiben

    info = ListImportService().format_info(
        db, definition, scope=ImportScope(tenant.id, True, False, False), strings=strings_for("de"),
    )
    assert info.rows[0] == ["Zelt", "12.5 kg", "14.12.2026", "Pfadi", "x"]


# ── Option löschen, die verwendet wird: leeren oder umhängen (1.17 L2, Entscheid F6) ─────────


def _choice_list_with_values(db, *, required=False):
    tenant = make_tenant(db)
    created, definition, keys = _typed_list(db, tenant.id)
    gruppe = list_columns.resolve_column(definition, keys["Gruppe"])
    if required:
        service.update_column(db, definition, gruppe, ListColumnUpdate(is_required=True))
    pfadi, woelfe = next(c for c in created.columns if c.title == "Gruppe").config["options"]
    for name, option in (("a", pfadi), ("b", pfadi), ("c", woelfe)):
        service.create_entry(db, definition.id, ListEntryCreate(values={keys["Name"]: {"text_value": name}, keys["Gruppe"]: {"option_id": option["id"]}}))
    return tenant, definition, keys, gruppe, pfadi, woelfe


def _group_values(db, definition, key):
    rows = db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id)).all()
    for row in rows:
        db.refresh(row)
    return sorted(row.values_json.get(key, {}).get("option_id", "") for row in rows)


def test_removing_a_used_option_reports_counts(db):
    tenant, definition, keys, gruppe, pfadi, woelfe = _choice_list_with_values(db)
    with pytest.raises(OptionInUseError) as raised:
        service.update_column(db, definition, gruppe, ListColumnUpdate(config={"options": [woelfe]}))
    assert raised.value.detail()["options"] == [{"id": pfadi["id"], "label": "Pfadi", "count": 2}]
    # nichts geändert
    assert _group_values(db, definition, keys["Gruppe"]) == sorted([pfadi["id"], pfadi["id"], woelfe["id"]])
    # API: 409 mit Anzahl (zuletzt, die Route rollt die Transaktion zurück)
    user = make_current_user(tenant.id, role="admin")
    with pytest.raises(HTTPException) as exc:
        lists_route.patch_column(definition.public_id, gruppe.key, ListColumnUpdate(config={"options": [woelfe]}), db=db, user=user)
    assert exc.value.status_code == 409
    assert exc.value.detail["options"] == [{"id": pfadi["id"], "label": "Pfadi", "count": 2}]


def test_removed_option_values_can_be_cleared(db):
    _tenant, definition, keys, gruppe, pfadi, woelfe = _choice_list_with_values(db)
    read = service.update_column(db, definition, gruppe, ListColumnUpdate(config={"options": [woelfe]}, option_moves={pfadi["id"]: None}))
    assert [o["id"] for o in next(c for c in read.columns if c.id == keys["Gruppe"]).config["options"]] == [woelfe["id"]]
    assert _group_values(db, definition, keys["Gruppe"]) == sorted(["", "", woelfe["id"]])


def test_removed_option_values_can_move_to_another_option(db):
    _tenant, definition, keys, gruppe, pfadi, woelfe = _choice_list_with_values(db)
    service.update_column(db, definition, gruppe, ListColumnUpdate(config={"options": [woelfe]}, option_moves={pfadi["id"]: woelfe["id"]}))
    assert _group_values(db, definition, keys["Gruppe"]) == [woelfe["id"]] * 3
    # andere Spalten bleiben unberührt
    names = sorted(row.values_json[keys["Name"]]["text_value"] for row in db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id)))
    assert names == ["a", "b", "c"]


def test_option_moves_are_validated(db):
    _tenant, definition, _keys, gruppe, pfadi, woelfe = _choice_list_with_values(db, required=True)
    # Pflichtspalte: nur umhängen
    with pytest.raises(field_values.FieldConfigError) as exc:
        service.update_column(db, definition, gruppe, ListColumnUpdate(config={"options": [woelfe]}, option_moves={pfadi["id"]: None}))
    assert exc.value.code == "list_option_move_required"
    # Ziel muss eine bleibende Option sein, Quelle eine wegfallende
    for moves in ({pfadi["id"]: pfadi["id"]}, {pfadi["id"]: "unbekannt"}, {woelfe["id"]: None}):
        with pytest.raises(field_values.FieldConfigError) as exc:
            service.update_column(db, definition, gruppe, ListColumnUpdate(config={"options": [woelfe]}, option_moves=moves))
        assert exc.value.code == "list_option_move_invalid"


def test_option_moves_stay_inside_the_list(db):
    # Gleicher Spalten-Key in einer fremden Liste: deren Werte bleiben unberührt
    _tenant, definition, keys, gruppe, pfadi, woelfe = _choice_list_with_values(db)
    other_tenant = make_tenant(db)
    other = make_list_definition(db, other_tenant.id)
    foreign = make_list_entry(db, other.id, values={keys["Gruppe"]: {"option_id": pfadi["id"]}})
    service.update_column(db, definition, gruppe, ListColumnUpdate(config={"options": [woelfe]}, option_moves={pfadi["id"]: None}))
    db.refresh(foreign)
    assert foreign.values_json[keys["Gruppe"]] == {"option_id": pfadi["id"]}
