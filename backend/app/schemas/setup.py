"""Einrichtungs-Assistent (hocX 1.11): API-Modelle für routes/setup.py."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SetupMode = Literal["wizard", "card", "off"]
StepStatus = Literal["open", "done", "skipped", "not_needed"]

# Gewählte Optionen (z. B. {"preset": "pfadijahr"}): klein, flach, keine Personendaten
_CHOICE_MAX_KEYS = 10
_CHOICE_MAX_TEXT = 64


class SetupStepRead(BaseModel):
    key: str
    group: str
    scope: Literal["tenant", "person"]
    status: StepStatus
    # derived = aus den Daten, manual = von Hand, legacy = Bestandsverein ohne Ableitung
    source: Literal["derived", "manual", "legacy"] | None = None
    detail: dict[str, int] | None = None
    set_by: str | None = None
    set_at: datetime | None = None
    choice: dict[str, Any] = {}
    feature: str | None = None
    feature_state: Literal["included", "locked", "new"]
    required: bool
    can_skip: bool
    can_mark_not_needed: bool
    blocked_by: list[str] = []
    blocked: bool = False
    permitted: bool
    missing_permissions: list[str] = []
    desktop_preferred: bool = False
    minutes: int = 1
    derivable: bool = True


class SetupProgress(BaseModel):
    done: int
    total: int
    open: int


class SetupCard(BaseModel):
    visible: bool
    hidden: bool
    reminder_due: bool


class SetupState(BaseModel):
    mode: SetupMode
    started_at: datetime
    steps: list[SetupStepRead]
    progress: SetupProgress
    next: list[str]
    card: SetupCard
    welcome_pending: bool
    wizard_finished: bool
    can_manage: bool


class SetupNextStep(BaseModel):
    key: str
    group: str
    feature_state: Literal["included", "locked", "new"]


class SetupSummary(BaseModel):
    mode: SetupMode
    progress: SetupProgress
    card: SetupCard
    welcome_pending: bool
    next: list[SetupNextStep]


class SetupStepUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: StepStatus
    choice: dict[str, str | int | bool] | None = None

    @field_validator("choice")
    @classmethod
    def _small_choice(cls, value: dict[str, str | int | bool] | None) -> dict[str, str | int | bool] | None:
        if value is None:
            return None
        if len(value) > _CHOICE_MAX_KEYS:
            raise ValueError("choice has too many entries")
        for key, item in value.items():
            if not key or len(key) > 40 or (isinstance(item, str) and len(item) > _CHOICE_MAX_TEXT):
                raise ValueError("choice entry too long")
        return value


class SetupDesktopLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,39}$")


class SetupCardUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hidden: bool = False
    # Erinnerung «nach 14 Tagen einmal» wurde angezeigt
    reminder_shown: bool = False


class SetupModeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: SetupMode


class SetupModeRead(BaseModel):
    mode: SetupMode


class SetupTeamMember(BaseModel):
    person_id: uuid.UUID
    display_name: str
    # Neutral wie in 1.10-account-confirm: nur angenommen oder ausstehend
    invite: Literal["accepted", "pending"]
    mfa: bool
    calendar: bool
    steps_done: int
    steps_total: int
    can_remind_from: datetime | None = None
    is_self: bool = False


class SetupTeam(BaseModel):
    people: list[SetupTeamMember]
    pending_invites: int


class SetupRemindRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    person_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class SetupRemindResult(BaseModel):
    person_id: uuid.UUID
    result: Literal["sent", "too_soon", "not_eligible"]


class SetupRemindResponse(BaseModel):
    results: list[SetupRemindResult]
