"""Tabellenformat der Termine für Import und Export (hocX 1.15).

Export (CSV/Excel aus dem Export-Dialog der Terminseite), Beispieldatei und Import sprechen
dieselben Spalten: Export → in Excel bearbeiten → Import funktioniert ohne Umbenennen.

- Spaltenköpfe kommen aus ``documentPdf.eventImport.col.<feld>`` (Dokumentsprache bzw. Sprache der
  Person); Spezialfelder tragen den eigenen Namen des Mandanten (event_field_config), ausgeblendete
  Spezialfelder fehlen im Export und in der Vorlage und werden beim Import nicht zugeordnet.
- Der Import erkennt die Köpfe aller Sprachen, die früheren Importnamen (Datum, Teilnehmer, …) und
  die Spalten des früheren Tabellenexports (Datum als Zeitraum, Organisation, Abgesagt).
- Werte: Datum TT.MM.JJJJ (Import auch ISO, TT/MM/JJJJ, Excel-Seriennummer), Uhrzeit HH:MM,
  Personen als Namen mit «; » getrennt (Import auch E-Mail), Abgesagt «ja» oder leer.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Participant

# Reihenfolge = Spaltenreihenfolge in Export und Vorlage
FIELD_KINDS: dict[str, str] = {
    "title": "text",
    "event_date": "date",
    "event_end_date": "date",
    "start_time": "time",
    "end_time": "time",
    "tag": "text",
    "location": "text",
    "description": "text",
    "program": "text",
    "participant_count": "count",
    "is_cancelled": "bool",
    "organizer_ids": "people",
    "leadership_ids": "people",
    "participant_ids": "people",
    "spezial1_ids": "people",
    "spezial2_ids": "people",
    "spezial3_ids": "people",
    "spezial_text1": "text",
    "spezial_text2": "text",
    "spezial_text3": "text",
    "spezial_time1": "time",
    "spezial_time2": "time",
    "spezial_count1": "count",
    "spezial_count2": "count",
    "spezial_count3": "count",
}
FIELDS = tuple(FIELD_KINDS)
PEOPLE_FIELDS = tuple(field for field, kind in FIELD_KINDS.items() if kind == "people")

# Frühere Importnamen (bis 1.14) und Spalten des früheren Tabellenexports (documentPdf col.*):
# bestehende Dateien werden weiter erkannt. «Teilnehmer»/«Teilnehmende» war immer die Zahl.
LEGACY_ALIASES: dict[str, tuple[str, ...]] = {
    "event_date": ("event_date", "startdatum", "start_datum", "datum", "date", "startdate"),
    "event_end_date": ("event_end_date", "enddatum", "end_datum", "endedatum", "enddate"),
    "tag": ("tag", "kategorie", "kategorietag"),
    "title": ("title", "titel", "name"),
    "description": ("description", "beschreibung", "details", "notiz"),
    "participant_count": ("participant_count", "teilnehmerzahl", "teilnehmer", "tn", "anzahl"),
    "start_time": ("start_time", "startzeit", "uhrzeit", "zeit", "von"),
    "end_time": ("end_time", "endzeit", "bis"),
    "location": ("location", "ort"),
    "is_cancelled": ("is_cancelled", "cancelled"),
}
# documentPdf-Schlüssel des früheren Tabellenexports je Feld (in allen Sprachen erkannt)
LEGACY_EXPORT_KEYS: dict[str, tuple[str, ...]] = {
    "event_date": ("col.date",),
    "tag": ("col.tags",),
    "title": ("col.title",),
    "description": ("col.description",),
    "participant_count": ("col.participants",),
    "location": ("col.location",),
    "organizer_ids": ("col.organizers",),
    "is_cancelled": ("col.cancelled",),
    "spezial_count1": ("col.spezialCount1",),
    "spezial_count2": ("col.spezialCount2",),
    "spezial_count3": ("col.spezialCount3",),
}

# Formelschutz des CSV-Exports (documents/exports.py, _csv_cell): «'» vor =, +, -, @ - beim
# Import wieder entfernt, damit z. B. eine Markdown-Liste «- Punkt» unverändert zurückkommt.
_PROTECTED_PREFIXES = ("'=", "'+", "'-", "'@", "'\t", "'\r")
_TRUE_WORDS = {"1", "x", "true", "wahr", "vrai", "vero", "y", "j", "si"}
_FALSE_WORDS = {"", "0", "false", "falsch", "faux", "falso", "nein", "no", "non", "n", "-", "–", "—"}
_EXCEL_EPOCH = date(1899, 12, 30)
# Excel-Seriennummern 1900-01-01 bis 2999-12-31 (Datumsbereich der Termine)
_EXCEL_SERIAL_MIN, _EXCEL_SERIAL_MAX = 1, 401_768
_RANGE_SEPARATOR = re.compile(r"\s*[–—]\s*|\s+-\s+|\s+bis\s+")
_TIME_PATTERN = re.compile(r"^(\d{1,2})(?:[:.h](\d{2})(?::(\d{2}))?)?\s*(?:uhr|h)?$")
_COMPACT_TIME = re.compile(r"^(\d{1,2})(\d{2})$")
PEOPLE_SEPARATOR = "; "
# Obergrenzen gegen Aufblähen (Security-Review 1.15): Länge einer Datums-/Zeitzelle, Personen je
# Zelle und Hinweise je Zeile
MAX_DATE_CHARS = 64
MAX_PEOPLE_PER_CELL = 200
MAX_WARNINGS_PER_ROW = 10


def normalize_header(value: str) -> str:
    """Vergleichsform eines Spaltenkopfs (wie tabular_import.normalize_header)."""
    decomposed = unicodedata.normalize("NFKD", str(value).casefold())
    return "".join(char for char in decomposed if char.isalnum())


def _special_alias(field_config, field: str) -> str:
    setting = getattr(field_config, field, None) if field_config is not None else None
    return setting.label.strip() if setting is not None and setting.label else ""


def is_hidden(field_config, field: str) -> bool:
    setting = getattr(field_config, field, None) if field_config is not None else None
    return bool(setting is not None and setting.hidden)


def visible_fields(field_config) -> list[str]:
    return [field for field in FIELDS if not is_hidden(field_config, field)]


def header_labels(strings: dict[str, str], field_config) -> dict[str, str]:
    """Spaltenkopf je sichtbarem Feld. Ein eigener Name eines Spezialfelds gilt, solange er mit
    keinem anderen Kopf zusammenfällt (sonst bliebe die Spalte beim Import nicht eindeutig)."""
    defaults = {field: strings.get(f"eventImport.col.{field}", field) for field in FIELDS}
    taken = {normalize_header(label) for label in defaults.values()}
    labels: dict[str, str] = {}
    for field in visible_fields(field_config):
        alias = _special_alias(field_config, field)
        if alias and normalize_header(alias) not in taken:
            labels[field] = alias
            taken.add(normalize_header(alias))
        else:
            labels[field] = defaults[field]
    return labels


def import_aliases(all_strings: Iterable[dict[str, str]], field_config) -> dict[str, list[str]]:
    """Erkannte Spaltenköpfe je Feld (ohne ausgeblendete Spezialfelder): eigener Name des
    Mandanten, Köpfe aller Sprachen, Feldname, frühere Namen. Reihenfolge = Vorrang."""
    strings_list = list(all_strings)
    aliases: dict[str, list[str]] = {}
    for field in visible_fields(field_config):
        names: list[str] = []
        alias = _special_alias(field_config, field)
        if alias:
            names.append(alias)
        names += [strings.get(f"eventImport.col.{field}", "") for strings in strings_list]
        names.append(field)
        names += LEGACY_ALIASES.get(field, ())
        for key in LEGACY_EXPORT_KEYS.get(field, ()):
            names += [strings.get(key, "") for strings in strings_list]
        aliases[field] = [name for name in dict.fromkeys(names) if name]
    return aliases


def resolve_columns(headers: list[str], aliases: dict[str, list[str]], explicit_map: dict[str, str] | None) -> dict[str, str]:
    """Feld → Spaltenkopf. Eine ausdrückliche Zuordnung gilt (leer = nicht zuordnen); sonst
    erkennt der Import die Spalte am Kopf. Jede Spalte gehört höchstens zu einem Feld: genaue
    Köpfe (Sprachen, eigener Name) gehen vor früheren Namen."""
    if explicit_map is not None:
        known = set(headers)
        return {field: explicit_map[field] for field in aliases if explicit_map.get(field) in known}
    by_normalized: dict[str, str] = {}
    for header in headers:
        by_normalized.setdefault(normalize_header(header), header)
    resolved: dict[str, str] = {}
    used: set[str] = set()
    # Zwei Durchgänge: zuerst die eigentlichen Köpfe (alle Felder), dann die früheren Namen -
    # so gewinnt z. B. «Teilnehmer (Namen)» die Personen und «Teilnehmer» bleibt die Zahl.
    for legacy in (False, True):
        for field, names in aliases.items():
            if field in resolved:
                continue
            legacy_names = set(LEGACY_ALIASES.get(field, ())) | {field}
            for name in names:
                if (name in legacy_names) != legacy:
                    continue
                header = by_normalized.get(normalize_header(name))
                if header and header not in used:
                    resolved[field] = header
                    used.add(header)
                    break
    return resolved


# ── Werte lesen ─────────────────────────────────────────────────────────────────────────────


def clean_text(value: str) -> str:
    text = str(value or "").strip()
    if text.startswith(_PROTECTED_PREFIXES):
        text = text[1:]
    return text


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
    text = clean_text(value).casefold()
    if text in _FALSE_WORDS:
        return False
    if text in _TRUE_WORDS or text in {word.casefold() for word in true_words if word}:
        return True
    raise ValueError("unknown boolean")


def split_people(value: str) -> list[str]:
    """Personen einer Zelle: getrennt mit «;» oder Zeilenumbruch, sonst mit Komma."""
    text = clean_text(value)
    if not text:
        return []
    parts = re.split(r"[;\n]", text) if re.search(r"[;\n]", text) else text.split(",")
    return [" ".join(part.split()) for part in parts if part.strip()][:MAX_PEOPLE_PER_CELL]


def format_time(value: time | None) -> str:
    return value.strftime("%H:%M") if value is not None else ""


def format_day(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value is not None else ""


# ── Personen zuordnen ───────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PersonMatch:
    participant_id: int | None
    display_name: str | None
    status: str  # "ok" | "notFound" | "ambiguous"


class PersonIndex:
    """Zuordnung Name/E-Mail → Person des Mandanten. Eindeutig heisst: genau eine Person mit
    diesem Namen (Anzeigename, «Vorname Nachname» oder «Nachname Vorname», ohne Gross-/Klein-
    schreibung) bzw. dieser E-Mail (nur mit Kontaktrecht); sonst genau eine aktive unter mehreren Treffern."""

    def __init__(self, db: Session, tenant_id: int, *, by_email: bool = False) -> None:
        # E-Mail-Suche nur mit participants.contacts (wie die Suche, search.py): sonst liesse sich
        # prüfen, wem eine Adresse gehört
        self._by_email = by_email
        rows = db.execute(
            select(Participant.id, Participant.display_name, Participant.first_name, Participant.last_name, Participant.email, Participant.is_active)
            .where(Participant.tenant_id == tenant_id)
        ).all()
        self._names: dict[str, set[int]] = {}
        self._emails: dict[str, set[int]] = {}
        self._display: dict[int, str] = {}
        self._active: dict[int, bool] = {}
        for row in rows:
            self._display[row.id] = row.display_name
            self._active[row.id] = bool(row.is_active)
            keys = {_name_key(row.display_name)}
            if row.first_name and row.last_name:
                keys |= {_name_key(f"{row.first_name} {row.last_name}"), _name_key(f"{row.last_name} {row.first_name}")}
            for key in keys - {""}:
                self._names.setdefault(key, set()).add(row.id)
            if row.email:
                self._emails.setdefault(row.email.strip().casefold(), set()).add(row.id)

    def match(self, token: str) -> PersonMatch:
        token = token.strip()
        if "@" in token:
            candidates = self._emails.get(token.casefold(), set()) if self._by_email else set()
        else:
            candidates = self._names.get(_name_key(token), set())
        if len(candidates) > 1:
            active = [pid for pid in candidates if self._active.get(pid)]
            candidates = set(active) if len(active) == 1 else candidates
        if not candidates:
            return PersonMatch(None, None, "notFound")
        if len(candidates) > 1:
            return PersonMatch(None, None, "ambiguous")
        (participant_id,) = candidates
        return PersonMatch(participant_id, self._display[participant_id], "ok")

    def names(self, ids: Iterable[int]) -> list[str]:
        return [self._display[pid] for pid in ids if pid in self._display]


def _name_key(value: str | None) -> str:
    return " ".join(str(value or "").casefold().split())


# ── Export und Vorlage ──────────────────────────────────────────────────────────────────────


def _int_ids(values) -> list[int]:
    return [int(value) for value in (values or []) if str(value).isdigit()]


def export_rows(db: Session, tenant_id: int, events: list, strings: dict[str, str], field_config) -> list[list[str]]:
    """Kopfzeile plus eine Zeile je Termin, alle Felder im Importformat."""
    labels = header_labels(strings, field_config)
    fields = list(labels)
    ids = {pid for event in events for field in PEOPLE_FIELDS if field in labels for pid in _int_ids(getattr(event, field, None))}
    names: dict[int, str] = {}
    if ids:
        names = dict(db.execute(select(Participant.id, Participant.display_name).where(Participant.tenant_id == tenant_id, Participant.id.in_(ids))).all())
    yes = strings.get("eventImport.yes", "x")
    rows = [[labels[field] for field in fields]]
    for event in events:
        row: list[str] = []
        for field in fields:
            value = getattr(event, field, None)
            kind = FIELD_KINDS[field]
            if kind == "date":
                row.append(format_day(value))
            elif kind == "time":
                row.append(format_time(value))
            elif kind == "count":
                row.append("" if value is None else str(max(0, int(value))))
            elif kind == "bool":
                row.append(yes if value else "")
            elif kind == "people":
                row.append(PEOPLE_SEPARATOR.join(names[pid] for pid in _int_ids(value) if pid in names))
            else:
                row.append(str(value or ""))
        rows.append(row)
    return rows


# Darstellung eines Felds in der Spaltenliste (Format-Texte im Frontend: common.importFormat.kinds.<format>)
_FORMAT_OVERRIDES = {"tag": "tag", "description": "markdown", "program": "markdown"}
REQUIRED_FIELDS = ("title", "event_date")


def column_spec(strings: dict[str, str], field_config) -> list[dict]:
    """Spaltendefinition für Beispiel, Vorlage und Hilfe: Feld, Spaltenkopf, Format, Pflicht.
    Dieselbe Quelle wie Import (import_aliases) und Export (export_rows)."""
    return [
        {"field": field, "header": header, "format": _FORMAT_OVERRIDES.get(field, FIELD_KINDS[field]), "required": field in REQUIRED_FIELDS}
        for field, header in header_labels(strings, field_config).items()
    ]


def org_examples(db: Session, tenant_id: int, *, people_allowed: bool) -> dict[str, str]:
    """Beispielwerte aus der eigenen Organisation: häufigster Tag und Standort der Termine und
    (nur mit participants.read) ein aktiver Personenname. Fehlt etwas, gelten neutrale Werte."""
    from sqlalchemy import func

    from app.models import Event

    def most_common(column) -> str | None:
        return db.scalar(
            select(column).where(Event.tenant_id == tenant_id, column.is_not(None), column != "")
            .group_by(column).order_by(func.count().desc(), column.asc()).limit(1)
        )

    result: dict[str, str] = {}
    tag = most_common(Event.tag)
    if tag and len(tag) <= 100:
        result["tag"] = tag
    location = most_common(Event.location)
    if location and len(location) <= 200:
        result["location"] = location
    if people_allowed:
        name = db.scalar(
            select(Participant.display_name).where(Participant.tenant_id == tenant_id, Participant.is_active.is_(True))
            .order_by(Participant.display_name.asc(), Participant.id.asc()).limit(1)
        )
        if name:
            result["person"] = name
    return result


def example_rows(strings: dict[str, str], field_config, *, year: int, org: dict[str, str] | None = None, person: bool = False) -> list[list[str]]:
    """Zwei Beispielzeilen (eintägige Sitzung mit Zeiten, mehrtägiges Lager) in Spaltenreihenfolge.
    ``org``: Werte der eigenen Organisation; ``person``: Personenspalte mit einem Namen füllen
    (Name aus ``org`` oder neutraler Platzhalter) - nur für die Anzeige, nicht für die Datei."""
    org = org or {}
    labels = header_labels(strings, field_config)
    person_name = org.get("person") or strings.get("eventImport.examplePerson", "")
    examples = [
        {
            "title": strings.get("eventImport.example1.title", ""),
            "event_date": f"05.05.{year}",
            "start_time": "19:30",
            "end_time": "21:30",
            "tag": org.get("tag") or strings.get("eventImport.example1.tag", ""),
            "location": org.get("location") or strings.get("eventImport.example1.location", ""),
            "description": strings.get("eventImport.example1.description", ""),
            "program": strings.get("eventImport.example1.program", ""),
            "participant_count": "12",
            "organizer_ids": person_name if person else "",
        },
        {
            "title": strings.get("eventImport.example2.title", ""),
            "event_date": f"10.07.{year}",
            "event_end_date": f"24.07.{year}",
            "tag": strings.get("eventImport.example2.tag", ""),
            "location": strings.get("eventImport.example2.location", ""),
            "description": strings.get("eventImport.example2.description", ""),
            "participant_count": "42",
            "spezial_count1": "30",
        },
    ]
    return [[example.get(field, "") for field in labels] for example in examples]


def template_rows(strings: dict[str, str], field_config, *, year: int, org: dict[str, str] | None = None) -> list[list[str]]:
    """Beispieldatei: Kopfzeile plus Beispielzeilen, ohne Personennamen (die Datei verlässt den
    Server unverschlüsselt)."""
    return [list(header_labels(strings, field_config).values())] + example_rows(strings, field_config, year=year, org=org)
