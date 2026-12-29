"""Werkzeug-Registry des Claude-Zugriffs (Plan 4.3).

Jedes Werkzeug wird über ``@tool(...)`` registriert, mit Bereich und Berechtigung; ohne beides
schlägt die Registrierung fehl (Ausnahme: ``hocx_overview`` und ``hocx_whoami`` mit ``overview=True``,
die nur die eigene Verbindung beschreiben). Beschreibungen sind statisch im Code, nie aus Mandantendaten.
Seit 1.17 (Paket T0) gilt die Registry für beide Kanäle: ``channels`` sagt, wer ein Werkzeug sieht
(``connector`` = Claude-Connector, ``assistant`` = KI-Assistent), ``group`` ordnet es einer Gruppe zu
(der Assistent gibt dem Modell nur die Werkzeuge einer Gruppe). Eine Zeile am Werkzeug entscheidet,
es gibt keine zweite Liste. Handler bekommen den ``context.ToolContext`` und greifen nie direkt auf
Verbindung, Konfiguration oder Obergrenzen zu (AST-Test ``tests/test_claude_access_tool_context.py``).
Werkzeugmodule importieren weder ``app.models`` noch ``app.repositories`` noch ``sqlalchemy``
(AST-Test ``tests/test_claude_access_tools_inventory.py``); Daten kommen aus ``sources/``, die
Ausgabe geht immer als ``policy.Output`` zurück und durch ``policy.emit``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.claude_access.constants import TOOL_AREAS
from app.claude_access.context import TOOL_CHANNELS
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
    channels: frozenset[str] = frozenset({"connector"})
    group: str = "overview"
    # Eigene, kürzere Beschreibung für den KI-Assistenten (1.18): wann welches Werkzeug, mit Beispielen;
    # statisch im Code wie ``description``. Ohne Angabe gilt ``description``.
    assistant_description: str | None = None
    # Abo-Funktionen, die gebucht sein müssen (mindestens lesend, wie ``require_feature(..., write=False)`` der App);
    # ohne sie wird das Werkzeug weder angeboten noch ausgeführt (1.19, z. B. Lieferantenrechnungen)
    features: tuple[str, ...] = ()

    def offered_to(self, channel: str) -> bool:
        return channel in self.channels


# Gruppen (Plan A2 1.2/1.3); «overview» = Beschreibung der eigenen Freigabe
TOOL_GROUPS: tuple[str, ...] = ("overview", "todos", "protocols", "events", "files", "photos", "submissions", "lists", "stats", "search", "finance", "people", "access", "projects", "settings")

TOOLS: dict[str, ToolSpec] = {}


def tool(*, name: str, title: str, description: str, input_model: type[BaseModel], area: str | None = None,
         permission: P | None = None, overview: bool = False, group: str | None = None,
         channels: tuple[str, ...] = ("connector",), assistant_description: str | None = None,
         features: tuple[str, ...] = ()) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    if not overview and (area is None or permission is None):
        raise ValueError(f"Werkzeug {name}: Bereich und Berechtigung sind Pflicht")
    if area is not None and area not in TOOL_AREAS:
        raise ValueError(f"Werkzeug {name}: unbekannter Bereich {area}")
    # Gruppe ohne Angabe: der Bereich (Übersichtswerkzeuge: «overview»)
    group = group or (area if area is not None else "overview")
    if not channels or any(channel not in TOOL_CHANNELS for channel in channels):
        raise ValueError(f"Werkzeug {name}: unbekannter Kanal in {channels}")
    if group not in TOOL_GROUPS:
        raise ValueError(f"Werkzeug {name}: unbekannte Gruppe {group}")
    if overview and "assistant" in channels:
        # Übersichtswerkzeuge beschreiben die Verbindung (Name, Ablauf, Filter) - für den Assistenten kommt
        # ein eigener Text (Plan A2 1.3, whoami)
        raise ValueError(f"Werkzeug {name}: Übersicht nur im Kanal connector")
    if assistant_description is not None and "assistant" not in channels:
        raise ValueError(f"Werkzeug {name}: assistant_description nur im Kanal assistant")
    if input_model.model_config.get("extra") != "forbid":
        raise ValueError(f"Werkzeug {name}: Eingabemodell braucht extra='forbid'")

    from app.core.features_generated import F

    known_features = {feature.value for feature in F}
    if any(code not in known_features for code in features):
        raise ValueError(f"Werkzeug {name}: unbekannte Abo-Funktion in {features}")

    def decorate(handler: Callable[..., Any]) -> Callable[..., Any]:
        if name in TOOLS:
            raise ValueError(f"Werkzeug doppelt registriert: {name}")
        TOOLS[name] = ToolSpec(name=name, title=title, description=description, area=area, permission=permission,
                               input_model=input_model, handler=handler, overview=overview, channels=frozenset(channels),
                               group=group, assistant_description=assistant_description, features=tuple(features))
        return handler

    return decorate


def load_all() -> dict[str, ToolSpec]:
    """Importiert alle Werkzeugmodule (registriert sie) und liefert die Registry (alle Kanäle)."""
    from app.claude_access.tools import (  # noqa: F401
        events, finance, files, lists, overview, people, photos, projects, protocols, stats, submissions, todos,
    )

    # 1.20: Werkzeuge, die andere zusammenfassen (eigene Aufgaben, Suche über alles), nach den Bereichs-Werkzeugen
    from app.claude_access.tools import mine, search  # noqa: F401

    return TOOLS


def tools_for(channel: str, *, group: str | None = None) -> dict[str, ToolSpec]:
    """Werkzeuge eines Kanals (optional nur einer Gruppe), in Registrierungsreihenfolge."""
    if channel not in TOOL_CHANNELS:
        raise ValueError(f"unbekannter Kanal {channel!r}")
    return {name: spec for name, spec in load_all().items()
            if spec.offered_to(channel) and (group is None or spec.group == group)}
