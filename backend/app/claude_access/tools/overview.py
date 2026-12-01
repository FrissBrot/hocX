"""Werkzeug ``hocx_overview``: was diese Verbindung freigibt (Verein, Bereiche, Filter, Ablauf)."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from app.claude_access.policy import Output, Principal
from app.claude_access.sources import overview as source
from app.claude_access.tools.registry import tool


class OverviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


@tool(
    name="hocx_overview", title="hocX: Übersicht der Freigabe", overview=True, input_model=OverviewInput,
    description=(
        "Zeigt, welche hocX-Daten diese Verbindung lesen darf: Verein, freigegebene Bereiche (Protokolle, Fotos, Pendenzen, "
        "Termine, Dateien, Abgaben), "
        "aktive Filter, Ablaufdatum und Mengenlimits. Zuerst aufrufen, um zu wissen, welche Werkzeuge nutzbar sind."
    ),
)
def hocx_overview(db, principal: Principal, args: OverviewInput) -> Output:
    return Output(data=source.describe(db, principal))
