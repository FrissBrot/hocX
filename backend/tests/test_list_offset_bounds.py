"""Listenrouten: jeder Versatz-Parameter (skip/offset) hat eine Obergrenze.

Ohne le= reicht ein sehr grosser Wert bis in OFFSET und endet als «bigint out of range» (500 statt
422). Prüft über das OpenAPI-Schema alle Query-Parameter und JSON-Bodies der App."""
from __future__ import annotations

from app.main import app
from app.schemas.base import MAX_QUERY_OFFSET


def _is_offset(name: str) -> bool:
    return name in {"skip", "offset"} or name.endswith("_offset") or name.endswith("_skip")


def _bounded(schema: dict) -> bool:
    if schema.get("type") != "integer":
        return True  # nur ganzzahlige Versätze landen in OFFSET
    maximum = schema.get("maximum")
    return maximum is not None and maximum <= MAX_QUERY_OFFSET


def _resolve(spec: dict, schema: dict) -> dict:
    ref = schema.get("$ref")
    if ref:
        return spec["components"]["schemas"][ref.rsplit("/", 1)[-1]]
    return schema


def test_every_offset_parameter_has_an_upper_bound():
    spec = app.openapi()
    missing: list[str] = []
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            for param in operation.get("parameters", []):
                if param.get("in") == "query" and _is_offset(param["name"]) and not _bounded(param.get("schema", {})):
                    missing.append(f"{method.upper()} {path} ?{param['name']}")
            body = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            if body:
                for name, prop in _resolve(spec, body).get("properties", {}).items():
                    if _is_offset(name) and not _bounded(prop):
                        missing.append(f"{method.upper()} {path} body.{name}")
    assert not missing, "Versatz ohne Obergrenze (le=MAX_QUERY_OFFSET):\n" + "\n".join(sorted(set(missing)))
