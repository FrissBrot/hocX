"""Deterministische Nachprüfungen einer Datenantwort des Assistenten (hocX 1.19).

Ohne Modell, nur lokal auf dem Antworttext:

- ``local_dates``: Kalenderdaten im ISO-Format («2027-01-10», wie die Werkzeuge sie liefern) zeigt hocX im
  Format der App (``formatDate`` im Frontend: TT.MM.JJJJ in allen Sprachen). Läuft vor dem Wiedereinsetzen
  der Platzhalter, ändert also nur den Text des Modells, nie eingesetzte Werte.
- ``contradicts``: die Antwort behauptet eine leere Menge («Es gibt keine Pendenzen …»), stützt sich aber
  selbst auf Zeilen, die ein Werkzeug in dieser Frage geliefert hat (Fehlerbild 1.19: Text «keine»,
  Quellen mehrere Pendenzen). Dann geht die Antwort einmal mit ``DENIAL_NUDGE`` zurück an das Modell.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

_ISO_DATE = re.compile(r"(?<![\w.\-/])(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?(?![\w\-])")


def local_dates(text: str) -> str:
    """ISO-Daten (mit optionaler Uhrzeit) als TT.MM.JJJJ [HH:MM]; ungültige Daten bleiben stehen."""

    def replace(match: re.Match) -> str:
        try:
            day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return match.group(0)
        shown = f"{day.day:02d}.{day.month:02d}.{day.year}"
        return f"{shown} {match.group(4)}" if match.group(4) else shown

    return _ISO_DATE.sub(replace, text or "")


# Behauptung einer leeren Menge im ersten Satz (nur dort steht die Kernaussage; «ohne Fälligkeit» in einer
# Aufzählung ist keine Verneinung). Bewusst eng: «Nein, …» auf eine Ja/Nein-Frage zählt nicht.
_DENIAL = re.compile(
    r"\b(?:es\s+gibt|gibt\s+es|es\s+sind|es\s+wurden|es\s+stehen|es\s+liegen|ich\s+habe|habe\s+ich|ich\s+finde|hocx\s+hat)"
    r"\s+(?:\w+\s+){0,2}?(?:keine|keinen|nichts)\b|^\s*keine\b|\bnichts\s+gefunden\b|\bkeine\s+\w*\s*gefunden\b|"
    r"\bil\s+n['’]y\s+a\s+(?:aucun|aucune|pas\s+de|rien)\b|^\s*aucun(?:e)?\b|\baucun(?:e)?\s+\w+\s+(?:n['’]a|n['’]est|ne\s)|"
    r"\bnon\s+ci\s+sono\b|\bnon\s+c['’]è\s+(?:nessun|niente)|^\s*nessun[oa]?\b|\bnon\s+ho\s+trovato\b|"
    r"\bthere\s+(?:are|is)\s+no\b|\bthere\s+are\s+none\b|^\s*no\s+\w+\s+(?:are|is|were|was|found)\b|\bi\s+found\s+no\b|"
    r"\bnone\s+(?:are|were|is)\b",
    re.IGNORECASE,
)
_FIRST_SENTENCE = re.compile(r"(?<=[^\d\s][.!?])\s+|\n")

DENIAL_NUDGE = (
    "[hocX] Deine Antwort sagt, es gebe nichts, nennt aber Zeilen aus den Werkzeugergebnissen als Quellen. Prüfe die "
    "Ergebnisse noch einmal: Hat ein Werkzeug mit passenden Filtern Zeilen geliefert, sind das die Treffer - zähle sie "
    "auf. «bis» ist immer inklusive (fällig am Datum selbst gehört dazu). Passen die Zeilen wirklich nicht, bleib bei "
    "deiner Aussage und lass sources leer. Antworte nur mit dem JSON nach Schema."
)


def denies(answer: str) -> bool:
    first = _FIRST_SENTENCE.split((answer or "").strip(), maxsplit=1)[0]
    return bool(_DENIAL.search(first))


def contradicts(final: dict[str, Any] | None, delivered_calls: list[list[str]]) -> bool:
    """Schlussantwort verneint, nennt aber gelieferte Zeilen (q…) als Quellen."""
    if not final or not bool(final.get("found")):
        return False
    proposed = final.get("sources") if isinstance(final.get("sources"), list) else []
    delivered = {key for call in delivered_calls for key in call}
    return bool(delivered.intersection(str(item) for item in proposed)) and denies(str(final.get("answer") or ""))
