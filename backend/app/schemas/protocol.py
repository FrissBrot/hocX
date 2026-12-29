from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Annotated, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.models.entities import AppUser, Circle, Event, Template, Tenant
from app.schemas.base import PublicIdModel, reject_nul_characters, reject_null
from app.schemas.event import EVENT_TAG_MAX_LENGTH, EventRead, check_event_date_range, check_event_tag_length
from app.schemas.fines import FinanceDecimal

# Mirrors the DB's ck_protocol_status CHECK constraint (models/entities.py) and
# ProtocolService._STATUS_ORDER - the full, ordered protocol lifecycle.
# Spalten sort_index/section_order_snapshot/render_order sind INTEGER; ohne Grenze scheiterte z. B.
# 2**31 erst in PostgreSQL (DataError, 400 plus Fehlerprotokoll; Nachtlauf 2026-11-25).
PgInteger = Annotated[int, Field(ge=-(2**31), le=2**31 - 1)]
# sort_index hat zusätzlich einen CHECK (>= 0, ck_*_sort_nonneg): ein negativer Wert ergab ein generisches 400
PgSortIndex = Annotated[int, Field(ge=0, le=2**31 - 1)]

ProtocolStatus = Literal["geplant", "vorbereitet", "durchgeführt", "abgeschlossen"]


# Pendenz-/Paket-Tags: Länge wie Termin-Tags, Anzahl begrenzt (vorher beliebig viele/lange Tags).
TODO_TAGS_MAX = 50
TodoTag = Annotated[str, StringConstraints(max_length=EVENT_TAG_MAX_LENGTH)]
TodoTags = Annotated[list[TodoTag], Field(max_length=TODO_TAGS_MAX)]
# Ändern: die Anzahl prüft ProtocolTodoService.update_todo nur, wenn sich die Tags tatsächlich
# ändern - Altdaten mit mehr als 50 Tags bleiben sonst unbearbeitbar (Entscheid E16, 1.15)
TodoTagsUpdate = list[TodoTag]
TOO_MANY_TAGS = "Too many tags"


def check_tag_count(tags: list[str] | None, before: list[str] | None = None) -> None:
    """Höchstzahl Tags nur bei geänderten Tags durchsetzen (E16): unveränderte Altdaten mit mehr
    als ``TODO_TAGS_MAX`` Tags werden mitgeschickt, ohne dass das Speichern anderer Felder scheitert."""
    if tags is None or len(tags) <= TODO_TAGS_MAX:
        return
    if before is not None and list(tags) == list(before):
        return
    raise ValueError(TOO_MANY_TAGS)


def require_task_text(value: str | None) -> str | None:
    """Aufgabentext getrimmt und nicht leer (vorher wurden "" und " " als Pendenz angenommen)."""
    if value is None:
        return value
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Task must not be blank")
    return cleaned


def _validate_reference_link(value: str | None) -> str | None:
    """Erlaubt nur leere Werte oder Links mit http(s):// als Schema.

    Verhindert Stored XSS ueber z.B. javascript:-URIs, die sonst als
    href in <a>-Tags im Frontend landen wuerden.
    """
    if value is None or value == "":
        return value
    if not value.lower().startswith(("http://", "https://")):
        raise ValueError("reference_link muss mit http:// oder https:// beginnen")
    return value


class ProtocolCreateSuggestion(BaseModel):
    """Datumsvorschlag im Dialog «Neues Protokoll» (1.17): die «nächste Sitzung» der Vorlage, solange
    sie nicht in der Vergangenheit liegt und noch kein Protokoll dieser Vorlage dafür besteht.
    ``source_protocol_date``: Datum des letzten Protokolls der Vorlage davor (dort eingetragen)."""

    next_session_date: date | None = None
    source_protocol_date: date | None = None


class ProtocolCreateFromTemplate(BaseModel):
    # UUIDs as received from the client - the router resolves these to internal ids
    # (see app.services.public_id_service) before calling into ProtocolService.
    template_id: uuid.UUID
    # Grenze: Die Nummer steht im UNIQUE-Index (tenant_id, protocol_number); ab ~2700 Byte scheitert er
    protocol_number: str | None = Field(default=None, max_length=200)
    protocol_date: date
    title: str | None = None
    event_id: uuid.UUID | None = None

    # Gleicher Bereich wie bei Terminen (1900-2999): mit dem Jahr 1 brach die Zyklusberechnung
    # (Vorjahres-Stichtag im Jahr 0) jeden Abruf der Zyklenliste mit 500 ab, mit 9999 die
    # Zyklusgrenzen (Folgejahr 10000).
    @field_validator("protocol_date")
    @classmethod
    def _protocol_date_in_range(cls, value: date) -> date:
        return check_event_date_range(value)


class ProtocolUpdate(BaseModel):
    title: str | None = None
    protocol_date: date | None = None
    event_id: uuid.UUID | None = None
    status: ProtocolStatus | None = None
    session_notes: str | None = None
    expected_session_notes: str | None = None
    track_changes_enabled: bool | None = None
    # NOT-NULL-Spalten: Weglassen ja, ausdrückliches null nein (sonst IntegrityError im Fehlerprotokoll)
    _reject_null = field_validator("protocol_date", "track_changes_enabled")(reject_null)

    @field_validator("protocol_date")
    @classmethod
    def _protocol_date_in_range(cls, value: date | None) -> date | None:
        return check_event_date_range(value)


class ProtocolListCycle(BaseModel):
    """Zyklus, in den ein Protokoll fuer die Gruppierung der Protokoll-Liste faellt - bestimmt
    ueber die CycleConfig seiner Vorlage. Ohne CycleConfig: Kalenderjahr (name = None, das
    Frontend beschriftet es dann selbst)."""

    key: str
    name: str | None = None
    cycle_year: int
    start_date: date
    end_date: date
    is_current: bool = False


class ProtocolRead(PublicIdModel):
    _fk_models: ClassVar[dict[str, type]] = {
        "tenant_id": Tenant,
        "template_id": Template,
        "event_id": Event,
        "created_by": AppUser,
        "reading_circle_id": Circle,
    }

    id: uuid.UUID
    tenant_id: uuid.UUID
    template_id: uuid.UUID
    # Lesekreis (1.15, K2): NULL = bisherige Leseregel; ändern über PUT /protocols/{id}/reading-circle
    reading_circle_id: uuid.UUID | None = None
    # 1.16 (L2/L3): Name des Lesekreises (auch eines eingefrorenen Stands, der in der Kreisliste fehlt;
    # nur für Personen, die Kreise zur Auswahl sehen) und «Stand vom» (frozen_at des Stands, sonst None).
    # Nur in GET /protocols und GET /protocols/{id} gefüllt (_build_protocol_reads).
    reading_circle_name: str | None = None
    reading_circle_frozen_at: datetime | None = None
    # Klassifizierung (1.15, K3): gewählte Stufe und Mindeststufe aus dem Inhalt (0 öffentlich,
    # 1 intern, 2 vertraulich); wirksam ist das Maximum. Ändern: PUT /protocols/{id}/classification
    classification: int = 1
    classification_min: int = 0
    template_version: int
    # Aktuelle Version der Vorlage (Migration 0214): höher als template_version heisst, die
    # Vorlage wurde seit dem Erstellen bzw. letzten Abgleich geändert (Hinweis im Editor).
    template_latest_version: int | None = None
    protocol_number: str
    title: str | None = None
    protocol_date: date
    event_id: uuid.UUID | None = None
    status: str
    version_major: int = 0
    version_minor: int = 0
    version_final_minor: int = 0
    session_notes: str | None = None
    track_changes_enabled: bool = False
    created_by: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    latest_pdf_url: str | None = None
    # Nur in der Liste (GET /api/protocols) gesetzt, siehe _build_protocol_reads.
    cycle: ProtocolListCycle | None = None
    # Nur in GET /api/protocols/{id}: Revision des Inhalts (Collaboration 1.7, Migration 0283),
    # gelesen vor allen Inhalten - der Editor vergleicht sie mit dem Live-Kanal.
    revision: int | None = None


class NextSessionAttendanceEntry(BaseModel):
    participant_id: uuid.UUID
    participant_name: str
    status: str


class NextSessionSlot(BaseModel):
    """Kommende Sitzung als reiner Termin (1.12.2, B-4): für Konten ohne «Entwürfe ansehen» nur
    Datum, Zeit und Ort aus dem Termin - kein Titel, keine Nummer, kein Status des Entwurfs."""

    date: date
    start_time: time | None = None
    end_time: time | None = None
    location: str | None = None


class NextSessionRead(BaseModel):
    protocol: ProtocolRead | None = None
    attendance_block_id: uuid.UUID | None = None
    entries: list[NextSessionAttendanceEntry] = Field(default_factory=list)
    # Nur für Konten ohne «Entwürfe ansehen» (dann ist protocol leer und entries enthält höchstens
    # die eigene An-/Abmeldung).
    slot: NextSessionSlot | None = None
    # Anwesenheit pro Termin (1.16): eigene Rückmeldung zum Termin der Sitzung («Ich komme» im Widget)
    event_id: uuid.UUID | None = None
    invited: bool = False
    my_rsvp: str | None = None
    my_rsvp_late: bool = False
    can_respond: bool = False


class ProtocolCycleInfo(BaseModel):
    cycle_config_id: uuid.UUID
    cycle_year: int
    label: str


class ProtocolCycleEventsRead(BaseModel):
    items: list[EventRead]
    total: int
    cycle: ProtocolCycleInfo | None = None


class ProtocolTemplateSyncRead(BaseModel):
    """Ergebnis von POST /protocols/{id}/sync-template (bei dry_run nur die Vorschau)."""

    applied: bool
    added_elements: list[str] = Field(default_factory=list)
    updated_elements: list[str] = Field(default_factory=list)
    removed_elements: list[str] = Field(default_factory=list)
    # Nicht mehr in der Vorlage, enthalten aber Daten - bleiben am Ende des Protokolls.
    kept_elements: list[str] = Field(default_factory=list)
    added_blocks: int = 0
    removed_blocks: int = 0
    kept_blocks: int = 0


class AttendanceExcusePayload(BaseModel):
    excused: bool = True


# Mirrors frontend/components/protocol/protocol-editor-shared.tsx's ATTENDANCE_OPTIONS.
class AttendanceStatusUpdate(BaseModel):
    status: Literal["present", "late", "excused", "absent"]


class LinkedTodoRead(BaseModel):
    """Felder einer Pendenz für den Tabellenblock (siehe services/linked_todo.py)."""

    task: str
    description: str | None = None
    participant: str | None = None
    due_date: date | None = None
    due_marker: str | None = None
    status_code: str | None = None
    origin: str = ""


class ProtocolElementBlockRead(BaseModel):
    # Built via explicit keyword construction (protocol_elements.py's _block_to_read) - not
    # from_attributes, so id/protocol_element_id/template_element_block_id/
    # element_definition_id are resolved to public UUIDs there directly. element_type_id/
    # render_type_id are lookup-table codes, deliberately kept as small numeric ids.
    id: uuid.UUID
    protocol_element_id: uuid.UUID
    template_element_block_id: uuid.UUID | None = None
    element_definition_id: uuid.UUID | None = None
    element_type_id: int
    render_type_id: int
    element_type_code: str | None = None
    render_type_code: str | None = None
    title_snapshot: str
    display_title_snapshot: str | None = None
    description_snapshot: str | None = None
    block_title_snapshot: str | None = None
    copy_from_last_protocol: bool = False
    is_editable_snapshot: bool
    allows_multiple_values_snapshot: bool
    sort_index: int
    render_order: int | None = None
    is_required_snapshot: bool
    is_visible_snapshot: bool
    export_visible_snapshot: bool
    configuration_snapshot_json: dict
    # Optimistische Sperre der Konfiguration (Migration 0149): beim PATCH als expected_config_version mitsenden.
    config_version: int = 0
    public_reference_ids: dict[str, dict[str, uuid.UUID]] = Field(default_factory=dict)
    # «Pro Pendenz»: die Pendenz des Blocks für die Zeilen «aus der Pendenz» (nur lesend, live)
    linked_todo: LinkedTodoRead | None = None
    # Gespeicherter Personenwert (UUID/Zahl) -> Name, siehe snapshot_reference_ids.participant_display_names
    participant_names: dict[str, str] = Field(default_factory=dict)
    text_content: str | None = None
    display_compiled_text: str | None = None
    display_snapshot_json: dict | None = None
    tracked_dirty: bool = False
    tracked_baseline_content: str | None = None
    # Blöcke im Editor (1.16, Migration 1320): Herkunft und ob ein Vorlagen-Block hier angepasst ist
    origin: Literal["template", "protocol"] = "template"
    config_customized: bool = False
    # 1.17: nur in der Antwort auf «Neuen Termin erstellen» - der eben angelegte Termin
    created_event: EventRead | None = None


class ProtocolElementRead(BaseModel):
    # Built via explicit keyword construction (protocol_element_service.py) - see
    # ProtocolElementBlockRead's identical note.
    id: uuid.UUID
    protocol_id: uuid.UUID
    template_element_id: uuid.UUID | None = None
    sort_index: int
    section_name_snapshot: str
    section_order_snapshot: int | None = None
    is_required_snapshot: bool
    is_visible_snapshot: bool
    export_visible_snapshot: bool
    show_when_empty: bool = False
    # Herkunft (0270): template | protocol (im Editor hinzugefügt) | session | import
    origin: str = "template"
    # Titel laut Vorlage, wenn im Protokoll umbenannt (sonst null)
    template_title: str | None = None
    visibility_customized: bool = False
    blocks: list[ProtocolElementBlockRead] = Field(default_factory=list)


class ProtocolElementCreate(BaseModel):
    """Traktandum nur in diesem Protokoll hinzufügen (Editor 1a). Länge/Leere prüft der Service
    nach dem Trimmen (422); die Grenze hier fängt nur übergrosse Eingaben ab."""
    title: str = Field(max_length=1000)
    after_element_id: uuid.UUID | None = None


class ProtocolElementOrderUpdate(BaseModel):
    """Vollständige neue Reihenfolge plus die Reihenfolge, von der der Client ausging (409 bei Abweichung)."""
    element_ids: list[uuid.UUID] = Field(min_length=1, max_length=1000)
    expected_element_ids: list[uuid.UUID] = Field(max_length=1000)


class ProtocolElementOrderEntry(BaseModel):
    id: uuid.UUID
    sort_index: int


class ProtocolElementOrderRead(BaseModel):
    element_ids: list[uuid.UUID]
    elements: list[ProtocolElementOrderEntry]


class EventLinkField(BaseModel):
    """Ein Feld eines verknüpften Termins (Auswahl, Reihenfolge, eigene Beschriftung)."""
    model_config = ConfigDict(extra="forbid")

    field: str = Field(max_length=40)
    label: str = Field(default="", max_length=200)
    enabled: bool = True


NEW_EVENT_TITLE_MAX_LENGTH = 500
NEW_EVENT_LOCATION_MAX_LENGTH = 500


class ProtocolBlockNewEvent(BaseModel):
    """Neuer Termin aus dem Protokoll-Editor (1.17, «Termin verknüpfen › Neuen Termin erstellen»):
    nur die Felder des Kurzformulars. Anwesenheit, Einladungskreis und Abmeldefrist folgen wie im
    Kalender der Tag-Vorgabe. ``classification`` None = Vorgabe (Stufe des Protokolls, höchstens die
    eigene Clearance); Grenzen prüft die Route."""
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=NEW_EVENT_TITLE_MAX_LENGTH)
    event_date: date
    tag: str | None = Field(default=None, max_length=EVENT_TAG_MAX_LENGTH)
    start_time: time | None = None
    end_time: time | None = None
    location: str | None = Field(default=None, max_length=NEW_EVENT_LOCATION_MAX_LENGTH)
    classification: int | None = Field(default=None, ge=0, le=3)

    @field_validator("title", "tag", "location")
    @classmethod
    def _clean_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return reject_nul_characters(value).strip()

    @field_validator("title")
    @classmethod
    def _title_required(cls, value: str) -> str:
        if not value:
            raise ValueError("title must not be blank")
        return value

    @field_validator("tag", "location")
    @classmethod
    def _empty_is_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("tag")
    @classmethod
    def _tag_length(cls, value: str | None) -> str | None:
        return check_event_tag_length(value)

    @field_validator("event_date")
    @classmethod
    def _date_in_range(cls, value: date) -> date:
        return check_event_date_range(value)


class ProtocolElementBlockCreate(BaseModel):
    """Block nur in diesem Protokoll anlegen (1.16). Erlaubte Typen prüft der Service (422).
    «Termin verknüpfen» (event_link) braucht event_id oder (1.17) new_event, «Liste anzeigen»
    (list) list_id."""
    model_config = ConfigDict(extra="forbid")

    element_type: str = Field(max_length=40)
    title: str | None = Field(default=None, max_length=1000)
    after_block_id: uuid.UUID | None = None
    event_id: uuid.UUID | None = None
    # 1.17: Termin im selben Schritt anlegen und verknüpfen (atomar, kein verwaister Termin)
    new_event: ProtocolBlockNewEvent | None = None
    event_fields: list[EventLinkField] | None = Field(default=None, max_length=40)
    editable: bool = True
    list_id: uuid.UUID | None = None
    # «Personen anzeigen» (1.17, P4): Einstellungen wie im PATCH settings (people_block_service.clean_settings)
    people: dict | None = None


class ProtocolElementBlockOrderUpdate(BaseModel):
    """Vollständige neue Reihenfolge der Blöcke eines Traktandums plus die erwartete (409 bei Abweichung)."""
    block_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    expected_block_ids: list[uuid.UUID] = Field(max_length=500)


class ProtocolElementBlockOrderRead(BaseModel):
    block_ids: list[uuid.UUID]


class ProtocolElementBlockSettingsUpdate(BaseModel):
    """Einstellungen eines Blocks im Editor (Whitelist; welche je Typ gelten, prüft der Service).
    Ungesetzte Felder bleiben unverändert."""
    model_config = ConfigDict(extra="forbid")

    block_title: str | None = Field(default=None, max_length=1000)
    export_visible: bool | None = None
    title_as_subtitle: bool | None = None
    todo_due_tag_filter: str | None = Field(default=None, max_length=500)
    event_filter: dict | None = None
    event_display: dict[str, bool] | None = None
    # Pendenzen (Teil 2): Standard-Person neuer Pendenzen; leerer Text = niemand
    todo_default_participant_id: uuid.UUID | Literal[""] | None = None
    # Termin verknüpfen (Teil 2): Termin wechseln, Felder, im Protokoll bearbeitbar
    event_id: uuid.UUID | None = None
    event_fields: list[EventLinkField] | None = Field(default=None, max_length=40)
    editable: bool | None = None
    # Liste anzeigen (Teil 2): Liste wechseln und Anzeige
    list_id: uuid.UUID | None = None
    list_display: dict | None = None
    # Personen anzeigen (1.17, P4): source, circle_id, list_id, entry_id, columns, display, group_list_id,
    # show_vacant, sort
    people: dict | None = None
    expected_config_version: int | None = None


class TemplateChangeOrderEntry(BaseModel):
    element_id: uuid.UUID
    template_element_id: uuid.UUID
    title: str


class TemplateChangeRead(BaseModel):
    """Eine Traktanden-Abweichung gegenüber der Vorlage; welche Felder gesetzt sind, hängt von kind ab."""
    key: str
    kind: Literal["added", "renamed", "visibility", "order", "block_added", "block_config"]
    element_id: uuid.UUID | None = None
    # Blöcke (1.16): block_added / block_config
    block_id: uuid.UUID | None = None
    block_type: str | None = None
    block_title: str | None = None
    changed_fields: list[str] | None = None
    template_element_id: uuid.UUID | None = None
    title: str | None = None
    after_template_element_id: uuid.UUID | None = None
    after_title: str | None = None
    old_title: str | None = None
    new_title: str | None = None
    old_visible: bool | None = None
    new_visible: bool | None = None
    old_order: list[TemplateChangeOrderEntry] | None = None
    new_order: list[TemplateChangeOrderEntry] | None = None


class ProtocolTemplateChangesRead(BaseModel):
    template_id: uuid.UUID
    template_name: str
    template_version: int
    can_apply: bool
    changes: list[TemplateChangeRead]


class ProtocolTemplateChangesApply(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=200)
    expected_template_version: int | None = None

    @field_validator("keys")
    @classmethod
    def _short_keys(cls, value: list[str]) -> list[str]:
        if any(len(key) > 100 for key in value):
            raise ValueError("key too long")
        return value


class ProtocolTemplateChangesApplyRead(BaseModel):
    applied: list[str]
    template_version: int
    changes: list[TemplateChangeRead]


class ProtocolElementUpdate(BaseModel):
    sort_index: PgSortIndex | None = None
    section_name_snapshot: str | None = None
    section_order_snapshot: PgInteger | None = None
    is_required_snapshot: bool | None = None
    is_visible_snapshot: bool | None = None
    export_visible_snapshot: bool | None = None
    # NOT-NULL-Spalten: Weglassen ja, ausdrückliches null nein (sonst 400 plus Fehlerprotokoll bzw. stilles Ignorieren)
    _reject_null = field_validator(
        "sort_index", "section_name_snapshot", "is_required_snapshot", "is_visible_snapshot", "export_visible_snapshot",
    )(reject_null)
    # Collaboration 1.7: Titel, von dem der Client beim Umbenennen ausging ({"section_name_snapshot": …},
    # der gespeicherte oder der angezeigte Titel). Abweichung -> 409 version_conflict.
    expected: dict[str, Any] | None = Field(default=None, max_length=10)


class ProtocolBlockChangeRead(BaseModel):
    """Letzte Änderung eines Blocks («zuletzt geändert von X um HH:MM», Collaboration 1.7)."""

    block_id: uuid.UUID
    element_id: uuid.UUID | None = None
    kind: str
    changed_at: datetime
    # None: Konto gelöscht oder Änderung ohne Person (Hintergrundjob)
    changed_by: str | None = None
    revision: int


class MatrixCellChange(BaseModel):
    """Eine Matrixzelle (Spalte × Zeile) setzen; ``value`` ersetzt den ganzen Zellinhalt."""

    column_id: str = Field(min_length=1, max_length=80)
    row_id: str = Field(min_length=1, max_length=80)
    value: dict[str, Any]
    # Zellinhalt, von dem der Client ausging (None: ohne Prüfung). Weicht der Server ab und ist
    # nicht schon gleich ``value`` -> 409 version_conflict.
    expected: dict[str, Any] | None = None


class MatrixCellsUpdate(BaseModel):
    """Collaboration-Audit F-05: Zellen statt des ganzen Blocks speichern. Der Server führt sie unter
    Zeilensperre in den aktuellen Stand ein; geprüft werden nur die Sperren genau dieser Zellen."""

    cells: list[MatrixCellChange] = Field(min_length=1, max_length=50)


class ProtocolElementBlockUpdate(BaseModel):
    block_title_snapshot: str | None = None
    description_snapshot: str | None = None
    sort_index: PgSortIndex | None = None
    render_order: PgInteger | None = None
    is_required_snapshot: bool | None = None
    is_visible_snapshot: bool | None = None
    export_visible_snapshot: bool | None = None
    configuration_snapshot_json: dict | None = None
    _reject_null = field_validator(
        "sort_index", "is_required_snapshot", "is_visible_snapshot", "export_visible_snapshot", "configuration_snapshot_json",
    )(reject_null)
    # Stand, von dem der Client ausging (ProtocolElementBlockRead.config_version). Weicht er ab,
    # antwortet die API 409 config_conflict mit dem aktuellen Stand. Fehlt er (ältere Clients),
    # wird wie bisher ohne Prüfung geschrieben.
    expected_config_version: int | None = None


class ProtocolElementBlockFromEventCreate(BaseModel):
    event_id: uuid.UUID


class QuickTodoCreate(BaseModel):
    task: str
    tag: TodoTag = "Sitzungsnotizen"

    _require_task_text = field_validator("task")(require_task_text)


class ProtocolTextUpdate(BaseModel):
    content: str
    # Optimistic concurrency: clients send the last server value they edited from. Omitted
    # for backwards compatibility with older clients and internal callers.
    expected_content: str | None = None


class ProtocolTextRead(BaseModel):
    protocol_element_block_id: uuid.UUID
    content: str
    status: str
    tracked_dirty: bool = False
    tracked_baseline_content: str | None = None


# todo_status.id ist SMALLINT: grössere Werte scheiterten erst in PostgreSQL («smallint out of
# range», 400 plus Fehlerprotokoll) statt als ungültige Eingabe.
TodoStatusId = Annotated[int, Field(ge=1, le=32767)]


class ProtocolTodoCreate(BaseModel):
    task: str
    assigned_user_id: uuid.UUID | None = None
    assigned_participant_id: uuid.UUID | None = None
    # Sammelpendenz (1.14): mit completion_mode «individual» entsteht je Person eine eigene Pendenz
    # unter einer Eltern-Pendenz (todo_collective_service); «shared» = eine Pendenz für alle.
    assigned_participant_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)
    completion_mode: Literal["shared", "individual"] = "shared"
    todo_status_id: TodoStatusId = 1
    due_date: date | None = None
    due_event_id: uuid.UUID | None = None
    due_marker: str | None = None
    reference_link: str | None = None
    tags: TodoTags = []
    # Veraltet und ignoriert (Audit MAIN-SEC-010): der Ersteller kommt serverseitig vom
    # angemeldeten Benutzer. Feld bleibt, damit ältere Clients ({"created_by": null}) gültig bleiben.
    created_by: uuid.UUID | None = None

    _validate_reference_link = field_validator("reference_link")(_validate_reference_link)
    _require_task_text = field_validator("task")(require_task_text)


class ProtocolTodoUpdate(BaseModel):
    assigned_participant_ids: list[uuid.UUID] | None = None
    task: str | None = None
    assigned_user_id: uuid.UUID | None = None
    assigned_participant_id: uuid.UUID | None = None
    todo_status_id: TodoStatusId | None = None
    due_date: date | None = None
    due_event_id: uuid.UUID | None = None
    due_marker: str | None = None
    completed_at: datetime | None = None
    reference_link: str | None = None
    tags: TodoTagsUpdate | None = None
    closed_in_protocol_id: uuid.UUID | None = None
    # Collaboration 1.7: Werte, von denen der Client bei den geänderten Feldern ausging (Darstellung
    # wie ProtocolTodoRead). Abweichung desselben Felds -> 409 version_conflict (field_conflicts.py).
    expected: dict[str, Any] | None = Field(default=None, max_length=40)

    _validate_reference_link = field_validator("reference_link")(_validate_reference_link)
    # Teil-Update: task und tags dürfen fehlen, aber nicht null sein. task=null scheiterte am
    # NOT NULL (400 plus Fehlerprotokoll), tags=null wurde als JSON-null gespeichert und jede
    # Antwort mit dieser Pendenz brach danach ab (ProtocolTodoRead.tags ist eine Liste).
    _reject_null = field_validator("task", "tags")(reject_null)
    _require_task_text = field_validator("task")(require_task_text)


class TodoCollectiveMember(BaseModel):
    """Eine Person einer Sammelpendenz (Kind-Pendenz) - nur an der Eltern-Pendenz, die nur sieht, wer
    mehr als das eigene Kind sehen darf (todo_visibility)."""

    todo_id: uuid.UUID
    participant_id: uuid.UUID | None = None
    name: str | None = None
    todo_status_code: str | None = None
    completed_at: datetime | None = None
    # Frist der Person (bei einer Abgabe die ihres Abgabefelds, 1.15)
    due: date | None = None
    # 1.15 Paket B (Termin-/Listen-Abgaben): Anlass des Abgabefelds - Termin bzw. Listeneintrag und Termindatum
    occasion_title: str | None = None
    occasion_date: date | None = None
    # Von Hand eingesammelte Abgabe mit mehreren Elementen: Bezeichnung des Abgabefelds («Text», «Foto»);
    # None bei einem Element oder wenn sie nur der Personenname ist
    element_label: str | None = None
    # Zeitfenster des Abgabefelds noch nicht offen: «öffnet am» (sonst None)
    opens_on: date | None = None
    # Laufende Busse der Person. None = Bussen-Schalter aus bzw. Modul nicht gebucht (keine Bussen-Spur);
    # der Betrag nur mit Kassen-/Berichtsrecht (finances.read, reports.personal), sonst None
    fine_running: bool | None = None
    fine_running_amount: FinanceDecimal | None = None
    # 1.16 T1: eigene Frist der Person (statt der gemeinsamen); zuletzt von Hand erinnert (wann, von wem)
    due_is_own: bool = False
    last_reminded_at: datetime | None = None
    last_reminded_by: str | None = None


class ProtocolTodoRead(BaseModel):
    # Built via explicit keyword construction in ProtocolTodoService (joined query rows,
    # not a plain ORM object) - see _common_fields, which resolves every FK field below.
    id: uuid.UUID
    protocol_element_block_id: uuid.UUID | None = None
    sort_index: int
    task: str
    assigned_user_id: uuid.UUID | None = None
    assigned_participant_id: uuid.UUID | None = None
    assigned_participant_name: str | None = None
    # Alle Verantwortlichen (z. B. mehrere Personen eines Ämtlis). Leer bei Todos mit nur
    # assigned_participant_id.
    assigned_participant_ids: list[uuid.UUID] = []
    todo_status_id: int
    todo_status_code: str | None = None
    due_date: date | None = None
    due_event_id: uuid.UUID | None = None
    due_event_title: str | None = None
    due_event_date: date | None = None
    due_marker: str | None = None
    resolved_due_date: date | None = None
    resolved_due_label: str | None = None
    completed_at: datetime | None = None
    reference_link: str | None = None
    tags: list[str] = []
    created_by: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    closed_in_protocol_id: uuid.UUID | None = None
    tracked_change: str | None = None
    tracked_change_before_json: dict | None = None
    pending_delete: bool = False
    # Herkunft aus einem Aufgabenpaket (siehe task_package_service)
    task_package_id: uuid.UUID | None = None
    task_package_name: str | None = None
    cycle_year: int | None = None
    overridden_fields: list[str] = []
    # Abgabe, die die Pendenz führt (Abgabebox, auch «Als Abgabe einsammeln» im Protokoll)
    submission_assignment_id: uuid.UUID | None = None
    # Sammelpendenz (Migration 0960): «individual» = Eltern-Pendenz, parent_id = Kind-Pendenz.
    # collective_total/collective_done: Zahl der Personen bzw. der erledigten (Eltern: ihre Kinder,
    # Kind: die Geschwister samt sich selbst); collective_members nur an der Eltern-Pendenz.
    completion_mode: str = "shared"
    parent_id: uuid.UUID | None = None
    collective_total: int | None = None
    collective_done: int | None = None
    collective_members: list[TodoCollectiveMember] | None = None
    # Nur an der Eltern-Pendenz (1.15): früheste Frist der offenen Personen, Zahl der offenen mit
    # verpasster Frist und ob die Personen Abgabefelder mit eigener Frist haben
    collective_next_due: date | None = None
    collective_overdue: int | None = None
    collective_with_submission: bool | None = None

    _validate_reference_link_read = field_validator("reference_link")(_validate_reference_link)


class TodoSubmissionCreated(BaseModel):
    """Antwort von POST /protocol-todos/{id}/create-submission («Als Abgabe einsammeln»)."""

    assignment_id: uuid.UUID
    title: str
    public_slug: str
    # Öffentliche Abgabebox-URL des Elements (None, falls die Abgabe über keinen Link erreichbar ist)
    element_url: str | None = None
    todo: "TodoListItem"


class TodoSubmissionFile(BaseModel):
    """Über die Abgabe eingereichte Datei (Dateiliste «Pendenz bearbeiten», Zustand «eingereicht»)."""

    id: uuid.UUID
    original_name: str
    mime_type: str | None = None
    file_size_bytes: int | None = None
    content_url: str
    scan_status: str = "clean"


class TodoSubmissionStatus(BaseModel):
    """GET /protocol-todos/{id}/submission: laufende Abgabe einer Pendenz für den Abschnitt
    «Dateien» (Statuskarte bzw. eingereichte Dateien). Nur mit submissions.read in Reichweite,
    weil element_url den Link-Token der Abgabebox enthält."""

    assignment_id: uuid.UUID
    title: str
    created_at: datetime
    # Zustand des Elements der Pendenz: open (noch nichts), submitted (Dateien da), closed
    element_status: str
    submitted_at: datetime | None = None
    # Öffentliche Abgabebox-URL des Elements (ohne Login nutzbar); None ohne erreichbaren Link
    element_url: str | None = None
    files: list[TodoSubmissionFile] = []
    # «Beenden» möglich: Einzelabgabe mit nur diesem Element, noch nichts eingereicht, Recht dazu
    can_stop: bool = False
    # «internal» = nur aus der Pendenz, «link» = auch über den Link (1.14, Migration 0980)
    access_mode: str = "link"
    window_start: date | None = None
    window_end: date | None = None
    # Element nimmt gerade Dateien an (offen, im Zeitfenster)
    upload_open: bool = False
    # Die anfragende Person darf hier hochladen (verantwortlich oder submissions.manage); setzt die Route
    can_upload: bool = False
    allowed_file_types: list[str] = []
    max_file_size_mb: int | None = None
    # Noch erlaubte Dateien im Abgabefeld (None = unbegrenzt)
    remaining_files: int | None = None
    # Nur an einer Sammelpendenz: Abgabefelder nach Zustand
    collective: "TodoSubmissionCollective | None" = None


class TodoSubmissionCollective(BaseModel):
    """Abgabefelder einer eingesammelten Sammelpendenz («Abgabe läuft · 8 Abgabefelder, 5 offen»)."""

    total: int = 0
    open: int = 0
    submitted: int = 0
    closed: int = 0


class TodoSubmissionCreate(BaseModel):
    """Body von POST /protocol-todos/{id}/create-submission (optional): Standard «nur intern» (P6)."""

    model_config = ConfigDict(extra="forbid")

    access_mode: Literal["internal", "link"] = "internal"
    allowed_file_types: list[Annotated[str, StringConstraints(max_length=20)]] | None = Field(default=None, max_length=50)
    max_files_per_element: int | None = Field(default=None, ge=1, le=999)


class TodoSubmissionUploadResult(BaseModel):
    """Antwort von POST /protocol-todos/{id}/submission-upload (1.14, B1)."""

    status: TodoSubmissionStatus
    errors: list[str] = []


class TodoLinkedEvent(BaseModel):
    """Termin dieser Pendenz für den Gruppenkopf der Pendenzenliste (1.18, services/todo_event_link.py).
    ``id`` gruppiert; Titel und Datum nur, wenn die Person den Termin sehen darf (``visible``), sonst
    ein neutraler Kopf. ``via``: heute «due_event» (Frist = Termin), ab 1.19 die Verknüpfung."""

    id: uuid.UUID
    visible: bool
    title: str | None = None
    event_date: date | None = None
    via: str = "due_event"


class TodoListItem(ProtocolTodoRead):
    protocol_id: uuid.UUID | None = None
    protocol_number: str | None = None
    protocol_date: date | None = None
    protocol_title: str | None = None
    protocol_status: str | None = None
    block_title: str | None = None
    element_ref: str | None = None
    # Pendenzen-Übersicht v2: Namen zu assigned_participant_ids (gleiche Reihenfolge), Titel der
    # nächsten Sitzung bei Fälligkeit «nächste Sitzung» und Titel der Abgabe, die die Pendenz schliesst
    assigned_participant_names: list[str] = []
    due_session_title: str | None = None
    submission_title: str | None = None
    # 1.18: Termin dieser Pendenz (Gruppierung wie Sammelpendenzen); nur in Listen mit Sicht der Person
    linked_event: TodoLinkedEvent | None = None
    # 1.20: aus einem früheren Termin übernommen (Anzeige «übernommen aus …», services/todo_event_link.py)
    taken_over_from: TodoLinkedEvent | None = None


class TodoDetailFile(BaseModel):
    id: uuid.UUID
    original_name: str
    mime_type: str | None = None
    file_size_bytes: int | None = None
    content_url: str


class TodoDetails(BaseModel):
    """Notizen und verknüpfte Dateien eines Todos - nur für das Todo-Popup, darum bewusst nicht
    Teil von ProtocolTodoRead (Übersicht, Momentaufnahmen, Exporte)."""

    notes: str = ""
    files: list[TodoDetailFile] = []
    # Kind einer Sammelpendenz: Aufgabe, Notizen und Dateien der Eltern-Pendenz («für alle»)
    collective_task: str | None = None
    collective_notes: str | None = None
    collective_files: list[TodoDetailFile] = []


class TodoCollectiveCreate(BaseModel):
    """POST /protocol-todos/{id}/collective: gemeinsame Pendenz in eine Sammelpendenz umwandeln.
    Ohne participant_ids werden die heutigen Verantwortlichen übernommen."""

    participant_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)


class TodoCollectiveMemberAdd(BaseModel):
    """POST /protocol-todos/{id}/collective/members: Person zu einer Sammelpendenz hinzufügen."""

    participant_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class TodoOwnDueUpdate(BaseModel):
    """PUT /protocol-todos/{id}/own-due (1.16 T1): eigene Frist einer Person der Sammelpendenz.
    Nur ein Datum; ``null`` setzt die Person zurück auf die gemeinsame Frist."""

    model_config = ConfigDict(extra="forbid")

    due_date: date | None = None


class TodoReminderResult(BaseModel):
    """POST /protocol-todos/{id}/remind (1.16 T1): wie viele Personen erinnert wurden, wie viele in
    den letzten 24 h schon erinnert waren (``too_soon``, ab ``retry_at`` wieder möglich) und wie viele
    die Tagesgrenze der Organisation nicht mehr zuliess (``limited``)."""

    reminded: int
    too_soon: int = 0
    limited: int = 0
    retry_at: datetime | None = None
    todo: "TodoListItem | None" = None


class TodoReminderRequest(BaseModel):
    """POST /protocol-todos/{id}/remind (1.18): optional nur diese Personen erinnern (Auswahl im
    Popover «Erinnerung senden»). Ohne Angabe wie bisher alle Offenen bzw. Verantwortlichen."""

    model_config = ConfigDict(extra="forbid")

    participant_ids: list[uuid.UUID] | None = Field(default=None, max_length=200)


class TodoReminderRecipient(BaseModel):
    """Eine Person im Popover «Erinnerung senden»: Kanäle nach ihren Benachrichtigungs-Einstellungen
    (``email``/``app``, leer = sie bekäme nichts), zuletzt erinnert, und ab wann wieder möglich."""

    participant_id: uuid.UUID
    name: str
    is_self: bool = False
    channels: list[str] = []
    last_reminded_at: datetime | None = None
    available: bool = False
    retry_at: datetime | None = None


class TodoReminderStatus(BaseModel):
    """GET /protocol-todos/{id}/reminder (1.18): Stand für den Bereich «Erinnern» im Pendenz-Popup."""

    released: bool = True
    recipients: list[TodoReminderRecipient] = []
    # Letzte manuelle Erinnerung zu dieser Pendenz (bzw. ihren Personen): wann, von wem, an wen
    last_reminded_at: datetime | None = None
    last_reminded_by: str | None = None
    last_reminded_by_self: bool = False
    last_reminded_names: list[str] = []


class TodoDetailsUpdate(BaseModel):
    notes: str | None = Field(default=None, max_length=100_000)
    file_ids: list[uuid.UUID] | None = Field(default=None, max_length=200)


IMAGE_CAPTION_MAX_LENGTH = 500


class ProtocolImageCaptionUpdate(BaseModel):
    """Bildunterschrift nachträglich ändern (Editor 1a). Getrimmt, leer = keine Unterschrift."""
    caption: str | None = Field(default=None, max_length=IMAGE_CAPTION_MAX_LENGTH * 4)

    @field_validator("caption")
    @classmethod
    def _clean_caption(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if len(value) > IMAGE_CAPTION_MAX_LENGTH:
            raise ValueError(f"Die Bildunterschrift darf höchstens {IMAGE_CAPTION_MAX_LENGTH} Zeichen lang sein")
        return value or None


class ProtocolImageRead(BaseModel):
    # Built via explicit keyword construction in FileService (joins ProtocolImage with its
    # StoredFile) - id/protocol_element_block_id/stored_file_id are set from the respective
    # rows' public_id there directly.
    id: uuid.UUID
    protocol_element_block_id: uuid.UUID
    stored_file_id: uuid.UUID
    sort_index: int
    title: str | None = None
    caption: str | None = None
    original_name: str
    mime_type: str | None = None
    file_size_bytes: int | None = None
    content_url: str
    duplicate_warning: str | None = None


class ProtocolExportRead(BaseModel):
    # None for a "global" export (todos/list/events spanning the whole tenant, not tied
    # to one protocol) - was the sentinel protocol_id=0 before the public_id migration.
    protocol_id: uuid.UUID | None = None
    export_format: str
    generated_file_id: uuid.UUID | None = None
    content_url: str | None = None
    storage_path: str | None = None
    created_at: datetime | None = None
    status: str
    version_major: int | None = None
    version_minor: int | None = None


class MarkdownExportRead(BaseModel):
    content: str


TodoSubmissionCreated.model_rebuild()
TodoSubmissionStatus.model_rebuild()


class ProtocolRevertRequest(BaseModel):
    """Body von POST /protocols/{id}/revert-status (1.13). Beim Wiedereröffnen eines abgeschlossenen
    (eingefrorenen) Protokolls Pflicht: Begründung für das Audit (Recht history.edit)."""

    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None
