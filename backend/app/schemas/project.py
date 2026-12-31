"""Schemas des Projekt-Kerns (1.19 P1). Fachliche Prüfung/Normalisierung im Dienst (project_service)."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ProjectStatus = Literal["planned", "active", "paused", "closed", "cancelled"]
OpenStatus = Literal["planned", "active", "paused"]
BillingMode = Literal["none", "effort"]
ProjectTerm = Literal["event", "project", "order", "mandate"]
LinkKindName = Literal["event", "protocol", "template", "todo", "submission", "album", "file"]


class ProjectFields(BaseModel):
    """Felder eines Projekts. Nur gesetzte Felder zählen (``changes``); ``None`` = leeren."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=400)
    type_id: uuid.UUID | None = None
    start_date: date | None = None
    end_date: date | None = None
    leader_id: uuid.UUID | None = None
    deputy_id: uuid.UUID | None = None
    partner_id: uuid.UUID | None = None
    location: str | None = Field(default=None, max_length=400)
    description: str | None = Field(default=None, max_length=8000)
    tags: list[str] | None = Field(default=None, max_length=40)
    circle_id: uuid.UUID | None = None
    classification: int | None = Field(default=None, ge=0, le=2)
    billing_mode: BillingMode | None = None
    budget_minutes: int | None = Field(default=None, ge=0)
    budget_rappen: int | None = Field(default=None, ge=0)

    def changes(self) -> dict:
        values = {key: getattr(self, key) for key in self.model_fields_set if key != "lock_version"}
        # Liste/Abrechnung/Stufe: «leer» heisst Standard, nicht NULL
        if "tags" in values and values["tags"] is None:
            values["tags"] = []
        if "billing_mode" in values and values["billing_mode"] is None:
            values["billing_mode"] = "none"
        return values


class ProjectCreate(ProjectFields):
    title: str = Field(max_length=400)


class ProjectUpdate(ProjectFields):
    lock_version: int = Field(ge=1)


class ProjectStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: OpenStatus
    lock_version: int = Field(ge=1)


class ProjectClose(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=2000)
    lock_version: int = Field(ge=1)


class ProjectReopen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(max_length=2000)
    lock_version: int = Field(ge=1)


class ProjectLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: LinkKindName
    item_id: uuid.UUID


class PersonRef(BaseModel):
    id: uuid.UUID
    display_name: str


class PartnerRef(BaseModel):
    id: uuid.UUID
    number: int
    display_name: str


class TypeRef(BaseModel):
    id: uuid.UUID
    system_key: str | None
    name: str | None
    term: str


class ProjectListItem(BaseModel):
    id: uuid.UUID
    number: int
    title: str
    type: TypeRef | None
    status: ProjectStatus
    start_date: date | None
    end_date: date | None
    leader: PersonRef | None
    partner: PartnerRef | None
    archived: bool
    location: str | None = None
    # Nur mit ``stats=true`` (Projektliste): Stand wie in der Übersicht, nur aus Sichtbarem (Entscheid 7)
    stats: "ProjectListStats | None" = None


class NextEventRef(BaseModel):
    id: uuid.UUID
    title: str
    date: date


class ProjectListStats(BaseModel):
    light: str
    # Wichtigster Grund der Ampel (rot vor gelb), für das Wort in der Liste
    reason: "TrafficReasonRead | None" = None
    # ``None`` = ohne Leserecht der Pendenzen bzw. ohne Stunden-Sicht
    todos_open: int | None = None
    minutes_recorded: int | None = None
    budget_minutes: int | None = None
    next_event: NextEventRef | None = None


class ProjectListResponse(BaseModel):
    items: list[ProjectListItem]
    total: int


class ProjectRead(BaseModel):
    """Detail. ``partner`` nur mit «Geschäftspartner ansehen» (sonst ``None``, ``partner_hidden``)."""

    id: uuid.UUID
    number: int
    title: str
    type: TypeRef | None
    status: ProjectStatus
    start_date: date | None
    end_date: date | None
    leader: PersonRef | None
    deputy: PersonRef | None
    partner: PartnerRef | None
    partner_hidden: bool
    location: str | None
    description: str | None
    tags: list[str]
    circle_id: uuid.UUID | None
    classification: int
    # Nur mit Recht auf die Nachkalkulation (project_akte_service.may_see_project_finances), sonst None
    billing_mode: BillingMode | None
    # Nur mit Stunden-Sicht (project_akte_service.may_see_hours), sonst None
    budget_minutes: int | None
    # Nur mit Recht auf die Nachkalkulation, sonst None
    budget_rappen: int | None
    # Sieht/ändert die Person Kostenziel und Verrechnungsart bzw. das Stundenbudget? Nur Benutzerführung
    finances_visible: bool = False
    hours_visible: bool = False
    closed_at: datetime | None
    # Wer abgeschlossen/abgebrochen hat (Banner im Kopf der Akte)
    closed_by: PersonRef | None = None
    closed_reason: str | None
    reopened_at: datetime | None
    reopened_reason: str | None
    archived_at: datetime | None
    lock_version: int
    created_at: datetime
    updated_at: datetime
    # Darf die anfragende Person Felder/Status ändern (projects.manage oder Leitung/Stellvertretung,
    # project_service.can_edit)? Nur Benutzerführung - jede Schreibroute prüft selbst.
    can_edit: bool = False
    # Darf sie Leitung/Stellvertretung, Archiv und Löschen bedienen (projects.manage)?
    can_manage: bool = False
    # Art fix: Zeit, Rechnungen/Buchungen oder Positionen hängen am Projekt (project_service.type_locked)
    type_locked: bool = False


class LinkedItemRead(BaseModel):
    kind: LinkKindName
    id: uuid.UUID
    title: str
    date: date | None
    # Projektakte (P2/P4): Pendenz-Status (open/in_progress/done/cancelled), Protokoll-/Vorlagenstatus, Termin
    # «cancelled»; wirksame Stufe; ob die Person das Objekt vom Projekt lösen darf
    status: str | None = None
    classification: int | None = None
    writable: bool = False
    # Pendenz als Meilenstein markiert (1.19, Migration 2470)
    milestone: bool = False


class LinkedItemsResponse(BaseModel):
    items: list[LinkedItemRead]
    truncated: bool


# ── Projektakte: Übersicht, Prüfliste, Verlauf, Auswahl ───────────────


class TrafficReasonRead(BaseModel):
    code: Literal["todos_overdue", "hours_over", "hours_high", "end_passed", "end_soon"]
    level: Literal["warning", "danger"]
    tab: str
    count: int | None = None
    percent: int | None = None
    days: int | None = None


class TrafficLightRead(BaseModel):
    level: Literal["green", "yellow", "red", "grey"]
    reasons: list[TrafficReasonRead]


class ProjectOverviewRead(BaseModel):
    """Zahlen der Projektakte - nur aus Sichtbarem (Entscheid 7). ``counts[kind]`` = ``None``: kein Leserecht der Art."""

    counts: dict[str, int | None]
    truncated: bool
    todos_open: int
    todos_overdue: int
    next_todos: list[LinkedItemRead]
    next_events: list[LinkedItemRead]
    minutes_recorded: int | None
    budget_minutes: int | None
    traffic_light: TrafficLightRead
    # Meilenstein-Zeitstrahl (nur sichtbare Pendenzen mit Markierung, nach Fälligkeit)
    milestones: list[LinkedItemRead] = []
    # Nur mit Leserecht der Verrechnung (sonst None): verrechnet bzw. noch nicht verrechnet, in Rappen
    billed_rappen: int | None = None
    unbilled_rappen: int | None = None


class ProjectCloseCheckRead(BaseModel):
    """Prüfliste vor dem Abschliessen; ``None`` = für diese Person/dieses Abo nicht verfügbar (Zeile fehlt)."""

    todos_open: int
    time_draft: int | None
    time_submitted: int | None
    unbilled_minutes: int | None
    unbilled_rappen: int | None
    invoices_open: int | None
    supplier_invoices_open: int | None
    blocked: bool


class LinkCandidateRead(BaseModel):
    id: uuid.UUID
    title: str
    date: date | None
    linked_elsewhere: bool


class ProjectHistoryEntryRead(BaseModel):
    at: datetime
    action: str
    actor_name: str | None
    fields: list[str]
    kind: LinkKindName | None
    item_id: uuid.UUID | None
    item_title: str | None
    status_from: str | None
    status_to: str | None


class ProjectNoteRead(BaseModel):
    id: uuid.UUID
    body: str
    author_name: str | None
    created_at: datetime
    can_delete: bool


class ProjectNotesRead(BaseModel):
    items: list[ProjectNoteRead]
    # Darf die Person Notizen hinzufügen (Bearbeitungsrecht, Projekt offen)? Nur Benutzerführung
    can_add: bool


class ProjectNoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(max_length=4000)


class ProjectMilestoneUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_milestone: bool


class AdoptionBudgetRead(BaseModel):
    book: str
    fiscal_year: str
    year_closed: bool


class AdoptionCandidateRead(BaseModel):
    event_id: uuid.UUID
    title: str
    event_date: date
    event_end_date: date | None
    budgets: list[AdoptionBudgetRead]
    booking_count: int


class ItemProjectRef(BaseModel):
    id: uuid.UUID
    number: int
    title: str
    status: ProjectStatus


class ItemProjectRead(BaseModel):
    project: ItemProjectRef | None
    hidden: bool
    can_change: bool


# ── Projektarten ─────────────────────────────────────────────────────────


class ProjectTypeFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    term: ProjectTerm | None = None
    tabs: list[str] | None = Field(default=None, max_length=20)
    time_enabled: bool | None = None
    approval_required: bool | None = None
    project_required_for_time: bool | None = None
    default_circle_id: uuid.UUID | None = None
    sort_index: int | None = Field(default=None, ge=0, le=10000)

    def changes(self) -> dict:
        values = {key: getattr(self, key) for key in self.model_fields_set if key != "lock_version"}
        for key in ("term", "tabs", "time_enabled", "approval_required", "project_required_for_time"):
            if key in values and values[key] is None:
                values.pop(key)
        return values


class ProjectTypeCreate(ProjectTypeFields):
    name: str = Field(max_length=200)


class ProjectTypeUpdate(ProjectTypeFields):
    lock_version: int = Field(ge=1)


class ProjectTypeRead(BaseModel):
    id: uuid.UUID
    system_key: str | None
    name: str | None
    term: ProjectTerm
    tabs: list[str]
    time_enabled: bool
    approval_required: bool
    project_required_for_time: bool
    default_circle_id: uuid.UUID | None
    sort_index: int
    archived_at: datetime | None
    lock_version: int
    # Anzahl Projekte dieser Art (auch archivierte) - nur für «Projekte verwalten» (sieht alle), sonst None
    project_count: int | None = None


# Vorwärtsverweise (Liste → Ampel-Grund, weiter unten definiert)
ProjectListItem.model_rebuild()
