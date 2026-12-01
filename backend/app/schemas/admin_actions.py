"""Schemas der Admin-Handaktionen (hocX 1.10, Plan Admin-Panel §6.1-6.5)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

# Obergrenze je Sammelaktion (Plan §6.1): mehr IDs lehnt das Backend ab.
MAX_BULK_IDS = 100

NoteBody = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class TenantAdminNoteWrite(BaseModel):
    body: NoteBody


class TenantAdminNoteRead(BaseModel):
    id: uuid.UUID
    body: str
    author_name: str | None = None
    author_email: str | None = None
    edited_by_name: str | None = None
    created_at: datetime
    updated_at: datetime


BulkTenantIds = Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_BULK_IDS)]


class BulkResultItem(BaseModel):
    id: uuid.UUID
    name: str | None = None
    # ok | unchanged | not_found | error
    outcome: Literal["ok", "unchanged", "not_found", "error"]
    detail: str | None = None


class BulkResult(BaseModel):
    items: list[BulkResultItem]
    succeeded: int
    failed: int


class BulkSubscriptionRequest(BaseModel):
    tenant_ids: BulkTenantIds
    plan_code: Annotated[str, StringConstraints(min_length=1, max_length=64)]


class BulkSubscriptionPreviewItem(BaseModel):
    id: uuid.UUID
    name: str | None = None
    found: bool = True
    current_plan_code: str | None = None
    current_plan_name: str | None = None
    unchanged: bool = False
    billing_cycle: str | None = None
    # Preis des neuen Plans je Abrechnungsperiode des Mandanten (vor Rabatt)
    new_price_rp: int | None = None
    discount_percent: float = 0
    # Features, die beim Wechsel nur noch lesbar sind bzw. wegfallen (Codes)
    read_only_features: list[str] = []
    removed_features: list[str] = []
    user_count: int = 0
    new_user_limit: int | None = None
    exceeds_user_limit: bool = False
    storage_used_bytes: int = 0
    new_storage_quota_bytes: int | None = None
    exceeds_storage: bool = False


class BulkSubscriptionPreview(BaseModel):
    plan_code: str
    plan_name: str
    items: list[BulkSubscriptionPreviewItem]


class BulkAnnouncementRequest(BaseModel):
    tenant_ids: BulkTenantIds
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class BulkAnnouncementPreviewItem(BaseModel):
    id: uuid.UUID
    name: str | None = None
    found: bool = True
    recipients: int = 0


class BulkAnnouncementPreview(BaseModel):
    items: list[BulkAnnouncementPreviewItem]
    total_recipients: int
    max_recipients: int
    # So sieht die Mail für eine Person aus (Sprache des Admins: Deutsch), ohne echte Empfänger
    sample_subject: str
    sample_text: str


class BulkAnnouncementResult(BulkResult):
    recipients: int = 0


class BulkChargeRequest(BaseModel):
    charge_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_BULK_IDS)]
    status: Literal["paid", "waived"]
    # Nur bei «bezahlt»; leer = heute
    paid_on: date | None = None


class ChargeReminderPreview(BaseModel):
    charge_id: uuid.UUID
    tenant_name: str
    level: int
    recipients: int
    amount_rp: int
    due_on: date
    last_reminder_at: datetime | None = None


class ChargeReminderResult(BaseModel):
    charge_id: uuid.UUID
    level: int
    recipients: int
