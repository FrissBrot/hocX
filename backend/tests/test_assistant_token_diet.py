"""Token-Diät und Schleifen-Abbruch der Werkzeug-Schleife (hocX 1.19, nach dem echten Lauf vom 25.12.2026).

Gemessen: rund 32'000 Eingabe-Tokens je Frage, davon rund 8'000 je Modellaufruf allein für die Beschreibungen
aller Werkzeuge. Geprüft wird hier ohne Anbieter: kurze Schemas, Auswahl je Gruppe (mit Ausweichwegen),
Erweiterung auf alle erlaubten Werkzeuge und der Schutz vor Schleifen. Rechte bleiben unberührt: ausgeführt
wird nur, was ``offered_tools`` erlaubt (``run_tool`` prüft zusätzlich).
"""
from __future__ import annotations

import json

from pydantic import ValidationError

from app.assistant import data_service
from app.claude_access.executor import invalid_arguments_message
from app.claude_access.tools.registry import tools_for


def _size(specs) -> int:
    return len(json.dumps(data_service.tool_definitions(specs), ensure_ascii=False))


def test_compact_schema_keeps_meaning_and_drops_noise():
    schema = {"title": "X", "type": "object", "additionalProperties": False, "properties": {
        "status": {"anyOf": [{"enum": ["open", "done"], "type": "string"}, {"type": "null"}], "default": None, "title": "Status"},
        "only_mine": {"default": False, "type": "boolean"},
        "query": {"anyOf": [{"maxLength": 100, "minLength": 1, "type": "string"}, {"type": "null"}], "default": None},
        "limit": {"default": 30, "maximum": 50, "minimum": 1, "type": "integer"},
        "day": {"anyOf": [{"format": "date", "type": "string"}, {"type": "null"}]},
    }}
    compact = data_service._compact_schema(schema)
    props = compact["properties"]
    assert props["status"] == {"enum": ["open", "done"], "type": "string"}
    assert props["only_mine"] == {"type": "boolean"}
    assert props["query"] == {"type": "string"}
    assert props["limit"] == {"default": 30, "maximum": 50, "minimum": 1, "type": "integer"}
    assert props["day"] == {"format": "date", "type": "string"}
    assert compact["additionalProperties"] is False and "title" not in compact
    # Feldnamen bleiben, auch wenn sie wie Schemaschlüssel heissen
    named = data_service._compact_schema({"type": "object", "properties": {"title": {"type": "string", "title": "T"}}})
    assert named["properties"] == {"title": {"type": "string"}}


def test_every_tool_schema_stays_valid_for_its_model():
    """Nichts, was das kurze Schema erlaubt, fehlt: jedes Feld des Eingabemodells bleibt beschrieben."""
    for name, spec in tools_for("assistant").items():
        compact = data_service._compact_schema(spec.input_model.model_json_schema())
        assert set(compact.get("properties", {})) == set(spec.input_model.model_fields), name


def test_presented_tools_per_group_with_fallbacks():
    every = tools_for("assistant")
    todos = data_service.presented_tools(every, "todos")
    assert {"todos_list", "todo_stats", "protocol_search", "file_text_search"} <= set(todos)
    assert not any(name.startswith("finance_") for name in todos)
    events = data_service.presented_tools(every, "events")
    # Beschlüsse und Pendenzen, die als Termine eingeordnet wurden (echter Lauf: 5x events_list)
    assert {"events_list", "event_get", "protocol_search", "todos_list"} <= set(events)
    assert data_service.presented_tools(every, None) == every
    assert data_service.presented_tools(every, "mixed") == every
    # Gruppe ohne eigenes erlaubtes Werkzeug: alle (sonst bliebe nur ein Ausweichweg)
    no_finance = {name: spec for name, spec in every.items() if spec.group != "finance"}
    assert data_service.presented_tools(no_finance, "finance") == no_finance
    # Nur erlaubte Werkzeuge, nie mehr als offered
    only_todos = {name: spec for name, spec in every.items() if spec.group == "todos"}
    assert data_service.presented_tools(only_todos, "todos") == only_todos


def test_presented_definitions_are_much_shorter():
    every = tools_for("assistant")
    full = _size(every)
    for group in data_service.PRESENT_EXTRA:
        assert _size(data_service.presented_tools(every, group)) < 0.5 * full, group


def test_extra_tools_exist_in_registry():
    every = tools_for("assistant")
    for group, names in data_service.PRESENT_EXTRA.items():
        assert set(names) <= set(every), group
        assert any(spec.group == group for spec in every.values()), group


def test_repeat_guard_stops_loops():
    seen: set[str] = set()
    counts: dict[str, int] = {}
    assert data_service.repeat_guard(seen, counts, "todo_stats", "{}") is None
    # gleiche Angaben (auch mit leeren Feldern oder anderer Reihenfolge): nicht nochmals
    stats = tools_for("assistant")["todo_stats"]
    assert data_service.repeat_guard(seen, counts, "todo_stats", '{"only_mine": false}', stats) == data_service.REPEATED_CALL
    # ein bewusst anderer Wert ist ein neuer Aufruf
    assert data_service.repeat_guard(seen, counts, "todo_stats", '{"only_mine": true}', stats) is None
    assert data_service.repeat_guard(seen, counts, "events_list", '{"query": "a", "order": "newest"}') is None
    assert data_service.repeat_guard(seen, counts, "events_list", '{"order": "newest", "query": "a"}') == data_service.REPEATED_CALL
    assert data_service.repeat_guard(seen, counts, "events_list", '{"query": "b"}') is None
    assert data_service.repeat_guard(seen, counts, "events_list", '{"query": "c"}') is None
    exhausted = data_service.repeat_guard(seen, counts, "events_list", '{"query": "d"}')
    assert exhausted is not None and "3-mal" in exhausted
    # Einzelabrufe holen jedes Mal etwas anderes: nicht begrenzt (nur dieselbe ID zweimal)
    for index in range(6):
        assert data_service.repeat_guard(seen, counts, "file_get_text", json.dumps({"id": f"id-{index}"})) is None
    assert data_service.repeat_guard(seen, counts, "file_get_text", '{"id": "id-0"}') == data_service.REPEATED_CALL


def test_invalid_arguments_name_the_way_back():
    every = tools_for("assistant")
    stats = every["todo_stats"]
    try:
        stats.input_model.model_validate({"status": "in_progress"})
    except ValidationError as exc:
        message = invalid_arguments_message(stats, exc)
    assert message.startswith("Unbekannter Parameter: status (erlaubt: only_mine, tag, per_day_days, window_days, per_person)")
    todos = every["todos_list"]
    try:
        todos.input_model.model_validate({"status": "in_progress"})
    except ValidationError as exc:
        message = invalid_arguments_message(todos, exc)
    assert "Ungültige Eingabe: status." in message and "'open'" in message and "'done'" in message
    # Der gesendete Wert geht nie zurück, ein vom Modell erfundener Parametername nur als Wortzeichen
    assert "in_progress" not in message
    try:
        stats.input_model.model_validate({"<script>x": 1})
    except ValidationError as exc:
        message = invalid_arguments_message(stats, exc)
    assert "<" not in message and "scriptx" in message
