"""Komponenten im Document Studio: Knoten- und Tiefengrenze (Bug-Bounty 2026-12-25, dokumente/eingaben).

Vorlagen prüfen Knotenzahl (MAX_NODES) und Tiefe (MAX_DEPTH) in `validate_structure`. Eine
Komponente (`parse_component_node`) lief an dieser Prüfung vorbei: nur die 2-MB-Grenze der
Anfrage galt. Ein Verweis auf eine solche Komponente expandiert beim Rendern jedes Mal in alle
Knoten (je Verweis neu kompiliert) - 2000 Verweise auf eine Komponente mit Zehntausenden Knoten
sprengen Zeit und Speicher des Rendervorgangs."""
from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.documents import layout, template_service


def _divider(index: int) -> dict:
    return {"id": f"d{index}", "type": "divider"}


def test_component_with_more_nodes_than_a_template_allows_is_rejected():
    children = [{"id": f"s{s}", "type": "stack", "children": [_divider(s * 1000 + i) for i in range(400)]} for s in range(10)]
    node = {"id": "root", "type": "stack", "children": children}
    assert layout.check_content_size(node) is node  # passt in die Anfragegrösse (2 MB)
    with pytest.raises((ValueError, ValidationError)):
        template_service.parse_component_node(node)


def test_component_nested_deeper_than_a_template_allows_is_rejected():
    node: dict = _divider(0)
    for level in range(1, layout.MAX_DEPTH + 10):
        node = {"id": f"n{level}", "type": "stack", "children": [node]}
    assert len(json.dumps(node)) < layout.MAX_CONTENT_BYTES
    with pytest.raises((ValueError, ValidationError)):
        template_service.parse_component_node(node)
