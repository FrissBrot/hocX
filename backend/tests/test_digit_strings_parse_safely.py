"""Ziffernfolgen aus gespeicherten Daten bzw. Anbieter-Antworten: «²» und überlange Zahlen
führen nicht mehr zu ValueError aus int() (1.15, Paket P2)."""
from __future__ import annotations

from app.services.cloud_import.providers import google_drive
from app.services.tenant_transfer_common import WordImportIdMaps, _as_int


def test_as_int_keeps_values_int_cannot_read():
    assert _as_int("42") == 42
    assert _as_int("²") == "²"
    assert _as_int("9" * 5000) == "9" * 5000


def test_generated_column_key_with_overlong_id_is_unresolvable():
    maps = WordImportIdMaps(participant_map={7: 70}, event_map={}, list_definition_map={}, list_entry_map={}, template_element_map={})
    assert maps.column_key("gen-p-7") == "gen-p-70"
    assert maps.column_key("gen-p-" + "9" * 5000) is None
    assert maps.column_key("gen-p-²") == "gen-p-²"  # kein generierter Schlüssel


def test_drive_size_ignores_non_ascii_digits():
    assert google_drive.parse_length("²") is None
    assert google_drive.parse_length("9" * 5000) is None
    assert google_drive.parse_length("1024") == 1024
