"""Globale Suche (Ctrl+K, routes/search.py): Treffer je Gruppe, nur was die Person öffnen darf."""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class SearchPerson(BaseModel):
    id: uuid.UUID
    name: str
    email: str | None
    is_active: bool


class SearchFile(BaseModel):
    id: uuid.UUID
    name: str
    is_image: bool
    is_video: bool = False
    # Herkunft (Protokoll, Abgabe, Album …), wie in der Dateiliste
    context: str


class SearchFileText(BaseModel):
    """Treffer im Inhalt einer Datei (1.19, Paket B: extrahierter bzw. erkannter Text)."""
    id: uuid.UUID
    name: str
    is_image: bool
    is_video: bool = False
    context: str
    # Kurzer Auszug um den ersten Treffer
    excerpt: str
    # Design Nr. 84 (1.19): Datum, Stufe und ob der Text aus der Texterkennung stammt (kann Lesefehler enthalten)
    created_at: datetime | None = None
    classification: int = 1
    ocr: bool = False


class SearchElement(BaseModel):
    """Element der Bibliothek (Seite /elements)."""
    id: uuid.UUID
    title: str
    description: str | None = None


class SearchBlock(BaseModel):
    """Block eines Bibliothek-Elements (configuration_json.blocks[].id ist eine Zahl des Clients)."""
    element_id: uuid.UUID
    element_title: str
    block_id: int
    title: str


class SearchList(BaseModel):
    """Strukturierte Liste (Seite /lists), nur Name und Beschreibung, keine Einträge."""
    id: uuid.UUID
    name: str
    description: str | None = None


class GlobalSearchQuery(BaseModel):
    q: str = Field(min_length=2, max_length=100)


class GlobalSearchRead(BaseModel):
    people: list[SearchPerson]
    files: list[SearchFile]
    file_texts: list[SearchFileText] = []
    elements: list[SearchElement] = []
    blocks: list[SearchBlock] = []
    lists: list[SearchList] = []
