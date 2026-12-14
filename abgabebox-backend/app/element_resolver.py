"""Berechnet die aktuell offenen Abgabe-Elemente fuer eine Assignment.

Bewusste Duplikation der Fensterlogik aus backend/app/services/submission_service.py
(Haupt-hocX) - siehe Architekturentscheidung im Plan: geteilter Code zwischen den
beiden Codebasen wuerde die Code-Isolation zwischen oeffentlichem und internem
Service unterlaufen.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app import repository

# Wie das Backend (todo_fine_service.TZ): Zeitfenster gelten in Schweizer Zeit, der Container läuft in UTC.
_TZ = ZoneInfo("Europe/Zurich")


def local_today() -> date:
    return datetime.now(_TZ).date()

# element_ref des Standard-Elements einer manuellen Abgabe, weitere Elemente heissen
# "manual-<public_id>" (Migration 0198; Duplikation aus
# backend/app/repositories/submission_repository.py, siehe Modul-Docstring).
MANUAL_ELEMENT_REF = "manual"
MANUAL_ELEMENT_PREFIX = "manual-"


def _reset_boundary(year: int, reset_month: int, reset_day: int) -> date:
    """Bewusste Duplikation aus backend/app/core/cycle_utils.py (siehe Modul-Docstring): der
    Reset-Tag wird auf den letzten gueltigen Tag des Monats gekappt (z.B. 30./31. Februar)."""
    try:
        return date(year, reset_month, reset_day)
    except ValueError:
        import calendar

        return date(year, reset_month, min(reset_day, calendar.monthrange(year, reset_month)[1]))


def _cycle_years(today: date, reset_month: int, reset_day: int, offsets: list[int]) -> set[int]:
    """Startjahre der Zyklen, die per Offset (0 = aktueller Zyklus, -1 = vorheriger, ...)
    gewaehlt sind. Bewusste Duplikation aus cycle_years_for_offsets()/get_cycle_year() in
    backend/app/core/cycle_utils.py."""
    boundary = _reset_boundary(today.year, reset_month, reset_day)
    if today <= boundary:
        cycle_start = _reset_boundary(today.year - 1, reset_month, reset_day) + timedelta(days=1)
    else:
        cycle_start = boundary + timedelta(days=1)
    return {cycle_start.year + offset for offset in offsets}


def _shift_date(day: date, days: int) -> date:
    """Datum ± Tage, an date.min/date.max geklemmt. Bewusste Duplikation aus
    backend/app/services/submission_service.py::_shift_date: Altbestände mit riesigem Offset (vor
    der Schema-Grenze 0..3650) oder Termine am Rand des Kalenders liefen sonst in einen
    OverflowError, und die ganze öffentliche Abgabe antwortete mit 500."""
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return date.max if days > 0 else date.min


def element_box_state(
    *, window_start: date | None, window_end: date | None, today: date, keep_open: bool, closed: bool,
    personal_only: bool = False,
) -> str:
    """Zustand eines Elements: nur «open» erscheint in der Abgabebox. Bewusst parallel zu
    backend/app/services/submission_service.py::element_box_state (die Abgabenliste der Verwaltung
    zeigt damit, warum eine Abgabe hier fehlt); beide Seiten prüfen den Katalog
    backend/tests/fixtures/submission_window_parity.json."""
    if closed:
        return "closed"
    if window_start is not None and today < window_start:
        return "upcoming"
    if window_end is not None and today > window_end and not keep_open:
        return "expired"
    # Nach dem Zurückziehen nur über den persönlichen Link (resolve_open_elements, Migration 0182)
    if personal_only:
        return "personal_only"
    return "open"


def _is_open(*, window_start: date | None, window_end: date | None, today: date, keep_open: bool, closed: bool) -> bool:
    return element_box_state(
        window_start=window_start, window_end=window_end, today=today, keep_open=keep_open, closed=closed
    ) == "open"


def _participant_initials(participant: dict) -> str:
    """Initialen statt vollem Namen.

    Der Endpunkt, der diese Labels ausliefert, hat kein Login - der Zugang ist allein der
    Link-Token in der URL (GET /public/{link_token}/assignments/{assignment_slug}/elements),
    und ein Link kann weitergegeben werden oder anderweitig bekannt werden.
    Damit dabei keine vollen Klarnamen von Vereinsmitgliedern (PII) preisgegeben
    werden, wird hier bewusst nur eine grobe, nicht eindeutig re-identifizierbare
    Kennung ("M.S.") zurueckgegeben statt des display_name.
    """
    first = (participant.get("first_name") or "").strip()
    last = (participant.get("last_name") or "").strip()
    if first and last:
        return f"{first[0].upper()}.{last[0].upper()}."
    display = (participant.get("display_name") or "").strip()
    parts = display.split()
    if len(parts) >= 2:
        return f"{parts[0][0].upper()}.{parts[-1][0].upper()}."
    if display:
        return f"{display[0].upper()}."
    return "—"


# Feldtypen der Listen (Migration 1400). Bewusste Duplikation der Anzeige aus
# backend/app/services/field_values (Code-Isolation, siehe Modul-Docstring); Format fest
# schweizerisch wie dort. Ein neuer Typ muss hier ergänzt werden (tests/test_element_resolver_field_types.py).
FIELD_TYPES = ("text", "participant", "participants", "event", "number", "date", "choice", "boolean")


def _number_label(value: object, config: dict) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    number = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    if not number.is_finite():
        return "—"
    decimals = config.get("decimals")
    if isinstance(decimals, int) and not isinstance(decimals, bool) and 0 <= decimals <= 4:
        text = f"{number.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP):,.{decimals}f}"
    else:
        text = f"{number.normalize():,f}"
    text = text.replace(",", "\u2019")
    unit = config.get("unit")
    return f"{text} {unit}" if isinstance(unit, str) and unit else text


def _value_label(
    value_type: str, value_json: dict, *, participants_by_id: dict[int, dict], events_by_id: dict[int, dict], config: dict | None = None
) -> str:
    config = config if isinstance(config, dict) else {}
    if value_type == "text":
        return str(value_json.get("text_value") or "—")
    if value_type == "number":
        return _number_label(value_json.get("number_value"), config)
    if value_type == "date":
        try:
            return date.fromisoformat(str(value_json.get("date_value"))).strftime("%d.%m.%Y")
        except ValueError:
            return "—"
    if value_type == "choice":
        options = config.get("options") if isinstance(config.get("options"), list) else []
        label = next((o.get("label") for o in options if isinstance(o, dict) and o.get("id") == value_json.get("option_id")), None)
        return str(label) if label else "—"
    if value_type == "boolean":
        # Ohne Sprache der Person: Haken statt Wort, wie die Listen-Anzeige
        return "✓" if value_json.get("bool_value") is True else "—"
    if value_type == "participant":
        participant = participants_by_id.get(int(value_json.get("participant_id") or 0))
        return _participant_initials(participant) if participant else "—"
    if value_type == "participants":
        initials = [
            _participant_initials(participants_by_id[int(pid)])
            for pid in value_json.get("participant_ids", [])
            if int(pid) in participants_by_id
        ]
        return ", ".join(initials) if initials else "—"
    if value_type == "event":
        # Was "Termin {internal id}" - a raw sequential DB id shown on an unauthenticated
        # public endpoint (audit-equivalent finding from the public_id migration). Shows
        # the event's title now, same as the main backend's equivalent _value_label - no
        # extra SELECT needed since events_by_id is already batch-fetched below.
        event = events_by_id.get(int(value_json.get("event_id") or 0))
        return event["title"] if event else "—"
    return "—"


def _sort_elements(elements: list[dict], sort_order: str, sort_dates: dict[str, date | None]) -> list[dict]:
    """Reihenfolge der Elemente - wird 1:1 vom Admin-Bereich (SubmissionAssignment.sort_order,
    dort konfiguriert) uebernommen, hier nicht mehr anpassbar. Bewusste Duplikation der
    gleichnamigen Logik aus backend/app/services/submission_service.py::_sort_raw_elements -
    siehe Modul-Docstring oben. sort() ist stabil, Gleichstand behaelt daher die urspruengliche
    Reihenfolge (z.B. Listen-Eintraege ohne eigenes Datum bei "date"/"proximity")."""
    if sort_order == "alphabetical":
        return sorted(elements, key=lambda el: el["label"].lower())
    if sort_order == "proximity":
        today = local_today()
        return sorted(
            elements,
            key=lambda el: abs((d - today).days) if (d := sort_dates.get(el["element_ref"])) is not None else float("inf"),
        )
    return sorted(
        elements,
        key=lambda el: (
            (d := sort_dates.get(el["element_ref"])) is None,
            d or date.min,
        ),
    )


def resolve_open_elements(db: Session, assignment: dict) -> list[dict]:
    """Offene Elemente (siehe _resolve_open_elements). Mit «nach dem Zurückziehen nur über den
    persönlichen Link» (Migration 0182) fallen Elemente weg, deren Abgabe die verantwortliche Person
    zurückgezogen hat: neu abgeben geht dann nur über ihren Link im Haupt-Backend."""
    elements = _resolve_open_elements(db, assignment)
    if not assignment.get("owner_resubmit_only_personal") or not elements:
        return elements
    locked = repository.withdrawn_elements(db, assignment_id=assignment["id"])
    if not locked:
        return elements
    # Gleiche Regel wie element_box_state(personal_only=True): nur bisher offene Elemente fallen weg
    return [element for element in elements if repository.element_key(element) not in locked]


def _resolve_open_elements(db: Session, assignment: dict) -> list[dict]:
    """Liefert alle Elemente, deren (optionales) Fenster/Frist aktuell laeuft UND die nicht
    manuell geschlossen wurden. Kumulatives Modell (seit 2026-08-17): ein Element mit Status
    'submitted' bleibt sichtbar/offen fuer weitere Uploads, nur 'closed' blendet es aus."""
    today = local_today()
    # Option «nach dem Enddatum offen halten» (Migration 0173): das Ende des Fensters bzw. der
    # Stichtag schliesst nichts mehr; es gelten nur auto_close und das Schliessen von Hand.
    keep_open = bool(assignment.get("keep_open_after_end"))
    latest_status = repository.latest_status_by_element(db, assignment_id=assignment["id"])
    file_counts = repository.count_files_by_element(db, assignment_id=assignment["id"])

    elements: list[dict] = []
    sort_dates: dict[str, date | None] = {}
    if assignment["source_type"] == "events":
        cycle_config_id = assignment.get("cycle_config_id")
        cycle_years: set[int] | None = None
        if cycle_config_id is not None:
            config = repository.get_cycle_config(db, cycle_config_id=cycle_config_id)
            cycle_years = (
                _cycle_years(today, config["reset_month"], config["reset_day"], assignment.get("cycle_offsets") or [])
                if config is not None else set()
            )
        events = repository.list_events_by_tag(
            db,
            tenant_id=assignment["tenant_id"],
            tag=assignment["tag_filter"],
            cycle_config_id=cycle_config_id,
            cycle_years=cycle_years,
        )
        for event in events:
            offset_before = assignment["offset_days_before"]
            offset_after = assignment["offset_days_after"]
            # None = kein Zeitfenster auf dieser Seite - die Abgabe bleibt offen, bis sie
            # manuell geschlossen wird, statt an ein festes Datum gebunden zu sein.
            window_start = _shift_date(event["event_date"], -offset_before) if offset_before is not None else None
            # Wie SubmissionService (Fälligkeit der Pendenz): ab dem letzten Tag des Termins
            event_end = event.get("event_end_date") or event["event_date"]
            window_end = _shift_date(event_end, offset_after) if offset_after is not None else None
            closed = latest_status.get((event["id"], None, None)) == "closed"
            if not _is_open(window_start=window_start, window_end=window_end, today=today, keep_open=keep_open, closed=closed):
                continue
            element_ref = f"event-{event['public_id']}"
            sort_dates[element_ref] = event["event_date"]
            elements.append(
                {
                    "element_ref": element_ref,
                    "event_id": event["id"],
                    "list_entry_id": None,
                    "manual_element_id": None,
                    "label": event["title"],
                    "window_start": window_start.isoformat() if window_start else None,
                    "window_end": window_end.isoformat() if window_end else None,
                    "uploaded_count": file_counts.get((event["id"], None, None), 0),
                }
            )
        return _sort_elements(elements, assignment["sort_order"], sort_dates)

    if assignment["source_type"] == "manual":
        # Von Hand angelegte Elemente (Migration 0198), je mit eigenem Zeitfenster wie Termine, in
        # der Reihenfolge aus dem Formular. Bewusste Duplikation von
        # SubmissionService._resolve_raw_elements, siehe Modul-Docstring.
        manual_elements = repository.list_manual_elements(db, assignment_id=assignment["id"]) or [
            # Ohne Elemente (Daten am Backend vorbei): wie vor 0198 ein Element, die Abgabe selbst
            {"id": None, "public_id": None, "is_default": True, "name": assignment["title"], "window_start": None, "window_end": None},
        ]
        for item in manual_elements:
            key = (None, None, None if item["is_default"] else item["id"])
            window_start, window_end = item.get("window_start"), item.get("window_end")
            closed = latest_status.get(key) == "closed"
            if not _is_open(window_start=window_start, window_end=window_end, today=today, keep_open=keep_open, closed=closed):
                continue
            elements.append(
                {
                    "element_ref": MANUAL_ELEMENT_REF if item["is_default"] else f"{MANUAL_ELEMENT_PREFIX}{item['public_id']}",
                    "event_id": None,
                    "list_entry_id": None,
                    "manual_element_id": key[2],
                    "label": item["name"],
                    "window_start": window_start.isoformat() if window_start else None,
                    "window_end": window_end.isoformat() if window_end else None,
                    "uploaded_count": file_counts.get(key, 0),
                }
            )
        return elements

    deadline = assignment["deadline"]
    # Listen: ein gemeinsamer Stichtag als Fensterende aller Einträge (abgelaufen → keiner offen)
    if not _is_open(window_start=None, window_end=deadline, today=today, keep_open=keep_open, closed=False):
        return []
    definition = repository.get_list_definition(db, list_definition_id=assignment["list_definition_id"])
    if definition is None:
        return []
    entries = repository.list_list_entries(db, list_definition_id=definition["id"])
    label_column = repository.get_label_column(db, definition=definition)
    value_type = label_column["value_type"] if label_column else "text"

    def label_value(entry: dict) -> dict:
        values = entry.get("values_json") or {}
        return (values.get(label_column["key"]) if label_column else None) or {}

    participant_ids: set[int] = set()
    event_ids: set[int] = set()
    for entry in entries:
        value_json = label_value(entry)
        if value_type == "participant" and value_json.get("participant_id"):
            participant_ids.add(int(value_json["participant_id"]))
        elif value_type == "participants":
            participant_ids.update(int(pid) for pid in value_json.get("participant_ids", []))
        elif value_type == "event" and value_json.get("event_id"):
            event_ids.add(int(value_json["event_id"]))
    participants_by_id = repository.get_participants(db, participant_ids=list(participant_ids))
    events_by_id = repository.get_events(db, tenant_id=definition["tenant_id"], event_ids=list(event_ids))

    for entry in entries:
        if latest_status.get((None, entry["id"], None)) == "closed":
            continue
        element_ref = f"entry-{entry['public_id']}"
        # Listen-Eintraege haben kein eigenes Datum (nur der gemeinsame, optionale Stichtag) -
        # "date"/"proximity"-Sortierung kann sie nicht unterscheiden, siehe _sort_elements.
        sort_dates[element_ref] = None
        elements.append(
            {
                "element_ref": element_ref,
                "event_id": None,
                "list_entry_id": entry["id"],
                "manual_element_id": None,
                "label": _value_label(
                    value_type,
                    label_value(entry),
                    participants_by_id=participants_by_id,
                    events_by_id=events_by_id,
                    config=label_column.get("config_json") if label_column else None,
                ),
                "window_start": None,
                "window_end": deadline.isoformat() if deadline else None,
                "uploaded_count": file_counts.get((None, entry["id"], None), 0),
            }
        )
    return _sort_elements(elements, assignment["sort_order"], sort_dates)


def resolve_single_element(db: Session, assignment: dict, element_ref: str) -> dict | None:
    for element in resolve_open_elements(db, assignment):
        if element["element_ref"] == element_ref:
            return element
    return None
