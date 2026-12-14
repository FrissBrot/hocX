"""Vollständigkeit «jeder Leser × jeder Feldtyp» (1.17, Listen-Paket L1).

Grösstes fachliches Risiko neuer Feldtypen (PRUEFUNG Abschnitt 5, «Still leere Anzeige»): ein
Leser mit eigener «Wert → Text»-Kopie fällt bei einem unbekannten Typ still auf ``text_value``
zurück und zeigt den Wert leer. Dieser Test speist jeden Leser mit einem gefüllten Wert JEDES Typs
aus ``field_values.FIELD_TYPES`` und verlangt einen nicht leeren Text.

Ein neuer Typ ohne Beispielwert in ``SAMPLES`` macht ``test_every_type_has_a_sample`` rot; ein
Leser, der den neuen Typ nicht kennt, macht seinen Fall rot.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import get_args

import pytest

from app.documents.providers import lists as list_provider
from app.models.entities import ListColumn
from app.schemas.list_definition import ListValueType
from app.services import field_values, list_columns, tenant_transfer_common
from app.services import submission_service, word_import_service
from app.services.list_import_service import ListImportService
from app.services.protocol_service import _matrix_auto_cell_value

BACKEND_ROOT = Path(__file__).resolve().parents[1]

OPTIONS = {"options": [{"id": "opt-aaaa", "label": "Jungschar"}, {"id": "opt-bbbb", "label": "Pfadi"}]}
CONFIGS = {"number": {"decimals": 2, "unit": "kg"}, "choice": OPTIONS}

# Gefüllter, gespeicherter Wert je Typ (interne IDs) - für einen neuen Typ hier ergänzen
SAMPLES: dict[str, dict] = {
    "text": {"text_value": "Hallo"},
    "participant": {"participant_id": 11},
    "participants": {"participant_ids": [11, 12]},
    "event": {"event_id": 21},
    "number": {"number_value": 1234.5},
    "date": {"date_value": "2026-12-14"},
    "choice": {"option_id": "opt-bbbb"},
    "boolean": {"bool_value": True},
}
NAMES = {11: "Anna Muster", 12: "Max Muster"}
EVENTS = {21: "Hock"}


def _column(value_type: str) -> ListColumn:
    return ListColumn(key="k1", title="Spalte", value_type=value_type, sort_index=10, config_json=CONFIGS.get(value_type, {}), is_required=False)


def test_every_type_has_a_sample():
    assert set(SAMPLES) == set(field_values.FIELD_TYPES)


def test_type_lists_agree_everywhere():
    """API-Schema, Modell-CHECK und Spaltenhelfer nennen dieselben Typen wie das Feldwerte-Modul."""
    assert get_args(ListValueType) == field_values.FIELD_TYPES
    assert list_columns.VALUE_TYPES == field_values.FIELD_TYPES
    check = next(c for c in ListColumn.__table__.constraints if c.name == "ck_list_column_value_type")
    for value_type in field_values.FIELD_TYPES:
        assert f"'{value_type}'" in str(check.sqltext)
    assert set(field_values.VALUE_KEYS) == set(field_values.FIELD_TYPES)


@pytest.mark.parametrize("value_type", field_values.FIELD_TYPES)
def test_central_module_reads_every_type(value_type):
    column = _column(value_type)
    field = list_columns.field_of(column)
    stored = SAMPLES[value_type]
    assert not field_values.is_empty(field, stored)
    assert field_values.display_text(field, stored, participant_names=NAMES, event_titles=EVENTS, yes="Ja")
    assert field_values.sort_key(field, stored, text="x")[0] == 0
    assert field_values.sanitize_stored(field, stored) == stored


@pytest.mark.parametrize("value_type", field_values.FIELD_TYPES)
def test_list_columns_text_of(value_type):
    assert list_columns.text_of(SAMPLES[value_type], _column(value_type), participant_names=NAMES, event_titles=EVENTS)


@pytest.mark.parametrize("value_type", field_values.FIELD_TYPES)
def test_submission_label(value_type):
    participants = {pid: SimpleNamespace(display_name=name) for pid, name in NAMES.items()}
    events = {21: SimpleNamespace(title="Hock", classification=0, classification_min=0)}
    label = submission_service._value_label(
        value_type, SAMPLES[value_type], participants_by_id=participants, events_by_id=events, column=_column(value_type),
    )
    assert label and label != "—"


class _Ctx:
    """Stellvertreter für den Dokument-Kontext: löst die Beispiel-IDs auf."""

    language = "de"

    def entity_by_ref(self, model, ref):
        if model.__name__ == "Participant" and ref in NAMES:
            return SimpleNamespace(id=ref, display_name=NAMES[ref])
        if model.__name__ == "Event" and ref in EVENTS:
            return SimpleNamespace(id=ref, title=EVENTS[ref], event_date=date(2026, 12, 14), event_end_date=None)
        return None


@pytest.mark.parametrize("value_type", field_values.FIELD_TYPES)
def test_pdf_list_cell_and_sort(value_type):
    view = list_provider._View([("k1", "Spalte", value_type)], [], fields={"k1": list_columns.field_of(_column(value_type))})
    assert list_provider._list_value(_Ctx(), view, "k1", SAMPLES[value_type])
    assert list_provider._sort_value(_Ctx(), view, "k1", SAMPLES[value_type])[0] == 0


@pytest.mark.parametrize("value_type", field_values.FIELD_TYPES)
def test_pdf_snapshot_view_keeps_frozen_options(value_type):
    """Eingefrorener Snapshot trägt die Einstellungen: der Leser braucht keine Live-Spalte."""
    column = _column(value_type)
    snapshot = {
        "snapshot_version": 2,
        "columns": [{"id": "k1", "title": "Spalte", "value_type": value_type, "sort_index": 10, **list_columns.snapshot_settings(column)}],
        "entries": [{"id": 1, "values": {"k1": SAMPLES[value_type]}}],
    }
    view = list_provider._snapshot_view(snapshot, None)
    assert list_provider._list_value(_Ctx(), view, "k1", view.entries[0]["values"]["k1"])


@pytest.mark.parametrize("value_type", field_values.SCALAR_TYPES)
def test_matrix_cell_from_list(value_type):
    cell = _matrix_auto_cell_value({"row_type": "text"}, SAMPLES[value_type], _column(value_type))
    assert cell.get("text_value")


@pytest.mark.parametrize("value_type", field_values.FIELD_TYPES)
def test_tenant_transfer_keeps_values(value_type):
    remapped = tenant_transfer_common.remap_list_value(
        value_type, SAMPLES[value_type], {11: 111, 12: 112}, {21: 121}, config=CONFIGS.get(value_type),
    )
    assert not field_values.is_empty(field_values.Field(value_type=value_type, config=CONFIGS.get(value_type, {})), remapped)


@pytest.mark.parametrize("value_type", field_values.SCALAR_TYPES)
def test_import_and_word_import_read_formatted_text(value_type):
    """Import liest den formatierten Text wieder (Rundlauf Anzeige -> Import)."""
    column = _column(value_type)
    text = list_columns.text_of(SAMPLES[value_type], column, yes="x")
    cell = ListImportService._scalar_cell(column, text)
    assert cell.stored == SAMPLES[value_type]
    assert ListImportService._stored_value(cell) == SAMPLES[value_type]
    assert word_import_service._value_key(value_type, SAMPLES[value_type])
    if value_type != "choice":  # Word-Import kennt keine Optionen (schreibt nie Auswahl)
        assert word_import_service._display_value(value_type, SAMPLES[value_type], {})


@pytest.mark.parametrize("value_type", field_values.FIELD_TYPES)
def test_import_placeholder_and_words_in_every_locale(value_type):
    from app.core.locale_config_generated import SUPPORTED_LOCALES
    from app.documents.strings import strings_for

    for locale in sorted(SUPPORTED_LOCALES):
        strings = strings_for(locale)
        assert strings.get(f"listImport.placeholder.{value_type}"), (locale, value_type)
        assert strings.get("fieldValue.yes") and strings.get("fieldValue.no"), locale


def test_unknown_type_is_never_shown_as_text():
    """Ein (noch) unbekannter Typ zeigt nichts statt eines fremden text_value."""
    field = field_values.Field(value_type="zukunft")
    assert field_values.display_text(field, {"text_value": "falsch"}) == ""
    assert field_values.is_empty(field, {"text_value": "falsch"})


def test_forged_snapshot_settings_and_values_do_not_break_the_pdf():
    """Ein vom Client geschriebener list_snapshot (meetings.edit) mit unsinnigen Einstellungen oder
    Zahlen darf den PDF-Build nicht abstürzen lassen (Security-Review L1)."""
    snapshot = {
        "snapshot_version": 2,
        "columns": [
            {"id": "a", "title": "A", "value_type": "number", "sort_index": 10, "config": {"decimals": 30, "unit": "‮kg"}},
            {"id": "b", "title": "B", "value_type": "number", "sort_index": 20, "config": {"decimals": -1}},
        ],
        "entries": [{"id": 1, "values": {"a": {"number_value": 1e300}, "b": {"number_value": 5}}}],
    }
    view = list_provider._snapshot_view(snapshot, None)
    values = view.entries[0]["values"]
    assert list_provider._list_value(_Ctx(), view, "a", values["a"]) == ""
    assert list_provider._list_value(_Ctx(), view, "b", values["b"]) == "5"
    assert field_values.format_number(Decimal("5"), decimals=-1) == "5"
    assert field_values.display_text(field_values.Field("number", {"decimals": 30}), {"number_value": 10**40}) == ""
    with pytest.raises(field_values.FieldConfigError):
        field_values.normalize_config("choice", {"options": [{"label": "a‮b"}]})
