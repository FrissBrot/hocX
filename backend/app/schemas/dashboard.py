"""Schemas des Dashboard-Systems 1.12 (``api/routes/dashboard.py``)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

WidgetSize = Literal["S", "M", "L", "XL"]
WidgetState = Literal["normal", "read_only", "step_up", "empty", "error"]
# Widget- und Schwerpunkt-IDs: kurz, nur Kleinbuchstaben (Katalog permissions/dashboard-widgets.json)
WidgetId = Field(min_length=1, max_length=32, pattern=r"^[a-z][a-z_]*$")


class DashboardLayoutItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = WidgetId
    size: WidgetSize


class DashboardAvailableWidget(BaseModel):
    id: str
    sizes: list[WidgetSize]
    default_size: WidgetSize


class DashboardWidgetRead(BaseModel):
    state: WidgetState
    actions: list[str] = Field(default_factory=list)
    # Kleine Zusammenfassung je Widget (Form siehe dashboard_service._<widget>); None bei
    # «Bestätigen» (zweiter Faktor) und «Fehler».
    data: dict[str, Any] | None = None


class DashboardLayoutRead(BaseModel):
    layout_version: int
    focus: str
    foci: list[str]
    customized: bool
    layout: list[DashboardLayoutItem]


class DashboardRead(DashboardLayoutRead):
    setup_open: bool
    available: list[DashboardAvailableWidget]
    quick_actions: list[str]
    widgets: dict[str, DashboardWidgetRead]


class DashboardLayoutUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    focus: str = WidgetId
    # None = Layout des Schwerpunkts unverändert (nur Schwerpunkt wechseln)
    widgets: list[DashboardLayoutItem] | None = Field(default=None, max_length=32)
    # Standard des Schwerpunkts wiederherstellen (persönliches Layout verwerfen)
    reset: bool = False
    version: int = Field(ge=1, le=1000)
