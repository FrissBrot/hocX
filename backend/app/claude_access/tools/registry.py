"""Werkzeug-Registry des Claude-Zugriffs (Plan 4.3).

Jedes Werkzeug wird über ``@tool(...)`` registriert, mit Bereich und Berechtigung; ohne beides
schlägt die Registrierung fehl (Ausnahme: ``hocx_overview`` und ``hocx_whoami`` mit ``overview=True``,
die nur die eigene Verbindung beschreiben). Beschreibungen sind statisch im Code, nie aus Mandantendaten.
Werkzeugmodule importieren weder ``app.models`` noch ``app.repositories`` noch ``sqlalchemy``
(AST-Test ``tests/test_claude_access_tools_inventory.py``); Daten kommen aus ``sources/``, die
Ausgabe geht immer als ``policy.Output`` zurück und durch ``policy.emit``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.claude_access.constants import AVAILABLE_AREAS
from app.core.permissions import P


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    area: str | None
    permission: P | None
    input_model: type[BaseModel]
    handler: Callable[..., Any]
    overview: bool = False


TOOLS: dict[str, ToolSpec] = {}


def tool(*, name: str, title: str, description: str, input_model: type[BaseModel], area: str | None = None,
         permission: P | None = None, overview: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    if not overview and (area is None or permission is None):
        raise ValueError(f"Werkzeug {name}: Bereich und Berechtigung sind Pflicht")
    if area is not None and area not in AVAILABLE_AREAS:
        raise ValueError(f"Werkzeug {name}: unbekannter Bereich {area}")
    if input_model.model_config.get("extra") != "forbid":
        raise ValueError(f"Werkzeug {name}: Eingabemodell braucht extra='forbid'")

    def decorate(handler: Callable[..., Any]) -> Callable[..., Any]:
        if name in TOOLS:
            raise ValueError(f"Werkzeug doppelt registriert: {name}")
        TOOLS[name] = ToolSpec(name=name, title=title, description=description, area=area, permission=permission,
                               input_model=input_model, handler=handler, overview=overview)
        return handler

    return decorate


def load_all() -> dict[str, ToolSpec]:
    """Importiert alle Werkzeugmodule (registriert sie) und liefert die Registry."""
    from app.claude_access.tools import events, files, overview, photos, protocols, submissions, todos  # noqa: F401

    return TOOLS
