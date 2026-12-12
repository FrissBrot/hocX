"""Modus «Einfach» des Dokument-Designers: welche Bausteine er kennt und welche 1–3
Einstellungen er je Baustein in Alltagssprache zeigt.

Der Einfach-Modus bearbeitet dieselbe Vorlage wie «Erweitert» (layout.TemplateContent), nur
über diese Beschreibung: Ein Baustein ist ein Knoten der obersten Ebene des Inhalts; der erste
passende Eintrag in ``SIMPLE_BLOCKS`` bestimmt Namen und Einstellungen. Knoten ohne Eintrag
erscheinen als «Eigener Bereich» (Ein/Aus und Reihenfolge, Rest im Modus «Erweitert»).

Arten von Einstellungen (Pfade mit Punkt, relativ zum Knoten):
- ``toggle``: boolescher Wert an ``path`` (``default``, wenn das Feld fehlt)
- ``variant``: Darstellung einer Elementart (``appearance``) für diesen Block
- ``text``: Text (TextContent) an ``path``, nur solange er aus reinem Text besteht
- ``markdown``: Fliesstext (rich_text) an ``path``
- ``names``: Unterschriften ``[{label, name}]`` an ``path``
- ``multi``: Mehrfachauswahl aus ``options`` an ``path``
- ``image``: Bild aus der Bibliothek (Quelle an ``path``)
- ``condition``: fertige Bedingung aus ``CONDITION_PRESETS`` als ``visible_if``
- ``size``: Schriftgrösse an ``path`` als Stufe (``options``: Faktor auf die Grösse ``base`` der
  Typografie des Erscheinungsbilds, ``None`` = wie im Erscheinungsbild)
- ``align``: Textausrichtung an ``path`` (``options``)
- ``color``: Farbe (#RRGGBB) an ``path``, leer = wie im Erscheinungsbild

Ein ``toggle`` mit ``on``/``off`` schreibt diese Werte statt true/false (z. B. ``params.status``).

Kontextleiste am Element (Designer D2, 1.15): ``bar`` nennt die Einstellungen, die ein Klick in die
Vorschau direkt am Element anbietet (Reihenfolge = Leiste); alle übrigen stehen unter «Mehr» im
Reiter «Inhalt». ``SIMPLE_MASTER`` beschreibt die Elemente der Kopf-/Fusszeile mit eigener
Positionsmarke (``master:<key>``, node_boxes.py); ihre Einstellungen sind Übersteuerungen der
Vorlage (layout.BrandOverrides): ``logo`` (Logo ersetzen bzw. aus dem Profil), ``override``
(Feld ``field`` mit ``options``), ``override_off`` (Feld ``field`` auf false, «Ausblenden»).

Texte (Namen, Beschriftungen, Hilfen) übersetzt das Frontend:
``documentStudio.simple.block.<key>`` und ``documentStudio.simple.setting.<block>.<setting>``.
"""
from __future__ import annotations

from typing import Any, get_args

from app.documents.appearance import APPEARANCE_VARIANTS, DESIGN_KEYS
from app.documents.catalog import TodoColumn

# «Nur zeigen, wenn …»: fertige Bedingungen statt eines freien Regel-Editors
CONDITION_PRESETS: dict[str, dict[str, Any]] = {
    "open_todos": {"op": "count", "path": "todos.open", "cmp": "gt", "value": 0},
    "protocol_open_todos": {"op": "count", "path": "protocol.open_todos", "cmp": "gt", "value": 0},
    "upcoming_events": {"op": "count", "path": "events.upcoming", "cmp": "gt", "value": 0},
}

_ONLY_IF_ANY = {"key": "only_if_any", "kind": "toggle", "path": "hide_if_empty", "default": True}


def _variant(kind: str) -> dict[str, Any]:
    return {"key": "style", "kind": "variant", "appearance": kind, "options": list(APPEARANCE_VARIANTS[kind])}


# Schriftgrösse von Titel und Untertitel in drei Stufen (Faktor auf brand.typography.<base>)
_SIZES = {"large": 1.25, "medium": None, "small": 0.8}


def _text_look(base: str) -> list[dict[str, Any]]:
    return [
        {"key": "align", "kind": "align", "path": "style.text.align", "options": ["left", "center"]},
        {"key": "size", "kind": "size", "path": "style.text.size", "base": base, "options": _SIZES},
        {"key": "color", "kind": "color", "path": "style.text.color"},
    ]


_TODO_COLUMNS: list[str] = list(get_args(TodoColumn))


SIMPLE_BLOCKS: list[dict[str, Any]] = [
    {
        "key": "protocol",
        "match": {"type": "data_block", "component": ["protocol_element"]},
        "settings": [
            {"key": "session_todos", "kind": "toggle", "path": "params.include_session_todos", "default": True},
            {"key": "images", "kind": "toggle", "path": "params.include_images", "default": True},
            {"key": "titles_only", "kind": "toggle", "path": "params.titles_only", "default": False},
        ],
    },
    {
        "key": "todos",
        "match": {"type": "data_block", "component": ["todo_table"]},
        "settings": [
            _ONLY_IF_ANY,
            _variant("todo"),
            {"key": "open_only", "kind": "toggle", "path": "params.status", "on": "open", "off": "all", "default": True},
            {"key": "columns", "kind": "multi", "path": "params.columns", "options": _TODO_COLUMNS, "default": ["status", "assignee", "due", "protocol"]},
        ],
        "bar": ["style", "columns", "open_only"],
    },
    {"key": "attendance", "match": {"type": "data_block", "component": ["attendance"]}, "settings": [_variant("attendance")], "bar": ["style"]},
    {"key": "session_date", "match": {"type": "data_block", "component": ["session_date"]}, "settings": [_variant("session_date")], "bar": ["style"]},
    {
        "key": "signatures",
        "match": {"type": "data_block", "component": ["signature_fields"]},
        "settings": [
            {"key": "names", "kind": "names", "path": "params.fields"},
            {"key": "place_date", "kind": "toggle", "path": "params.with_place_date", "default": True},
        ],
    },
    {"key": "events", "match": {"type": "data_block", "component": ["event_table", "event_agenda", "event_calendar_month"]}, "settings": [_ONLY_IF_ANY]},
    {"key": "balance", "match": {"type": "data_block", "component": ["finance_balance"]}, "settings": [_variant("finance_balance")], "bar": ["style"]},
    {"key": "kpis", "match": {"type": "data_block", "component": ["kpi_tiles"]}, "settings": [_variant("kpi_tiles")], "bar": ["style"]},
    {"key": "data", "match": {"type": "data_block"}, "settings": [_ONLY_IF_ANY]},
    {"key": "verify", "match": {"type": "verify_note"}, "settings": [{"key": "qr", "kind": "toggle", "path": "show_qr", "default": False}]},
    {
        "key": "metadata",
        "match": {"type": "metadata"},
        "settings": [{"key": "fields", "kind": "multi", "path": "fields", "options": ["number", "date", "status", "version", "place"], "default": ["number", "date", "status", "version"]}],
    },
    {"key": "title", "match": {"type": "text", "role": ["title"]}, "settings": [{"key": "text", "kind": "text", "path": "content"}, *_text_look("size_title")], "bar": ["align", "size", "color"]},
    {"key": "subtitle", "match": {"type": "text", "role": ["subtitle"]}, "settings": [{"key": "text", "kind": "text", "path": "content"}, *_text_look("size_subtitle")], "bar": ["align", "size", "color"]},
    {"key": "heading", "match": {"type": "text", "role": ["heading"]}, "settings": [{"key": "text", "kind": "text", "path": "content"}]},
    {"key": "text", "match": {"type": "text"}, "settings": [{"key": "text", "kind": "text", "path": "content"}]},
    {"key": "rich_text", "match": {"type": "rich_text"}, "settings": [{"key": "text", "kind": "markdown", "path": "markdown"}]},
    {"key": "image", "match": {"type": "image"}, "settings": [{"key": "image", "kind": "image", "path": "source"}]},
    {"key": "toc", "match": {"type": "toc"}, "settings": []},
    {"key": "divider", "match": {"type": "divider"}, "settings": []},
    {"key": "page_break", "match": {"type": "page_break"}, "settings": []},
    {"key": "spacer", "match": {"type": "spacer"}, "settings": []},
    {"key": "list", "match": {"type": "list"}, "settings": []},
    {"key": "table", "match": {"type": "table"}, "settings": []},
    {"key": "qr_code", "match": {"type": "qr_code"}, "settings": []},
    {"key": "page_number", "match": {"type": "page_number"}, "settings": []},
    # Abschnitte, Kästen und frei positionierte Ebenen (Farbband im Kopf der Dokumenttyp-Designs):
    # nur die fertige Bedingung, Inhalt im Modus «Erweitert»
    {"key": "group", "match": {"type": ["section", "container", "stack", "row", "column", "grid", "absolute_layer"]}, "settings": [{"key": "condition", "kind": "condition"}]},
]

# Elemente der Kopf-/Fusszeile mit Positionsmarke «master:<key>» (typst/main.typ, layout.typ)
SIMPLE_MASTER: list[dict[str, Any]] = [
    {
        "key": "logo",
        "settings": [
            {"key": "replace", "kind": "logo"},
            {"key": "size", "kind": "override", "field": "header_logo_size", "options": ["small", "medium", "large"]},
            {"key": "hide", "kind": "override_off", "field": "header_show_logo"},
        ],
    },
    {"key": "header", "settings": []},
    {"key": "footer", "settings": []},
]

# «+ Baustein hinzufügen»: häufige Bausteine (Schlüssel der Bibliothek, components.LIBRARY)
SIMPLE_ADD: list[str] = ["text", "heading", "events_table", "finance_balance", "image", "divider", "signatures", "page_break"]


def simple_payload() -> dict[str, Any]:
    """Für den Katalog des Designers (components.catalog_payload)."""
    return {
        "blocks": SIMPLE_BLOCKS,
        "add": SIMPLE_ADD,
        "master": SIMPLE_MASTER,
        "styles": list(DESIGN_KEYS),
        "conditions": CONDITION_PRESETS,
    }


def match_block(node: dict[str, Any]) -> str | None:
    """Schlüssel des ersten passenden Bausteins (wie ``matchSimpleBlock`` in
    frontend/lib/documents/simple.ts), None = «Eigener Bereich»."""
    for block in SIMPLE_BLOCKS:
        match = block["match"]
        types = match["type"] if isinstance(match["type"], list) else [match["type"]]
        if node.get("type") not in types:
            continue
        if "component" in match and str(node.get("component") or "") not in match["component"]:
            continue
        if "role" in match and str(node.get("role") or "paragraph") not in match["role"]:
            continue
        return block["key"]
    return None
