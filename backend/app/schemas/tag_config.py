from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, Field, RootModel, field_validator

_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_MAX_TAG_NAME_LENGTH = 200
_MAX_TAGS_PER_PATCH = 500


class TagConfigEntry(BaseModel):
    model_config = {"extra": "forbid"}

    color: str | None = Field(default=None)
    important: bool | None = Field(default=None)
    # Anwesenheit pro Termin (1.16, Q3): Vorgaben für neue Termine mit diesem Tag ohne Protokoll -
    # «Anwesenheit erfassen», Einladungskreis (public_id des Kreises, "" = keiner) und Abmeldefrist
    # in Stunden vor Beginn (-1 = keine Frist).
    attendance: bool | None = Field(default=None)
    invitation_circle_id: str | None = Field(default=None, max_length=36)
    rsvp_deadline_hours: int | None = Field(default=None, ge=-1, le=8760)
    # Eigene Erinnerungszeitpunkte der Terminart (1.19): {"days": [1-3 Tage], "audience": invited|unanswered|accepted|null};
    # fehlt der Eintrag, gilt die Vorgabe der Organisation (notifications/event_reminders.py)
    reminder: dict | None = Field(default=None)

    @field_validator("reminder")
    @classmethod
    def _validate_reminder(cls, value: dict | None) -> dict | None:
        if value is None:
            return None
        from app.notifications import event_reminders

        if set(value) - {"days", "audience"} or not isinstance(value.get("days"), list):
            raise ValueError("reminder needs days and optional audience")
        return event_reminders.write_override(value["days"], value.get("audience"))

    @field_validator("invitation_circle_id")
    @classmethod
    def _validate_circle(cls, value: str | None) -> str | None:
        if value:
            uuid.UUID(value)
        return value

    @field_validator("color")
    @classmethod
    def _validate_color(cls, value: str | None) -> str | None:
        if value not in (None, "") and not _HEX_COLOR.fullmatch(value):
            raise ValueError("color must be a #RRGGBB hex string")
        return value


class TagConfigPatch(RootModel[dict[str, TagConfigEntry]]):
    """PATCH /tag-config payload: a partial map of tag name -> {color, important}. Fields are
    merged into the tag's existing entry; an empty entry
    ({}) is how the frontend clears a tag's config (e.g. when renaming - see
    frontend/lib/hooks/use-tag-config.ts renameTag)."""

    @field_validator("root")
    @classmethod
    def _validate_shape(cls, value: dict[str, TagConfigEntry]) -> dict[str, TagConfigEntry]:
        if len(value) > _MAX_TAGS_PER_PATCH:
            raise ValueError(f"Cannot patch more than {_MAX_TAGS_PER_PATCH} tags at once")
        for tag_name in value:
            if not tag_name or len(tag_name) > _MAX_TAG_NAME_LENGTH:
                raise ValueError(f"Tag name must be 1-{_MAX_TAG_NAME_LENGTH} characters")
        return value
