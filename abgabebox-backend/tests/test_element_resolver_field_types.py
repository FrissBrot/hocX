"""Listen-Abgaben mit Feldtypen (1.17, Migration 1400): Die Bezeichnung eines Eintrags zeigt jeden
Feldtyp, auch wenn die Bezeichnungsspalte Zahl, Datum, Auswahl oder Ja/Nein ist (Regel «sonst die
erste Spalte»). Bewusste Kopie der Anzeige aus backend/app/services/field_values - ein neuer Typ
muss in ``element_resolver.FIELD_TYPES`` und ``SAMPLES`` ergänzt werden."""
import pytest

from app import element_resolver

CONFIG = {"decimals": 2, "unit": "kg", "options": [{"id": "abcd1", "label": "Pfadi"}]}
SAMPLES = {
    "text": {"text_value": "Kochen"},
    "participant": {"participant_id": 1},
    "participants": {"participant_ids": [1]},
    "event": {"event_id": 2},
    "number": {"number_value": 1234.5},
    "date": {"date_value": "2026-12-14"},
    "choice": {"option_id": "abcd1"},
    "boolean": {"bool_value": True},
}


def test_every_known_type_has_a_sample():
    assert set(SAMPLES) == set(element_resolver.FIELD_TYPES)


@pytest.mark.parametrize("value_type", element_resolver.FIELD_TYPES)
def test_label_is_never_empty(value_type):
    label = element_resolver._value_label(
        value_type, SAMPLES[value_type],
        participants_by_id={1: {"first_name": "Anna", "last_name": "Muster", "display_name": "Anna Muster"}},
        events_by_id={2: {"title": "Hock"}}, config=CONFIG,
    )
    assert label and label != "—"


def test_formats_follow_the_main_backend():
    assert element_resolver._value_label("number", {"number_value": 1234.5}, participants_by_id={}, events_by_id={}, config=CONFIG) == "1’234.50 kg"
    assert element_resolver._value_label("date", {"date_value": "2026-02-01"}, participants_by_id={}, events_by_id={}) == "01.02.2026"
    assert element_resolver._value_label("choice", {"option_id": "fremd"}, participants_by_id={}, events_by_id={}, config=CONFIG) == "—"
    assert element_resolver._value_label("number", {"number_value": "1e999"}, participants_by_id={}, events_by_id={}) == "—"
