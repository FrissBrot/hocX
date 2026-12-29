"""«Meine Woche» im KI-Assistenten (hocX 1.20, Analyse P1, Entscheid A10 b).

Karte beim Öffnen des Assistenten und Antwort auf «Was steht diese Woche an?» - **ohne KI-Anbieter und ohne
Kontingent**: hocX liest selbst, mit den Rechten der Person und der Werkzeug-Rolle ``hocx_assistant`` (dieselben
Leseregeln wie die Werkzeuge ``my_obligations`` und ``events_list``), und zeigt das Ergebnis direkt (nichts geht an
einen Anbieter, darum keine Pseudonymisierung nötig). Inhalte: eigene Pendenzen, die bis in sieben Tagen fällig oder
überfällig sind, eigene Abgaben mit Frist in dieser Zeit, Einladungen ohne Antwort und Termine der Woche, in denen die
Person eine Rolle hat. Nur Bereiche, die die Organisation für Datenfragen freigibt.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.security import CurrentUser

WEEK_DAYS = 7
MAX_ROWS = 12

# «Was steht (diese Woche) an?», «Was habe ich diese Woche?» - fest beantwortet wie «Was kannst du?»
_MY_WEEK_QUESTION = re.compile(
    r"^\s*(?:und\s+)?(?:was\s+(?:steht|stöht|isch|ist|läuft)\s+(?:(?:für\s+mich|bei\s+mir)\s+)?(?:diese|die|nächste)\s+woche\s+an"
    r"|was\s+steht\s+(?:für\s+mich\s+)?an|was\s+habe?\s+ich\s+diese\s+woche(?:\s+alles)?|meine\s+woche"
    r"|qu['’]est-ce\s+qui\s+m['’]attend\s+cette\s+semaine|ma\s+semaine|cosa\s+ho\s+questa\s+settimana|la\s+mia\s+settimana"
    r"|what['’]?s\s+(?:on|up)\s+(?:for\s+me\s+)?this\s+week|my\s+week)\s*[?!.]*\s*$",
    re.IGNORECASE,
)


def is_my_week_question(question: str) -> bool:
    return len(question or "") <= 80 and bool(_MY_WEEK_QUESTION.match(question or ""))


def _due(row) -> date | None:
    due = row.resolved_due_date or row.ProtocolTodo.due_date
    return due.date() if due is not None and hasattr(due, "date") else due


def collect(db: Session, user: CurrentUser, *, platform=None) -> dict[str, Any] | None:
    """Inhalt der Karte oder None (Datenfragen aus bzw. weder Pendenzen noch Termine freigegeben)."""
    from app.assistant import settings_service
    from app.claude_access.anon import KnownEntities
    from app.claude_access.assistant_context import build_assistant_principal
    from app.claude_access.sources import events as event_source
    from app.claude_access.sources import mine as mine_source
    from app.claude_access.tool_db_role import tool_session
    from app.core.swiss_date import swiss_today

    access = settings_service.data_access(db, user, platform)
    if access.reason is not None or not ({"todos", "events"} & set(access.areas)):
        return None
    today = swiss_today()
    until = today + timedelta(days=WEEK_DAYS)
    principal = build_assistant_principal(user, areas=access.areas, known=KnownEntities())
    result: dict[str, Any] = {"from": today.isoformat(), "to": until.isoformat(), "todos": [], "submissions": [],
                              "invites": [], "events": [], "counts": {}}
    with tool_session(principal.tenant_id) as tool_db:
        if "todos" in access.areas:
            data = mine_source.obligations(tool_db, principal, today, invites_until=until if "events" in access.areas else today)
            submissions: dict[int, dict] = {}
            todos = []
            overdue = 0
            for row in data.rows:
                due = _due(row)
                if due is None or due > until:
                    continue
                todo = row.ProtocolTodo
                overdue += due < today
                assignment_id = getattr(todo, "submission_assignment_id", None)
                if assignment_id is not None and assignment_id in data.submissions:
                    title, _kind = data.submissions[assignment_id]
                    entry = submissions.setdefault(assignment_id, {"title": title, "due": due.isoformat(), "count": 0,
                                                                   "path": f"/todos?todo={todo.public_id}"})
                    entry["count"] += 1
                    entry["due"] = min(entry["due"], due.isoformat())
                    continue
                todos.append({"title": todo.task, "due": due.isoformat(), "overdue": due < today,
                              "path": f"/todos?todo={todo.public_id}"})
            result["todos"] = todos[:MAX_ROWS]
            result["submissions"] = sorted(submissions.values(), key=lambda item: item["due"])[:MAX_ROWS]
            result["invites"] = [{"title": event.title, "date": event.event_date.isoformat(),
                                  "deadline": deadline.isoformat(timespec="minutes") if deadline else None,
                                  "path": f"/events?event={event.public_id}"} for event, deadline in data.invites][:MAX_ROWS]
            result["counts"].update({"todos": len(todos), "overdue": overdue, "submissions": sum(item["count"] for item in submissions.values()),
                                     "invites": len(data.invites)})
        if "events" in access.areas:
            events = event_source.list_events(tool_db, principal, event_source.ListArgs(
                date_from=today, date_to=until, exclude_cancelled=True, person_id=user.user_id), offset=0, limit=MAX_ROWS)
            result["events"] = [{"title": event.title, "date": event.event_date.isoformat(),
                                 "time": event.start_time.strftime("%H:%M") if event.start_time else None,
                                 "location": event.location, "path": f"/events?event={event.public_id}"} for event in events]
            result["counts"]["events"] = len(events)
    result["empty"] = not any(result[key] for key in ("todos", "submissions", "invites", "events"))
    return result
