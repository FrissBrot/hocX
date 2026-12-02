from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel

StorageCategoryKey = Literal["photos", "videos", "video_copies", "files", "protocols", "trash", "other"]


class StorageCategoryUsage(BaseModel):
    key: StorageCategoryKey
    label: str
    bytes: int


class StorageUsageRead(BaseModel):
    total_bytes: int
    quota_bytes: int | None
    categories: list[StorageCategoryUsage]


class StorageHistoryPoint(BaseModel):
    month: str  # JJJJ-MM, letzter Messwert des Monats
    bytes: int


class StorageJumpRead(BaseModel):
    """Auffälliger Monatszuwachs und seine wahrscheinlichste Ursache (nur Titel, die die Person sehen darf)."""

    month: str
    growth_bytes: int
    kind: Literal["event", "album", "assignment", "protocol", "cloud_import", "photos"]
    bytes: int
    title: str | None


class StorageHistoryRead(BaseModel):
    """Verlauf und Prognose für Abo & Nutzung › Speicher (1.11, storage_usage_history_service)."""

    points: list[StorageHistoryPoint]
    jump: StorageJumpRead | None = None
    collecting_since: date | None
    rate_bytes_per_month: int | None
    months_left: float | None
    quota_bytes: int | None
