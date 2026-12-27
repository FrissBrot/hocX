"""Termine aus beliebigen Listen deuten (1.19 I2): Excel/CSV ohne hocX-Format und eingefügter Text (E13).

Ablauf, ganz lokal und ohne Modell (Konzept «Import über den Assistenten» 2.4, 3.2, 3.4):

1. **Raster** - Zeilen und Zellen der Datei (Tabellen-Sandbox ``tabular_import``) bzw. Zeilen des Texts
   (Tabulatoren = Spalten, eingefügt aus Excel).
2. **Kopfzeile** suchen (erste Zeile mit mindestens zwei bekannten Spaltenwörtern in vier Sprachen);
   Titel- und Leerzeilen darüber liefern Jahr-Hinweise («Jahresprogramm 2027»).
3. **Spalten** nach Kopf und Inhalt einordnen: Datum, Wochentag, Uhrzeit (Beginn/Ende), Titel, Ort,
   Tag (Kategorie), Beschreibung, Personen. Ohne Datumsspalte wird jede Zeile als freie Zeile gelesen.
4. **Zeilen** deuten: Monats-Überschriften («März», «mars 2027») ergänzen Tage ohne Monat; Datum/Zeit
   nach ``event_free_parse``; Wiederholungen («jeden Dienstag bis 30.6.») werden zu Einzelterminen.
5. **Jahr** für die ganze Liste in fester Reihenfolge: Hinweis in Überschrift/Dateiname → Wochentag passt
   nur zu einem Jahr → nächstes Vorkommen ab heute (liegt es weniger als 60 Tage zurück: Rückfrage);
   Jahreswechsel innerhalb der Liste (Monat fällt) zählt hoch.

Ergebnis ist ein **Vorschlag** (``Proposal``): eine Tabelle mit hocX-Feldern (ISO-Datum, HH:MM), dazu je
Zeile Herkunft, Annahmen und Gründe für «unsicher», offene Fragen (Jahr, Ende einer Wiederholung) und die
Wiederholungen als Gruppen. Geprüft und angelegt wird über den bestehenden Termin-Import (I1:
``EventService.preview_table`` / ``import_table`` mit Auswahl). Nichts wird gespeichert.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, time, timedelta

from app.services import event_free_parse as fp

# Grenzen (zusätzlich zu den Tabellen-Grenzen 2000 Zeilen / 50 Spalten / 1000 Zeichen)
MAX_TEXT_CHARS = 50_000
MAX_TEXT_LINES = 2000
MAX_RESULT_ROWS = 2000
# Rechenlast (Security-Review I2): Zeichen im ganzen Raster, Stichprobe für die Spalten-Einordnung,
# Spalten und Zellen wie der Tabellen-Import
MAX_GRID_CHARS = 300_000
CLASSIFY_SAMPLE_ROWS = 200
MAX_GRID_COLUMNS = 50
MAX_GRID_CELL_CHARS = 1000
HEADER_SCAN_ROWS = 20
RAW_PREVIEW_CHARS = 300
# Rückfrage statt Annahme, wenn das nächste Vorkommen erst kürzlich war (Konzept 3.2, Regel 3)
RECENT_PAST_DAYS = 60
# «unsicher», wenn ein Termin so weit weg liegt (meist falsches Jahr)
FAR_PAST_DAYS = 365
FAR_FUTURE_DAYS = 3 * 366

# Felder der Ergebnistabelle (Spaltenköpfe = Feldnamen, Zuordnung 1:1)
FIELDS = ("event_date", "event_end_date", "start_time", "end_time", "title", "location", "tag", "description",
          "organizer_ids", "leadership_ids", "participant_ids")

_HEADER_WORDS: dict[str, tuple[str, ...]] = {
    "date": ("datum", "daten", "wann", "termin", "date", "dates", "quand", "data", "date e ora", "quando", "when", "day", "jour", "giorno", "tag datum"),
    "end_date": ("bis datum", "enddatum", "ende datum", "date de fin", "data fine", "end date", "bis am", "jusqu'au"),
    "weekday": ("wochentag", "tag", "wt", "jour de la semaine", "giorno della settimana", "weekday", "day of week"),
    "time": ("zeit", "uhrzeit", "zeiten", "von", "beginn", "start", "ab", "heure", "heures", "horaire", "debut", "ora", "orario", "inizio", "time", "from"),
    "end_time": ("bis", "ende", "schluss", "fin", "fine", "end", "to", "until"),
    "title": ("anlass", "was", "programm", "titel", "title", "titre", "titolo", "evenement", "event", "veranstaltung", "aktivitat", "aktivitaet",
              "activite", "attivita", "thema", "sujet", "tema", "quoi", "cosa", "what", "bezeichnung", "name", "anlassname", "programmpunkt"),
    "location": ("ort", "wo", "treffpunkt", "lieu", "ou", "luogo", "dove", "location", "where", "place", "venue", "standort", "rendez-vous",
                 "lokal", "raum", "salle", "sala", "room", "adresse"),
    "tag": ("stufe", "gruppe", "abteilung", "kategorie", "category", "categorie", "categoria", "groupe", "gruppo", "group", "typ", "art", "type", "tag"),
    "description": ("bemerkung", "bemerkungen", "details", "info", "infos", "mitnehmen", "beschreibung", "description", "remarque", "remarques",
                    "note", "notes", "osservazioni", "descrizione", "commento", "comments", "hinweis", "hinweise", "a prendre", "da portare", "bring"),
    "leadership_ids": ("leitung", "verantwortlich", "verantwortliche", "wer", "responsable", "responsables", "qui", "responsabile", "chi", "lead",
                       "leader", "who", "hauptleitung", "leiter", "leiterin", "kontakt", "contact", "contatto"),
}
_HEADER_LOOKUP: dict[str, str] = {}
for _role, _words in _HEADER_WORDS.items():
    for _word in _words:
        _HEADER_LOOKUP.setdefault(_word, _role)


def key(value: str | None) -> str:
    """Vergleichsform für Orte und Tags: ohne Akzente, klein, nur Buchstaben/Ziffern (wie die Vorschau)."""
    return " ".join(re.sub(r"[^\w]+", " ", fp.fold(value or "")).split())


def _header_role(cell: str) -> str | None:
    key = fp.fold(cell).strip(" :.*")
    return _HEADER_LOOKUP.get(key)


# ── Ergebnis ──────────────────────────────────────────────────────────────────────────────────


@dataclass
class Note:
    code: str
    params: dict[str, str | int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"code": self.code, "params": dict(self.params)}


@dataclass
class ProposalRow:
    source_row: int
    raw: str
    start: fp.PartialDate | None = None
    end: fp.PartialDate | None = None
    resolved_start: date | None = None
    resolved_end: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    overnight: bool = False
    title: str | None = None
    location: str | None = None
    tag: str | None = None
    description: str | None = None
    people: dict[str, str] = field(default_factory=dict)
    series_id: str | None = None
    uncertain: list[Note] = field(default_factory=list)
    assumed_year: bool = False
    date_error: str | None = None
    ambiguous_date: bool = False
    # Datum aus einer Monats-Überschrift ergänzt
    month_from_heading: bool = False

    def cells(self) -> list[str]:
        values = {
            "event_date": self.resolved_start.isoformat() if self.resolved_start else ("?" if self.date_error else ""),
            "event_end_date": self.resolved_end.isoformat() if self.resolved_end and self.resolved_end != self.resolved_start else "",
            "start_time": self.start_time.strftime("%H:%M") if self.start_time else "",
            "end_time": self.end_time.strftime("%H:%M") if self.end_time else "",
            "title": self.title or "",
            "location": self.location or "",
            "tag": self.tag or "",
            "description": self.description or "",
            **{key: self.people.get(key, "") for key in ("organizer_ids", "leadership_ids", "participant_ids")},
        }
        return [values[name][:1000] for name in FIELDS]


@dataclass
class Series:
    id: str
    label: str
    source_row: int
    weekday: int | None
    interval_weeks: int
    nth: int | None
    start: date | None
    end: date | None
    count: int = 0
    # missing_start | missing_end | too_many | end_before_start
    problem: str | None = None
    has_exception: bool = False

    def as_dict(self) -> dict:
        return {
            "id": self.id, "label": self.label[:RAW_PREVIEW_CHARS], "source_row": self.source_row, "weekday": self.weekday,
            "interval_weeks": self.interval_weeks, "nth": self.nth, "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None, "count": self.count, "problem": self.problem,
            "has_exception": self.has_exception,
        }


@dataclass
class Proposal:
    source: str
    rows: list[ProposalRow] = field(default_factory=list)
    series: list[Series] = field(default_factory=list)
    assumptions: list[Note] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)
    ignored_rows: int = 0
    columns: list[dict] = field(default_factory=list)
    year: int | None = None
    year_source: str | None = None

    def table(self) -> tuple[list[str], list[list[str]]]:
        return list(FIELDS), [row.cells() for row in self.rows]


@dataclass
class Answers:
    """Antworten der Person auf Rückfragen (zustandslos: kommen mit der nächsten Deutung mit)."""

    year: int | None = None
    series: dict[str, tuple[date | None, date | None]] = field(default_factory=dict)


# ── Raster ────────────────────────────────────────────────────────────────────────────────────


def grid_from_text(text: str) -> list[list[str]]:
    """Zeilen eines eingefügten Texts; mit Tabulatoren (aus Excel kopiert) als Spalten."""
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError("text_too_long")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) > MAX_TEXT_LINES:
        raise ValueError("text_too_many_lines")
    tabbed = sum(1 for line in lines if "\t" in line) >= max(2, len([line for line in lines if line.strip()]) // 2)
    grid = [line.split("\t") if tabbed else [line] for line in lines]
    if any(len(row) > MAX_GRID_COLUMNS for row in grid):
        raise ValueError("too_many_columns")
    return [[cell[:MAX_GRID_CELL_CHARS] for cell in row] for row in grid]


# ── Deutung ───────────────────────────────────────────────────────────────────────────────────


@dataclass
class _Columns:
    roles: dict[int, str]
    header_index: int | None


def _find_header(grid: list[list[str]]) -> int | None:
    for index, row in enumerate(grid[:HEADER_SCAN_ROWS]):
        roles = [_header_role(cell) for cell in row if cell.strip()]
        if sum(1 for role in roles if role) >= 2 and len([role for role in roles if role]) >= len(roles) / 2:
            return index
    return None


def _is_date_cell(value: str) -> bool:
    try:
        return fp.find_date(value) is not None or fp.parse_day_only(value) is not None
    except fp.DateError:
        return True


def _is_time_cell(value: str) -> bool:
    try:
        if fp.find_date(value) is not None:
            return False
    except fp.DateError:
        return False
    span = fp.find_time(value, column=True)
    return span is not None and (span.all_day or span.start is not None or span.end is not None)


def _is_weekday_cell(value: str) -> bool:
    key = fp.fold(value).strip(" .,")
    return key in fp.WEEKDAYS or key in fp._FULL_WEEKDAYS


def _share(values: list[str], test) -> float:
    filled = [value for value in values if value.strip()]
    return sum(1 for value in filled if test(value)) / len(filled) if filled else 0.0


def _classify(grid: list[list[str]], header_index: int | None, known_locations: set[str], known_tags: set[str]) -> _Columns:
    width = max((len(row) for row in grid), default=0)
    data = grid[header_index + 1:] if header_index is not None else grid
    # Monats-/Titelzeilen (eine Zelle) zählen nicht zum Spalteninhalt; eingeordnet wird nach einer
    # Stichprobe (Rechenlast)
    data = ([row for row in data if sum(1 for cell in row if cell.strip()) > 1] or data)[:CLASSIFY_SAMPLE_ROWS]
    header = grid[header_index] if header_index is not None else []
    roles: dict[int, str] = {}
    for column in range(width):
        values = [row[column] if column < len(row) else "" for row in data]
        if not any(value.strip() for value in values):
            continue
        by_header = _header_role(header[column]) if column < len(header) else None
        if _share(values, _is_weekday_cell) >= 0.8:
            roles[column] = "weekday"
        elif _share(values, _is_date_cell) >= 0.6 and by_header not in ("time", "end_time"):
            roles[column] = "end_date" if by_header == "end_date" else "date"
        elif _share(values, _is_time_cell) >= 0.6:
            roles[column] = "end_time" if by_header == "end_time" else "time"
        elif by_header in ("title", "location", "tag", "description", "leadership_ids"):
            roles[column] = by_header
    # Zweite Datums-/Zeitspalte ohne eigenen Kopf: Ende
    for kind, end_kind in (("date", "end_date"), ("time", "end_time")):
        columns = [column for column, role in roles.items() if role == kind]
        for extra in columns[1:]:
            roles[extra] = end_kind if end_kind not in roles.values() else "unused"
    text_columns = [column for column in range(width) if column not in roles and any(
        (row[column] if column < len(row) else "").strip() for row in data)]
    for column in list(text_columns):
        values = [key(row[column]) for row in data if column < len(row) and row[column].strip()]
        if known_locations and values and sum(1 for value in values if value in known_locations) / len(values) >= 0.5:
            roles[column] = "location"
            text_columns.remove(column)
        elif known_tags and values and sum(1 for value in values if value in known_tags) / len(values) >= 0.5:
            roles[column] = "tag"
            text_columns.remove(column)
    if "title" not in roles.values() and text_columns:
        # Längster freier Text = Titel (Konzept 2.4, Schritt 3); bei Gleichstand die linke Spalte
        def average(column: int) -> float:
            values = [row[column] for row in data if column < len(row) and row[column].strip()]
            return sum(len(value) for value in values) / len(values) if values else 0.0
        title = max(text_columns, key=lambda column: (average(column), -column))
        roles[title] = "title"
        text_columns.remove(title)
    return _Columns(roles=roles, header_index=header_index)


def interpret(
    grid: list[list[str]],
    *,
    source: str,
    today: date,
    known_locations: dict[str, str] | None = None,
    known_tags: dict[str, str] | None = None,
    filename: str | None = None,
    answers: Answers | None = None,
    row_offset: int = 1,
    ai_roles: dict[int, str] | None = None,
    ai_header_index: int | None = None,
) -> Proposal:
    """Deutet ein Raster (Datei-Zeilen oder Text-Zeilen) zu einem Vorschlag. ``known_*``: Vergleichsform
    (``fold``) → Schreibweise im Bestand. ``row_offset``: Nummer der ersten Rasterzeile (Herkunft).

    ``ai_roles``/``ai_header_index`` (1.19 I5, Form A): Zuordnung aus der KI-Deutung des Spaltenprofils. Sie füllt
    nur, was die Regeln offen lassen (Spalten ohne Rolle, Kopfzeile nicht gefunden); eine Rolle, die es nur einmal
    gibt (Datum, Titel …), ersetzt nie eine Regel-Zuordnung. In ``columns`` steht die Herkunft (``rules``/``ai``)."""
    answers = answers or Answers()
    known_locations = known_locations or {}
    known_tags = known_tags or {}
    proposal = Proposal(source=source)
    if sum(len(str(cell or "")) for row in grid for cell in row) > MAX_GRID_CHARS:
        raise ValueError("too_large")
    grid = [[" ".join(str(cell or "").split()) for cell in row] for row in grid]
    header_index = _find_header(grid)
    if header_index is None and ai_header_index is not None and 0 <= ai_header_index < min(len(grid), HEADER_SCAN_ROWS):
        header_index = ai_header_index
    columns = _classify(grid, header_index, set(known_locations), set(known_tags))
    from_ai = _merge_ai_roles(columns.roles, ai_roles or {}, max((len(row) for row in grid), default=0))
    width = max((len(row) for row in grid), default=0)
    # Eine Spalte (Text, Liste ohne Tabelle): jede Zeile als freie Zeile lesen
    has_date_column = width > 1 and "date" in columns.roles.values()
    header = grid[header_index] if header_index is not None else []
    proposal.columns = [
        {"index": column, "header": (header[column] if column < len(header) else "")[:200], "role": role,
         "source": "ai" if column in from_ai else "rules"}
        for column, role in sorted(columns.roles.items())
    ]
    hints = fp.year_hints(filename or "")
    for row in grid[: header_index or 0]:
        hints += fp.year_hints(" ".join(row))

    month_context: int | None = None
    month_year: int | None = None
    start_index = header_index + 1 if header_index is not None else 0
    raw_rows: list[ProposalRow] = []
    recurrences: list[tuple[ProposalRow, fp.Recurrence]] = []
    for offset, row in enumerate(grid[start_index:]):
        source_row = row_offset + start_index + offset
        filled = [cell for cell in row if cell.strip()]
        if not filled:
            continue
        joined = " ".join(filled)
        if len(filled) == 1:
            heading = fp.parse_month_heading(filled[0])
            if heading is not None:
                month_context, month_year = heading
                if month_year is not None:
                    hints.append(month_year)
                proposal.ignored_rows += 1
                continue
            if re.fullmatch(r"(?:20\d{2})(?:\s*/\s*\d{2,4})?", filled[0].strip()):
                hints += fp.year_hints(filled[0])
                proposal.ignored_rows += 1
                continue
        entry = ProposalRow(source_row=source_row, raw=joined[:RAW_PREVIEW_CHARS])
        if has_date_column and len(filled) > 1 or (has_date_column and _row_has_role_value(row, columns.roles, "date")):
            recurrence = _from_columns(entry, row, columns.roles, month_context, month_year, known_locations, known_tags)
        else:
            recurrence = _from_line(entry, joined, month_context, month_year, known_locations, known_tags)
        if entry.start is None and entry.date_error is None and recurrence is None:
            if not entry.title:
                proposal.ignored_rows += 1
                continue
            # Zeile ohne Datum, z. B. Titelzeile über der Liste: Jahr-Hinweis, nicht als Termin
            if not raw_rows:
                hints += fp.year_hints(joined)
                proposal.ignored_rows += 1
                continue
        if recurrence is not None:
            recurrences.append((entry, recurrence))
            continue
        raw_rows.append(entry)
    # «di»/«do» nach der Sprache der Liste deuten; bleibt es mehrdeutig, ist die Zeile «unsicher»
    language = fp.short_weekday_language(row.raw for row in raw_rows + [entry for entry, _rule in recurrences])
    for row in raw_rows:
        row.start = fp.narrow_weekdays(row.start, language)
        if row.start is not None and len(row.start.weekdays) > 1:
            row.uncertain.append(Note("weekdayAmbiguous"))
    _resolve_years(proposal, raw_rows, hints, today, answers)
    _expand_series(proposal, recurrences, raw_rows, today, answers)
    for entry in proposal.rows:
        _check_row(entry, today)
    if len(proposal.rows) > MAX_RESULT_ROWS:
        raise ValueError("too_many_rows")
    return proposal


# Rollen, die die KI-Deutung (Form A) vergeben darf; «ignore» = Spalte bewusst nicht verwenden
AI_ROLES = ("date", "end_date", "weekday", "time", "end_time", "title", "location", "tag", "description", "leadership_ids", "ignore")
_UNIQUE_ROLES = frozenset({"date", "end_date", "weekday", "time", "end_time", "title"})


def _merge_ai_roles(roles: dict[int, str], ai_roles: dict[int, str], width: int) -> set[int]:
    """KI-Zuordnung (Form A) in die Regel-Zuordnung übernehmen, ohne Regeln zu überschreiben. Gibt die Spalten zurück,
    die ihre Rolle aus der KI haben."""
    taken = {role for role in roles.values() if role in _UNIQUE_ROLES}
    from_ai: set[int] = set()
    for column, role in sorted(ai_roles.items()):
        if not 0 <= column < width or role not in AI_ROLES or role == "ignore" or column in roles:
            continue
        if role in _UNIQUE_ROLES and role in taken:
            continue
        roles[column] = role
        if role in _UNIQUE_ROLES:
            taken.add(role)
        from_ai.add(column)
    return from_ai


def _row_has_role_value(row: list[str], roles: dict[int, str], role: str) -> bool:
    return any(r == role and column < len(row) and row[column].strip() for column, r in roles.items())


def _cell(row: list[str], roles: dict[int, str], role: str) -> str:
    return " ".join(row[column] for column, r in sorted(roles.items()) if r == role and column < len(row) and row[column].strip())


def _known(value: str | None, known: dict[str, str]) -> str | None:
    return known.get(key(value)) if value else None


def _apply_date(entry: ProposalRow, text: str, month_context: int | None, month_year: int | None) -> fp.DateSpan | None:
    try:
        span = fp.find_date(text)
    except fp.DateError as exc:
        entry.date_error = str(exc)
        return None
    if span is None:
        try:
            day_only = fp.parse_day_only(text)
        except fp.DateError as exc:
            entry.date_error = str(exc)
            return None
        if day_only is not None and month_context is not None:
            day, weekdays = day_only
            try:
                fp._check(day, month_context, month_year)
            except fp.DateError as exc:
                entry.date_error = str(exc)
                return None
            entry.start = fp.PartialDate(day=day, month=month_context, year=month_year, weekdays=weekdays)
            entry.month_from_heading = True
        return None
    entry.start, entry.end = span.start, span.end
    if span.start.year is None and month_year is not None and span.start.month == month_context:
        entry.start = fp.PartialDate(span.start.day, span.start.month, month_year, span.start.weekdays)
    entry.ambiguous_date = span.ambiguous
    return span


def _apply_time(entry: ProposalRow, span: fp.TimeSpan | None) -> None:
    if span is None or span.all_day:
        return
    entry.start_time, entry.end_time, entry.overnight = span.start, span.end, span.overnight


def _from_columns(entry, row, roles, month_context, month_year, known_locations, known_tags) -> fp.Recurrence | None:
    date_text = _cell(row, roles, "date")
    recurrence = fp.find_recurrence(" ".join(cell for cell in row if cell.strip()))
    if recurrence is None:
        _apply_date(entry, date_text, month_context, month_year)
        end_text = _cell(row, roles, "end_date")
        if end_text:
            holder = ProposalRow(source_row=entry.source_row, raw="")
            _apply_date(holder, end_text, month_context, month_year)
            if holder.date_error:
                entry.date_error = holder.date_error
            entry.end = holder.start or entry.end
    weekday_text = fp.fold(_cell(row, roles, "weekday")).strip(" .,")
    if weekday_text and entry.start is not None and not entry.start.weekdays:
        days = fp.WEEKDAYS.get(weekday_text) or ({fp._FULL_WEEKDAYS[weekday_text]} if weekday_text in fp._FULL_WEEKDAYS else set())
        entry.start = fp.PartialDate(entry.start.day, entry.start.month, entry.start.year, frozenset(days))
    start_text, end_text = _cell(row, roles, "time"), _cell(row, roles, "end_time")
    if start_text:
        _apply_time(entry, fp.find_time(start_text, column=True))
    if end_text:
        span = fp.find_time(end_text, column=True)
        if span is not None and not span.all_day:
            entry.end_time = span.start or span.end
            entry.overnight = bool(entry.start_time and entry.end_time and entry.end_time < entry.start_time)
    title_text = _cell(row, roles, "title")
    if title_text:
        parts = fp.split_line(title_text)
        if not start_text and parts.time is not None:
            _apply_time(entry, parts.time)
        entry.title = (parts.texts[0] if parts.texts and parts.time is not None else title_text)[:1000]
    elif date_text:
        # Datum und Titel in derselben Zelle («Sa 14.3. Waldtag»)
        parts = fp.split_line(date_text)
        if parts.texts:
            entry.title = parts.texts[0]
        if not start_text and parts.time is not None:
            _apply_time(entry, parts.time)
    if not start_text and entry.start_time is None and date_text:
        parts = fp.split_line(date_text)
        if parts.time is not None:
            _apply_time(entry, parts.time)
    location = _cell(row, roles, "location")
    # Ort und Tag in der Schreibweise der Datei: den Vorschlag der bestehenden Schreibweise macht die
    # Vorschau (E10), nie still hier
    entry.location = location or None
    tag = _cell(row, roles, "tag")
    entry.tag = tag or None
    description = _cell(row, roles, "description")
    entry.description = description or None
    people = _cell(row, roles, "leadership_ids")
    if people:
        entry.people["leadership_ids"] = people
    if recurrence is not None and not entry.title:
        parts = fp.split_line(" ".join(cell for column, cell in enumerate(row) if roles.get(column) not in ("location", "tag", "description")))
        entry.title = parts.texts[0] if parts.texts else None
        if entry.start_time is None:
            _apply_time(entry, parts.time)
        if parts.date is not None:
            entry.start = parts.date.start
    return recurrence


def _from_line(entry, text, month_context, month_year, known_locations, known_tags) -> fp.Recurrence | None:
    parts = fp.split_line(text)
    if parts.date_error:
        entry.date_error = parts.date_error
    elif parts.date is not None:
        entry.start, entry.end = parts.date.start, parts.date.end
        entry.ambiguous_date = parts.date.ambiguous
        if entry.start.year is None and month_year is not None and entry.start.month == month_context:
            entry.start = fp.PartialDate(entry.start.day, entry.start.month, month_year, entry.start.weekdays)
    elif parts.recurrence is None:
        # «14. Waldweihnacht» unter einer Monats-Überschrift
        holder_text = text.split(" ", 1)
        try:
            day_only = fp.parse_day_only(holder_text[0])
        except fp.DateError as exc:
            entry.date_error = str(exc)
            day_only = None
        if day_only is not None and month_context is not None:
            day, weekdays = day_only
            try:
                fp._check(day, month_context, month_year)
                entry.start = fp.PartialDate(day=day, month=month_context, year=month_year, weekdays=weekdays)
                entry.month_from_heading = True
                parts = fp.split_line(holder_text[1] if len(holder_text) > 1 else "")
            except fp.DateError as exc:
                entry.date_error = str(exc)
    _apply_time(entry, parts.time)
    texts = list(parts.texts)
    if texts:
        entry.title = texts.pop(0)[:1000]
    # Ort: ein Textstück, das ein bestehender Ort ist, sonst das Stück nach dem Titel
    for index, piece in enumerate(texts):
        if _known(piece, known_locations):
            entry.location = piece
            texts.pop(index)
            break
    else:
        if texts:
            entry.location = texts.pop(0)
    for index, piece in enumerate(texts):
        if _known(piece, known_tags):
            entry.tag = piece
            texts.pop(index)
            break
    if texts:
        entry.description = " · ".join(texts)[:1000]
    return parts.recurrence


# ── Jahr ──────────────────────────────────────────────────────────────────────────────────────


def _assign(rows: list[ProposalRow], base: int) -> list[tuple[ProposalRow, date | None, date | None, bool]]:
    """Jahre für die Liste ab Basisjahr ``base``: explizite Jahre setzen den Stand, fällt der Monat,
    zählt das Jahr hoch (Jahreswechsel). Gibt (Zeile, Beginn, Ende, Jahr angenommen) zurück."""
    result = []
    year = base
    previous: tuple[int, int] | None = None
    for row in rows:
        if row.start is None:
            result.append((row, None, None, False))
            continue
        if row.start.year is not None:
            year = row.start.year
            start = row.start.resolve(year)
            assumed = False
        else:
            if previous is not None and (row.start.month, row.start.day) < previous and previous[0] - row.start.month >= 1:
                year += 1
            start = row.start.resolve(year)
            assumed = True
        previous = (row.start.month, row.start.day)
        end = None
        if row.end is not None:
            end_year = row.end.year if row.end.year is not None else (start.year if start else year)
            end = row.end.resolve(end_year)
            if end is not None and start is not None and end < start and row.end.year is None:
                end = row.end.resolve(end_year + 1)
        result.append((row, start, end, assumed))
    return result


def _weekday_fit(assigned) -> tuple[int, int]:
    matches = mismatches = 0
    for row, start, _end, _assumed in assigned:
        if row.start is None or not row.start.weekdays or start is None:
            continue
        if start.weekday() in row.start.weekdays:
            matches += 1
        else:
            mismatches += 1
    return matches, mismatches


def _resolve_years(proposal: Proposal, rows: list[ProposalRow], hints: list[int], today: date, answers: Answers) -> None:
    yearless = [row for row in rows if row.start is not None and row.start.year is None]
    base: int | None = None
    source: str | None = None
    if answers.year is not None:
        base, source = answers.year, "answer"
    elif yearless:
        distinct = sorted(set(hints))
        if distinct and (len(distinct) == 1 or (len(distinct) == 2 and distinct[1] == distinct[0] + 1)):
            base, source = distinct[0], "heading"
        else:
            candidates = [today.year - 1, today.year, today.year + 1, today.year + 2]
            fits = {year: _weekday_fit(_assign(rows, year)) for year in candidates}
            perfect = [year for year, (matches, mismatches) in fits.items() if matches > 0 and mismatches == 0]
            if len(perfect) == 1:
                base, source = perfect[0], "weekday"
            else:
                first = yearless[0].start
                this_year = first.resolve(today.year) or first.resolve(today.year + 1)
                if this_year is not None and this_year >= today:
                    base, source = today.year, "next"
                elif this_year is not None and (today - this_year).days < RECENT_PAST_DAYS:
                    proposal.questions.append({"kind": "year", "options": [today.year, today.year + 1], "rows": len(yearless)})
                    source = "question"
                else:
                    base, source = today.year + 1, "next"
    proposal.year, proposal.year_source = base, source
    if base is not None and yearless:
        proposal.assumptions.append(Note(f"year.{source}", {"year": base}))
    assigned = _assign(rows, base if base is not None else today.year)
    for row, start, end, assumed in assigned:
        if row.start is not None and row.start.year is None and base is None:
            # Jahr offen (Rückfrage): kein Datum, bis die Person antwortet
            row.uncertain.append(Note("yearOpen"))
            proposal.rows.append(row)
            continue
        row.resolved_start, row.resolved_end, row.assumed_year = start, end, assumed
        if row.start is not None and start is None:
            row.date_error = "day"
        proposal.rows.append(row)


# ── Wiederholungen ────────────────────────────────────────────────────────────────────────────


def _resolve_partial(partial: fp.PartialDate | None, *, not_before: date | None, today: date) -> date | None:
    if partial is None:
        return None
    if partial.year is not None:
        return partial.resolve(partial.year)
    anchor = not_before or today
    for year in (anchor.year, anchor.year + 1):
        candidate = partial.resolve(year)
        if candidate is not None and candidate >= anchor:
            return candidate
    return None


def _expand_series(proposal: Proposal, recurrences, rows: list[ProposalRow], today: date, answers: Answers) -> None:
    year = proposal.year
    for entry, rule in recurrences:
        series_id = f"s{entry.source_row}"
        answered_start, answered_end = answers.series.get(series_id, (None, None))
        start_partial = rule.start or entry.start
        if start_partial is not None and start_partial.year is None and year is not None:
            start = start_partial.resolve(year)
        else:
            start = _resolve_partial(start_partial, not_before=None, today=today)
        start = answered_start or start
        end = answered_end or _resolve_partial(rule.end, not_before=start, today=today)
        series = Series(
            id=series_id, label=entry.raw, source_row=entry.source_row, weekday=rule.weekday,
            interval_weeks=rule.interval_weeks, nth=rule.nth, start=start, end=end, has_exception=rule.has_exception,
        )
        proposal.series.append(series)
        if start is None:
            series.problem = "missing_start"
        elif end is None:
            series.problem = "missing_end"
        elif end < start:
            series.problem = "end_before_start"
        elif rule.weekday is None and rule.nth is None and entry.start is None and rule.start is None and answered_start is None:
            series.problem = "missing_start"
        if series.problem:
            proposal.questions.append({"kind": "series", "series_id": series_id, "problem": series.problem})
            continue
        occurrences = fp.expand(rule, start, end)
        if len(occurrences) > fp.MAX_SERIES_OCCURRENCES:
            series.problem = "too_many"
            proposal.questions.append({"kind": "series", "series_id": series_id, "problem": "too_many", "max": fp.MAX_SERIES_OCCURRENCES})
            continue
        series.count = len(occurrences)
        if len(rows) + sum(item.count for item in proposal.series) > MAX_RESULT_ROWS:
            raise ValueError("too_many_rows")
        for day in occurrences:
            proposal.rows.append(ProposalRow(
                source_row=entry.source_row, raw=entry.raw, resolved_start=day,
                start=fp.PartialDate(day.day, day.month, day.year),
                start_time=entry.start_time, end_time=entry.end_time, overnight=entry.overnight,
                title=entry.title, location=entry.location, tag=entry.tag, description=entry.description,
                people=dict(entry.people), series_id=series_id,
                uncertain=[Note("seriesException")] if rule.has_exception else [],
            ))
    # Reihenfolge der Ergebnistabelle: nach Herkunft, Serien an ihrer Stelle
    proposal.rows.sort(key=lambda row: (row.source_row, row.resolved_start or date.min))


# ── Prüfung je Zeile ──────────────────────────────────────────────────────────────────────────


def _check_row(entry: ProposalRow, today: date) -> None:
    start = entry.resolved_start
    if start is None:
        return
    if entry.overnight and entry.start_time and entry.end_time:
        # «20–02 Uhr»: Ende am Folgetag
        entry.resolved_end = max(entry.resolved_end or start, start + timedelta(days=1))
        entry.uncertain.append(Note("overnight"))
    if entry.start is not None and entry.start.weekdays and start.weekday() not in entry.start.weekdays:
        entry.uncertain.append(Note("weekdayMismatch", {"weekday": start.weekday()}))
    if entry.ambiguous_date:
        entry.uncertain.append(Note("dateOrTime"))
    if (today - start).days > FAR_PAST_DAYS or (start - today).days > FAR_FUTURE_DAYS:
        entry.uncertain.append(Note("dateFarAway"))
    if entry.resolved_end is not None and entry.resolved_end < start:
        entry.date_error = "range"


# ── Mit Bestand und Termin-Import (Route) ─────────────────────────────────────────────────────

# Fehlercodes der Deutung (Frontend common.csvImportErrors.<code>)
ERROR_CODES = frozenset({
    "free_import_image_too_many_rows",
    "free_import_text_too_long", "free_import_text_too_many_lines", "free_import_too_many_rows", "free_import_unreadable",
    "free_import_too_large", "free_import_too_many_columns",
})


def analyze(db, user, grid: list[list[str]], *, source: str, filename: str | None, answers: Answers,
            tenant_id: int, column_map=None, people_allowed: bool = False, contacts_allowed: bool = False,
            uncertain_source_rows: set[int] | None = None, reading: dict | None = None,
            ai_roles: dict[int, str] | None = None, ai_header_index: int | None = None,
            evidence: dict[int, tuple[int, str]] | None = None) -> dict:
    """Deutet das Raster mit den Orten und Tags, die die Person sieht, und prüft die Ergebnistabelle wie der
    Datei-Import (I1: Pflichtfelder, Personen, Dubletten, neue Tags). Gibt Vorschlag und Vorschau zurück;
    angelegt wird erst über ``POST /events/import-rows`` mit Auswahl."""
    from app.models import Event
    from app.services import event_import_review
    from app.services.event_service import EventService, swiss_today
    from app.services.event_visibility import event_read_scope
    from app.services.tabular_import import TabularData

    scope = event_read_scope(user)
    known_locations = _keyed(event_import_review._most_common(db, scope, Event.location))
    known_tags = _keyed(event_import_review._most_common(db, scope, Event.tag))
    try:
        proposal = interpret(
            grid, source=source, today=swiss_today(), known_locations=known_locations, known_tags=known_tags,
            filename=filename, answers=answers, ai_roles=ai_roles, ai_header_index=ai_header_index,
        )
    except ValueError as exc:
        raise ValueError(f"free_import_{exc}") from exc
    # KI-Deutung Form B (1.19 I5): Zeilen des Rasters stammen aus Zeilen des Texts - Herkunft und Beleg (Zeile und
    # ihr Text in der Schreibweise der Datei) je Termin, damit jede gedeutete Angabe ihre Quelle zeigt
    cited: dict[int, int] = {}
    if evidence:
        for entry in proposal.rows:
            found = evidence.get(entry.source_row)
            if found is not None:
                cited[id(entry)] = found[0]
                entry.source_row, entry.raw = found[0], found[1][:RAW_PREVIEW_CHARS]
    # Bild/PDF (I3): unsicher gelesene Zeilen der Quelle markieren (auch Termine einer Wiederholung daraus)
    for entry in proposal.rows:
        if uncertain_source_rows and entry.source_row in uncertain_source_rows:
            entry.uncertain.append(Note("ocrLowConfidence"))
    headers, cells = proposal.table()
    table = TabularData(format="csv", headers=headers, rows=cells, header_row=1)
    explicit_map = {name: name for name in FIELDS}
    preview = EventService().preview_table(
        db, table, scope=scope, tenant_id=tenant_id, column_map=explicit_map,
        people_allowed=people_allowed, contacts_allowed=contacts_allowed,
    )
    for row in preview["rows"]:
        entry = proposal.rows[row["row_number"] - 2]
        row["source_row"] = entry.source_row
        row["raw"] = entry.raw
        row["series_id"] = entry.series_id
        row["notes"] = [note.as_dict() for note in entry.uncertain]
        row["evidence_line"] = cited.get(id(entry))
        if entry.date_error and not row.get("error_code"):
            row["error_code"] = "startDateFormat"
    return {
        "headers": headers,
        "rows": cells,
        "column_map": explicit_map,
        "preview": preview,
        "year": proposal.year,
        "year_source": proposal.year_source,
        "assumptions": [note.as_dict() for note in proposal.assumptions],
        "questions": proposal.questions,
        "series": [series.as_dict() for series in proposal.series],
        "columns": proposal.columns,
        "ignored_rows": proposal.ignored_rows,
        "reading": reading,
    }


def _keyed(values: dict[str, str]) -> dict[str, str]:
    """Bestand (Vergleichsform der Vorschau) in die Vergleichsform dieser Deutung."""
    return {key(value): value for value in values.values()}
