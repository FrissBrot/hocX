from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.base import reject_nul_characters


class CalendarFeedUpsert(BaseModel):
    # In der UI-Sprache vom Frontend uebersetzt (z. B. "hocX – Termine (Mandant)") - erscheint als
    # Kalendername in Apple/Google.
    calendar_name: str = Field(min_length=1, max_length=200)
    todo_scope: Literal["mine", "all"] = "mine"
    include_completed: bool = False
    # Datensparsam voreingestellt (PRIV-018): Kalenderanbieter speichern abonnierte Inhalte.
    hide_details: bool = True
    # Tag-Filter (1.9): mindestens einer der Tags; leer = alles
    filter_tags: list[str] = Field(default_factory=list, max_length=20)
    # Info-Termine «Ferien & Feiertage» (OpenHolidays) im Termin-Abo mitliefern
    include_holidays: bool = False

    @field_validator("*")
    @classmethod
    def _no_nul_characters(cls, value: Any) -> Any:
        return reject_nul_characters(value)


class CalendarFeedRead(BaseModel):
    kind: Literal["events", "todos"]
    calendar_name: str
    # Relativer Pfad - das Frontend setzt die eigene Origin davor (wie ShareLinkRead.url).
    path: str
    todo_scope: Literal["mine", "all"]
    include_completed: bool
    hide_details: bool
    filter_tags: list[str] = []
    include_holidays: bool = False
    created_at: datetime
    token_created_at: datetime
    last_accessed_at: datetime | None = None
    # "invalid": nach Ausstellung der URL wurden alle Sitzungen widerrufen (Passwortwechsel,
    # "ueberall abmelden") - der Feed liefert dann 404, bis eine neue URL erzeugt wird.
    status: Literal["active", "invalid"]


class CalendarFeedPreview(BaseModel):
    """Vorschau «so viele Einträge passen» - ohne zu speichern."""

    todo_scope: Literal["mine", "all"] = "mine"
    include_completed: bool = False
    filter_tags: list[str] = Field(default_factory=list, max_length=20)
    include_holidays: bool = False

    @field_validator("*")
    @classmethod
    def _no_nul_characters(cls, value: Any) -> Any:
        return reject_nul_characters(value)


class CalendarFeedPreviewRead(BaseModel):
    count: int


class CalendarTagOptions(BaseModel):
    events: list[str]
    todos: list[str]
