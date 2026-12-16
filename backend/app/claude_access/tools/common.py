"""Gemeinsame Eingabetypen der Werkzeuge (Paginierung)."""
from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints

from app.claude_access.constants import MAX_LIST_LIMIT

# Cursor = Versatz als Zahl (zustandslos, kein Geheimnis); höchstens 5000 Einträge tief
Cursor = Annotated[str, StringConstraints(pattern=r"^\d{1,4}$")]
Limit = Annotated[int, Field(ge=1, le=MAX_LIST_LIMIT)]
SearchText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
TagText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
MAX_OFFSET = 5000
# Volltext-Treffer je Seite (Auszug ~240 Zeichen): klein halten, rund 1'500 Tokens je Antwort (Paket W)
SEARCH_LIMIT_DEFAULT = 8
SEARCH_LIMIT_MAX = 15


def offset_of(cursor: str | None) -> int:
    return min(int(cursor), MAX_OFFSET) if cursor else 0


def next_cursor(offset: int, limit: int, returned: int) -> str | None:
    following = offset + returned
    return str(following) if returned == limit and following < MAX_OFFSET else None


def masked(masker, value: str | None) -> str | None:
    """Text durch die Namensmaskierung (``masker`` None = Maskierung aus)."""
    return masker.mask(value) if masker is not None and value else value


def source_ref(title: str | None, day, path: str) -> dict:
    """Quellenangabe (1.16, W9) in jeder Listenzeile: Titel (schon maskiert), Datum und ein relativer
    Pfad in der App (nie eine absolute URL oder Domain - die kennt nur die App selbst)."""
    return {"titel": title, "datum": day.isoformat() if day else None, "pfad": path}
