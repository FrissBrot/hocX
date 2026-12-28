from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.models.entities import CycleConfig, ListDefinition, Tenant
from app.public_links.defaults import end_of_swiss_day, ensure_storable_expiry
from app.schemas.base import PublicIdModel

_LINK_DATE_ONLY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

SubmissionSourceType = Literal["events", "list", "manual"]
SubmissionElementStatus = Literal["open", "submitted", "closed"]
SubmissionSortOrder = Literal["alphabetical", "date", "proximity"]
# Wann ein Element nach einer Abgabe automatisch schliesst (siehe SubmissionAssignment.auto_close).
SubmissionAutoClose = Literal["never", "first_upload", "max_files"]
# Wie eingereicht wird (Migration 0980)
SubmissionAccessMode = Literal["internal", "link"]
# Meldung bei neuen Abgaben (1.19 D4): aus · sofort (10 min gebündelt) · täglich 18:00
SubmissionNotifyMode = Literal["off", "instant", "daily"]

# 0 = aktueller Zyklus, -1 = vorheriger usw. (siehe SubmissionAssignment.cycle_offsets)
CycleOffset = Annotated[int, Field(ge=-20, le=0)]
# Zeitfenster einer Termin-Abgabe in Tagen vor/nach dem Termin. Ohne Obergrenze lief Datum ± Offset
# über date.min/date.max (OverflowError beim Abgleich, die Abgabe glich nie mehr ab). 10 Jahre
# reichen für jedes reale Fenster; Lesen (SubmissionAssignmentRead) bleibt bewusst ohne Grenze.
OFFSET_DAYS_MAX = 3650
OffsetDays = Annotated[int, Field(ge=0, le=OFFSET_DAYS_MAX)]

SLUG_PATTERN = r"^[a-z0-9-]+$"

LinkName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
ManualElementName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# Obergrenzen gegen übergrosse Anfragen (Formular: von Hand angelegte Elemente)
MAX_MANUAL_ELEMENTS = 200
MAX_ELEMENT_RESPONSIBLE = 50
# Tags für die Pendenzen einer Abgabe (Migration 0202)
MAX_TODO_TAGS = 20
TODO_TAG_MAX_LENGTH = 80
# Höchstzahl Dateien je Abgabefeld: ohne Obergrenze konnte ein Wert über INTEGER hinaus erst in der
# Datenbank scheitern (500). Das Formular zählt bis hier (frontend MAX_FILES_PER_ELEMENT).
MAX_FILES_PER_ELEMENT = 999
# Grösstes Video in einer Abgabe (MB) - Galerie-Grenze GALLERY_VIDEO_MAX_BYTES (1 GiB)
MAX_VIDEO_SIZE_MB = 1024


def clean_todo_tags(tags: list[str]) -> list[str]:
    """Getrimmt, ohne leere und ohne Doppel (Gross-/Kleinschreibung egal), Reihenfolge bleibt."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        value = str(tag).strip()[:TODO_TAG_MAX_LENGTH].strip()
        if value and value.lower() not in seen:
            seen.add(value.lower())
            cleaned.append(value)
    return cleaned


class SubmissionManualElementWrite(BaseModel):
    """Element einer Einzelabgabe im Formular (Migration 0198). ``id`` = bestehendes Element dieser
    Abgabe, ``None`` = neu. Verantwortliche sind öffentliche Personen-IDs des eigenen Mandanten."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: ManualElementName
    window_start: date | None = None
    window_end: date | None = None
    responsible_participant_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_ELEMENT_RESPONSIBLE)

    @model_validator(mode="after")
    def _window_order(self) -> "SubmissionManualElementWrite":
        if self.window_start is not None and self.window_end is not None and self.window_start > self.window_end:
            raise ValueError("Der Start liegt nach dem Ende")
        return self


class SubmissionManualElementRead(BaseModel):
    id: uuid.UUID
    element_ref: str
    name: str
    window_start: date | None = None
    window_end: date | None = None
    is_default: bool = False
    responsible_participant_ids: list[uuid.UUID] = Field(default_factory=list)


class SubmissionAssignmentBase(BaseModel):
    title: str
    description: str | None = None
    source_type: SubmissionSourceType
    tag_filter: str | None = None
    offset_days_before: int | None = Field(default=None, ge=0)
    offset_days_after: int | None = Field(default=None, ge=0)
    cycle_config_id: uuid.UUID | None = None
    cycle_offsets: list[CycleOffset] = Field(default_factory=list)
    list_definition_id: uuid.UUID | None = None
    deadline: date | None = None
    allowed_file_types: list[str] = Field(default_factory=list)
    max_files_per_element: int | None = Field(default=5, ge=1)
    max_file_size_mb: int = Field(default=20, ge=1, le=100)
    # Videos (.mp4/.m4v/.mov) bis zur Galerie-Grenze 1 GiB (Migration 0410); None = über die
    # Abgabebox keine Videos (Bestand vor 1.10, bis ein Admin sie einschaltet)
    max_video_size_mb: int | None = Field(default=MAX_VIDEO_SIZE_MB, ge=1, le=MAX_VIDEO_SIZE_MB)
    sort_order: SubmissionSortOrder = "date"
    auto_close: SubmissionAutoClose = "never"
    # Nach dem Enddatum offen halten, bis auto_close oder Schliessen von Hand (Migration 0173)
    keep_open_after_end: bool = False
    responsible_participant_source: str | None = None
    # Persönlicher Link für Verantwortliche (Migration 0181): off · view · manage
    owner_access: Literal["off", "view", "manage"] = "off"
    owner_access_days: int = Field(default=30, ge=1, le=90)
    owner_resubmit_only_personal: bool = False
    # Tags für jede Pendenz der Abgabe (Migration 0202); todo_own_tag = zusätzlich ein Tag mit dem
    # Titel der Abgabe
    todo_tags: list[str] = Field(default_factory=list, max_length=MAX_TODO_TAGS)
    todo_own_tag: bool = False
    # «internal» = nur angemeldet aus der Pendenz, ohne Link; «link» = zusätzlich über Abgabe-Links (0980)
    access_mode: SubmissionAccessMode = "link"

    @field_validator("todo_tags")
    @classmethod
    def _clean_todo_tags(cls, value: list[str]) -> list[str]:
        return clean_todo_tags(value)


class SubmissionFileVisibility(BaseModel):
    """Wer darf eingereichte Dateien sehen? (Kontext-Freigabe je Auftrag, Migration 0196)
    ``mode = "default"`` übernimmt den Standard des Moduls (Organisation › Datenschutz)."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["default", "custom"] = "default"
    audience: Literal["role_only", "all_participants", "own_submissions"] = "role_only"
    file_filter: Literal["all", "images"] = "images"


class SubmissionAssignmentCreate(SubmissionAssignmentBase):
    public_slug: str = Field(pattern=SLUG_PATTERN)
    offset_days_before: OffsetDays | None = None
    offset_days_after: OffsetDays | None = None
    # Obergrenze nur beim Schreiben; Lesen (SubmissionAssignmentRead) bleibt wie bei den Offsets offen
    max_files_per_element: int | None = Field(default=5, ge=1, le=MAX_FILES_PER_ELEMENT)
    # Ueber welche Links die Abgabe erreichbar ist. None = die Standard-Links des Mandanten
    # (Verhalten fuer API-Clients ohne Link-Auswahl); [] = ueber keinen Link erreichbar.
    link_ids: list[uuid.UUID] | None = None
    # Prüfer (Konten mit Login, Migration 0195); None/[] = keine
    reviewer_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)
    # Kontext-Freigabe (Migration 0196); None = Standard des Moduls
    file_visibility: SubmissionFileVisibility | None = None
    # Elemente einer Einzelabgabe (0198); None = ein Standard-Element mit Titel und Stichtag
    manual_elements: list[SubmissionManualElementWrite] | None = Field(default=None, max_length=MAX_MANUAL_ELEMENTS)
    # Meldung bei neuen Abgaben (1.19 D4, Migration 2220): neue Abgaben «täglich» (Entscheid R14);
    # bestimmte Empfänger (Konten mit Leserecht), leer = Prüfer bzw. Verwaltung (R13)
    notify_mode: SubmissionNotifyMode = "daily"
    notify_recipients: list[uuid.UUID] | None = Field(default=None, max_length=100)


class SubmissionAssignmentUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    public_slug: str | None = Field(default=None, pattern=SLUG_PATTERN)
    source_type: SubmissionSourceType | None = None
    tag_filter: str | None = None
    offset_days_before: OffsetDays | None = None
    offset_days_after: OffsetDays | None = None
    cycle_config_id: uuid.UUID | None = None
    cycle_offsets: list[CycleOffset] | None = None
    list_definition_id: uuid.UUID | None = None
    deadline: date | None = None
    allowed_file_types: list[str] | None = None
    max_files_per_element: int | None = Field(default=None, ge=1, le=MAX_FILES_PER_ELEMENT)
    max_file_size_mb: int | None = Field(default=None, ge=1, le=100)
    max_video_size_mb: int | None = Field(default=None, ge=1, le=MAX_VIDEO_SIZE_MB)
    sort_order: SubmissionSortOrder | None = None
    auto_close: SubmissionAutoClose | None = None
    keep_open_after_end: bool | None = None
    responsible_participant_source: str | None = None
    owner_access: Literal["off", "view", "manage"] | None = None
    owner_access_days: int | None = Field(default=None, ge=1, le=90)
    owner_resubmit_only_personal: bool | None = None
    todo_tags: list[str] | None = Field(default=None, max_length=MAX_TODO_TAGS)
    todo_own_tag: bool | None = None
    # None = unverändert; «internal» entfernt die Link-Zuordnungen (die Links selbst bleiben)
    access_mode: SubmissionAccessMode | None = None

    @field_validator("todo_tags")
    @classmethod
    def _clean_todo_tags(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else clean_todo_tags(value)
    # None = Link-Zuordnung unveraendert lassen.
    link_ids: list[uuid.UUID] | None = None
    # None = Prüfer unverändert lassen; [] = alle entfernen (Migration 0195)
    reviewer_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)
    # None = Kontext-Freigabe unverändert lassen (Migration 0196)
    file_visibility: SubmissionFileVisibility | None = None
    # None = Elemente der Einzelabgabe unverändert; fehlende werden entfernt (samt Einreichungen)
    manual_elements: list[SubmissionManualElementWrite] | None = Field(default=None, max_length=MAX_MANUAL_ELEMENTS)
    # None = Meldung bei neuen Abgaben unverändert (1.19 D4); [] = wieder Prüfer bzw. Verwaltung
    notify_mode: SubmissionNotifyMode | None = None
    notify_recipients: list[uuid.UUID] | None = Field(default=None, max_length=100)


class SubmissionAssignmentRead(PublicIdModel, SubmissionAssignmentBase):
    _fk_models: ClassVar[dict[str, type]] = {"tenant_id": Tenant, "list_definition_id": ListDefinition, "cycle_config_id": CycleConfig}

    id: uuid.UUID
    tenant_id: uuid.UUID
    public_slug: str
    link_ids: list[uuid.UUID] = Field(default_factory=list)
    # Erreichbarkeit über die zugeordneten Abgabe-Links (1.12.2): «ok» = mindestens ein gültiger
    # Link, «expired» = nur abgelaufene, «unassigned» = keiner. Serverseitig berechnet, damit Personen
    # ohne submissions.manage (die die Link-Liste samt Token nicht laden) keinen falschen Hinweis sehen.
    link_state: Literal["ok", "expired", "unassigned"] = "unassigned"
    # Prüfer des Auftrags (öffentliche Konto-IDs, Migration 0195)
    reviewer_ids: list[uuid.UUID] = Field(default_factory=list)
    # Meldung bei neuen Abgaben (1.19 D4): Häufigkeit und bestimmte Empfänger (öffentliche Konto-IDs,
    # gesetzt von der Route; leer = Prüfer bzw. Verwaltung)
    notify_mode: SubmissionNotifyMode = "off"
    notify_recipients: list[uuid.UUID] = Field(default_factory=list)
    # Kontext-Freigabe des Auftrags (Migration 0196); «default» = Standard des Moduls
    file_visibility: SubmissionFileVisibility = Field(default_factory=SubmissionFileVisibility)
    # Alle Elemente abgegeben oder geschlossen (Reiter «Abgeschlossen», Migration 0182)
    completed_at: datetime | None = None
    # Elemente einer Einzelabgabe (Migration 0198), sonst leer
    manual_elements: list[SubmissionManualElementRead] = Field(default_factory=list)
    # Namen der Quelle (1.12.2, A-10): Liste bzw. Zyklus, auch ohne Leserecht auf Listen/Zyklen
    list_name: str | None = None
    cycle_config_name: str | None = None
    # Klassifizierung (1.16, K5): gewählte Stufe und Mindeststufe; Abgabe-Dateien erben die wirksame
    classification: int = 1
    classification_min: int = 0
    created_at: datetime
    updated_at: datetime


class SubmissionReviewerCandidate(BaseModel):
    """Wählbarer Prüfer im Auftragsformular: aktives Konto mit Login des Mandanten."""

    id: uuid.UUID
    display_name: str


def _link_date_means_end_of_swiss_day(value: object) -> object:
    """Wie ShareLinkCreate: das Formular schickt ein reines Datum, es gilt bis zum Tagesende."""
    if isinstance(value, str) and _LINK_DATE_ONLY_RE.fullmatch(value.strip()):
        value = date.fromisoformat(value.strip())
    if isinstance(value, date) and not isinstance(value, datetime):
        return end_of_swiss_day(value)
    return value


class SubmissionLinkCreate(BaseModel):
    name: LinkName
    is_default: bool = False
    # Ohne Angabe gilt die Standardfrist (public_links/defaults.py); unbefristet nur mit
    # unlimited=True (bewusste Wahl im Dialog, ABG-002).
    expires_at: datetime | None = None
    unlimited: bool = False

    _expiry_date = field_validator("expires_at", mode="before")(_link_date_means_end_of_swiss_day)
    _storable_expiry = field_validator("expires_at")(ensure_storable_expiry)

    @model_validator(mode="after")
    def _unlimited_excludes_date(self) -> "SubmissionLinkCreate":
        if self.unlimited and self.expires_at is not None:
            raise ValueError("Entweder ein Ablaufdatum oder unbefristet, nicht beides")
        return self


class SubmissionLinkUpdate(BaseModel):
    name: LinkName | None = None
    is_default: bool | None = None
    # Nur wenn das Feld mitgeschickt wird: Datum setzen oder mit null auf unbefristet stellen.
    expires_at: datetime | None = None

    _expiry_date = field_validator("expires_at", mode="before")(_link_date_means_end_of_swiss_day)
    _storable_expiry = field_validator("expires_at")(ensure_storable_expiry)


class SubmissionLinkRead(BaseModel):
    id: uuid.UUID
    name: str
    is_default: bool
    # Das Token ist selbst die Zugangsberechtigung - nur fuer Schreibberechtigte ausgeliefert.
    token: str
    url: str
    assignment_count: int
    created_at: datetime
    # None = unbefristet; expired: die Abgabebox antwortet für diesen Link wie für einen unbekannten
    expires_at: datetime | None = None
    expired: bool = False


class SubmissionFileRead(BaseModel):
    id: uuid.UUID
    original_name: str
    mime_type: str | None
    file_size_bytes: int | None
    content_url: str
    scan_status: str = "clean"


class SubmissionBoxAvailabilityRead(BaseModel):
    """Sichtbarkeit in der öffentlichen Abgabebox (SubmissionService.box_availability): jedes
    Element zählt genau einmal. Ohne ``open`` zeigt die Abgabebox die Abgabe nicht."""

    open: int = 0
    # Fenster beginnt später
    upcoming: int = 0
    # Fenster bzw. Stichtag vorbei, nicht geschlossen, ohne «nach dem Ende offen halten»
    expired: int = 0
    # von Hand geschlossen
    closed: int = 0
    # offen, aber nach dem Zurückziehen nur noch über den persönlichen Link (Migration 0182)
    personal_only: int = 0
    # frühester Beginn eines noch nicht offenen Fensters
    next_opens_on: date | None = None
    # spätestes Ende eines abgelaufenen Fensters
    last_window_end: date | None = None


class SubmissionOutstandingRead(BaseModel):
    """Noch nicht eingereichte Elemente nach Zeitfenster (SubmissionService.outstanding_status):
    jedes nicht erledigte Element zählt genau einmal."""

    # Zeitfenster offen (oder keines), noch nicht eingereicht
    open: int = 0
    # Zeitfenster bzw. Stichtag vorbei, noch nicht eingereicht
    overdue: int = 0
    # Zeitfenster beginnt später
    upcoming: int = 0
    # frühester Beginn eines noch nicht offenen Fensters
    next_opens_on: date | None = None
    # frühestes Ende eines offenen, noch nicht eingereichten Elements («schliesst in 5 Tagen»)
    next_closes_on: date | None = None


class SubmissionSummaryRead(BaseModel):
    """Fortschritt einer Abgabe; jedes Element zählt höchstens einmal (siehe
    SubmissionRepository.summarize_states)."""

    submitted: int
    quarantine: int
    infected: int
    closed: int
    total: int
    box: SubmissionBoxAvailabilityRead = Field(default_factory=SubmissionBoxAvailabilityRead)
    outstanding: SubmissionOutstandingRead = Field(default_factory=SubmissionOutstandingRead)
    # «Nur intern»: Verantwortliche ohne Login (können nicht einreichen), Zahl und erste Namen
    cannot_submit: int = 0
    cannot_submit_names: list[str] = Field(default_factory=list)


class SubmissionElementRead(BaseModel):
    element_ref: str
    label: str
    window_start: date | None = None
    window_end: date | None = None
    # Datum des Anlasses bei Termin-Abgaben (Anzeige in der Tabelle der Detailseite, 1.15)
    event_date: date | None = None
    status: SubmissionElementStatus
    submitted_at: datetime | None = None
    upload_id: uuid.UUID | None = None
    files: list[SubmissionFileRead] = Field(default_factory=list)
    responsible_participant_id: uuid.UUID | None = None
    # Alle Verantwortlichen (mehrere = gemeinsam); responsible_participant_id ist die erste
    responsible_participant_ids: list[uuid.UUID] = Field(default_factory=list)
    # Namen der Verantwortlichen in derselben Reihenfolge (1.12.2, A-6): Leser von Abgaben ohne
    # participants.read sahen sonst «Unbekannter Teilnehmer»
    responsible_participant_names: list[str] = Field(default_factory=list)
    # Über den persönlichen Link zurückgezogene Dateien (0181), wiederherstellbar
    withdrawn_count: int = 0


class SubmissionElementRestore(BaseModel):
    element_ref: str = Field(min_length=1, max_length=200)


class SubmissionUploadLogEntry(PublicIdModel):
    id: uuid.UUID
    element_ref: str
    status: str
    error_message: str | None = None
    created_at: datetime


class SubmissionDisplayDateNoticeRead(BaseModel):
    """Hinweis im Upload-Verlauf (1.19 B++): Anzeigedatum der Bilder einer Einreichung auf das
    Termin-Datum gesetzt. Ohne Termin-Titel - die Oberfläche zeigt die Bezeichnung des Elements."""

    id: uuid.UUID
    element_ref: str
    target_date: date
    file_count: int
    status: Literal["pending", "confirmed", "undone", "capture_written"]
    failed_count: int = 0
    created_at: datetime
    submitted_at: datetime | None = None
    decided_at: datetime | None = None
    decided_by_name: str | None = None


class SubmissionDisplayDateNoticeList(BaseModel):
    notices: list[SubmissionDisplayDateNoticeRead]
    # Bestätigen/Rückgängig: submissions.manage; Aufnahmedatum schreiben zusätzlich photos.manage
    can_manage: bool = False
    can_write_capture: bool = False


class SubmissionDisplayDateNoticeAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notice_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class SubmissionDisplayDateNoticeResult(BaseModel):
    updated: int = 0
    files: int = 0
    failed: int = 0


class SubmissionPreviewRequest(BaseModel):
    """Vorschau im Erstell-Assistenten (1.14, B6): welche Abgabefelder entstehen, welche Personen-
    quellen es gibt und wer bei «nur intern» nicht einreichen kann. Schreibt nichts."""

    model_config = ConfigDict(extra="forbid")

    source_type: SubmissionSourceType
    tag_filter: str | None = Field(default=None, max_length=200)
    cycle_config_id: uuid.UUID | None = None
    cycle_offsets: list[CycleOffset] = Field(default_factory=list, max_length=21)
    list_definition_id: uuid.UUID | None = None
    offset_days_before: OffsetDays | None = None
    offset_days_after: OffsetDays | None = None
    deadline: date | None = None
    responsible_participant_source: str | None = Field(default=None, max_length=200)
    # Einmalige Sammlung: die gewählten Personen
    responsible_participant_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_ELEMENT_RESPONSIBLE)
    access_mode: SubmissionAccessMode = "link"


class SubmissionPreviewElement(BaseModel):
    label: str
    window_start: date | None = None
    window_end: date | None = None


class SubmissionResponsibleSource(BaseModel):
    """Personenfeld eines Termins bzw. Personenspalte einer Liste mit Anzahl gefüllter Einträge."""

    key: str
    # Spaltentitel (Liste); bei Terminfeldern übersetzt das Frontend den Schlüssel
    title: str | None = None
    filled: int = 0


class SubmissionPreviewRead(BaseModel):
    element_count: int = 0
    # die ersten Abgabefelder (chronologisch bzw. in Listenreihenfolge)
    samples: list[SubmissionPreviewElement] = Field(default_factory=list)
    responsible_sources: list[SubmissionResponsibleSource] = Field(default_factory=list)
    # Personen, die (mit der gewählten Quelle) eine Pendenz bekommen
    people: int = 0
    # «Nur intern»: Personen ohne Login (können nicht einreichen)
    cannot_submit: int = 0
    cannot_submit_names: list[str] = Field(default_factory=list)
