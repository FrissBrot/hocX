"""Werkzeuge «Statistik» (hocX 1.17, Paket W): Anwesenheits-Zahlen je Termin und Übersicht aus den
Protokollen. Nur Zahlen, von hocX gerechnet (Summen, Quoten); Personen höchstens als Platzhalter
und nur, soweit die App sie zeigt. Bussen, Finanzen und Abmeldegründe nie.

Ausgabe strukturiert: jede Zahl steht in einem Feld (Block ``zahlen``), Personen im Feld ``person``,
nie in zusammengesetzten Sätzen - so kann die Pseudonymisierung (Paket ANON) sie sicher erkennen.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.sources import events as event_source
from app.claude_access.sources import stats as source
from app.claude_access.tools.common import Cursor, Limit, masked, next_cursor, offset_of, source_ref
from app.claude_access.tools.registry import tool
from app.core.permissions import P
from app.core.swiss_date import swiss_today
from app.services.statistics_common import AttendanceCounts

CategoryCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_-]{1,40}$")]
# Längster Zeitraum einer Übersicht (Tage)
MAX_PERIOD_DAYS = 3 * 366
GUEST_LABEL = "Person ohne Konto"


def _rate(part: int, total: int) -> float | None:
    return round(100.0 * part / total, 1) if total else None


def _summary(summary) -> dict:
    return {"eingeladen": summary.invited, "zugesagt": summary.accepted, "abgemeldet": summary.declined, "offen": summary.open,
            "anwesend": summary.present, "verspaetet": summary.late, "entschuldigt": summary.excused, "abwesend": summary.absent,
            # 1.19 D1: davon über den persönlichen Link (ohne Login) zu- oder abgesagt
            "davon_per_link": summary.via_link}


# Längster relativer Zeitraum (Tage) für past_days
RELATIVE_DAYS_MAX = 366


class AttendanceStatsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date_from: date | None = None
    date_to: date | None = None
    # Relativ (1.18): die letzten n Tage bis heute, von hocX gerechnet; date_from/date_to gehen vor
    past_days: Annotated[int, Field(ge=1, le=RELATIVE_DAYS_MAX)] | None = None
    category: CategoryCode | None = None
    cursor: Cursor | None = None
    limit: Limit = 10


@tool(
    name="attendance_stats", group="stats", channels=("connector", "assistant"), title="hocX: Anwesenheit je Termin zählen",
    area="events", permission=P.MEETINGS_READ, input_model=AttendanceStatsInput,
    description=(
        "Zahlen zur Anwesenheit der Termine mit Anwesenheitserfassung (von hocX gerechnet): je Termin eingeladen, zugesagt, "
        "abgemeldet, offen sowie festgestellt anwesend, verspätet, entschuldigt, abwesend; dazu die Summe über alle passenden "
        "Termine und je Monat (je_monat, je ein Block zahlen). Die eigene Anwesenheit zählt stats_overview (zahlen.ich). "
        "Filter: date_from/date_to (JJJJ-MM-TT) oder past_days (die letzten n Tage), category (Kategorie-Code). "
        "Abgesagte Termine zählen nicht. "
        "Keine Namen, keine Abmeldegründe. Mit cursor weiterblättern (die Summe gilt immer für alle Termine)."
    ),
    assistant_description=(
        "Anwesenheit an Terminen zählen (hocX rechnet): Summe in zahlen (eingeladen, zugesagt, abgemeldet, offen, "
        "anwesend, verspaetet, entschuldigt, abwesend, davon_per_link = Rückmeldungen über den Link aus der Mail, termine, "
        "quote_zugesagt_prozent, quote_anwesend_prozent) und "
        "je Termin. Für «wie viele waren an Terminen, Gruppenstunden oder im Lager anwesend/eingeladen/entschuldigt», "
        "Zusagequoten. Zeitraum: date_from/date_to (ein Jahr: 2026-01-01 bis 2026-12-31) oder past_days. category nur, wenn "
        "die Frage eine Art Termin nennt (Lager, Gruppenstunde); «Kinder», «Teilnehmende», «Mitglieder» sind keine Kategorie. Sitzungen "
        "(Protokolle) zählt stats_overview."
    ),
)
def attendance_stats(db, principal: ToolContext, args: AttendanceStatsInput) -> Output:
    offset = offset_of(args.cursor)
    date_from, date_to = args.date_from, args.date_to
    if date_from is None and date_to is None and args.past_days is not None:
        date_to = swiss_today()
        date_from = date_to - timedelta(days=args.past_days)
    category, category_note = event_source.known_category(db, args.category)
    result = source.event_attendance(db, principal, date_from=date_from, date_to=date_to, category=category,
                                     offset=offset, limit=args.limit)
    masker = principal.masker(db) if principal.mask_names_for("events") else None
    events = [
        {"id": str(event.public_id), "titel": masked(masker, event.title), "datum": event.event_date.isoformat(),
         "zahlen": _summary(summary), "quelle": source_ref(masked(masker, event.title), event.event_date, f"/events?event={event.public_id}")}
        for event, summary in result.events
    ]
    total = _summary(result.total)
    total["termine"] = result.event_count
    total["quote_zugesagt_prozent"] = _rate(result.total.accepted, result.total.invited)
    total["quote_anwesend_prozent"] = _rate(result.total.present + result.total.late,
                                            result.total.present + result.total.late + result.total.excused + result.total.absent)
    # Je Monat ein eigener Zahlenblock (die Karte zeigt höchstens 12 Werte je Block), von hocX gezählt
    data = {"stand": swiss_today().isoformat(), "zahlen": total, "termine": events,
            "je_monat": [{"monat": month, "zahlen": _summary(summary)} for month, summary in (result.monthly or {}).items()],
            "next_cursor": next_cursor(offset, args.limit, len(events))}
    notes = [category_note] if category_note else []
    if result.truncated:
        notes.append(f"Es wurden nur die ersten {source.MAX_EVENTS_SUMMED} Termine gezählt; bitte den Zeitraum eingrenzen.")
    if notes:
        data["hinweis"] = " ".join(notes)
    return Output(data=data, area="events", items=[("events", event.public_id) for event, _ in result.events])


class StatsOverviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    year: Annotated[int, Field(ge=2000, le=2100)] | None = None
    date_from: date | None = None
    date_to: date | None = None
    # Relativ (1.18): die letzten n Tage bis heute, von hocX gerechnet
    past_days: Annotated[int, Field(ge=1, le=RELATIVE_DAYS_MAX)] | None = None
    per_person_limit: Annotated[int, Field(ge=0, le=50)] = 10

    @model_validator(mode="after")
    def _period(self):
        if sum(1 for given in (self.year is not None, bool(self.date_from or self.date_to), self.past_days is not None) if given) > 1:
            raise ValueError("year, date_from/date_to oder past_days")
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from nach date_to")
        return self


def _period(args: StatsOverviewInput) -> tuple[date, date]:
    today = swiss_today()
    if args.year is not None:
        return date(args.year, 1, 1), date(args.year, 12, 31)
    if args.past_days is not None:
        return today - timedelta(days=args.past_days), today
    if args.date_from is None and args.date_to is None:
        return date(today.year, 1, 1), date(today.year, 12, 31)
    date_to = args.date_to or today
    date_from = args.date_from or date(date_to.year, 1, 1)
    if (date_to - date_from).days > MAX_PERIOD_DAYS:
        date_from = date.fromordinal(date_to.toordinal() - MAX_PERIOD_DAYS)
    return date_from, date_to


def _counts(counts) -> dict:
    return {"anwesend": counts.present, "verspaetet": counts.late, "entschuldigt": counts.excused, "abwesend": counts.absent,
            "total": counts.total, "quote_anwesend_prozent": _rate(counts.present + counts.late, counts.total)}


def _person(row, masker) -> str:
    """Person als Platzhalter (Maskierung) bzw. Name. Einträge ohne Konto (alte, von Hand getippte Namen)
    kennt die Maskierung nicht - sie gehen mit Maskierung nur als «Person ohne Konto» hinaus."""
    if masker is None:
        return row.name
    if row.key.startswith("id:"):
        try:
            return masker.label(int(row.key[3:]))
        except ValueError:
            return GUEST_LABEL
    return GUEST_LABEL


@tool(
    name="stats_overview", group="stats", channels=("connector", "assistant"), title="hocX: Statistik aus Protokollen",
    area="protocols", permission=P.MEETINGS_READ, input_model=StatsOverviewInput,
    description=(
        "Übersicht aus den abgeschlossenen Protokollen eines Zeitraums (von hocX gerechnet): Anzahl Protokolle, Anwesenheit "
        "aus den Anwesenheitsblöcken gesamt (zahlen.anwesenheit), für die fragende Person (zahlen.ich), je Monat und je Person "
        "(je Eintrag ein eigener Block zahlen: anwesend, verspätet, entschuldigt, abwesend, Quote), soweit hocX sie dir zeigt "
        "(sonst nur die eigene Zeile; Namen je nach Verbindung als «Person 1»). Zeitraum: year oder "
        "date_from/date_to (höchstens 3 Jahre) oder past_days (die letzten n Tage), ohne Angabe das laufende Jahr. "
        "Bussen und Finanzen nie. Pendenzen zählt todo_stats."
    ),
    assistant_description=(
        "Zahlen aus den Sitzungsprotokollen eines Zeitraums (hocX rechnet): protokolle (Anzahl abgeschlossene "
        "Protokolle), anwesenheit (an Sitzungen gesamt) und ich (eigene Anwesenheit). Für «wie viele Protokolle», "
        "«wie oft war ich an Sitzungen». year=2025 oder date_from/date_to oder past_days; ohne Angabe das laufende Jahr. "
        "Termine und Gruppenstunden zählt attendance_stats, Pendenzen todo_stats."
    ),
)
def stats_overview(db, principal: ToolContext, args: StatsOverviewInput) -> Output:
    date_from, date_to = _period(args)
    stats = source.protocol_stats(db, principal, date_from=date_from, date_to=date_to)
    zeitraum = {"von": date_from.isoformat(), "bis": date_to.isoformat()}
    if stats is None:
        return Output(data={"zeitraum": zeitraum, "zahlen": {"protokolle": 0}, "je_monat": [], "je_person": []}, area="protocols")
    masker = principal.masker(db) if principal.mask_names_for("protocols") else None
    people = sorted(stats.per_person, key=lambda row: (-row.counts.total, row.key))[: min(args.per_person_limit, principal.budget.list_rows)]
    # Die fragende Person («ich»): eigene Zeile, auch wenn sie über per_person_limit hinaus fiele;
    # nie in einem Protokoll erfasst = 0. Zahlen je Person und je Monat stehen je in einem eigenen
    # Zahlenblock (Schlüssel ohne Namen/Platzhalter; die Person steht im Feld daneben)
    own_key = f"id:{principal.user.user_id}"
    own = next((row.counts for row in stats.per_person if row.key == own_key), None)
    data = {
        "zeitraum": zeitraum,
        "grundlage": "abgeschlossene Protokolle",
        "zahlen": {"protokolle": stats.protocol_count, "anwesenheit": _counts(stats.total),
                   "ich": _counts(own if own is not None else AttendanceCounts())},
        "je_monat": [{"monat": month, "zahlen": _counts(counts)} for month, counts in stats.monthly.items()],
        "je_person": [{"person": _person(row, masker), "ich": row.key == own_key, "zahlen": _counts(row.counts)} for row in people],
        "je_person_sichtbar": "alle" if stats.everyone_visible else "nur_eigene",
        "personen_gesamt": len(stats.per_person),
    }
    # Keine einzelnen Objekte in der Ausgabe: gezählt wird über dieselbe Abfrage wie protocols_list
    return Output(data=data, area="protocols")
