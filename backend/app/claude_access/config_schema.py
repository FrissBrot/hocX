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

from app.claude_access.constants import DEFAULT_PHOTO_SOURCES, PHOTO_SOURCES

SCHEMA_VERSION = 1

Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
PhotoSource = Literal["gallery_upload", "protocol_image", "submission_upload"]
assert set(PhotoSource.__args__) == set(PHOTO_SOURCES)  # type: ignore[attr-defined]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _DateRange(_Strict):
    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def _ordered(self) -> "_DateRange":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from liegt nach date_to")
        return self


class ProtocolFilter(_DateRange):
    """Nur abgeschlossene Protokolle (Entscheid 11) - dafür gibt es bewusst keinen Schalter."""

    template_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    mask_names: bool = True


class PhotoFilter(_DateRange):
    """``album_ids`` und ``file_ids`` sind ODER-verknüpft (diese Alben und/oder diese Fotos), die
    übrigen Filter grenzen weiter ein (UND). Partner-Alben sind nie wählbar."""

    album_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    file_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    sources: list[PhotoSource] = Field(default_factory=list, max_length=3)
    tags_any: list[Tag] = Field(default_factory=list, max_length=50)
    allow_originals: bool = False


class ConnectionConfig(_Strict):
    schema_version: Literal[1] = SCHEMA_VERSION
    protocols: ProtocolFilter | None = None
    photos: PhotoFilter | None = None

    def areas(self) -> list[str]:
        return [area for area in ("protocols", "photos") if getattr(self, area) is not None]


def effective_sources(photos: PhotoFilter) -> tuple[str, ...]:
    """Leere Auswahl = Standardquellen (Galerie, Protokollbilder) - Abgaben nur ausdrücklich."""
    return tuple(photos.sources) if photos.sources else DEFAULT_PHOTO_SOURCES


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
    """Liste ``new`` ist nicht weiter als ``old`` (leer = keine Einschränkung = am weitesten)."""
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
    if old.protocols is None and new.protocols is not None:
        return False
    if old.photos is None and new.photos is not None:
        return False
    if new.protocols is not None and old.protocols is not None:
        o, n = old.protocols, new.protocols
        if not _covers(o.template_ids, n.template_ids) or not _range_within(o, n) or (o.mask_names and not n.mask_names):
            return False
    if new.photos is not None and old.photos is not None:
        o, n = old.photos, new.photos
        if n.allow_originals and not o.allow_originals:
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
    return True
