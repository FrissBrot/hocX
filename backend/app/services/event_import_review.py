"""Prüfung importierter Terminzeilen gegen den Bestand (1.19 I1, Konzept «Import über den Assistenten» 2.5).

Ergänzt die Zeilen aus ``EventService._parse_csv_rows_unchecked`` um:

- **Status** ``ready`` | ``error`` | ``duplicate`` (Vorschau-Filter, Standard-Auswahl).
- **Dubletten:** gleicher Beginn und gleicher bzw. sehr ähnlicher Titel wie ein bestehender Termin, den die
  Person sieht (kein Orakel über vertrauliche Termine), oder wie eine frühere Zeile derselben Datei.
- **Kategorie (Tag, E10):** bekannte Tags in der Schreibweise des Bestands; unbekannte Werte stehen in
  ``new_tags`` und brauchen beim Übernehmen eine ausdrückliche Entscheidung (anlegen, zuordnen, leer).
- **Ort (E10):** freier Text; entspricht er bis auf Gross-/Kleinschreibung, Leerzeichen, Satzzeichen und
  Akzente einem bestehenden Ort, wird dessen Schreibweise vorgeschlagen (nie still ersetzt, nie angelegt).
- **Auswahl beim Übernehmen (E8):** ``apply_selection`` prüft die gewählten Zeilen erneut gegen den Bestand
  (gleichzeitiges Anlegen) und wendet die Entscheidungen an. Fehlerhafte Zeilen sind nie wählbar.

Rechnet nur lokal, ohne Modell, liest nur den eigenen Mandanten (RLS + ``event_read_scope``).
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Event
from app.schemas.event import EVENT_TAG_MAX_LENGTH
from app.services.event_visibility import EventReadScope

# Ab dieser Ähnlichkeit (difflib, normalisierte Titel) gilt ein Titel als «sehr ähnlich»
TITLE_SIMILARITY = 0.88
# Obergrenzen der Bestandsabfragen (Tags/Orte als Vorschlag, nicht als vollständige Liste)
MAX_KNOWN_VALUES = 2000
MAX_DECISIONS = 200
# Rechenlast begrenzen (Security-Review I1): Titel nur bis zu dieser Länge vergleichen, und je Datum
# höchstens so viele Ähnlichkeitsvergleiche - darüber nur noch exakter Abgleich
MAX_TITLE_COMPARE_CHARS = 160
MAX_SIMILARITY_CHECKS_PER_DATE = 400


def normalize_text(value: str | None) -> str:
    """Vergleichsform: ohne Akzente (ä wird a), klein, nur Buchstaben/Ziffern, ein Leerzeichen."""
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value[: MAX_TITLE_COMPARE_CHARS * 2])
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^\w]+", " ", stripped.casefold()).split())


def titles_similar(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if left == right:
        return True
    left, right = left[:MAX_TITLE_COMPARE_CHARS], right[:MAX_TITLE_COMPARE_CHARS]
    shorter, longer = sorted((len(left), len(right)))
    # Obergrenze der Ähnlichkeit aus den Längen (2*kürzer/(beide)): billig vorab ausschliessen
    if 2 * shorter / (shorter + longer) < TITLE_SIMILARITY:
        return False
    matcher = difflib.SequenceMatcher(None, left, right, autojunk=False)
    return matcher.real_quick_ratio() >= TITLE_SIMILARITY and matcher.quick_ratio() >= TITLE_SIMILARITY and matcher.ratio() >= TITLE_SIMILARITY


class _DateIndex:
    """Titel je Datum: exakter Abgleich über ein Set, Ähnlichkeit nur bis zum Deckel je Datum."""

    def __init__(self) -> None:
        self._exact: dict[tuple[date, str], object] = {}
        self._items: dict[date, list[tuple[str, object]]] = {}
        self._checks: dict[date, int] = {}

    def add(self, event_date: date, title: str, value: object) -> None:
        self._exact.setdefault((event_date, title), value)
        self._items.setdefault(event_date, []).append((title, value))

    def find(self, event_date: date, title: str) -> object | None:
        if (event_date, title) in self._exact:
            return self._exact[(event_date, title)]
        for other, value in self._items.get(event_date, []):
            used = self._checks.get(event_date, 0)
            if used >= MAX_SIMILARITY_CHECKS_PER_DATE:
                return None
            self._checks[event_date] = used + 1
            if titles_similar(title, other):
                return value
        return None


class TagDecision(BaseModel):
    action: Literal["create", "map", "clear"]
    tag: str | None = Field(default=None, max_length=EVENT_TAG_MAX_LENGTH)


class EventImportOptions(BaseModel):
    """Auswahl und Entscheidungen der Person beim Übernehmen (E8, E10).

    ``selected_rows`` None = früheres Verhalten (alle Zeilen, eine fehlerhafte verhindert den Import);
    eine Liste = nur diese Zeilen (Teilimport nach ausdrücklicher Wahl)."""

    selected_rows: list[int] | None = Field(default=None, max_length=5000)
    allow_duplicate_rows: list[int] = Field(default_factory=list, max_length=5000)
    # Schlüssel: unbekannter Tag in Vergleichsform (normalize_text), wie ``new_tags[].key`` der Vorschau
    tag_decisions: dict[str, TagDecision] = Field(default_factory=dict, max_length=MAX_DECISIONS)
    apply_location_suggestions: bool = True

    @field_validator("tag_decisions")
    @classmethod
    def _keys(cls, value: dict[str, TagDecision]) -> dict[str, TagDecision]:
        for key in value:
            if len(key) > EVENT_TAG_MAX_LENGTH * 2:
                raise ValueError("tag decision key too long")
        return value


class ImportSelectionError(ValueError):
    """Auswahl oder Entscheidung ungültig: ``code`` für die 400-Antwort (Frontend events.csvImportErrors)."""

    def __init__(self, code: str, **params: str | int) -> None:
        super().__init__(code)
        self.code = code
        self.params = params

    def detail(self) -> dict:
        return {"code": self.code, "message": self.code, "params": dict(self.params)}


@dataclass
class _Known:
    tags: dict[str, str] = field(default_factory=dict)  # Vergleichsform -> Schreibweise im Bestand
    locations: dict[str, str] = field(default_factory=dict)
    existing: _DateIndex = field(default_factory=_DateIndex)  # Datum, norm. Titel -> (Titel, public_id)


def _most_common(db: Session, scope: EventReadScope, column) -> dict[str, str]:
    """Bestehende Werte einer Spalte (sichtbare Termine), je Vergleichsform die häufigste Schreibweise."""
    rows = db.execute(
        select(column, func.count()).where(scope.clause(), column.is_not(None), column != "")
        .group_by(column).order_by(func.count().desc(), column.asc()).limit(MAX_KNOWN_VALUES)
    ).all()
    result: dict[str, str] = {}
    for value, _count in rows:
        key = normalize_text(value)
        if key and key not in result:
            result[key] = value
    return result


def _load_known(db: Session, scope: EventReadScope, dates: set[date]) -> _Known:
    known = _Known(tags=_most_common(db, scope, Event.tag), locations=_most_common(db, scope, Event.location))
    if dates:
        for event_date, title, public_id in db.execute(
            select(Event.event_date, Event.title, Event.public_id).where(scope.clause(), Event.event_date.in_(sorted(dates)))
        ).all():
            known.existing.add(event_date, normalize_text(title), (title, public_id))
    return known


def _row_date(row: dict) -> date | None:
    try:
        return date.fromisoformat(row["event_date"]) if row.get("event_date") else None
    except ValueError:
        return None


def _existing_duplicate(known: _Known, row: dict) -> dict | None:
    event_date = _row_date(row)
    if event_date is None:
        return None
    found = known.existing.find(event_date, normalize_text(row.get("title")))
    if found is None:
        return None
    existing_title, public_id = found
    return {"kind": "existing", "event_id": str(public_id), "title": existing_title[:200], "event_date": event_date.isoformat()}


def review_rows(db: Session, rows: list[dict], *, scope: EventReadScope) -> dict:
    """Status, Dubletten, Tag- und Ortsabgleich für die Vorschau. Ändert ``rows`` an Ort und Stelle und
    gibt die Zusatzangaben der Vorschau zurück (``new_tags``, ``known_tags``, ``duplicate_count``)."""
    dates = {d for d in (_row_date(row) for row in rows if not row.get("error")) if d is not None}
    known = _load_known(db, scope, dates)
    seen = _DateIndex()
    new_tags: dict[str, dict] = {}
    duplicate_count = 0
    for row in rows:
        row["duplicate"] = None
        row["location_suggestion"] = None
        row["tag_new"] = False
        row["tag_key"] = None
        if row.get("error"):
            row["status"] = "error"
            continue
        tag = row.get("tag")
        if tag:
            key = normalize_text(tag)
            if key in known.tags:
                row["tag"] = known.tags[key]
            elif key:
                row["tag_new"] = True
                row["tag_key"] = key
                entry = new_tags.setdefault(key, {"key": key, "value": tag, "count": 0})
                entry["count"] += 1
        location = row.get("location")
        if location:
            suggestion = known.locations.get(normalize_text(location))
            if suggestion and suggestion != location:
                row["location_suggestion"] = suggestion
        duplicate = _existing_duplicate(known, row)
        event_date = _row_date(row)
        title = normalize_text(row.get("title"))
        if duplicate is None and event_date is not None:
            seen_row = seen.find(event_date, title)
            if seen_row is not None:
                duplicate = {"kind": "file", "row_number": seen_row}
        if event_date is not None:
            seen.add(event_date, title, row["row_number"])
        row["duplicate"] = duplicate
        row["status"] = "duplicate" if duplicate else "ready"
        duplicate_count += 1 if duplicate else 0
    return {
        "new_tags": list(new_tags.values()),
        "known_tags": sorted(known.tags.values(), key=str.casefold)[:MAX_KNOWN_VALUES],
        "duplicate_count": duplicate_count,
    }


@dataclass
class Selection:
    rows: list[dict]
    skipped_rows: int
    skipped_duplicate_rows: list[int]


def apply_selection(db: Session, rows: list[dict], options: EventImportOptions | None, *, scope: EventReadScope) -> Selection:
    """Zeilen, die angelegt werden: ohne ``options`` alle (eine fehlerhafte bricht ab, wie bisher);
    sonst nur die gewählten, mit erneuter Dublettenprüfung und den Entscheidungen der Person."""
    if options is None or options.selected_rows is None:
        for row in rows:
            if row.get("error"):
                raise ValueError(row["error"])
        return Selection(rows=list(rows), skipped_rows=0, skipped_duplicate_rows=[])

    review_rows(db, rows, scope=scope)
    known_tags = _most_common(db, scope, Event.tag)
    selected = set(options.selected_rows)
    allowed = set(options.allow_duplicate_rows)
    for row in rows:
        if row["row_number"] in selected and row.get("error"):
            raise ImportSelectionError("import_selected_row_invalid", row=row["row_number"])
    chosen: list[dict] = []
    skipped_duplicates: list[int] = []
    accepted = _DateIndex()
    for row in rows:
        if row["row_number"] not in selected:
            continue
        event_date = _row_date(row)
        title = normalize_text(row.get("title"))
        is_duplicate = (row.get("duplicate") or {}).get("kind") == "existing" or (
            event_date is not None and accepted.find(event_date, title) is not None
        )
        if is_duplicate and row["row_number"] not in allowed:
            # Gibt es (inzwischen) schon und wurde nicht ausdrücklich gewünscht: auslassen und melden
            skipped_duplicates.append(row["row_number"])
            continue
        if row.get("tag_new"):
            key = normalize_text(row["tag"])
            decision = options.tag_decisions.get(key)
            if decision is None:
                raise ImportSelectionError("import_tag_decision_missing", tag=row["tag"][:EVENT_TAG_MAX_LENGTH])
            if decision.action == "clear":
                row["tag"] = None
            elif decision.action == "map":
                target = known_tags.get(normalize_text(decision.tag))
                if target is None:
                    raise ImportSelectionError("import_tag_decision_invalid", tag=row["tag"][:EVENT_TAG_MAX_LENGTH])
                row["tag"] = target
        if options.apply_location_suggestions and row.get("location_suggestion"):
            row["location"] = row["location_suggestion"]
        if event_date is not None:
            accepted.add(event_date, title, True)
        chosen.append(row)
    return Selection(rows=chosen, skipped_rows=len(rows) - len(chosen), skipped_duplicate_rows=skipped_duplicates)
