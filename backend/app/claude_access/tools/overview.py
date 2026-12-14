"""Werkzeuge ``hocx_overview`` (was diese Verbindung freigibt) und ``hocx_whoami`` (warum etwas fehlt)."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.sources import overview as source
from app.claude_access.tools.registry import tool


class OverviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


@tool(
    name="hocx_overview", group="overview", title="hocX: Übersicht der Freigabe", overview=True, input_model=OverviewInput,
    description=(
        "Zeigt, welche hocX-Daten diese Verbindung lesen darf: Verein, freigegebene Bereiche (Protokolle, Fotos, Pendenzen, "
        "Termine, Dateien, Abgaben), "
        "aktive Filter, Ablaufdatum und Mengenlimits. Zuerst aufrufen, um zu wissen, welche Werkzeuge nutzbar sind."
    ),
)
def hocx_overview(db, principal: ToolContext, args: OverviewInput) -> Output:
    return Output(data=source.describe(db, principal))


class WhoamiInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


@tool(
    name="hocx_whoami", group="overview", title="hocX: Was sieht diese Verbindung?", overview=True, input_model=WhoamiInput,
    description=(
        "Erklärt, was diese Verbindung sehen darf und warum etwas fehlt: je Bereich erlaubt oder Grund "
        "(area_not_in_connection, area_capped, permission_missing mit Recht, nothing_released), Leserechte, "
        "Namensmaskierung und Obergrenze der Klassifizierung («intern»). Aufrufen, wenn Daten fehlen."
    ),
)
def hocx_whoami(db, principal: ToolContext, args: WhoamiInput) -> Output:
    return Output(data=source.access_report(principal))
