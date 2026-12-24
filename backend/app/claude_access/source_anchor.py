"""Fundstellen-Anker der Assistenten-Quellen (hocX 1.19, «Quellen markieren»).

Ein Werkzeug des Kanals ``assistant`` hängt an seine Quellenangabe (``quelle``) unter ``ANCHOR_KEY``
die **Rohtexte** der Stellen, auf die sich eine Antwort stützen kann (Kandidaten): Protokoll-Block,
Dateitext um den Treffer, Feld einer Pendenz oder eines Termins, Textzelle einer Liste. Die Texte
stammen direkt aus der Datenbank (nie vom Modell, nie pseudonymisiert).

- ``AssistantPrincipal.annotate_output`` nimmt den Anker aus der Quelle heraus und merkt ihn sich zur
  Kennung (``q1`` …) - **bevor** ANON die Daten sieht; ``strip`` entfernt ihn in ``policy.emit`` für
  jeden Kanal noch einmal (Verteidigung in der Tiefe: der Anker geht nie an einen Anbieter oder den
  Connector, auch nicht maskiert).
- Welche Stelle gezeigt wird, bestimmt hocX lokal nach der Antwort (``app/assistant/source_anchors.py``:
  Satz mit der grössten Wortüberdeckung mit der angezeigten Antwort, sonst um das Suchwort).
- Anker-Texte gehören nie in Logs.
"""
from __future__ import annotations

import re
from typing import Any

ANCHOR_KEY = "anker"
# Höchstens so viele Kandidaten je Quelle und Zeichen je Kandidat (Protokoll mit vielen Blöcken)
MAX_CANDIDATES = 80
MAX_CANDIDATE_CHARS = 4_000
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MD_MARKS = re.compile(r"(\*\*|__|~~|`|^#{1,6}\s+|^\s*[-*+]\s+|^\s*\d+\.\s+|^>\s?)", re.MULTILINE)
_INLINE_SPACE = re.compile(r"[ \t\r\f\v ]+")
_LINES = re.compile(r"\n\s*\n+")


def clean(text: str | None) -> str:
    """Markdown grob entfernen, Leerraum je Zeile zusammenziehen (Zeilen bleiben: ein Ausschnitt
    reicht nie über eine Zeile hinaus und lässt sich so in der Seite wiederfinden)."""
    value = _MD_LINK.sub(r"\1", text or "")
    value = _MD_MARKS.sub("", value)
    value = "\n".join(_INLINE_SPACE.sub(" ", line).strip() for line in value.split("\n"))
    return _LINES.sub("\n", value).strip()


def candidate(text: str | None, **locators: Any) -> dict[str, Any] | None:
    """Kandidat: bereinigter Rohtext und Kennungen der Stelle (``block``, ``element``, ``field``,
    ``entry``). Leerer Text ergibt keinen Kandidaten."""
    body = clean(text)[:MAX_CANDIDATE_CHARS]
    if not body:
        return None
    return {"text": body, **{key: str(value) for key, value in locators.items() if value is not None}}


def attach(ref: dict, principal, candidates: list[dict | None], *, focus: list[str] | None = None,
           kind: str) -> dict:
    """Anker an eine Quellenangabe (nur Kanal ``assistant``; sonst unverändert)."""
    if getattr(principal, "channel", None) != "assistant":
        return ref
    items = [item for item in candidates if item][:MAX_CANDIDATES]
    if not items:
        return ref
    return {**ref, ANCHOR_KEY: {"kind": kind, "candidates": items,
                                "focus": [word for word in (focus or []) if isinstance(word, str)][:6]}}


def strip(value: Any) -> Any:
    """Kopie ohne Anker (jede Ebene): was hinausgeht, trägt nie einen Rohtext-Anker."""
    if isinstance(value, list):
        return [strip(item) for item in value]
    if isinstance(value, dict):
        return {key: strip(item) for key, item in value.items() if key != ANCHOR_KEY}
    return value


def _fold(value: str) -> str:
    # Je Zeichen genau ein Zeichen (Positionen bleiben gleich): ä -> a, É -> e
    import unicodedata

    return "".join((unicodedata.normalize("NFKD", char)[:1] or char).lower() for char in value)


def window(text: str | None, words: list[str], *, width: int = MAX_CANDIDATE_CHARS) -> str:
    """Rohtext um den ersten Treffer eines der ``words`` (sonst der Anfang), an Zeilen ausgerichtet."""
    body = text or ""
    if len(body) <= width:
        return body
    folded = _fold(body)
    hits = [position for position in (folded.find(_fold(word)) for word in words if word) if position >= 0]
    center = min(hits) if hits else 0
    start = max(0, min(center - width // 3, len(body) - width))
    line_start = body.rfind("\n", 0, start)
    start = line_start + 1 if line_start >= 0 and start - line_start < 400 else start
    return body[start:start + width]


def paragraphs(text: str | None, **locators: Any) -> list[dict[str, Any] | None]:
    """Kandidaten je Absatz (Dateitext): kurze Stücke, damit der gewählte Ausschnitt nah an der Stelle liegt."""
    result: list[dict[str, Any] | None] = []
    for part in re.split(r"\n\s*\n", text or ""):
        if part.strip():
            result.append(candidate(part[:1_200], **locators))
        if len(result) >= MAX_CANDIDATES:
            break
    return result
