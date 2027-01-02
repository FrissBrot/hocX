from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.base import reject_null
from app.schemas.event import EVENT_TAG_MAX_LENGTH
from app.schemas.protocol import TODO_TAGS_MAX, _validate_reference_link, require_task_text

RecurrenceType = Literal["once", "monthly", "weekly", "events"]
DueRuleType = Literal["none", "fixed", "offset"]
TodoDeleteMode = Literal["all", "future", "none"]

# Höchstzahl Termin-Tags einer Wiederholung "pro Termin" (eine Aufgabe für mehrere Terminarten).
EVENT_TAGS_MAX = 20

# sort_index ist INTEGER; ohne Grenze scheiterte z. B. 2**31 erst in PostgreSQL (DataError,
# 400 plus Fehlerprotokoll). Die Oberfläche sendet keinen Wert, Umsortieren vergibt 0..n.
SORT_INDEX_MAX = 1_000_000


def _clean_package_name(value: str | None) -> str | None:
    """Paketname getrimmt und nicht leer (" " wurde bisher als leerer Name gespeichert)."""
    if value is None:
        return value
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Name must not be blank")
    return cleaned


class TaskPackageResponsible(BaseModel):
    """Ein Verantwortlicher einer Paket-Aufgabe: entweder eine Listenzeile (Ämtli, wird bei
    jeder Erzeugung live aus der Liste aufgelöst) oder eine feste Person."""

    list_definition_id: uuid.UUID | None = None
    list_entry_id: uuid.UUID | None = None
    participant_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_source(self) -> TaskPackageResponsible:
        has_list = self.list_definition_id is not None and self.list_entry_id is not None
        if has_list == (self.participant_id is not None):
            raise ValueError("Verantwortliche brauchen entweder eine Listenzeile oder eine Person")
        return self


class TaskPackageRecurrence(BaseModel):
    type: RecurrenceType = "once"
    # monthly: Tag im Monat (zu grosse Werte werden auf den Monatsletzten gekürzt)
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    # weekly: 0 = Montag ... 6 = Sonntag
    weekday: int | None = Field(default=None, ge=0, le=6)
    # events: Termine mit einem dieser Tags im Zyklus (einer genügt; ein Termin zählt nur einmal).
    # Früher ein einzelnes event_tag - wird beim Lesen noch angenommen (_legacy_event_tag).
    # Deckel schon beim Parsen: die Liste wird vor der Rechteprüfung validiert (Security-Review).
    event_tags: list[str] | None = Field(default=None, max_length=EVENT_TAGS_MAX * 5)
    # events: Pendenz eines Termins erst X Tage vor dem Termindatum anlegen (None = sofort).
    # strict: "14", 14.0 oder true sind kein gültiger Vorlauf.
    create_days_before: int | None = Field(default=None, ge=0, le=3650, strict=True)

    @model_validator(mode="before")
    @classmethod
    def _legacy_event_tag(cls, data: Any) -> Any:
        """Ältere Clients (während eines Updates) senden noch event_tag: in event_tags übernehmen."""
        if isinstance(data, dict) and "event_tag" in data:
            data = dict(data)
            legacy = data.pop("event_tag")
            if isinstance(legacy, str) and legacy.strip():
                current = data.get("event_tags")
                tags = list(current[: EVENT_TAGS_MAX * 5]) if isinstance(current, list) else []
                data["event_tags"] = [*tags, legacy]
        return data

    @field_validator("event_tags")
    @classmethod
    def _clean_event_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        result: list[str] = []
        seen: set[str] = set()
        for raw in value:
            tag = raw.strip()
            if not tag:
                continue
            if len(tag) > EVENT_TAG_MAX_LENGTH:
                raise ValueError("Termin-Tag ist zu lang")
            if tag not in seen:
                seen.add(tag)
                result.append(tag)
                if len(result) > EVENT_TAGS_MAX:
                    raise ValueError(f"Höchstens {EVENT_TAGS_MAX} Termin-Tags")
        return result

    @model_validator(mode="after")
    def _required_fields(self) -> TaskPackageRecurrence:
        if self.type != "events":
            # Nur "pro Termin" speichert Tags
            self.event_tags = None
        elif not self.event_tags:
            raise ValueError("Wiederholung pro Termin braucht mindestens einen Termin-Tag")
        if self.type == "monthly" and self.day_of_month is None:
            raise ValueError("Monatliche Wiederholung braucht einen Tag im Monat")
        if self.type == "weekly" and self.weekday is None:
            raise ValueError("Wöchentliche Wiederholung braucht einen Wochentag")
        if self.type != "events" and self.create_days_before is not None:
            raise ValueError("Ein Vorlauf zum Erstellen ist nur bei Wiederholung pro Termin möglich")
        return self


class TaskPackageDueRule(BaseModel):
    type: DueRuleType = "none"
    # fixed: Tag/Monat innerhalb des Zyklus
    month: int | None = Field(default=None, ge=1, le=12)
    day: int | None = Field(default=None, ge=1, le=31)
    # offset: Tage nach (positiv) bzw. vor (negativ) dem Wiederholungsdatum bzw. Zyklusstart
    offset_days: int | None = Field(default=None, ge=-366, le=366)

    @model_validator(mode="after")
    def _required_fields(self) -> TaskPackageDueRule:
        if self.type == "fixed" and (self.month is None or self.day is None):
            raise ValueError("Festes Fälligkeitsdatum braucht Tag und Monat")
        if self.type == "offset" and self.offset_days is None:
            raise ValueError("Relative Fälligkeit braucht eine Anzahl Tage")
        return self


class TaskPackageItemBase(BaseModel):
    task: str = Field(min_length=1)
    reference_link: str | None = None
    tags: list[str] = []
    responsible: list[TaskPackageResponsible] = []
    recurrence: TaskPackageRecurrence = TaskPackageRecurrence()
    due_rule: TaskPackageDueRule = TaskPackageDueRule()

    _validate_reference_link = field_validator("reference_link")(_validate_reference_link)

    @model_validator(mode="after")
    def _fixed_only_once(self) -> TaskPackageItemBase:
        if self.due_rule.type == "fixed" and self.recurrence.type != "once":
            raise ValueError("Ein festes Fälligkeitsdatum ist nur bei einmal pro Zyklus möglich")
        return self


def _check_item_tags(value: list[str]) -> list[str]:
    """Tags einer Paket-Aufgabe wie bei Pendenzen begrenzen (Länge wie Termin-Tags, Anzahl)."""
    if len(value) > TODO_TAGS_MAX:
        raise ValueError(f"Höchstens {TODO_TAGS_MAX} Tags")
    if any(len(tag) > EVENT_TAG_MAX_LENGTH for tag in value):
        raise ValueError("Tag ist zu lang")
    return value


def check_item_tags_changed(value: list[str], before: list[str] | None) -> None:
    """Ändern einer Paket-Aufgabe: Tags nur prüfen, wenn sie sich ändern (Entscheid E16, 1.15) -
    das Formular schickt immer alle Felder, Altdaten mit mehr Tags blieben sonst unbearbeitbar."""
    if before is not None and list(value) == list(before):
        return
    _check_item_tags(value)


class _TaskPackageItemInput(TaskPackageItemBase):
    """Nur Eingaben prüfen streng (Text nicht leer, Tags begrenzt); Lesen bestehender Aufgaben
    (TaskPackageItemRead) bleibt unverändert, damit ältere Daten weiter angezeigt werden."""

    _require_task_text = field_validator("task")(require_task_text)


class TaskPackageItemCreate(_TaskPackageItemInput):
    sort_index: int | None = Field(default=None, ge=0, le=SORT_INDEX_MAX)

    _check_item_tags = field_validator("tags")(_check_item_tags)


class TaskPackageItemUpdate(_TaskPackageItemInput):
    """Tags prüft die Route mit ``check_item_tags_changed`` gegen den gespeicherten Stand."""

    sort_index: int | None = Field(default=None, ge=0, le=SORT_INDEX_MAX)


class TaskPackageItemRead(TaskPackageItemBase):
    id: uuid.UUID
    sort_index: int


class TaskPackageCycleAssign(BaseModel):
    cycle_config_id: uuid.UUID
    # None = laufender Zyklus
    start_cycle_year: int | None = Field(default=None, ge=1900, le=3000)


class TaskPackageCycleRead(BaseModel):
    id: uuid.UUID
    cycle_config_id: uuid.UUID
    cycle_config_name: str
    start_cycle_year: int
    current_cycle_year: int
    current_cycle_label: str


# Eindeutiger Index (tenant_id, name): ein sehr langer Name sprengt die Zeilengrenze des Index
# (PostgreSQL), die Anfrage scheiterte als unerklärter 400. Gleiche Grenze wie «Duplizieren».
PACKAGE_NAME_MAX_LENGTH = 200


class TaskPackageCreate(BaseModel):
    name: str = Field(min_length=1, max_length=PACKAGE_NAME_MAX_LENGTH)
    description: str | None = None
    is_active: bool = True

    _clean_name = field_validator("name")(_clean_package_name)


class TaskPackageUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=PACKAGE_NAME_MAX_LENGTH)
    description: str | None = None
    is_active: bool | None = None

    _clean_name = field_validator("name")(_clean_package_name)
    # Teil-Update: Weglassen ist erlaubt, null nicht (NOT NULL; die IntegrityError wurde als
    # 409 «Name existiert bereits» gemeldet und landete im Fehlerprotokoll).
    _reject_null = field_validator("name", "is_active")(reject_null)


class TaskPackageDuplicate(BaseModel):
    name: str = Field(min_length=1, max_length=PACKAGE_NAME_MAX_LENGTH)

    _clean_name = field_validator("name")(_clean_package_name)


class TaskPackageNextDue(BaseModel):
    """Früheste Fälligkeit ab heute unter den offenen Instanzen des Pakets."""

    due_date: date
    task: str


class TaskPackageEventTag(BaseModel):
    tag: str
    event_count: int
    next_date: date | None = None


class TaskPackageRemovalCount(BaseModel):
    deleted: int = 0
    kept: int = 0


class TaskPackageRemovalImpact(BaseModel):
    all: TaskPackageRemovalCount
    future: TaskPackageRemovalCount
    none: TaskPackageRemovalCount


class TaskPackageRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    is_active: bool
    cycles: list[TaskPackageCycleRead] = []
    items: list[TaskPackageItemRead] = []
    open_todo_count: int = 0
    todo_count: int = 0
    next_due: TaskPackageNextDue | None = None
    created_at: datetime
    updated_at: datetime


class TaskPackagePreviewEntry(BaseModel):
    item_id: uuid.UUID
    task: str
    occurrence_key: str
    occurrence_date: date
    due_date: date | None = None
    assignee_names: list[str] = []
    exists: bool = False
    # Nur bei "pro Termin" mit Vorlauf: ab diesem Tag entsteht die Pendenz
    create_date: date | None = None
    # Noch nicht angelegt, weil create_date in der Zukunft liegt
    scheduled: bool = False


class TaskPackagePreview(BaseModel):
    cycle_config_id: uuid.UUID
    cycle_year: int
    cycle_label: str
    entries: list[TaskPackagePreviewEntry] = []


class TaskPackageSyncResult(BaseModel):
    created: int = 0
    updated: int = 0


class TaskPackageTodoRemovalResult(BaseModel):
    deleted: int = 0
    kept: int = 0
