"""Katalog der Fachkomponenten (``data_block``-Knoten des Document Studio): jede Komponente mit
Gruppe, Parametern (Pydantic), Zugriffsrecht und Provider.

``GET /api/document-studio/catalog`` liefert daraus Gruppen und JSON-Schemata, damit der
Designer die Parameterformulare generieren kann. Referenzfelder tragen ``x-source`` (z. B.
``participants``), damit das Frontend die passende Auswahl lädt. Strukturelemente (Überschrift,
Text, Abstand, Tabelle, QR-Code …) sind keine Katalogeinträge, sondern Layoutknoten (layout.py).

Neue Fachkomponente (siehe docs-site/docs/technik/document-studio.md):
1. Modell in model.py (Block-Union), 2. Parameter + Eintrag hier, 3. Provider in providers/,
4. Basis-Komponente in typst/base/blocks.typ, 5. Beispieldaten in samples.py, 6. Texte
``blockType.<typ>`` und ``empty.<typ>`` in frontend/messages/<locale>/documentPdf.json,
Parameter-Labels in documentStudio.json. ``scripts/check-document-catalog.py`` prüft das.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.documents.model import BLOCK_MODELS

BlockGroup = Literal["protocol", "people", "tasks", "events", "lists", "finance", "statistics", "forms"]
Access = Literal["reader", "writer", "finance", "accounting"]


def _source(name: str) -> dict:
    return {"x-source": name}


class BlockSpec(BaseModel):
    """Ein Block in einem Rezept bzw. einer Render-Anfrage (noch ohne Daten)."""

    model_config = ConfigDict(extra="forbid")

    type: str
    title: str | None = Field(None, max_length=300)
    hide_if_empty: bool = True
    level: int = Field(1, ge=1, le=4)
    params: dict[str, Any] = Field(default_factory=dict)


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoParams(_Params):
    pass


# ── Struktur ────────────────────────────────────────────────────────────────










# ── Protokoll ───────────────────────────────────────────────────────────────


class ProtocolRefParams(_Params):
    """Leer = Protokoll des Kontexts (beim Protokoll-Export)."""

    protocol_id: uuid.UUID | None = Field(None, json_schema_extra=_source("protocols"))


class ProtocolElementParams(ProtocolRefParams):
    """Leeres ``element_id`` = alle exportsichtbaren Elemente. ``titles_only`` ergibt eine
    Traktandenliste (nur die Abschnittstitel) statt der Inhalte. ``content`` filtert die Blöcke
    der Elemente: ``text`` (nur Texte, Listen, Formulare - Kurz-/Beschlussprotokoll),
    ``text_and_todos`` (zusätzlich Aufgaben). ``invitation_only``: nur Traktanden, die laut
    Protokollvorlage in Einladung und Traktandenliste erscheinen."""

    element_id: uuid.UUID | None = Field(None, json_schema_extra=_source("protocol_elements"))
    include_session_todos: bool = True
    titles_only: bool = False
    invitation_only: bool = False
    content: Literal["all", "text", "text_and_todos"] = "all"
    include_images: bool = True


class SessionDateParams(ProtocolRefParams):
    session_date: date | None = None
    label: str | None = Field(None, max_length=120)


class FormRowParam(_Params):
    label: str = Field("", max_length=200)
    value: str = Field("", max_length=2000)


class FormParams(_Params):
    label_heading: str | None = Field(None, max_length=120)
    value_heading: str | None = Field(None, max_length=120)
    rows: list[FormRowParam] = Field(default_factory=list, max_length=100)




class ProtocolBlockRefParams(_Params):
    protocol_block_id: uuid.UUID | None = Field(None, json_schema_extra=_source("protocol_blocks"))


class EntryExitParams(_Params):
    """Ein-/Austritte aus den Mitgliederdaten (Eintritts-/Austrittsdatum) im Zeitraum."""

    date_from: date | None = None
    date_to: date | None = None


class ImageParams(_Params):
    file_id: uuid.UUID | None = Field(None, json_schema_extra=_source("images"))
    caption: str | None = Field(None, max_length=300)


class ImageGalleryParams(ProtocolRefParams):
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=60, json_schema_extra=_source("images"))
    columns: int = Field(2, ge=1, le=3)


# ── Personen ────────────────────────────────────────────────────────────────


RelativePeriod = Literal["", "current_year", "last_year", "last_12_months", "current_month", "last_month"]


class PeriodParams(_Params):
    """Zeitraum: relativ zu heute (``relative``), Zyklus relativ zu heute (wie in der
    Statistik) oder feste Daten - in dieser Priorität."""

    relative: RelativePeriod = ""
    cycle_config_id: uuid.UUID | None = Field(None, json_schema_extra=_source("cycles"))
    cycle_offset: int = Field(0, ge=-3, le=0)
    date_from: date | None = None
    date_to: date | None = None


class AttendanceMatrixParams(PeriodParams):
    template_id: uuid.UUID | None = Field(None, json_schema_extra=_source("templates"))
    show_rates: bool = True


# Übername (nickname) ist für alle sichtbar; phone_mobile/address_block/street/zip/town/birthdate
# tragen die Marke «contact_details» (nur mit participants.contact_details + MFA, 1.18 P9).
MemberColumn = Literal[
    "nickname", "email", "role", "joined_at", "left_at", "status",
    "phone_mobile", "address_block", "street", "zip", "town", "birthdate",
]


class MemberListParams(_Params):
    active_only: bool = True
    columns: list[MemberColumn] = Field(default_factory=lambda: ["email", "joined_at"])
    template_id: uuid.UUID | None = Field(None, json_schema_extra=_source("templates"))


class MemberDirectoryParams(_Params):
    """Verzeichnis nach Funktion (1.18, P9): je Eintrag einer Profil-Liste (Standard: Funktions-Liste)
    die am Stichtag zugewiesenen Mitglieder. Nur sichtbare Listen (P5); eine vertrauliche Liste macht
    den Export «vertraulich»."""

    # Profil-Liste; leer = Funktions-Liste der Organisation
    list_id: uuid.UUID | None = Field(None, json_schema_extra=_source("lists"))
    at: date | None = None
    active_only: bool = True
    columns: list[MemberColumn] = Field(default_factory=list)


class SignatureFieldParam(_Params):
    label: str | None = Field(None, max_length=120)
    name: str | None = Field(None, max_length=120)


class SignatureFieldsParams(_Params):
    fields: list[SignatureFieldParam] = Field(default_factory=lambda: [SignatureFieldParam(), SignatureFieldParam()], max_length=12)
    with_place_date: bool = True


class AttendanceSheetParams(_Params):
    source: Literal["active_members", "template", "protocol"] = "active_members"
    template_id: uuid.UUID | None = Field(None, json_schema_extra=_source("templates"))
    protocol_id: uuid.UUID | None = Field(None, json_schema_extra=_source("protocols"))
    columns: list[str] = Field(default_factory=list, max_length=6)
    blank_rows: int = Field(3, ge=0, le=50)


# ── Aufgaben ────────────────────────────────────────────────────────────────

TodoColumn = Literal["status", "assignee", "due", "protocol", "tags"]


class TodoTableParams(_Params):
    # open = offen und in Arbeit; in_progress nur die in Arbeit
    status: Literal["all", "open", "in_progress", "done"] = "open"
    participant_id: uuid.UUID | None = Field(None, json_schema_extra=_source("participants"))
    tag: str | None = Field(None, max_length=120)
    due_until: date | None = None
    # Mit due_until: Pendenzen ohne Fälligkeit trotzdem aufnehmen (bisheriges Verhalten)
    include_undated: bool = True
    # Nur offene Pendenzen, deren Fälligkeit vor heute liegt
    overdue_only: bool = False
    protocol_id: uuid.UUID | None = Field(None, json_schema_extra=_source("protocols"))
    group_by: Literal["none", "person", "status", "tag"] = "none"
    columns: list[TodoColumn] = Field(default_factory=lambda: ["status", "assignee", "due", "protocol"])
    # Spalte «Busse», sobald eine der Pendenzen eine Busse trägt (Modul Pendenzen-Bussen)
    show_fines: bool = True
    # Im Export-Dialog von Hand abgewählte Pendenzen (öffentliche IDs); nur Seitenkontext
    exclude_ids: list[uuid.UUID] = Field(default_factory=list, max_length=2000, json_schema_extra={"x-widget": "hidden"})


# ── Termine ─────────────────────────────────────────────────────────────────

EventColumn = Literal[
    "date", "tag", "title", "description", "participant_count", "spezial_count1", "spezial_count2", "spezial_count3", "location",
    "organizers", "cancelled",
]


EventCategoryCode = Literal["camp", "group_session", "leader_event", "other"]
EventTag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class EventExportCycle(BaseModel):
    """Eine Zyklusperiode (Zyklus-Konfiguration des Mandanten, Startjahr der Periode)."""

    model_config = ConfigDict(extra="forbid")

    config_id: uuid.UUID
    year: int = Field(ge=1900, le=2200)


class EventExportFilter(BaseModel):
    """Filter des Export-Dialogs für Termine (Seitenkontext ``export_filter``, 1.11).

    Ersetzt die Terminauswahl der Vorlage vollständig: was der Dialog als «N Termine» zählt,
    steht im PDF, in CSV/Excel und im Kalender. Gegenstück im Browser:
    frontend/lib/documents/event-export-filter.ts (gleiche Regeln, Abgleich per Test)."""

    model_config = ConfigDict(extra="forbid")

    # all | upcoming (endet heute oder später) | past (endete vor heute) | custom (überschneidet von–bis)
    range: Literal["all", "upcoming", "past", "custom"] = "all"
    date_from: date | None = None
    date_to: date | None = None
    # Termin gehört zu einer der Perioden (zeitlich überlappend oder ausdrücklich zugeordnet)
    cycles: list[EventExportCycle] = Field(default_factory=list, max_length=20)
    # Tag (ganzer Tag-Text oder einer der kommagetrennten Tags, Gross/klein egal); «ohne Tag» extra
    tags: list[EventTag] = Field(default_factory=list, max_length=50)
    untagged: bool = False
    # Kategorien ausser «Ferien & Feiertage»; leer = alle
    categories: list[EventCategoryCode] = Field(default_factory=list, max_length=4)
    holidays: Literal["exclude", "include", "only"] = "exclude"
    include_cancelled: bool = True
    # Suche wie auf der Terminseite (Titel, Tag, Beschreibung, Ort)
    query: str = Field("", max_length=200)
    # Im Dialog von Hand abgewählte Termine (öffentliche IDs)
    exclude_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5000)

    @model_validator(mode="after")
    def _check_range(self) -> "EventExportFilter":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from liegt nach date_to")
        return self


class EventSelectionParams(_Params):
    tags: list[str] = Field(default_factory=list, max_length=30)
    date_from: date | None = None
    date_to: date | None = None
    include_cancelled: bool = True
    # Info-Termine «Ferien & Feiertage» (OpenHolidays, services/event_categories.py) nur auf Wunsch
    include_holidays: bool = False
    # Gespeicherter Terminfilter wie im Element-Editor (event_filter.py); hat Vorrang.
    event_filter: dict[str, Any] | None = Field(None, json_schema_extra={"x-widget": "hidden"})
    # Filter aus dem Export-Dialog (nur Seitenkontext); hat Vorrang vor allem anderen
    export_filter: EventExportFilter | None = Field(None, json_schema_extra={"x-widget": "hidden"})


class EventTableParams(EventSelectionParams):
    columns: list[EventColumn] = Field(default_factory=lambda: ["date", "tag", "title", "description"])
    gray_past: bool = True
    show_tag_colors: bool = False


class EventCalendarParams(EventSelectionParams):
    pass


class EventAgendaParams(EventSelectionParams):
    show_location: bool = True


# ── Listen ──────────────────────────────────────────────────────────────────


class ListTableParams(_Params):
    list_id: uuid.UUID | None = Field(None, json_schema_extra=_source("lists"))
    # Spalten-Keys der Liste (list_column.public_id, Migration 0186); Auswahl im Studio über die
    # Quelle «list_columns», die die Spalten der gewählten Liste (``list_id``) lädt
    group_by: str = Field("", max_length=64, json_schema_extra={**_source("list_columns"), "x-source-param": "list_id"})
    sort_by: str = Field("", max_length=64, json_schema_extra={**_source("list_columns"), "x-source-param": "list_id"})
    sort_direction: Literal["asc", "desc"] = "asc"
    filter_column: str = Field("", max_length=64, json_schema_extra={**_source("list_columns"), "x-source-param": "list_id"})
    # Sichtbare Spalten in dieser Reihenfolge; leer = alle Spalten der Liste
    visible_columns: list[str] = Field(default_factory=list, max_length=20, json_schema_extra={**_source("list_columns"), "x-source-param": "list_id"})
    filter_participant_id: uuid.UUID | None = Field(None, json_schema_extra=_source("participants"))
    filter_event_id: uuid.UUID | None = Field(None, json_schema_extra=_source("events"))
    filter_text: str | None = Field(None, max_length=200)
    # Auswahl-Spalte: Option (ID, Quelle «list_choice_options»); Ja/Nein-Spalte: nur Ja bzw. Nein (1.17, L3)
    filter_option_id: str | None = Field(None, max_length=32, json_schema_extra={**_source("list_choice_options"), "x-source-param": "list_id"})
    filter_bool: Literal["", "yes", "no"] = ""
    highlight_empty: bool = False
    # Summenzeile je Zahlspalte (Entscheid F4)
    show_totals: bool = False


# ── Finanzen ────────────────────────────────────────────────────────────────


class FinanceBalanceParams(_Params):
    account_ids: list[uuid.UUID] = Field(default_factory=list, max_length=30, json_schema_extra=_source("finance_accounts"))
    as_of: date | None = None


class FinanceTransactionsParams(_Params):
    """Ohne Konto: eine Buchungsliste je Konto."""

    account_id: uuid.UUID | None = Field(None, json_schema_extra=_source("finance_accounts"))
    relative: RelativePeriod = ""
    date_from: date | None = None
    date_to: date | None = None
    subtotals: Literal["none", "month", "year"] = "month"
    last_n: int | None = Field(None, ge=1, le=1000)
    # Abrechnung je Termin (1.16): nur Buchungen dieses Termins, ohne Konto alle Konten mit Buchungen
    event_id: uuid.UUID | None = Field(None, json_schema_extra=_source("events"))


class BalanceSheetParams(_Params):
    """Bilanz eines Buchs zum Stichtag (F3, 1.18). Ohne Buch das Standard-Buch, ohne Stichtag heute."""

    book_id: uuid.UUID | None = None
    as_of: date | None = None


class IncomeStatementParams(_Params):
    """Erfolgsrechnung eines Buchs je Geschäftsjahr (F3, 1.18). Ohne Jahr das laufende."""

    book_id: uuid.UUID | None = None
    fiscal_year_id: uuid.UUID | None = None


class FinesParams(ProtocolRefParams):
    status: Literal["all", "open"] = "all"
    relative: RelativePeriod = ""
    date_from: date | None = None
    date_to: date | None = None
    group_by_person: bool = False


# ── Statistik ───────────────────────────────────────────────────────────────

KpiKey = Literal["sessions", "attendanceRate", "openTodos", "doneTodos", "events", "members", "finesTotal"]
ChartType = Literal[
    "attendance_over_time",
    "attendance_by_participant",
    "finance_by_month",
    "fines_by_participant",
    "fines_by_type",
    "todos",
    "groups_sessions",
    "groups_avg",
    # Finanz-Diagramme (FD, 1.18): buch-fähig, eine Datenquelle (services/finance_charts).
    "finance_group_year",
    "finance_month_trend",
    "finance_projection",
    "finance_open_items",
    "finance_account_balance",
]
StatTableType = Literal["attendance_by_participant", "fines_by_participant", "groups", "finance_by_month"]

# Finanz-Diagramme (FD, 1.18): buch-fähige Diagramme über services/finance_charts. Optionales Buch je
# Baustein; ohne Angabe das Standard-Buch der Organisation (konsolidiert über die Oberfläche).
FD_CHART_TYPES: frozenset[str] = frozenset({
    "finance_group_year", "finance_month_trend", "finance_projection", "finance_open_items", "finance_account_balance",
})
# Alle Diagramme, die Geldbeträge der Organisation zeigen (heben die Protokollstufe auf «intern»,
# protocol_classification). Bussen-Diagramme zählen über ihren eigenen Weg.
FINANCE_MONEY_CHART_TYPES: frozenset[str] = FD_CHART_TYPES | {"finance_by_month"}


class KpiTilesParams(PeriodParams):
    tiles: list[KpiKey] = Field(default_factory=lambda: ["sessions", "attendanceRate", "openTodos", "events"], max_length=8)


class ChartParams(PeriodParams):
    chart_type: ChartType = "attendance_over_time"
    cycle_key: str | None = Field(None, max_length=200, json_schema_extra={"x-widget": "hidden"})
    # Finanz-Diagramme (FD): optionales Buch (public_id) bzw. konsolidiert über double-Bücher. Ohne
    # Angabe das Standard-Buch der Organisation. Für andere Diagramme ohne Wirkung.
    book: uuid.UUID | None = Field(None, json_schema_extra={"x-widget": "finance-book"})
    consolidated: bool = Field(False, json_schema_extra={"x-widget": "hidden"})


class StatTableParams(PeriodParams):
    table: StatTableType = "attendance_by_participant"


# ── Sonstiges ───────────────────────────────────────────────────────────────






# ── Register ────────────────────────────────────────────────────────────────

ProviderFn = Callable[[Any, BlockSpec, Any], list[Any]]


@dataclass(frozen=True)
class CatalogEntry:
    type: str
    group: BlockGroup
    params: type[_Params]
    access: Access = "reader"


CATALOG: dict[str, CatalogEntry] = {
    entry.type: entry
    for entry in (
        CatalogEntry("protocol_element", "protocol", ProtocolElementParams),
        CatalogEntry("session_date", "protocol", SessionDateParams),
        CatalogEntry("session_notes", "protocol", ProtocolRefParams),
        CatalogEntry("form", "forms", FormParams),
        CatalogEntry("matrix", "protocol", ProtocolBlockRefParams),
        CatalogEntry("entry_exit", "protocol", EntryExitParams, access="writer"),
        CatalogEntry("image", "protocol", ImageParams),
        CatalogEntry("image_gallery", "protocol", ImageGalleryParams),
        CatalogEntry("attendance", "people", ProtocolRefParams),
        CatalogEntry("attendance_matrix", "people", AttendanceMatrixParams),
        CatalogEntry("member_list", "people", MemberListParams, access="writer"),
        CatalogEntry("member_directory", "people", MemberDirectoryParams, access="writer"),
        CatalogEntry("signature_fields", "forms", SignatureFieldsParams),
        CatalogEntry("attendance_sheet", "people", AttendanceSheetParams, access="writer"),
        CatalogEntry("todo_table", "tasks", TodoTableParams),
        CatalogEntry("event_table", "events", EventTableParams),
        CatalogEntry("event_calendar_month", "events", EventCalendarParams),
        CatalogEntry("event_agenda", "events", EventAgendaParams),
        # Wie die Listen-API (GET /api/lists…): nur Schreibende.
        CatalogEntry("list_table", "lists", ListTableParams, access="writer"),
        CatalogEntry("finance_balance", "finance", FinanceBalanceParams, access="finance"),
        CatalogEntry("finance_transactions", "finance", FinanceTransactionsParams, access="finance"),
        # Jahresrechnung (F3): braucht zusätzlich das Feature «accounting» (double-Buchhaltung)
        CatalogEntry("balance_sheet", "finance", BalanceSheetParams, access="accounting"),
        CatalogEntry("income_statement", "finance", IncomeStatementParams, access="accounting"),
        CatalogEntry("fines", "finance", FinesParams, access="finance"),
        CatalogEntry("kpi_tiles", "statistics", KpiTilesParams),
        CatalogEntry("chart", "statistics", ChartParams),
        CatalogEntry("stat_table", "statistics", StatTableParams),
    )
}

# Block-Modelle ohne eigene Katalog-Komponente: entstehen nur als Kinder eines Protokollelements
CHILD_ONLY_BLOCKS = frozenset({"richtext", "static_text", "bullet_list"})
assert set(CATALOG) | CHILD_ONLY_BLOCKS == set(BLOCK_MODELS), "Katalog und Dokumentmodell passen nicht zusammen"


def validate_spec(spec: BlockSpec) -> _Params:
    """Parameter eines Blocks gegen das Katalog-Schema prüfen (ValueError bei Fehlern)."""
    entry = CATALOG.get(spec.type)
    if entry is None:
        raise ValueError(f"Unbekannter Block-Typ: {spec.type}")
    return entry.params.model_validate(spec.params)


# Elementarten (brand.APPEARANCE_VARIANTS), deren Darstellung ein Block dieser Komponente im
# Designer übersteuern kann. Traktanden enthalten alle Blockarten eines Protokolls.
_TABLE_COMPONENTS = ("matrix", "attendance_matrix", "member_list", "member_directory", "attendance_sheet", "todo_table", "event_table", "list_table", "finance_transactions", "balance_sheet", "income_statement", "fines", "stat_table")
APPEARANCE_KINDS: dict[str, tuple[str, ...]] = {
    **{name: ("table",) for name in _TABLE_COMPONENTS},
    "matrix": ("matrix", "table"),
    "todo_table": ("todo", "table"),
    "protocol_element": ("table", "todo", "matrix", "attendance", "session_date", "finance_balance", "form", "text", "static_text", "bullet_list", "image", "chart", "entry_exit"),
    "attendance": ("attendance",),
    "session_date": ("session_date",),
    "finance_balance": ("finance_balance",),
    "kpi_tiles": ("kpi_tiles",),
    "form": ("form",),
    "session_notes": ("text",),
    "entry_exit": ("entry_exit",),
    "image": ("image",),
    "image_gallery": ("image",),
    "chart": ("chart",),
}


def catalog_payload(*, fines: bool = True) -> list[dict[str, Any]]:
    """``fines`` False: Bussen ausgeschaltet - ohne Bussen-Komponenten und -Auswahlwerte."""
    return [
        {
            "type": entry.type,
            "group": entry.group,
            "access": entry.access,
            "needs_protocol": entry.type in NEEDS_PROTOCOL,
            "params_schema": entry.params.model_json_schema() if fines else strip_fine_values(entry.params.model_json_schema()),
            "appearance_kinds": list(APPEARANCE_KINDS.get(entry.type, ())),
        }
        for entry in CATALOG.values()
        if fines or entry.type not in FINE_COMPONENTS
    ]


# ── Bussen ein-/ausschaltbar (1.15, core/fines_switch.py) ─────────────────────
# Reine Bussen-Komponenten bzw. -Werte: bei ausgeschalteten Bussen bietet der Katalog sie nicht an
# und der Aufbau lässt sie ganz weg (kein Fehler, kein leerer Kasten).
FINE_COMPONENTS = frozenset({"fines"})
FINE_CHARTS = frozenset({"fines_by_participant", "fines_by_type"})
FINE_STAT_TABLES = frozenset({"fines_by_participant"})
FINE_KPIS = frozenset({"finesTotal"})
FINE_DOCUMENT_TYPES = frozenset({"fines"})
_FINE_ENUM_VALUES = FINE_CHARTS | FINE_STAT_TABLES | FINE_KPIS


def fines_only(spec_type: str, params: Any) -> bool:
    """Liefert die Komponente mit diesen Parametern nur Bussen-Daten?"""
    if spec_type in FINE_COMPONENTS:
        return True
    if spec_type == "chart":
        return getattr(params, "chart_type", None) in FINE_CHARTS
    if spec_type == "stat_table":
        return getattr(params, "table", None) in FINE_STAT_TABLES
    return False


def strip_fine_values(schema: Any) -> Any:
    """JSON-Schema ohne Bussen-Auswahlwerte (Diagrammart, Tabelle, Kennzahl)."""
    if isinstance(schema, dict):
        result = {key: strip_fine_values(value) for key, value in schema.items()}
        if isinstance(result.get("enum"), list):
            result["enum"] = [value for value in result["enum"] if value not in _FINE_ENUM_VALUES]
        return result
    if isinstance(schema, list):
        return [strip_fine_values(item) for item in schema]
    return schema


# Komponenten, die ohne Protokoll im Kontext (oder Protokollreferenz) leer bleiben
NEEDS_PROTOCOL = frozenset({"protocol_element", "session_notes", "attendance", "matrix"})
