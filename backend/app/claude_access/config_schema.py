"""Konfiguration einer Claude-Verbindung (Spalte ``claude_connection.config``).

Validiert mit ``extra="forbid"`` und ``schema_version``: eine ungültige oder unbekannte Fassung
liefert gar nichts (``parse_stored`` gibt None, die Policy lehnt jeden Aufruf ab). Ein Bereich ohne
Eintrag ist aus. Die Referenzen (Vorlagen, Alben, Fotos) sind Public-IDs; ob sie zum Mandanten
gehören, prüft ``connections.validate_references`` beim Speichern und die Policy bei jedem Aufruf
erneut (eine Referenz kann später gelöscht oder fremd werden - dann zählt sie einfach nicht).
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from app.claude_access.constants import (
    ALL_AREAS,
    DEFAULT_FILE_SOURCES,
    DEFAULT_PHOTO_SOURCES,
    FILE_SOURCES,
    MAX_SUBMISSION_ASSIGNMENTS,
    PHOTO_SOURCES,
)

SCHEMA_VERSION = 1

Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
PhotoSource = Literal["gallery_upload", "protocol_image", "submission_upload"]
assert set(PhotoSource.__args__) == set(PHOTO_SOURCES)  # type: ignore[attr-defined]
FileSource = Literal["gallery_upload", "word_import", "protocol_image", "submission_upload"]
assert set(FileSource.__args__) == set(FILE_SOURCES)  # type: ignore[attr-defined]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _clear_when_all(raw: Any, flag: str, keys: tuple[str, ...]) -> Any:
    """«alle …» und eine Einzelauswahl schliessen sich aus: bei ``flag`` die Auswahl leeren, damit
    gespeicherte Konfiguration, Anzeige und Auswertung eindeutig sind (Security-Review 1.11)."""
    if isinstance(raw, dict) and raw.get(flag) is True:
        return {**raw, **{key: (False if key == "only_mine" else []) for key in keys if key in raw}}
    return raw


class _DateRange(_Strict):
    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def _ordered(self) -> "_DateRange":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from liegt nach date_to")
        return self


class ProtocolFilter(_DateRange):
    """Nur abgeschlossene Protokolle (Entscheid 11) - dafür gibt es bewusst keinen Schalter.

    Freigabe (1.11, Standard «nichts»): gewählte Vorlagen oder ausdrücklich ``all_templates``.
    Ohne beides zeigt der Bereich nichts."""

    template_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    all_templates: bool = False
    mask_names: bool = True

    @model_validator(mode="before")
    @classmethod
    def _all_clears_selection(cls, raw: Any) -> Any:
        return _clear_when_all(raw, "all_templates", ("template_ids",))

    def has_release(self) -> bool:
        return self.all_templates or bool(self.template_ids)


class PhotoFilter(_DateRange):
    """``album_ids`` und ``file_ids`` sind ODER-verknüpft (diese Alben und/oder diese Fotos), die
    übrigen Filter grenzen weiter ein (UND). Partner-Alben sind nie wählbar."""

    album_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    # 1.11: ausdrücklich alle eigenen Fotos (Quelle, Tags, Zeitraum grenzen weiter ein)
    all_photos: bool = False
    sources: list[PhotoSource] = Field(default_factory=list, max_length=3)
    tags_any: list[Tag] = Field(default_factory=list, max_length=50)
    allow_originals: bool = False
    # Fotos aus Cloud-Importen: standardmässig blockiert, auch für gespeicherte Verbindungen ohne Feld;
    # Freigabe nur ausdrücklich je Verbindung (Erweitern mit Step-up) und nur für Microsoft, Dropbox,
    # WebDAV - Google-Importe nie (connector_scope.NEVER_RELEASED_IMPORT_SOURCES). Nutzer-Entscheid 1.10.2.
    exclude_cloud_imports: bool = True

    @model_validator(mode="before")
    @classmethod
    def _all_clears_selection(cls, raw: Any) -> Any:
        return _clear_when_all(raw, "all_photos", ("album_ids", "file_ids"))

    def has_release(self) -> bool:
        """Freigabe: Alben, Einzelfotos oder ausdrücklich alle; Quelle/Tags/Zeitraum allein geben nichts frei."""
        return self.all_photos or bool(self.album_ids) or bool(self.file_ids)


class TodoFilter(_Strict):
    """Pendenzen (1.10). Nie Bussen (fest im Werkzeug ausgeschlossen); Pendenzen aus Protokoll-
    Entwürfen nie (Entscheid 11 sinngemäss). ``tags_any`` mit ODER."""

    only_mine: bool = False
    only_open: bool = True
    tags_any: list[Tag] = Field(default_factory=list, max_length=50)
    # 1.11: ausdrücklich alle Pendenzen (sonst nur «meine» und/oder gewählte Tags)
    all_todos: bool = False
    mask_names: bool = True

    @model_validator(mode="before")
    @classmethod
    def _all_clears_selection(cls, raw: Any) -> Any:
        return _clear_when_all(raw, "all_todos", ("tags_any", "only_mine"))

    def has_release(self) -> bool:
        return self.all_todos or self.only_mine or bool(self.tags_any)


class EventFilter(_DateRange):
    """Termine (1.10): Zeitraum (Termindatum) und Termin-Tags (ODER). Personenlisten gehen nie hinaus,
    nur ihre Anzahl; Namen in Freitexten je nach ``mask_names``."""

    tags_any: list[Tag] = Field(default_factory=list, max_length=50)
    # 1.11: ausdrücklich alle Termine (sonst nur gewählte Tags)
    all_events: bool = False
    mask_names: bool = True

    @model_validator(mode="before")
    @classmethod
    def _all_clears_selection(cls, raw: Any) -> Any:
        return _clear_when_all(raw, "all_events", ("tags_any",))

    def has_release(self) -> bool:
        return self.all_events or bool(self.tags_any)


class FileFilter(_DateRange):
    """Dateien (1.10, Entscheid 10): Quelle, Tags (ODER), Zeitraum UND/ODER einzeln gewählte Dateien.
    Nur Nicht-Bilder (Bilder: Bereich Fotos). Cloud-Importe standardmässig blockiert, Freigabe per
    ``exclude_cloud_imports=False`` (1.10.2)."""

    sources: list[FileSource] = Field(default_factory=list, max_length=4)
    tags_any: list[Tag] = Field(default_factory=list, max_length=50)
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    # 1.11: ausdrücklich alle Dateien der Quellen (sonst nur einzeln gewählte)
    all_files: bool = False
    mask_names: bool = True
    exclude_cloud_imports: bool = True

    @model_validator(mode="before")
    @classmethod
    def _all_clears_selection(cls, raw: Any) -> Any:
        return _clear_when_all(raw, "all_files", ("file_ids",))

    def has_release(self) -> bool:
        return self.all_files or bool(self.file_ids)


class SubmissionFilter(_Strict):
    """Abgaben (1.10, Plan 3): nur einzeln gewählte Aufträge (Pflicht, keine «alle») - die Inhalte
    stammen von Aussenstehenden (Prompt-Injection, Plan 5)."""

    assignment_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_SUBMISSION_ASSIGNMENTS)
    mask_names: bool = True

    def has_release(self) -> bool:
        return bool(self.assignment_ids)


class ConnectionConfig(_Strict):
    schema_version: Literal[1] = SCHEMA_VERSION
    protocols: ProtocolFilter | None = None
    photos: PhotoFilter | None = None
    todos: TodoFilter | None = None
    events: EventFilter | None = None
    files: FileFilter | None = None
    submissions: SubmissionFilter | None = None

    def areas(self) -> list[str]:
        return [area for area in ALL_AREAS if getattr(self, area, None) is not None]

    def areas_without_release(self) -> list[str]:
        """Gewählte Bereiche, die (noch) nichts freigeben (1.11: Standard «nichts»)."""
        return [area for area in self.areas() if not getattr(self, area).has_release()]

    def wide_open_areas(self) -> list[str]:
        """Bereiche mit ausdrücklich «alle …» (Hinweis «weit offen – jetzt eingrenzen»)."""
        flags = {"protocols": "all_templates", "photos": "all_photos", "todos": "all_todos", "events": "all_events", "files": "all_files"}
        return [area for area, flag in flags.items() if getattr(self, area, None) is not None and getattr(getattr(self, area), flag)]


# Bis 1.10 hiess «keine Auswahl» «alles». Migration 0550 übersetzt gespeicherte Verbindungen in die
# ausdrückliche Form (dieselbe Regel steht dort als SQL); Tests nutzen diese Funktion für Altdaten.
LEGACY_RELEASE = {
    "protocols": ("all_templates", ("template_ids",)),
    "photos": ("all_photos", ("album_ids", "file_ids")),
    "todos": ("all_todos", ("tags_any", "only_mine")),
    "events": ("all_events", ("tags_any",)),
    "files": ("all_files", ("file_ids",)),
}


def explicit_legacy(raw: dict[str, Any]) -> dict[str, Any]:
    """Konfiguration im Format bis 1.10 (leer = alles) in die ausdrückliche Form übersetzen, ohne
    die Wirkung zu ändern: ein Bereich ohne Auswahl bekommt ``all_…: true``."""
    result = dict(raw)
    for area, (flag, keys) in LEGACY_RELEASE.items():
        value = result.get(area)
        if isinstance(value, dict) and flag not in value and not any(value.get(key) for key in keys):
            result[area] = {**value, flag: True}
    return result


def effective_sources(photos: PhotoFilter) -> tuple[str, ...]:
    """Leere Auswahl = Standardquellen (Galerie, Protokollbilder) - Abgaben nur ausdrücklich."""
    return tuple(photos.sources) if photos.sources else DEFAULT_PHOTO_SOURCES


def effective_file_sources(files: FileFilter) -> tuple[str, ...]:
    """Leere Auswahl = Standardquellen (Ablage, Protokollanhänge) - Word-Importe und Abgaben nur ausdrücklich."""
    return tuple(files.sources) if files.sources else DEFAULT_FILE_SOURCES


def parse_stored(raw: Any) -> ConnectionConfig | None:
    """Gespeicherte Konfiguration oder None (ungültig, unbekannte Fassung)."""
    if not isinstance(raw, dict) or raw.get("schema_version") != SCHEMA_VERSION:
        return None
    try:
        return ConnectionConfig.model_validate(raw)
    except ValidationError:
        return None


def to_stored(config: ConnectionConfig) -> dict[str, Any]:
    return config.model_dump(mode="json")


def _covers(old: list, new: list) -> bool:
    """Liste ``new`` ist nicht weiter als ``old``. Leeres ``old`` heisst hier «keine Einschränkung»:
    bei Freigabe-Listen kommt das seit 1.11 nur mit «alle …» vor (ohne Freigabe prüft is_narrowing
    vorher), bei Tags/Quellen grenzt eine leere Liste nicht ein."""
    if not old:
        return True
    return bool(new) and set(new) <= set(old)


def _range_within(old: _DateRange, new: _DateRange) -> bool:
    if old.date_from is not None and (new.date_from is None or new.date_from < old.date_from):
        return False
    if old.date_to is not None and (new.date_to is None or new.date_to > old.date_to):
        return False
    return True


def is_narrowing(old: ConnectionConfig, new: ConnectionConfig) -> bool:
    """True, wenn ``new`` nichts freigibt, was ``old`` nicht schon freigab (Einschränken wirkt
    sofort, Erweitern verlangt Step-up). Im Zweifel False."""
    for area in ALL_AREAS:
        if getattr(old, area, None) is None and getattr(new, area, None) is not None:
            return False
    # Ohne Bereich «Termine» liefern Fotos Termin-Angaben aller Termine (sources/photo_events.py); mit dem
    # Bereich nur die dort freigegebenen. Den Bereich bei Fotos wegnehmen erweitert also (Security-Review 1.11).
    if old.events is not None and new.events is None and new.photos is not None:
        return False
    for area, flag in (("protocols", "all_templates"), ("photos", "all_photos"), ("todos", "all_todos"), ("events", "all_events"),
                       ("files", "all_files")):
        o_filter, n_filter = getattr(old, area, None), getattr(new, area, None)
        if o_filter is not None and n_filter is not None and getattr(n_filter, flag) and not getattr(o_filter, flag):
            return False
        # Gab der Bereich bisher nichts frei, ist jede Freigabe eine Erweiterung (leer heisst seit 1.11 «nichts»)
        if o_filter is not None and n_filter is not None and not o_filter.has_release() and n_filter.has_release():
            return False
    if new.protocols is not None and old.protocols is not None and new.protocols.has_release():
        o, n = old.protocols, new.protocols
        if not _covers(o.template_ids, n.template_ids) or not _range_within(o, n) or (o.mask_names and not n.mask_names):
            return False
    if new.photos is not None and old.photos is not None and new.photos.has_release():
        o, n = old.photos, new.photos
        if n.allow_originals and not o.allow_originals:
            return False
        if o.exclude_cloud_imports and not n.exclude_cloud_imports:
            return False
        if not _range_within(o, n):
            return False
        if not set(effective_sources(n)) <= set(effective_sources(o)) or not _covers(o.tags_any, n.tags_any):
            return False
        if (o.album_ids or o.file_ids) and not (n.album_ids or n.file_ids):
            return False
        if not set(n.album_ids) <= set(o.album_ids) or not set(n.file_ids) <= set(o.file_ids):
            if o.album_ids or o.file_ids:
                return False
    if new.todos is not None and old.todos is not None and new.todos.has_release():
        o, n = old.todos, new.todos
        if (o.only_mine and not n.only_mine) or (o.only_open and not n.only_open) or (o.mask_names and not n.mask_names):
            return False
        if not _covers(o.tags_any, n.tags_any):
            return False
    if new.events is not None and old.events is not None and new.events.has_release():
        o, n = old.events, new.events
        if not _range_within(o, n) or not _covers(o.tags_any, n.tags_any) or (o.mask_names and not n.mask_names):
            return False
    if new.files is not None and old.files is not None and new.files.has_release():
        o, n = old.files, new.files
        if not _range_within(o, n) or (o.mask_names and not n.mask_names):
            return False
        if o.exclude_cloud_imports and not n.exclude_cloud_imports:
            return False
        if not set(effective_file_sources(n)) <= set(effective_file_sources(o)) or not _covers(o.tags_any, n.tags_any):
            return False
        if not _covers(o.file_ids, n.file_ids):
            return False
    if new.submissions is not None and old.submissions is not None:
        o, n = old.submissions, new.submissions
        if not set(n.assignment_ids) <= set(o.assignment_ids) or (o.mask_names and not n.mask_names):
            return False
    return True
