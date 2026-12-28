"""Werkzeug «Meine Zeit» (hocX 1.19, Entscheid 28.12.2026 «nur eigene Zeit»): ``time_mine`` - nur Kanal ``assistant``,
nur lesend, nur die Einträge der fragenden Person (``sources/time.py``: Person, Rechte, Sicht).

Zeitraum, Projekt und Status als Filter; hocX rechnet: Stunden je Status (gerundete Minuten wie die Auswertung der App,
Zurückgewiesene separat und nie in der Summe), je Projekt und die jüngsten Einträge. Keine Sätze und Beträge, keine
Beschreibungen. Dazu die Regeln der Organisation (Rundung, «Text ist Pflicht», Wochen-Erinnerung). Titel vertraulicher Projekte nur bei bestätigter Frage und dann als «[Projekt n]»; Stunden auf nicht
angezeigten Projekten stehen als Zahl im Block ``nicht_angezeigt``. Die Begründung einer Zurückweisung stammt von einer
anderen Person und geht durch die Namensmaskierung.
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.sources import my_time as source
from app.claude_access.tools.common import Cursor, Limit, masked, next_cursor, offset_of
from app.claude_access.tools.projects import _hours
from app.claude_access.tools.registry import tool
from app.core.permissions import P
from app.core.swiss_date import swiss_today
from app.services.content_access import CONFIDENTIAL

_STATUS_TEXT = {"draft": "nicht eingereicht", "submitted": "eingereicht, wartet auf Freigabe", "approved": "freigegeben",
                "rejected": "zurückgewiesen", "billed": "verrechnet"}
_REASON_MAX = 300
Period = Literal["this_week", "last_week", "this_month", "last_month", "this_year", "last_year"]
Status = Literal["draft", "submitted", "approved", "rejected", "billed"]


def _range(period: Period, today: date) -> tuple[date, date]:
    if period in ("this_week", "last_week"):
        start = today - timedelta(days=today.weekday())
        if period == "last_week":
            start -= timedelta(days=7)
        return start, start + timedelta(days=6)
    if period in ("this_month", "last_month"):
        first = today.replace(day=1)
        if period == "last_month":
            first = (first - timedelta(days=1)).replace(day=1)
        following = (first + timedelta(days=32)).replace(day=1)
        return first, following - timedelta(days=1)
    year = today.year - (1 if period == "last_year" else 0)
    return date(year, 1, 1), date(year, 12, 31)


def _title(masker, number, title, level) -> str:
    if level is not None and int(level) >= CONFIDENTIAL:
        return masker.project(number, title)
    return masked(masker, title) or ""


def _rules(settings: source.Settings) -> dict:
    """Regeln der Organisation (Einstellungen › Zeit): fertige Sätze, das Modell übernimmt sie."""
    return {
        "rundung": "auf die Viertelstunde je Eintrag" if settings.rounding_unit == 15 else "auf 6 Minuten je Eintrag",
        "text_pflicht": settings.text_required,
        "erinnerung": ("Montag 07:00 für die Vorwoche, wenn noch Einträge nicht eingereicht oder zurückgewiesen sind "
                       "(Kanal wählt die Person in den Benachrichtigungen)") if settings.week_reminder else "ausgeschaltet",
    }


class TimeMineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Vorgefertigter Zeitraum (rechnet hocX, Wochen Montag bis Sonntag) ODER von/bis; period gewinnt
    period: Period | None = None
    date_from: date | None = None
    date_to: date | None = None
    project_id: uuid.UUID | None = None
    status: Status | None = None
    cursor: Cursor | None = None
    limit: Limit = 15


@tool(
    name="time_mine", group="projects", channels=("assistant",), title="hocX: Meine Zeit", area="projects",
    permission=P.TIME_TRACK, input_model=TimeMineInput, features=("time_tracking",),
    description=(
        "Die eigene Zeiterfassung der fragenden Person (nie fremde Zeiten): Stunden je Status (nicht eingereicht, "
        "eingereicht, freigegeben, zurückgewiesen, verrechnet), je Projekt und die jüngsten Einträge. Filter: period "
        "(this_week, last_week, this_month, last_month, this_year, last_year) oder date_from/date_to, project_id "
        "(aus projects_list), status. Keine Sätze oder Beträge. Vertrauliche Projekttitel als [Projekt n]."
    ),
    assistant_description=(
        "Nur die EIGENE Zeiterfassung der fragenden Person: «Wie viele Stunden habe ich diese Woche erfasst?» -> "
        "period=\"this_week\"; «Was ist von mir noch nicht eingereicht?» -> status=\"draft\"; «Was wurde zurückgewiesen?» -> "
        "status=\"rejected\" (mit Begründung); «Stunden im März auf Projekt X» -> zuerst projects_list (query), dann project_id "
        "und date_from/date_to (YYYY-MM-DD). Stunden stehen als Text (z. B. «12.50 h», unverändert übernehmen), Anzahlen in "
        "zahlen; hocX rechnet, nie selbst addieren. Zurückgewiesene zählen nicht in stunden_gesamt. Zeiten anderer Personen "
        "gibt es hier nicht (auch nicht für Leitung): dann ehrlich sagen, dass der Assistent nur die eigene Zeit liest. "
        "Platzhalter [Projekt n] unverändert übernehmen. Fragen zu den Regeln der Erfassung («Muss ich einen Text "
        "eingeben?», «Wann werde ich erinnert?», «Wie wird gerundet?») beantwortet der Block regeln (period=\"this_week\")."
    ),
)
def time_mine(db, principal: ToolContext, args: TimeMineInput) -> Output:
    today = swiss_today()
    if not source.allowed(principal):
        return Output(data={"stand": today.isoformat(), "zahlen": {}, "hinweis": "Zeiterfassung für diese Person nicht freigegeben"},
                      area="projects")
    date_from, date_to = (_range(args.period, today) if args.period else (args.date_from, args.date_to))
    if date_from is not None and date_to is not None and date_from > date_to:
        date_from, date_to = date_to, date_from
    flt = source.Filter(date_from=date_from, date_to=date_to, project_id=args.project_id, status=args.status)
    masker = principal.masker(db)
    rows = source.totals(db, principal, flt)
    minutes: dict[str, int] = {}
    counts: dict[str, int] = {}
    hidden_minutes = hidden_entries = 0
    for row in rows:
        if row.level_hidden:
            if row.status != "rejected":
                hidden_minutes += int(row.rounded)
            hidden_entries += int(row.entries)
            continue
        minutes[row.status] = minutes.get(row.status, 0) + int(row.rounded)
        counts[row.status] = counts.get(row.status, 0) + int(row.entries)
    counted = sum(m for status, m in minutes.items() if status != "rejected")
    data: dict = {
        "stand": today.isoformat(),
        "zeitraum": {"von": date_from.isoformat() if date_from else None, "bis": date_to.isoformat() if date_to else None},
        "stunden_gesamt": _hours(counted),
        "stunden_je_status": {_STATUS_TEXT[s]: _hours(minutes.get(s, 0)) for s in source.STATUSES if s in minutes},
        "zahlen": {"eintraege": sum(counts.values()), "minuten_gesamt": counted,
                   **{f"eintraege_{s}": counts.get(s, 0) for s in source.STATUSES}},
        "hinweis": "gerundete Stunden wie in der Auswertung der App; Zurückgewiesene zählen nicht zur Summe; nur eigene Einträge",
        "regeln": _rules(source.settings(db, principal)),
    }
    if hidden_entries:
        data["nicht_angezeigt"] = {"eintraege": hidden_entries, "stunden": _hours(hidden_minutes),
                                   "grund": "Projekte mit Stufe vertraulich, ohne bestätigte Frage nicht angezeigt"}
    limit = min(args.limit, principal.budget.list_rows)
    offset = offset_of(args.cursor)
    if offset == 0:
        data["projekte"] = [
            {"id": str(r.project_public_id), "nummer": r.project_number, "titel": _title(masker, r.project_id, r.project_title, r.project_level),
             "stunden": _hours(int(r.rounded)), "eintraege": int(r.entries)}
            for r in source.by_project(db, principal, flt, limit)
        ]
    listed = source.entries(db, principal, flt, offset=offset, limit=limit)
    items = []
    for r in listed:
        item = {
            "datum": r.work_date.isoformat(), "stunden": _hours(int(r.rounded_minutes)),
            "projekt": {"id": str(r.project_public_id), "nummer": r.project_number,
                        "titel": _title(masker, r.project_id, r.project_title, r.project_level)},
            "taetigkeit": masked(masker, r.activity_name), "status": _STATUS_TEXT.get(r.status, r.status),
            "verrechenbar": bool(r.billable),
        }
        if r.status == "rejected" and r.reject_reason:
            item["begruendung"] = (masked(masker, r.reject_reason) or "")[:_REASON_MAX]
        items.append(item)
    data["eintraege"] = items
    data["next_cursor"] = next_cursor(offset, limit, len(items))
    return Output(data=data, area="projects")
