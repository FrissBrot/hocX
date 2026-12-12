"""Browser-Cache für Datei-Inhalte mit Prüfung je Abruf (1.15, K4, Fund R-17 / Entscheid E17 a).

Vorschauen, Ansichten und Inhalte von Dateien lagen bis 1.15 sieben Tage ``immutable`` im
Browser-Cache: ein entzogenes Leserecht oder eine hochgestufte Datei («vertraulich») blieb dort
bis zu einer Woche sichtbar, ohne dass der Server gefragt wurde. Jetzt gilt ``private, no-cache``
mit ETag: der Browser darf die Kopie behalten, muss aber bei jedem Abruf nachfragen. Die Route
prüft das Leserecht wie immer **vor** der Antwort; nur wenn es noch gilt und sich die Datei nicht
geändert hat, antwortet sie ``304 Not Modified`` ohne Inhalt (kein erneuter Download).
"""
from __future__ import annotations

import hashlib
import os

from fastapi import Request
from fastapi.responses import Response

# Für Inhalte, deren Sichtbarkeit sich ändern kann (Leserecht, Stufe, Freigabelink widerrufen)
REVALIDATE = "private, no-cache"


def file_etag(path: str | os.PathLike) -> str | None:
    """ETag einer lokalen Datei (Änderungszeit + Grösse, wie Starlettes ``FileResponse``)."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    base = f"{stat.st_mtime}-{stat.st_size}".encode()
    return f'"{hashlib.md5(base, usedforsecurity=False).hexdigest()}"'


def content_etag(content: bytes) -> str:
    """ETag für einen Inhalt im Speicher."""
    return f'"{hashlib.blake2b(content, digest_size=16).hexdigest()}"'


def _matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    candidates = {value.strip().removeprefix("W/") for value in if_none_match.split(",")}
    return "*" in candidates or etag.removeprefix("W/") in candidates


def not_modified(request: Request | None, etag: str | None, headers: dict[str, str] | None = None) -> Response | None:
    """``304`` ohne Inhalt, wenn der Browser genau diese Fassung schon hat; sonst ``None``.
    Erst aufrufen, nachdem die Route das Leserecht geprüft hat. Range-Anfragen laufen normal."""
    if request is None or etag is None or request.headers.get("range"):
        return None
    if not _matches(request.headers.get("if-none-match"), etag):
        return None
    kept = {key: value for key, value in (headers or {}).items() if key.lower() in {"cache-control", "x-content-type-options", "x-robots-tag", "vary"}}
    return Response(status_code=304, headers={**kept, "ETag": etag})


def revalidated_file_response(request: Request | None, path, *, media_type: str, headers: dict[str, str]) -> Response:
    """``FileResponse`` mit ETag und ``Cache-Control: private, no-cache``; ``304``, wenn der Browser
    diese Fassung schon hat. Das Leserecht hat die Route vorher geprüft."""
    from fastapi.responses import FileResponse

    headers = {**headers, "Cache-Control": REVALIDATE}
    etag = file_etag(path)
    unchanged = not_modified(request, etag, headers)
    if unchanged is not None:
        return unchanged
    if etag is not None:
        headers["ETag"] = etag
    return FileResponse(path=path, media_type=media_type, headers=headers)
