"""Anfragen mit Entscheid (1.20 K12 FU3): «Zu entscheiden» und «Meine Anfragen»."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ApprovalTask(BaseModel):
    """Eine Zeile in «Zu entscheiden»: eine Anfrage oder eine bestehende Freigabe eines Fachmoduls (Lieferantenrechnung,
    Zeit). Bestehende Freigaben werden hier nur angezeigt; entschieden wird in ihrem Modul (Entscheid E5 a)."""

    source: Literal["approval", "supplier_invoice", "time"]
    id: str
    kind: str
    title: str
    amount_rappen: int | None = None
    currency: str = "CHF"
    requester_name: str | None = None
    submitted_at: datetime | None = None
    waiting_days: int = 0
    count: int = 1
    minutes: int | None = None
    href: str | None = None


class ApprovalTaskList(BaseModel):
    items: list[ApprovalTask]
    total: int


class ApprovalEntryRead(BaseModel):
    action: str
    revision: int
    actor_name: str | None = None
    reason: str | None = None
    created_at: datetime


class ApprovalRead(BaseModel):
    id: uuid.UUID
    kind: str
    subject_ref: str | None = None
    revision: int
    status: str
    title: str
    amount_rappen: int | None = None
    currency: str
    requester_name: str | None = None
    is_mine: bool
    reason: str | None = None
    decided_by_name: str | None = None
    decided_at: datetime | None = None
    submitted_at: datetime
    created_at: datetime
    can_decide: bool
    can_withdraw: bool
    step_up: bool
    history: list[ApprovalEntryRead] = []


class ApprovalMineList(BaseModel):
    items: list[ApprovalRead]


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool
    revision: int = Field(ge=1)
    # Stand der Fachdaten, den die entscheidende Person gesehen hat (z. B. lock_version der Auslage mit Konten)
    subject_version: int | None = Field(default=None, ge=1)
    reason: str | None = Field(default=None, max_length=2000)


class ApprovalChangesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)
