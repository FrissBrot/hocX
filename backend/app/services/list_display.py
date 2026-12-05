"""Darstellung eines Tabellenblocks mit verknüpfter Liste im Protokoll und im PDF (hocX 1.13).

Der Block speichert ``linked_list_display``: ``"table"`` (alle Spalten nebeneinander) oder
``"assignment"`` (pro Eintrag, wer zuständig ist, mit «x von y besetzt»). Fehlt der Wert, gilt
«automatisch»: Zuordnung, wenn die Liste eine Personen-Spalte hat, sonst Tabelle. Eine Liste ohne
Personen-Spalte erscheint immer als Tabelle - auch wenn der Block «assignment» gespeichert hat
(früher zeigte eine Materialliste dort «0 von 5 besetzt»).

Die Rollen «Bezeichnung»/«Verantwortliche» kommen immer von der Liste, nie vom Block.
Die Daten-Migration 0790 trägt eine eingefrorene Kopie von with_display (Gleichlauf-Test in
tests/test_list_block_display.py).
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

DISPLAY_TABLE = "table"
DISPLAY_ASSIGNMENT = "assignment"
DISPLAY_VALUES = (DISPLAY_TABLE, DISPLAY_ASSIGNMENT)
PERSON_TYPES = ("participant", "participants")


def has_person_column(value_types: Iterable[Any]) -> bool:
    return any(value_type in PERSON_TYPES for value_type in value_types)


def auto_display(value_types: Iterable[Any]) -> str:
    """Standard eines neuen bzw. bestehenden Blocks: Zuordnung nur mit Personen-Spalte."""
    return DISPLAY_ASSIGNMENT if has_person_column(value_types) else DISPLAY_TABLE


def resolve_display(stored: Any, value_types: Iterable[Any]) -> str:
    """Tatsächliche Darstellung aus dem gespeicherten Wert und den Spaltentypen der angezeigten
    Liste (live oder eingefrorener Snapshot). Unbekannte Werte gelten als «automatisch»."""
    types = list(value_types)
    if not has_person_column(types):
        return DISPLAY_TABLE
    if stored == DISPLAY_TABLE:
        return DISPLAY_TABLE
    return DISPLAY_ASSIGNMENT


def snapshot_value_types(snapshot: Any) -> list[str] | None:
    """Spaltentypen eines Listen-Snapshots (v2: ``columns``); None, wenn der Snapshot keine
    Spalten trägt (v1 oder kein Snapshot)."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("columns"), list):
        return None
    return [str(column.get("value_type") or "text") for column in snapshot["columns"] if isinstance(column, dict)]


def with_display(config: Any, value_types: Iterable[Any] | None) -> Any:
    """Daten-Migration: setzt ``linked_list_display`` in einer Blockkonfiguration mit verknüpfter
    Liste, falls noch nicht gesetzt. Grundlage sind die Spalten des eingefrorenen Snapshots, sonst
    ``value_types`` (die Live-Liste). Ohne bekannte Spalten bleibt der Block unverändert
    (automatisch beim Anzeigen)."""
    if not isinstance(config, dict) or config.get("linked_list_id") in (None, ""):
        return config
    if config.get("linked_list_display") in DISPLAY_VALUES:
        return config
    types = snapshot_value_types(config.get("list_snapshot"))
    if types is None:
        types = list(value_types) if value_types is not None else None
    if types is None:
        return config
    return {**config, "linked_list_display": auto_display(types)}
