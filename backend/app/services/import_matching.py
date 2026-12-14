"""Werte aus Tabellen-Importen zuordnen (hocX 1.15, Listen-Import): Personen und Termine eines
Mandanten über Namen, E-Mail bzw. Datum und Titel finden, Datumszellen lesen, Exportschutz
entfernen.

Gemeinsam nutzbar für alle Importe; die Vergleichsform der Namen ist dieselbe wie in der globalen
Suche (``core/text_fold.py``: Gross-/Kleinschreibung, Umlaute und Akzente gleich).

Ergebnis einer Zuordnung ist immer ``ok`` (genau eine Person/ein Termin), ``ambiguous`` (mehrere
Kandidaten, die Person wählt in der Vorschau) oder ``notFound``. Alle Abfragen sind auf den
Mandanten gebunden; Kandidaten tragen nur interne IDs, die Routen geben öffentliche IDs aus.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.content_access import INTERNAL as INTERNAL_LEVEL, effective_level_expr
from app.core.text_fold import fold_text
from app.models import Event, Participant

MAX_CANDIDATES = 8
MAX_TOKENS_PER_CELL = 200
# Personen-/Termin-Werte je Datei (Security-Review 1.15: begrenzt Antwortgrösse der Vorschau)
MAX_TOKENS_PER_FILE = 20_000
MAX_DATE_CHARS = 64
PEOPLE_SEPARATOR = "; "  # wie der Termin-Export (event_table_format.py)

# Formelschutz des CSV-Exports (documents/exports.py, _csv_cell): «'» vor =, +, -, @, Tab, CR -
# beim Import wieder entfernt, damit Export → Import denselben Text ergibt.
_PROTECTED_PREFIXES = ("'=", "'+", "'-", "'@", "'\t", "'\r")
_TRUE_WORDS = {"1", "x", "true", "wahr", "vrai", "vero", "y", "j", "si"}
_FALSE_WORDS = {"", "0", "false", "falsch", "faux", "falso", "nein", "no", "non", "n", "-", "–", "—"}
_EXCEL_EPOCH = date(1899, 12, 30)
# Excel-Seriennummern 1900-01-01 bis 2999-12-31
_EXCEL_SERIAL_MIN, _EXCEL_SERIAL_MAX = 1, 401_768
_RANGE_SEPARATOR = re.compile(r"\s*[–—]\s*|\s+-\s+|\s+bis\s+")
_TIME_PATTERN = re.compile(r"^(\d{1,2})(?:[:.h](\d{2})(?::(\d{2}))?)?\s*(?:uhr|h)?$")
_COMPACT_TIME = re.compile(r"^(\d{1,2})(\d{2})$")
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_ISO_DAY_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})(?::\d{2})?")
# «12.07.2026 – Titel», «12.07.2026 – 18.07.2026 – Titel» (Format des Listen-Exports, auch mit «-»)
_EVENT_CELL = re.compile(r"^(?P<start>[0-9][0-9./-]{3,18}[0-9])(?:\s*[–—-]\s*(?P<end>[0-9][0-9./-]{3,18}[0-9]))?\s*[–—-]\s+(?P<title>.+)$")


def clean_cell(value: object) -> str:
    """Zelltext ohne Rand-Leerzeichen und ohne den Formelschutz des Exports."""
    text = str(value if value is not None else "").strip()
    if text.startswith(_PROTECTED_PREFIXES):
        text = text[1:]
    return text


def match_key(value: str | None) -> str:
    """Vergleichsform eines Namens oder Titels: gefaltet wie die Suche, Kommas als Leerzeichen,
    Leerraum zusammengefasst («Muster, Max» = «muster max»)."""
    return " ".join(fold_text(str(value or "")).replace(",", " ").split())


def split_tokens(value: str, *, dedupe: bool = True) -> list[str]:
    """Mehrere Werte einer Zelle: getrennt mit «;» oder Zeilenumbruch, sonst mit Komma (Export
    der Listen: «Anna Meier, Max Muster»). ``dedupe``: gleiche Schreibweisen («anna», «Anna») nur
    einmal (Listen-Import); der Termin-Import zählt jede Nennung (Hinweise je Wert)."""
    text = clean_cell(value)
    if not text:
        return []
    parts = re.split(r"[;\n]", text) if re.search(r"[;\n]", text) else text.split(",")
    tokens = [" ".join(part.split()) for part in parts if part.strip()]
    if dedupe:
        unique: dict[str, str] = {}
        for token in tokens:
            unique.setdefault(match_key(token) or token, token)
        tokens = list(unique.values())
    return tokens[:MAX_TOKENS_PER_CELL]


def parse_date_value(value: str) -> tuple[date, time | None, date | None]:
    """Datum aus einer Zelle: (Datum, Uhrzeit aus einem Excel-Datum mit Zeit, Enddatum eines
    Zeitraums «12.07.2026 – 18.07.2026» aus dem früheren Export). ValueError bei unbekanntem Format."""
    text = str(value or "").strip()
    if len(text) > MAX_DATE_CHARS:
        # Vor jeder Regex: lange Zellen voller Leerzeichen liessen die Zeitraum-Trennung
        # quadratisch laufen (Security-Review 1.15)
        raise ValueError("date too long")
    parts = _RANGE_SEPARATOR.split(text, maxsplit=1)
    if len(parts) == 2 and parts[0] and parts[1]:
        start, start_time = _single_date(parts[0])
        end, _ = _single_date(parts[1])
        return start, start_time, end
    start, start_time = _single_date(text)
    return start, start_time, None


def _single_date(text: str) -> tuple[date, time | None]:
    text = text.strip()
    # ISO mit Uhrzeit (Excel-Datum mit Zeit, aus der Tabellen-Sandbox als «2026-07-12 18:30»)
    for pattern in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            parsed = datetime.strptime(text, pattern)
        except ValueError:
            continue
        return parsed.date(), parsed.time().replace(second=0) if (parsed.hour or parsed.minute) else None
    for pattern in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%y", "%Y%m%d"):
        try:
            return datetime.strptime(text, pattern).date(), None
        except ValueError:
            continue
    # Excel-Seriennummer (Zelle ohne Datumsformat), optional mit Tagesbruchteil als Uhrzeit
    # Nur fünf- oder sechsstellig (ab 1927): «2026» allein ist kein Datum, sondern ein Fehler.
    if re.fullmatch(r"\d{5,6}(?:[.,]\d+)?", text):
        serial = float(text.replace(",", "."))
        if _EXCEL_SERIAL_MIN <= serial <= _EXCEL_SERIAL_MAX:
            day = _EXCEL_EPOCH + timedelta(days=int(serial))
            minutes = round((serial - int(serial)) * 24 * 60)
            return day, (time(minutes // 60, minutes % 60) if 0 < minutes < 24 * 60 else None)
    raise ValueError("unknown date format")


def parse_time_value(value: str) -> time:
    """Uhrzeit: 18:30, 18.30, 18h30, 1830, 18, 18 Uhr, 18:30:00; Excel-Bruchteil 0.77083."""
    text = str(value or "").strip().casefold()
    if len(text) > MAX_DATE_CHARS:
        raise ValueError("time too long")
    if re.fullmatch(r"0?[.,]\d+", text):
        minutes = round(float(text.replace(",", ".")) * 24 * 60)
        if 0 <= minutes < 24 * 60:
            return time(minutes // 60, minutes % 60)
        raise ValueError("unknown time format")
    compact = _COMPACT_TIME.fullmatch(text)
    match = _TIME_PATTERN.fullmatch(text)
    if compact and not match:
        hours, minutes = int(compact.group(1)), int(compact.group(2))
    elif match:
        hours, minutes = int(match.group(1)), int(match.group(2) or 0)
    else:
        raise ValueError("unknown time format")
    if hours == 24 and minutes == 0:
        hours = 0
    return time(hours, minutes)


def parse_bool_value(value: str, true_words: Iterable[str]) -> bool:
    text = clean_cell(value).casefold()
    if text in _FALSE_WORDS:
        return False
    if text in _TRUE_WORDS or text in {word.casefold() for word in true_words if word}:
        return True
    raise ValueError("unknown boolean")


def parse_day(value: str) -> date:
    """Nur das Datum einer Zelle (Termin-Verknüpfung im Listen-Import), Formate wie parse_date_value."""
    text = str(value or "").strip()
    if len(text) > MAX_DATE_CHARS:
        raise ValueError("date too long")
    return _single_date(text)[0]


def excel_text(value: str) -> str:
    """Text aus einer Excel-Zelle, die Excel als Datum gespeichert hat: die Tabellen-Sandbox liefert
    ISO («2026-07-12», «2026-07-12 18:30»); in Textspalten erscheint es wie eingegeben (TT.MM.JJJJ)."""
    if _ISO_DAY.fullmatch(value):
        return datetime.strptime(value, "%Y-%m-%d").strftime("%d.%m.%Y")
    match = _ISO_DAY_TIME.fullmatch(value)
    if match:
        return f"{datetime.strptime(match.group(1), '%Y-%m-%d').strftime('%d.%m.%Y')} {match.group(2)}"
    return value


def is_event_cell(text: str) -> bool:
    """Zelle im Termin-Format des Listen-Exports («TT.MM.JJJJ – Titel»): Datum und Titel."""
    match = _EVENT_CELL.match(clean_cell(text)) if len(text) <= MAX_DATE_CHARS * 8 else None
    if match is None:
        return False
    try:
        parse_day(match.group("start"))
    except ValueError:
        return False
    return True


def format_day(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value is not None else ""


def event_label(event_date: date | None, event_end_date: date | None, title: str | None) -> str:
    """Wie der Listen-Export (documents/providers/lists.py): «12.07.2026 – 18.07.2026 – Titel»."""
    when = format_day(event_date)
    if event_end_date is not None and event_end_date != event_date:
        when = f"{when} – {format_day(event_end_date)}"
    return f"{when} – {title or ''}".strip(" –")


@dataclass(frozen=True)
class Candidate:
    id: int
    label: str
    inactive: bool = False


@dataclass(frozen=True)
class Match:
    status: str  # "ok" | "ambiguous" | "notFound"
    id: int | None = None
    label: str | None = None
    candidates: tuple[Candidate, ...] = field(default_factory=tuple)


_NOT_FOUND = Match("notFound")


class PersonResolver:
    """Name/E-Mail → Person des Mandanten.

    Gesucht wird nacheinander über: Anzeigename (Spitz-/Übername), «Vorname Nachname»,
    «Nachname Vorname» (auch «Nachname, Vorname»), E-Mail (nur mit Kontaktrecht, wie die Suche),
    zuletzt den Vornamen allein. Eindeutig = genau ein Treffer, oder unter mehreren genau eine aktive
    Person; sonst ``ambiguous`` mit Kandidaten."""

    def __init__(self, db: Session, tenant_id: int, *, by_email: bool = False, first_name_fallback: bool = True) -> None:
        # first_name_fallback=False: nur volle Namen/E-Mail (Termin-Import, wie bis 1.15)
        self._by_email = by_email
        self._first_name_fallback = first_name_fallback
        rows = db.execute(
            select(
                Participant.id, Participant.display_name, Participant.first_name, Participant.last_name,
                Participant.email, Participant.is_active,
            ).where(Participant.tenant_id == tenant_id)
        ).all()
        self._names: dict[str, set[int]] = {}
        self._first: dict[str, set[int]] = {}
        self._emails: dict[str, set[int]] = {}
        self._label: dict[int, str] = {}
        self._full_name: dict[int, str] = {}
        self._active: dict[int, bool] = {}
        for row in rows:
            self._label[row.id] = row.display_name
            self._active[row.id] = bool(row.is_active)
            full = " ".join(part for part in (row.first_name, row.last_name) if part)
            self._full_name[row.id] = full
            keys = {match_key(row.display_name)}
            if row.first_name and row.last_name:
                keys |= {match_key(f"{row.first_name} {row.last_name}"), match_key(f"{row.last_name} {row.first_name}")}
            for key in keys - {""}:
                self._names.setdefault(key, set()).add(row.id)
            first = match_key(row.first_name)
            if first:
                self._first.setdefault(first, set()).add(row.id)
            if row.email:
                self._emails.setdefault(row.email.strip().casefold(), set()).add(row.id)
        self._cache: dict[str, Match] = {}

    def add(self, participant_id: int, display_name: str) -> None:
        """Neu angelegte Person (Import «als Person ohne Login anlegen») für weitere Zeilen."""
        self._label[participant_id] = display_name
        self._active[participant_id] = True
        self._names.setdefault(match_key(display_name), set()).add(participant_id)
        self._cache.clear()

    def knows(self, participant_id: int) -> bool:
        return participant_id in self._label

    def label(self, participant_id: int) -> str:
        return self._label.get(participant_id, "")

    def names(self, ids: Iterable[int]) -> list[str]:
        return [self._label[pid] for pid in ids if pid in self._label]

    def match(self, token: str) -> Match:
        token = clean_cell(token)
        if not token:
            return _NOT_FOUND
        cache_key = token.casefold() if "@" in token else match_key(token)
        if cache_key not in self._cache:
            if "@" in token:
                ids = self._emails.get(cache_key, set()) if self._by_email else set()
            else:
                ids = self._names.get(cache_key, set()) or (self._first.get(cache_key, set()) if self._first_name_fallback else set())
            self._cache[cache_key] = self._result(ids)
        return self._cache[cache_key]

    def _result(self, ids: set[int]) -> Match:
        if not ids:
            return _NOT_FOUND
        if len(ids) > 1:
            active = [pid for pid in ids if self._active.get(pid)]
            if len(active) == 1:
                ids = set(active)
        if len(ids) == 1:
            (pid,) = ids
            return Match("ok", pid, self._label[pid])
        return Match("ambiguous", candidates=self._candidates(ids))

    def _candidates(self, ids: Iterable[int]) -> tuple[Candidate, ...]:
        ordered = sorted(ids, key=lambda pid: (not self._active.get(pid), self._label[pid].casefold(), pid))[:MAX_CANDIDATES]
        labels = [self._label[pid] for pid in ordered]
        result = []
        for pid in ordered:
            label = self._label[pid]
            full = self._full_name.get(pid) or ""
            # Gleicher Anzeigename bei mehreren: den vollen Namen dazu, wenn er sich unterscheidet
            if labels.count(label) > 1 and full and match_key(full) != match_key(label):
                label = f"{label} ({full})"
            result.append(Candidate(pid, label, inactive=not self._active.get(pid)))
        return tuple(result)


class EventResolver:
    """Zellinhalt → Termin des Mandanten: «Datum – Titel» (Format des Listen-Exports), nur Datum
    oder nur Titel. Datum und Titel: Titel ohne Gross-/Kleinschreibung und Akzente; passt kein
    Titel, stehen die Termine dieses Tages zur Auswahl."""

    def __init__(self, db: Session, tenant_id: int) -> None:
        rows = db.execute(
            # K6: Importe ordnen nur Termine bis «intern» zu - Treffer nennen sonst Titel vertraulicher Termine
            select(Event.id, Event.title, Event.event_date, Event.event_end_date).where(
                Event.tenant_id == tenant_id, effective_level_expr(Event) <= INTERNAL_LEVEL)
        ).all()
        self._cache: dict[str, Match] = {}
        self._by_day: dict[date, list[int]] = {}
        self._by_title: dict[str, list[int]] = {}
        self._label: dict[int, str] = {}
        self._day: dict[int, date] = {}
        self._title: dict[int, str] = {}
        for row in rows:
            self._label[row.id] = event_label(row.event_date, row.event_end_date, row.title)
            self._day[row.id] = row.event_date
            self._title[row.id] = match_key(row.title)
            self._by_day.setdefault(row.event_date, []).append(row.id)
            self._by_title.setdefault(match_key(row.title), []).append(row.id)

    def knows(self, event_id: int) -> bool:
        return event_id in self._label

    def label(self, event_id: int) -> str:
        return self._label.get(event_id, "")

    def match(self, text: str) -> Match:
        text = clean_cell(text)
        if not text:
            return _NOT_FOUND
        key = match_key(text)
        if key not in self._cache:
            self._cache[key] = self._match(text)
        return self._cache[key]

    def _match(self, text: str) -> Match:
        day, title = self._split(text)
        if day is not None and title:
            on_day = self._by_day.get(day, [])
            exact = [eid for eid in on_day if self._title[eid] == match_key(title)]
            if exact:
                return self._result(exact)
            return self._result(on_day, force_choice=True) if on_day else _NOT_FOUND
        if day is not None:
            return self._result(self._by_day.get(day, []))
        return self._result(self._by_title.get(match_key(text), []))

    @staticmethod
    def _split(text: str) -> tuple[date | None, str]:
        try:
            return parse_day(text), ""
        except ValueError:
            pass
        match = _EVENT_CELL.match(text)
        if match:
            try:
                return parse_day(match.group("start")), match.group("title").strip()
            except ValueError:
                pass
        return None, text

    def _result(self, ids: list[int], *, force_choice: bool = False) -> Match:
        if not ids:
            return _NOT_FOUND
        if len(ids) == 1 and not force_choice:
            return Match("ok", ids[0], self._label[ids[0]])
        ordered = sorted(ids, key=lambda eid: (self._day[eid], self._label[eid]), reverse=True)[:MAX_CANDIDATES]
        return Match("ambiguous", candidates=tuple(Candidate(eid, self._label[eid]) for eid in ordered))
