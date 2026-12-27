from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Annotated, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from sqlalchemy.orm import object_session

from app.models.entities import Circle, CycleConfig, Participant, Tenant
from app.schemas.base import PublicIdModel, reject_nul_characters
from app.services import public_id_service

# Gleiche Grenze wie POST /events/rename-tag für den neuen Tag. Ohne sie entstanden per API oder
# CSV längere Tags, die sich danach nie mehr umbenennen oder zusammenführen liessen.
EVENT_TAG_MAX_LENGTH = 100


def check_event_tag_length(value: str | None) -> str | None:
    if value is not None and len(value) > EVENT_TAG_MAX_LENGTH:
        raise ValueError(f"tag must be at most {EVENT_TAG_MAX_LENGTH} characters")
    return value


# Plausibler Bereich für Termindaten. Ohne Grenze nahm die API jedes ISO-Datum an (z. B.
# 9999-12-31): Kalender-Abo (DTEND = Enddatum + 1 Tag), Zyklus (Jahr + 1) und Abgabe-Zeitfenster
# rechnen damit über date.max hinaus und brechen mit OverflowError/ValueError ab.
# event.participant_count ist INTEGER: grössere Werte scheiterten erst beim INSERT/UPDATE
# (NumericValueOutOfRange) - mit Eintrag im Fehlerprotokoll bzw. Abbruch des ganzen CSV-Imports.
EVENT_PARTICIPANT_COUNT_MAX = 2_147_483_647

EVENT_DATE_MIN = date(1900, 1, 1)
EVENT_DATE_MAX = date(2999, 12, 31)


def check_event_date_range(value: date | None) -> date | None:
    if value is not None and not (EVENT_DATE_MIN <= value <= EVENT_DATE_MAX):
        raise ValueError(f"date must be between {EVENT_DATE_MIN.isoformat()} and {EVENT_DATE_MAX.isoformat()}")
    return value


_PARTICIPANT_ID_FIELDS = (
    "organizer_ids",
    "leadership_ids",
    "participant_ids",
    "spezial1_ids",
    "spezial2_ids",
    "spezial3_ids",
)


class CycleAssignment(BaseModel):
    # EventCycle (the join row this is read from) has no public_id of its own (composite
    # PK, out of the public_id migration's scope) - resolve cycle_config_id explicitly
    # via the same session the source row is attached to, same technique as PublicIdModel.
    cycle_config_id: uuid.UUID
    # event_cycle.cycle_year ist SMALLINT: grössere Werte scheiterten erst beim INSERT (DataError,
    # 400 plus Fehlerprotokoll). Bewusst nur der Spaltenbereich, keine fachliche Grenze - das
    # Schema liest auch bestehende Zuordnungen (EventRead).
    cycle_year: int = Field(ge=-32768, le=32767)

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def _resolve_cycle_config_id(cls, data: Any) -> Any:
        if isinstance(data, dict) or not hasattr(data, "cycle_config_id"):
            return data
        db = object_session(data)
        return {
            "cycle_config_id": public_id_service.resolve_public_id(db, CycleConfig, data.cycle_config_id),
            "cycle_year": data.cycle_year,
        }


class EventBase(BaseModel):
    event_date: date
    event_end_date: date | None = None
    tag: str | None = None
    title: str
    description: str | None = None
    participant_count: int = Field(default=0, le=EVENT_PARTICIPANT_COUNT_MAX)
    is_cancelled: bool = False
    organizer_ids: list[uuid.UUID] | None = None
    leadership_ids: list[uuid.UUID] | None = None
    participant_ids: list[uuid.UUID] | None = None
    spezial1_ids: list[uuid.UUID] | None = None
    spezial2_ids: list[uuid.UUID] | None = None
    spezial3_ids: list[uuid.UUID] | None = None
    location: str | None = None
    spezial_text1: str | None = None
    spezial_text2: str | None = None
    spezial_text3: str | None = None
    start_time: time | None = None
    end_time: time | None = None
    spezial_time1: time | None = None
    spezial_time2: time | None = None
    # Frei benennbare Zahlen (Migration 0650), Alias/Ausblenden wie die übrigen Spezialfelder
    spezial_count1: int | None = Field(default=None, ge=0, le=EVENT_PARTICIPANT_COUNT_MAX)
    spezial_count2: int | None = Field(default=None, ge=0, le=EVENT_PARTICIPANT_COUNT_MAX)
    spezial_count3: int | None = Field(default=None, ge=0, le=EVENT_PARTICIPANT_COUNT_MAX)
    program: str | None = None


class EventCreate(EventBase):
    cycle_assignments: list[CycleAssignment] | None = None

    @field_validator("*")
    @classmethod
    def _no_nul_characters(cls, value: Any) -> Any:
        return reject_nul_characters(value)

    @field_validator("tag")
    @classmethod
    def _tag_length(cls, value: str | None) -> str | None:
        return check_event_tag_length(value)

    @field_validator("event_date", "event_end_date")
    @classmethod
    def _date_in_range(cls, value: date | None) -> date | None:
        return check_event_date_range(value)


class EventUpdate(BaseModel):
    event_date: date | None = None
    event_end_date: date | None = None
    tag: str | None = None
    title: str | None = None
    description: str | None = None
    participant_count: int | None = Field(default=None, le=EVENT_PARTICIPANT_COUNT_MAX)
    is_cancelled: bool | None = None
    organizer_ids: list[uuid.UUID] | None = None
    leadership_ids: list[uuid.UUID] | None = None
    participant_ids: list[uuid.UUID] | None = None
    spezial1_ids: list[uuid.UUID] | None = None
    spezial2_ids: list[uuid.UUID] | None = None
    spezial3_ids: list[uuid.UUID] | None = None
    location: str | None = None
    spezial_text1: str | None = None
    spezial_text2: str | None = None
    spezial_text3: str | None = None
    start_time: time | None = None
    end_time: time | None = None
    spezial_time1: time | None = None
    spezial_time2: time | None = None
    spezial_count1: int | None = Field(default=None, ge=0, le=EVENT_PARTICIPANT_COUNT_MAX)
    spezial_count2: int | None = Field(default=None, ge=0, le=EVENT_PARTICIPANT_COUNT_MAX)
    spezial_count3: int | None = Field(default=None, ge=0, le=EVENT_PARTICIPANT_COUNT_MAX)
    program: str | None = None
    cycle_assignments: list[CycleAssignment] | None = None
    # Stand der Rollenlisten, von dem der Client ausging (je Feld wie organizer_ids). Ist ein Feld
    # hier angegeben, übernimmt der Server nur die Differenz zur gesendeten Liste (hinzugefügt/
    # entfernt) auf den aktuellen Stand - zwei gleichzeitige Änderungen überschreiben sich nicht
    # mehr (Nachtlauf 2026-11-19). Ohne Angabe ersetzt die Liste wie bisher den Stand.
    role_ids_base: dict[str, list[uuid.UUID]] | None = None
    # Collaboration 1.7: Werte, von denen der Client bei den geänderten Feldern ausging (Text-, Datums-
    # und Zeitfelder wie in EventRead; Rollenlisten laufen über role_ids_base). Abweichung desselben
    # Felds -> 409 version_conflict (field_conflicts.py). Ohne Angabe wie bisher.
    expected: dict[str, Any] | None = Field(default=None, max_length=40)
    # Versionsprüfung (Entscheid E12): Stand des Termins, von dem der Client ausging (EventRead.
    # lock_version). Eine Rollenliste ohne role_ids_base auf einem inzwischen geänderten Termin
    # ergibt 409 «stale_version». Ohne Angabe wie bisher.
    lock_version: int | None = Field(default=None, ge=1)

    @field_validator("*")
    @classmethod
    def _no_nul_characters(cls, value: Any) -> Any:
        return reject_nul_characters(value)

    @field_validator("role_ids_base")
    @classmethod
    def _known_role_fields(cls, value: dict[str, list[uuid.UUID]] | None) -> dict[str, list[uuid.UUID]] | None:
        if value is not None and not set(value) <= set(_PARTICIPANT_ID_FIELDS):
            raise ValueError("role_ids_base only accepts role id fields")
        return value

    @field_validator("event_date", "title", "is_cancelled")
    @classmethod
    def _reject_explicit_null(cls, value: Any) -> Any:
        # Weglassen ist erlaubt (Teil-Update), ausdrückliches null nicht: sonst fiele z. B. der
        # Vergleich mit dem Enddatum mit TypeError (500) um oder die NOT-NULL-Spalte würde verletzt.
        if value is None:
            raise ValueError("must not be null")
        return value

    @field_validator("tag")
    @classmethod
    def _tag_length(cls, value: str | None) -> str | None:
        return check_event_tag_length(value)

    @field_validator("event_date", "event_end_date")
    @classmethod
    def _date_in_range(cls, value: date | None) -> date | None:
        return check_event_date_range(value)


class EventIntegrationSource(BaseModel):
    provider: str
    managed: bool
    # Nur hitobito (Anlässe 1.12): Felder mit Datenhoheit hitobito (in hocX gesperrt), Zustand der
    # Verknüpfung (linked/unlinked) und des Anlasses in hitobito (active/cancelled/deleted)
    locked_fields: list[str] = []
    link_id: uuid.UUID | None = None
    link_state: str | None = None
    remote_state: str | None = None
    connection_name: str | None = None
    # Name der Datenbank (MiData, jubla.db, cevi.db bzw. Verbindungsname) für sichtbare Texte statt «hitobito»
    source_name: str | None = None
    counts: dict[str, int] = {}
    unlinked_people: int = 0


class EventRead(PublicIdModel, EventBase):
    _fk_models: ClassVar[dict[str, type]] = {"tenant_id": Tenant, "invitation_circle_id": Circle}
    _fk_list_models: ClassVar[dict[str, type]] = {field: Participant for field in _PARTICIPANT_ID_FIELDS}
    # integration_source ist eine Eigenschaft von Event (services/event_sources.py), keine Spalte
    _relationship_fields: ClassVar[tuple[str, ...]] = ("cycle_assignments", "integration_source", "has_origin_protocol")

    id: uuid.UUID
    tenant_id: uuid.UUID
    # Lookup-table code, deliberately kept as a small numeric id (not migrated - see the
    # public_id migration's excluded-tables list).
    event_category_id: int
    cycle_assignments: list[CycleAssignment] = []
    # Aus einer externen Quelle verwaltet (OpenHolidays): managed False = von Hand geändert
    integration_source: EventIntegrationSource | None = None
    created_at: datetime
    updated_at: datetime
    # Versionsprüfung beim Ändern der Rollenlisten (E12, EventUpdate.lock_version)
    lock_version: int = 1
    # Anwesenheit pro Termin (1.16): Einstellungen am Termin (Zahlen und Liste: /events/{id}/attendance)
    attendance_enabled: bool = False
    invitation_circle_id: uuid.UUID | None = None
    rsvp_deadline_hours: int | None = None
    attendance_closed_at: datetime | None = None
    # Klassifizierung (1.16, K6): gewählte Stufe und Mindeststufe; wirksam ist das Maximum
    classification: int = 1
    classification_min: int = 0
    # Herkunft (1.17): im Protokoll-Editor angelegt. Welches Protokoll, sagt GET /events/{id}/origin
    # nur Personen, die es lesen dürfen (die interne ID bleibt hier bewusst draussen).
    has_origin_protocol: bool = False


class EventOriginRead(BaseModel):
    """Herkunft eines Termins (1.17): Protokoll, in dem er angelegt wurde. ``protocol_id``/``title``
    nur, wenn die Person das Protokoll lesen darf; sonst nur ``from_protocol`` («in einem Protokoll»)."""

    from_protocol: bool
    protocol_id: uuid.UUID | None = None
    title: str | None = None
    protocol_date: date | None = None


CSV_IMPORT_FIELDS = ("event_date", "event_end_date", "tag", "title", "description", "participant_count")


class EventImportWarning(BaseModel):
    code: str
    params: dict[str, str | int] = {}


class EventImportPreviewRow(BaseModel):
    row_number: int
    event_date: str | None = None
    event_end_date: str | None = None
    tag: str | None = None
    title: str | None = None
    description: str | None = None
    participant_count: int | None = None
    start_time: str | None = None
    end_time: str | None = None
    location: str | None = None
    is_cancelled: bool = False
    # Zugeordnete Personen je Personenfeld (Anzeigenamen; nur mit participants.read)
    people: dict[str, list[str]] = {}
    # Weitere ausgefüllte Felder (Programm, Spezialfelder) für die Vorschau
    extra_fields: list[str] = []
    # Hinweise ohne Abbruch (Person nicht gefunden/nicht eindeutig, Text gekürzt): Code + Parameter
    # (Frontend events.csvWarnings.<code>)
    warnings: list[EventImportWarning] = []
    error: str | None = None
    # Übersetzbarer Fehler-Code (Frontend events.csvErrors.<code>) mit Parametern, z. B. {"row": 3}.
    error_code: str | None = None
    error_params: dict[str, str | int] | None = None
    # 1.19 I1 (event_import_review.py): ready | error | duplicate
    status: str = "ready"
    # Gibt es schon: {"kind": "existing", "event_id", "title", "event_date"} oder {"kind": "file", "row_number"}
    duplicate: dict[str, str | int] | None = None
    # Schreibweise eines bestehenden Orts (E10, Vorschlag, nie still ersetzt)
    location_suggestion: str | None = None
    # Tag gibt es noch nicht: braucht beim Übernehmen eine Entscheidung (EventImportOptions.tag_decisions)
    tag_new: bool = False
    # Schlüssel der Entscheidung (EventImportPreview.new_tags[].key)
    tag_key: str | None = None
    # Freie Liste (1.19 I2, event_free_import.py): Zeile/Text der Quelle, Wiederholung, Gründe für «unsicher»
    source_row: int | None = None
    raw: str | None = None
    series_id: str | None = None
    notes: list[EventImportWarning] = []
    # KI-Deutung Form B (1.19 I5): Zeile des Texts, aus der die KI diesen Termin gelesen hat (Beleg; Text in ``raw``)
    evidence_line: int | None = None


class EventImportNewTag(BaseModel):
    key: str
    value: str
    count: int


class EventImportPreview(BaseModel):
    detected_columns: list[str]
    resolved_map: dict[str, str]
    rows: list[EventImportPreviewRow]
    valid_count: int
    error_count: int
    duplicate_count: int = 0
    new_tags: list[EventImportNewTag] = []
    # Bestehende Tags (Auswahl «Zuordnen zu …»), nur aus Terminen, die die Person sieht
    known_tags: list[str] = []


class EventFreeImportSeries(BaseModel):
    id: str
    label: str
    source_row: int
    weekday: int | None = None
    interval_weeks: int
    nth: int | None = None
    start: date | None = None
    end: date | None = None
    count: int = 0
    # missing_start | missing_end | end_before_start | too_many
    problem: str | None = None
    has_exception: bool = False


class EventFreeImportQuestion(BaseModel):
    # year (options) | series (series_id, problem)
    kind: str
    options: list[int] = []
    rows: int | None = None
    series_id: str | None = None
    problem: str | None = None
    max: int | None = None


class EventFreeImportColumn(BaseModel):
    index: int
    header: str
    role: str
    # rules | ai (1.19 I5: Zuordnung aus der KI-Deutung des Spaltenprofils)
    source: str = "rules"


class EventFreeImportReading(BaseModel):
    words: int
    mean_confidence: int
    pages: int
    cropped: bool
    is_table: bool
    few_words: bool


class EventFreeImportAiReplay(BaseModel):
    """Ergebnis einer KI-Deutung zum erneuten Deuten ohne neuen Aufruf (Antworten auf Rückfragen). Wird wie eine
    Eingabe der Person geprüft: Form A nur Zuordnung, Form B nur Werte, die in der jeweiligen Zeile stehen."""

    model_config = ConfigDict(extra="forbid")

    form: Literal["columns", "text"]
    header_row: int | None = Field(default=None, ge=0, le=19)
    roles: dict[int, Literal["date", "end_date", "weekday", "time", "end_time", "title", "location", "tag", "description",
                             "leadership_ids", "ignore"]] = Field(default_factory=dict, max_length=50)
    # Je Zeile: erste und letzte Zeile der Quelle, dann 8 Felder (höchstens 300 Zeichen je Wert)
    rows: list[Annotated[list[Annotated[str, StringConstraints(max_length=300)]], Field(min_length=10, max_length=10)]] = Field(
        default_factory=list, max_length=100)


class EventFreeImportAi(BaseModel):
    # columns (Form A, Spaltenprofil) | text (Form B, pseudonymisierter Text) | None (keine KI-Deutung möglich)
    form: str | None = None
    # Angebot: die Regeln liessen etwas offen und die KI-Deutung wäre möglich
    offered: bool = False
    # Warum keine KI-Deutung: personal_data | too_large | not_needed | quota | unavailable | ...
    blocked: str | None = None
    used: bool = False
    # Fehler beim Anbieter (Deutung bleibt lokal): unavailable | busy | bad_response
    error: str | None = None
    # Von der KI gelieferte Werte ohne Beleg im gesendeten Text (verworfen)
    dropped: int = 0
    provider: str | None = None
    tariff: int = 0
    replay: EventFreeImportAiReplay | None = None


class EventFreeImportAnalysis(BaseModel):
    """Vorschlag aus einer freien Liste (1.19 I2): Ergebnistabelle (für POST /events/import-rows), Vorschau
    wie beim Datei-Import und die Annahmen und Rückfragen der Deutung. Nichts ist angelegt."""

    headers: list[str]
    rows: list[list[str]]
    column_map: dict[str, str]
    preview: EventImportPreview
    year: int | None = None
    # heading | weekday | next | answer | question
    year_source: str | None = None
    assumptions: list[EventImportWarning] = []
    questions: list[EventFreeImportQuestion] = []
    series: list[EventFreeImportSeries] = []
    columns: list[EventFreeImportColumn] = []
    ignored_rows: int = 0
    # Bild/PDF (1.19 I3): was die lokale Texterkennung gelesen hat (ohne Inhalte)
    reading: EventFreeImportReading | None = None
    # KI-Deutung (1.19 I5, nur im Assistenten): Angebot bzw. Ergebnis; None = nicht vorgesehen
    ai: EventFreeImportAi | None = None


class EventImportResult(BaseModel):
    """Ergebnis eines Imports (1.19 I1): angelegte Termine, Stapel für «Rückgängig», Auslassungen."""

    batch_id: uuid.UUID | None = None
    created_count: int
    skipped_count: int = 0
    # Gewählte Zeilen, die es inzwischen schon gibt (erneute Prüfung beim Übernehmen)
    skipped_duplicate_rows: list[int] = []
    events: list[EventRead] = []


class ImportBatchRead(BaseModel):
    id: uuid.UUID
    created_at: datetime
    created_by_name: str | None = None
    source: str
    created_count: int
    skipped_count: int
    # active | undone | expired
    status: str
    undone_at: datetime | None = None
    undone_count: int | None = None
    kept_count: int | None = None
    undo_until: datetime


class ImportBatchKeptEvent(BaseModel):
    id: uuid.UUID
    title: str
    event_date: date
    # changed | linked (nicht lesbare Termine erscheinen nur als kept_hidden_count)
    reason: str


class ImportBatchUndoPreview(BaseModel):
    status: str
    created_at: datetime
    delete_count: int
    kept_count: int
    kept: list[ImportBatchKeptEvent] = []
    kept_hidden_count: int = 0


class ImportBatchUndoResult(BaseModel):
    deleted_count: int
    # Gelöschte Termine (für die Terminliste der Oberfläche)
    deleted_ids: list[uuid.UUID] = []
    kept_count: int
    kept: list[ImportBatchKeptEvent] = []
    kept_hidden_count: int = 0
