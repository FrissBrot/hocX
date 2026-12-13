"""Standardmuster für Protokollnummer und Titel neuer Sitzungsvorlagen (1.16, «Pro Vereinsjahr»).

Nummer: «2026/3» (Vereinsjahr-Beginn und Zähler im Zyklus). Titel: «Vorstandssitzung 3 – 12.12.2026».
Ohne eingestelltes Vereinsjahr rechnet hocX mit dem Kalenderjahr (Zyklusgrenze 31.12.).
``{vorlage}`` ist der aktuelle Vorlagenname und folgt Umbenennungen.
"""
from __future__ import annotations

import difflib
import re

DEFAULT_PROTOCOL_NUMBER_PATTERN = "[cycle_yyyy_start]/[n_cycle]"
DEFAULT_TITLE_PATTERN = "{vorlage} {n_cycle} – {date:DD.MM.YYYY}"


def number_pattern_or_default(value: str | None) -> str:
    """Neue Vorlage: ein nicht gesetztes (None) oder leeres Muster bekommt den Standard."""
    return value if value and value.strip() else DEFAULT_PROTOCOL_NUMBER_PATTERN


def title_pattern_or_default(value: str | None) -> str:
    return value if value and value.strip() else DEFAULT_TITLE_PATTERN


# Platzhalter, die der Vorlagen-Dialog (Tabelle «Alle Platzhalter», Chips) und die Benutzerdoku
# nennen. Die Vorschau rechnet für jeden einen Beispielwert (protocol_service._format_pattern kennt
# zusätzlich ältere Schreibweisen wie [date] oder [dd.mm.yyyy], die hier nicht mehr beworben werden).
PLACEHOLDERS: tuple[str, ...] = (
    "vorlage",
    "n",
    "n_year",
    "n_month",
    "n_cycle",
    "n_cycle_all",
    "cycle_yyyy_start",
    "cycle_yyyy_end",
    "date:DD.MM.YYYY",
    "date:DD.MM.YY",
    "date:DD.MM",
    "date:YYYY-MM-DD",
    "yyyy",
    "yy",
    "mm",
    "m",
    "dd",
    "d",
)


# Alle Platzhalter, die protocol_service._format_pattern ersetzt (Kleinschreibung = Schlüssel; die
# Schreibweise ist egal, «{date:dd.mm.yyyy}» = «{date:DD.MM.YYYY}»). Ältere Schreibweisen
# ([date], [dd.mm.yyyy], [dd.mm.yy]) bleiben gültig, werden aber nicht mehr vorgeschlagen.
LEGACY_PLACEHOLDERS: tuple[str, ...] = ("date", "dd.mm.yyyy", "dd.mm.yy")
_CANONICAL = {token.lower(): token for token in (*PLACEHOLDERS, *LEGACY_PLACEHOLDERS)}

# Häufige Verwechslungen (deutsche Namen, Datumsformate ohne «date:»)
_HINTS = {"datum": "date:DD.MM.YYYY", "jahr": "yyyy", "monat": "mm", "tag": "dd", "nummer": "n", "name": "vorlage",
          "template": "vorlage", "zyklus": "cycle_yyyy_start", "dd.mm": "date:DD.MM", "yyyy-mm-dd": "date:YYYY-MM-DD"}

# [token] oder {token}; Inhalt ohne Klammern und ohne Zeilenumbruch, höchstens 40 Zeichen
TOKEN_RE = re.compile(r"\[([^\[\]{}\n]{1,40})\]|\{([^\[\]{}\n]{1,40})\}")


def canonical_placeholder(token: str) -> str | None:
    """«DATE:dd.mm.yyyy» -> «date:DD.MM.YYYY»; None, wenn hocX den Platzhalter nicht kennt."""
    return _CANONICAL.get(token.strip().lower())


def unknown_placeholders(pattern: str | None) -> list[dict[str, str | None]]:
    """Unbekannte Platzhalter eines Musters, je mit dem ähnlichsten bekannten als Vorschlag
    (``{"token": "[datum]", "suggestion": "[date:DD.MM.YYYY]"}``; Vorschlag None, wenn keiner passt).
    Dieselbe Erkennung wie beim Einsetzen (TOKEN_RE), Gross-/Kleinschreibung egal."""
    found: list[dict[str, str | None]] = []
    seen: set[str] = set()
    for match in TOKEN_RE.finditer(pattern or ""):
        inner = match.group(1) if match.group(1) is not None else match.group(2)
        if canonical_placeholder(inner) is not None or match.group(0) in seen:
            continue
        seen.add(match.group(0))
        key = inner.strip().lower()
        hint = _HINTS.get(key)
        close = [hint.lower()] if hint else difflib.get_close_matches(key, [t.lower() for t in PLACEHOLDERS], n=1, cutoff=0.6)
        open_, close_ = ("[", "]") if match.group(1) is not None else ("{", "}")
        found.append({
            "token": match.group(0),
            "suggestion": f"{open_}{_CANONICAL[close[0]]}{close_}" if close else None,
        })
    return found
