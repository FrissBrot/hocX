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

import unicodedata
from datetime import time
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Participant
from app.services import import_matching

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

# Werte lesen und Personen zuordnen: gemeinsame Quelle für alle Tabellen-Importe
# (services/import_matching.py, auch Listen-Import); hier nur die Termin-eigenen Grenzen.
PEOPLE_SEPARATOR = import_matching.PEOPLE_SEPARATOR
MAX_DATE_CHARS = import_matching.MAX_DATE_CHARS
MAX_PEOPLE_PER_CELL = import_matching.MAX_TOKENS_PER_CELL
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


# ── Werte lesen (import_matching.py) ─────────────────────────────────────────────────────────

clean_text = import_matching.clean_cell
parse_date_value = import_matching.parse_date_value
parse_time_value = import_matching.parse_time_value
parse_bool_value = import_matching.parse_bool_value


def split_people(value: str) -> list[str]:
    """Personen einer Zelle (import_matching.split_tokens), jede Nennung einzeln."""
    return import_matching.split_tokens(value, dedupe=False)


def format_time(value: time | None) -> str:
    return value.strftime("%H:%M") if value is not None else ""


format_day = import_matching.format_day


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


# Darstellung eines Felds in der Spaltenliste (Format-Texte im Frontend: importFormat.kinds.<format>)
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
    from app.services import content_access

    def most_common(column) -> str | None:
        return db.scalar(
            # Nur Termine bis «intern» (K7): Beispielwerte erscheinen ohne Prüfung der Person
            select(column).where(
                Event.tenant_id == tenant_id, column.is_not(None), column != "",
                content_access.effective_level_expr(Event) <= content_access.INTERNAL,
            )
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
