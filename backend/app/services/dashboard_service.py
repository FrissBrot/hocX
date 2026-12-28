"""Dashboard-System 1.12: Übersicht mit Widgets (Plan audit-reports/plans/2026-12-01-dashboard-system-plan.md).

Quelle des Katalogs ist ``permissions/dashboard-widgets.json`` (generiert nach
``core/dashboard_catalog_generated.py``). Grundsätze:

- **Berechtigungen statt Rollennamen.** Ob ein Widget erscheint, entscheiden allein die
  Berechtigung(en) und das gebuchte Feature (``CurrentUser.can``/``has_feature``). Fehlt das Recht,
  gibt es das Widget nicht - auch nicht ausgegraut oder im Anpassen-Katalog.
- **Dieselbe Prüfung wie der Fach-Endpunkt.** Jede Zusammenfassung ruft die Route bzw. den Dienst
  auf, den die Fachseite nutzt (inkl. ``require_permission``, Leser-Einschränkungen, Maskierung
  von Namen), und kürzt danach nur.
- **Gebündelt, aber unabhängig.** ``GET /api/dashboard`` liefert die kleinen Zusammenfassungen der
  Widgets im Layout in einer Anfrage. Jede läuft in einem eigenen Savepoint unter einem
  Statement-Timeout; scheitert eine, bekommt nur dieses Widget den Zustand ``error``.
- **Persönliches Layout** (``user_dashboard_preference``, Migration 0600) speichert nur Widget-IDs
  und Grössen je Schwerpunkt. Beim Lesen fällt still weg, was das Konto nicht mehr sehen darf;
  Widgets neuer Rechte (im Standard des Schwerpunkts, beim Speichern noch nicht bekannt) kommen
  ans Ende.
- Keine Rollen-Standards in v1 (Fachentscheid im Doc «hocX Dashboard-System»).
"""
from __future__ import annotations

import inspect
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import TypeAdapter
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined
from fastapi import params
from sqlalchemy import and_, case, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.swiss_date import swiss_today
from app.core import runtime_metrics
from app.core.dashboard_catalog_generated import CATALOG
from app.core.db import run_in_savepoint
from app.core.request_memo import request_memo
from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import CycleConfig, Event, FinanceAccount, FinanceTransaction, Tenant, UserDashboardPreference
from app.services.event_categories import HOLIDAY_CATEGORY_ID
from app.services.event_visibility import event_read_scope

_logger = logging.getLogger(__name__)

LAYOUT_VERSION: int = CATALOG["layout_version"]
MAX_DEFAULT_WIDGETS: int = CATALOG["max_default_widgets"]
SIZES: dict[str, int] = CATALOG["sizes"]
WIDGETS: dict[str, dict[str, Any]] = {widget["id"]: widget for widget in CATALOG["widgets"]}
WIDGET_ORDER: list[str] = [widget["id"] for widget in CATALOG["widgets"]]
FOCUS: list[dict[str, Any]] = CATALOG["focus"]
FOCUS_BY_ID: dict[str, dict[str, Any]] = {focus["id"]: focus for focus in FOCUS}
QUICK_ACTIONS: dict[str, dict[str, Any]] = CATALOG["quick_actions"]

# Obergrenze für eine Zusammenfassung (Plan: «Zusammenfassung mit Zeitlimit, sonst Zustand Fehler»)
SUMMARY_STATEMENT_TIMEOUT_MS = 2500
# Obergrenze für die ganze Anfrage GET /api/dashboard
REQUEST_BUDGET_SECONDS = 6.0
# Ab dieser Dauer je Widget ein Log-Eintrag (nur Widget-Code und Dauer)
SLOW_WIDGET_LOG_MS = 1000
# «Letzte Buchungen»: höchstens so viele Konten je Anfrage (je Konto eine Fach-Abfrage)
TX_MAX_ACCOUNTS = 8
LIST_LIMIT = 6
AGENDA_DAYS = 28
# Widgets «Meine Pendenzen» / «Termine & Fristen» (Design 6accd39c2348, 1.13): die Grösse L/XL zeigt
# mehr Zeilen als M, darum liefern beide etwas mehr als LIST_LIMIT; das Frontend kürzt je Grösse
TODOS_LIMIT = 8
PROTOCOL_WIDGET_LIMIT = 200  # Protokolle je Status für «Entwürfe» und «Zu genehmigen»
TODO_PAGE = 200  # Zeilen je Abruf der eigenen Pendenzen
TODO_MAX_PAGES = 10  # Obergrenze: 2000 Pendenzen je Person
AGENDA_LIMIT = 10
# «Einnahmen und Ausgaben»: aktuelles Geschäftsjahr (Periode des Hauptzyklus), ohne Hauptzyklus
# die letzten CHART_FALLBACK_MONTHS Monate bis heute
CHART_FALLBACK_MONTHS = 12
# Speicher-Hinweis im Widget «Organisation» ab dieser Auslastung (wie inbox.STORAGE_LEVELS)
STORAGE_HINT_PERCENT = 80


def _perm(key: str) -> P:
    return P(key)


# ── Sichtbarkeit ───────────────────────────────────────────────────────────


def widget_visible(user: CurrentUser, widget_id: str) -> bool:
    """Darf das Konto das Widget sehen? Recht (eines genügt; leer = jedes Konto) plus Feature,
    das auch im Nur-Lesen-Zustand nach einem Downgrade lesbar bleibt."""
    widget = WIDGETS.get(widget_id)
    if widget is None:
        return False
    feature = widget["feature"]
    if feature is not None and not user.has_feature(feature, write=False):
        return False
    visible = widget["visible"]
    if not visible:
        return True
    return any(_perm(key) in user.permissions for key in visible)


def allowed_widgets(user: CurrentUser) -> list[str]:
    return [widget_id for widget_id in WIDGET_ORDER if widget_visible(user, widget_id)]


def _feature_read_only(user: CurrentUser, feature: str | None) -> bool:
    return feature is not None and not user.has_feature(feature) and user.has_feature(feature, write=False)


def widget_actions(user: CurrentUser, widget_id: str) -> list[str]:
    """Aktionen, die das Konto direkt im Widget ausführen darf (dieselbe Prüfung wie die Schreibroute)."""
    widget = WIDGETS[widget_id]
    if _feature_read_only(user, widget["feature"]):
        return []
    return [action for action, key in widget["actions"].items() if user.can(_perm(key))]


def available_foci(user: CurrentUser) -> list[str]:
    """Passende Schwerpunkte in Rangfolge; «Mitglied» nur, wenn sonst keiner passt."""
    matching = []
    for focus in FOCUS:
        if not focus["when"]:
            continue
        if focus["feature"] is not None and not user.has_feature(focus["feature"]):
            continue
        if all(user.can(_perm(key)) for key in focus["when"]):
            matching.append(focus["id"])
    return matching or [FOCUS[-1]["id"]]


def quick_actions(user: CurrentUser, focus_id: str) -> list[str]:
    result = []
    for code in FOCUS_BY_ID[focus_id]["quick_actions"]:
        action = QUICK_ACTIONS[code]
        if action["feature"] is not None and not user.has_feature(action["feature"]):
            continue
        if user.can(_perm(action["permission"])):
            result.append(code)
    return result


# ── Layout ─────────────────────────────────────────────────────────────────


def default_layout(user: CurrentUser, focus_id: str, *, setup_open: bool, allowed: list[str] | None = None) -> list[dict[str, str]]:
    """Standard des Schwerpunkts, ohne Widgets ohne Recht (rückt nach, keine Lücken). Hero
    «Organisation» nur, solange die Einrichtung offen ist; danach steht das Hero-Widget danach
    (z. B. Nächste Sitzung) vorne. Beim Schwerpunkt «Mitglied» hängen Widgets weiterer Rechte
    hinten an (eigene Rollen ohne passenden Schwerpunkt, Doc «Bis dahin gilt»)."""
    allowed = allowed if allowed is not None else allowed_widgets(user)
    allowed_set = set(allowed)
    focus = FOCUS_BY_ID[focus_id]
    items = [{"id": wid, "size": size} for wid, size in focus["widgets"] if wid in allowed_set]
    after_setup = focus.get("hero_after_setup")
    if after_setup and not setup_open:
        index = next((i for i, item in enumerate(items) if item["id"] == after_setup), None)
        if index is not None:
            items.insert(0, items.pop(index))
    if not focus["when"]:
        present = {item["id"] for item in items}
        for wid in allowed:
            if len(items) >= MAX_DEFAULT_WIDGETS:
                break
            if wid not in present:
                items.append({"id": wid, "size": WIDGETS[wid]["default_size"]})
    return items[:MAX_DEFAULT_WIDGETS]


def _sanitize(items: Any, allowed_set: set[str]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(items, list):
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        wid, size = item.get("id"), item.get("size")
        if not isinstance(wid, str) or wid not in allowed_set or wid in seen:
            continue
        if size not in WIDGETS[wid]["sizes"]:
            size = WIDGETS[wid]["default_size"]
        seen.add(wid)
        result.append({"id": wid, "size": size})
    return result


def _migrate_layout(layout: dict[str, Any], version: int) -> dict[str, Any]:
    """Gespeichertes Layout auf die aktuelle Katalog-Version heben. Version 1 ist die erste; spätere
    Umbenennungen/Zusammenlegungen von Widgets werden hier beschrieben (alte ID -> neue ID)."""
    return layout if isinstance(layout, dict) else {}


def load_preference(db: Session, user: CurrentUser) -> dict[str, Any]:
    row = db.get(UserDashboardPreference, (user.user_id, user.current_tenant_id))
    if row is None or row.tenant_id != user.current_tenant_id or row.user_id != user.user_id:
        return {}
    return _migrate_layout(row.layout or {}, row.layout_version)


def resolve(user: CurrentUser, preference: dict[str, Any], *, setup_open: bool) -> dict[str, Any]:
    """Aktiver Schwerpunkt und Layout für das Konto (ohne Daten)."""
    allowed = allowed_widgets(user)
    allowed_set = set(allowed)
    foci = available_foci(user)
    stored_focus = preference.get("focus")
    active = stored_focus if stored_focus in foci else foci[0]
    defaults = default_layout(user, active, setup_open=setup_open, allowed=allowed)
    stored = (preference.get("layouts") or {}).get(active) if isinstance(preference.get("layouts"), dict) else None
    customized = isinstance(stored, dict) and isinstance(stored.get("widgets"), list)
    if customized:
        layout = _sanitize(stored["widgets"], allowed_set)
        known = set(stored.get("known") or [])
        present = {item["id"] for item in layout}
        # Neue Rechte: Widgets aus dem Standard, die beim Speichern noch nicht erlaubt waren, ans Ende
        layout.extend(item for item in defaults if item["id"] not in known and item["id"] not in present)
    else:
        layout = defaults
    return {"focus": active, "foci": foci, "layout": layout, "customized": customized, "allowed": allowed}


def save_preference(
    db: Session, user: CurrentUser, *, focus: str, widgets: list[dict[str, str]] | None, version: int, reset: bool = False,
) -> None:
    """Aktiven Schwerpunkt und optional dessen Layout speichern (``widgets=None``: Layout bleibt,
    ``reset``: Standard wiederherstellen). Nur
    Widgets und Schwerpunkte, die das Konto jetzt sehen darf; ``known`` merkt sich, was beim
    Speichern erlaubt war (für «neue Rechte fügen ihre Widgets am Ende an»). Ohne Commit."""
    if version != LAYOUT_VERSION:
        raise HTTPException(status_code=409, detail={"code": "dashboard_layout_version", "message": "Layout version changed"})
    if focus not in available_foci(user):
        raise HTTPException(status_code=422, detail={"code": "dashboard_unknown_focus", "message": "Unknown focus"})
    allowed = allowed_widgets(user)
    preference = load_preference(db, user)
    layouts = dict(preference.get("layouts") or {}) if isinstance(preference.get("layouts"), dict) else {}
    # Gespeicherte Layouts nicht mehr passender Schwerpunkte bleiben nicht liegen
    foci = set(available_foci(user))
    layouts = {key: value for key, value in layouts.items() if key in foci}
    if reset:
        layouts.pop(focus, None)
    elif widgets is not None:
        for item in widgets:
            if item["id"] not in WIDGETS or item["id"] not in allowed:
                raise HTTPException(status_code=422, detail={"code": "dashboard_unknown_widget", "message": "Unknown widget"})
            if item["size"] not in WIDGETS[item["id"]]["sizes"]:
                raise HTTPException(status_code=422, detail={"code": "dashboard_invalid_size", "message": "Invalid size"})
        layouts[focus] = {"widgets": _sanitize(widgets, set(allowed)), "known": allowed}
    layout = {"focus": focus, "layouts": layouts}
    statement = pg_insert(UserDashboardPreference).values(
        user_id=user.user_id, tenant_id=user.current_tenant_id, layout=layout, layout_version=LAYOUT_VERSION,
    )
    db.execute(statement.on_conflict_do_update(
        index_elements=["user_id", "tenant_id"],
        set_={"layout": layout, "layout_version": LAYOUT_VERSION, "updated_at": func.now()},
    ))


# ── Zusammenfassungen ──────────────────────────────────────────────────────


def _call(route: Callable[..., Any], **kwargs: Any) -> Any:
    """Route direkt aufrufen (gleiche Prüfungen wie der Fach-Endpunkt). Nicht übergebene
    Query-Parameter bekommen ihren Standardwert statt des ``Query(...)``-Objekts."""
    for name, parameter in inspect.signature(route).parameters.items():
        if name in kwargs or parameter.default is inspect.Parameter.empty:
            continue
        default = parameter.default
        # Eine Abhängigkeit (Depends) würde hier still übersprungen - z. B. ein späterer Guard.
        # Solche Routen nicht direkt aufrufen (Security-Review N3).
        if isinstance(default, params.Depends):
            raise TypeError(f"{route.__name__}: Abhängigkeit {name!r} muss übergeben werden")
        if isinstance(default, FieldInfo):
            if default.default is PydanticUndefined:
                raise TypeError(f"{route.__name__}: Pflichtparameter {name!r} fehlt")
            default = default.default
        kwargs[name] = default
    return route(**kwargs)


def _dump(model: Any, value: Any) -> Any:
    """Wie FastAPI eine Antwort serialisiert (response_model), damit dieselben Felder ankommen."""
    return jsonable_encoder(TypeAdapter(model).validate_python(value, from_attributes=True))


def _session(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import protocols as protocol_routes
    from app.schemas.protocol import NextSessionRead

    sessions = _dump(list[NextSessionRead], _call(protocol_routes.get_upcoming_sessions, db=db, user=user))
    # Ohne «Entwürfe ansehen» nur als Termin (slot, 1.12.2)
    sessions = [session for session in sessions if session.get("protocol") or session.get("slot")][:3]
    return {"sessions": sessions, "empty": not sessions}


def _todos(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import todos as todo_routes
    from app.schemas.protocol import TodoListItem

    # Eigene Pendenzen (GET /api/todos/my: meetings.read oder todos.complete_own). Ohne «Sitzungen
    # ansehen» nur Pendenzen ohne Protokoll; «restricted» sagt im Widget, dass Protokoll-Pendenzen
    # das Recht brauchen (Nutzerentscheid 1.12.2)
    if not user.can(P.MEETINGS_READ) and not user.can(P.TODOS_COMPLETE_OWN):
        return {"items": [], "open": 0, "overdue": 0, "empty": True, "restricted": True}
    # Die Liste ordnet offene Pendenzen vor erledigte: weitere Seiten nur, solange die letzte Zeile der
    # vollen Seite noch offen ist, sonst zählte das Widget nur die ersten TODO_PAGE (Zähler/Überfällige)
    rows: list[dict[str, Any]] = []
    for page in range(TODO_MAX_PAGES):
        chunk = _dump(list[TodoListItem], _call(todo_routes.list_my_todos, skip=page * TODO_PAGE, limit=TODO_PAGE, db=db, user=user))
        rows.extend(chunk)
        if len(chunk) < TODO_PAGE or chunk[-1].get("todo_status_code") in ("done", "cancelled"):
            break
    today = swiss_today().isoformat()
    open_items = [row for row in rows if row.get("todo_status_code") not in ("done", "cancelled")]
    open_items.sort(key=lambda row: (row.get("resolved_due_date") or "9999-12-31"))
    overdue = sum(1 for row in open_items if row.get("resolved_due_date") and str(row["resolved_due_date"])[:10] < today)
    # Offene Anmeldungen als eigene Gruppe zuoberst in «Meine Pendenzen» (Design 1.18): Termine mit
    # «Anmeldung erforderlich», zu denen die Person eingeladen ist und noch nicht geantwortet hat
    # (kein eigenes Recht - nur Eingeladene). Beantwortete verschwinden; geschlossene bleiben bis
    # zum Terminende mit Ansprechperson. Die Antwort setzt die bestehende Route /api/my/events/{id}/rsvp.
    attendance = _attendance_tasks(db, user)
    return {
        "items": open_items[:TODOS_LIMIT], "attendance": attendance,
        "open": len(open_items) + len(attendance), "overdue": overdue,
        "empty": not open_items and not attendance,
        # Ohne «Entwürfe ansehen» erscheinen Pendenzen aus Protokollen erst nach dem Abschluss
        "drafts_hidden": not user.can(P.MEETINGS_READ_DRAFTS),
        "restricted": not user.can(P.MEETINGS_READ),
    }


def _attendance_tasks(db: Session, user: CurrentUser) -> list[dict[str, Any]]:
    """Offene Anmelde-Aufgaben der Person (noch nicht beantwortet), inkl. gerade geschlossener.
    Reicht die bestehende Serialisierung von /api/my/events weiter (schema MyEventItem)."""
    from app.api.routes.event_attendance import _my_item
    from app.schemas.event_attendance import MyEventItem
    from app.services import event_attendance_service as attendance_svc

    pairs = attendance_svc.my_upcoming(db, user, today=swiss_today(), include_closed=True)
    items = [_my_item(db, event, row, can_manage=attendance_svc.can_manage(user, event)) for event, row in pairs if row.rsvp is None]
    return _dump(list[MyEventItem], items)


def _not_bare_session_marker():
    """Automatisch erzeugte Sitzungs-Platzhalter ohne Protokoll ausblenden - wie GET /api/events
    und der ICS-Feed (EventRepository.list; 1.12.2, B-9)."""
    from app.models import Protocol

    from app.repositories.event_repository import visible_event_condition

    return visible_event_condition()


def _agenda(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.core.security import require_permission

    require_permission(user, P.MEETINGS_READ)  # wie GET /api/events
    today = swiss_today()
    until = today + timedelta(days=AGENDA_DAYS)
    rows = db.execute(
        select(Event.id, Event.public_id, Event.title, Event.event_date, Event.event_end_date, Event.start_time, Event.location,
               Event.tag, Event.event_category_id, Event.attendance_enabled, Event.attendance_closed_at,
               Event.rsvp_deadline_at)
        .where(
            event_read_scope(user).clause(), Event.is_cancelled.is_(False),  # K6: Mandant + Stufe
            func.coalesce(Event.event_end_date, Event.event_date) >= today,
            Event.event_date <= until,
            _not_bare_session_marker(),
        )
        .order_by(Event.event_date, Event.start_time.nulls_last())
        .limit(AGENDA_LIMIT)
    ).all()
    # Antwortstatus je Termin für die eigene Anmeldung (Design 1.18): «Antwort offen» / «angemeldet» /
    # «abgemeldet» / «geschlossen». Nur für Eingeladene (eigene Zeile vorhanden), wie attendance-summary.
    attendance_status = _agenda_attendance_status(db, user, rows)
    # Ferien & Feiertage erscheinen seit 1.13 als ruhige Info-Zeile (Design 6accd39c2348), zählen
    # aber weiter nicht als Termin mit Protokoll/Anwesenheit (services/event_categories.py)
    items = [
        {"kind": "event", "id": str(row.public_id), "title": row.title, "date": row.event_date.isoformat(),
         "end_date": row.event_end_date.isoformat() if row.event_end_date else None,
         "time": row.start_time.strftime("%H:%M") if row.start_time else None, "sub": row.location or row.tag or "",
         "category_id": row.event_category_id, "quiet": row.event_category_id == HOLIDAY_CATEGORY_ID,
         "attendance": attendance_status.get(row.id)}
        for row in rows
    ]
    # Abgabefristen zusätzlich mit submissions.read (Feature Abgabebox), wie GET /api/submission-assignments;
    # Fortschritt wie GET /api/submission-assignments/summaries (gleiches Recht, gleiche Reichweite)
    if user.can(P.SUBMISSIONS_READ):
        open_assignments = [assignment for assignment in _assignments(db, user) if not assignment.get("completed_at")]
        deadlines = [
            assignment for assignment in open_assignments
            if assignment.get("deadline") and today.isoformat() <= str(assignment["deadline"]) <= until.isoformat()
        ]
        summaries = _submission_summaries(db, user) if deadlines else {}
        for assignment in deadlines:
            summary = summaries.get(assignment["id"]) or {}
            items.append({"kind": "deadline", "id": assignment["id"], "title": assignment["title"], "date": str(assignment["deadline"]),
                          "end_date": None, "time": None, "sub": "", "category_id": None, "quiet": False,
                          "submitted": summary.get("submitted", 0), "total": summary.get("total", 0)})
        items.extend(_element_deadlines(db, user, open_assignments, today, until))
    items.sort(key=lambda item: (max(item["date"], today.isoformat()), item["time"] or ""))
    return {"items": items[:AGENDA_LIMIT], "days": AGENDA_DAYS, "empty": not items}


def _agenda_attendance_status(db: Session, user: CurrentUser, rows: list[Any]) -> dict[int, str]:
    """Eigener Antwortstatus je Termin mit «Anmeldung erforderlich», nur für Eingeladene (materialisierte
    Zeile, wie attendance-summary). Werte: open / accepted / declined / closed."""
    from app.services import event_attendance_service as attendance_svc

    event_ids = [row.id for row in rows if row.attendance_enabled]
    if not event_ids:
        return {}
    mine = attendance_svc.my_rows(db, user.current_tenant_id, user.user_id, event_ids)
    by_id = {row.id: row for row in rows}
    now = attendance_svc._now()
    result: dict[int, str] = {}
    for event_id, attendance_row in mine.items():
        if attendance_row.no_longer_invited:
            continue
        row = by_id.get(event_id)
        if row is None:
            continue
        if attendance_row.rsvp == "accepted":
            result[event_id] = "accepted"
        elif attendance_row.rsvp == "declined":
            result[event_id] = "declined"
        else:
            # starts_at liest nur event_date/start_time - die Select-Zeile trägt beide; der
            # Anmeldeschluss (rsvp_deadline_at, 1.18) schliesst die offene Antwort ebenfalls.
            started = attendance_svc.starts_at(row) <= now
            closed = row.attendance_closed_at is not None or started or attendance_svc.registration_closed(row, now)
            result[event_id] = "closed" if closed else "open"
    return result


# Abgaben, deren Elemente eigene Fristen haben (Einzelabgaben mit Elementen, Termin-Abgaben); bei
# Listen-Abgaben gilt die Frist der Abgabe für alle Einträge
ELEMENT_DEADLINE_SOURCES = ("manual", "events")
# Höchstens so viele Abgaben je Anfrage auf Element-Fristen prüfen (je Abgabe eine Fach-Abfrage)
ELEMENT_DEADLINE_MAX_ASSIGNMENTS = 12


def _element_deadlines(db: Session, user: CurrentUser, assignments: list[dict[str, Any]], today: date, until: date) -> list[dict[str, Any]]:
    """Fristen einzelner Abgabe-Elemente (Fensterende je Element) im Zeitraum, über
    GET /api/submission-assignments/{id}/elements - gleiches Recht und gleiche Prüfer-Reichweite
    wie die Abgabenliste. Ohne Elemente, die von Hand geschlossen sind oder deren Frist die der
    Abgabe selbst ist (die steht schon als eigene Zeile)."""
    from app.api.routes import submission_assignments as submission_routes
    from app.schemas.submission import SubmissionElementRead

    candidates = [assignment for assignment in assignments if assignment.get("source_type") in ELEMENT_DEADLINE_SOURCES]
    items: list[dict[str, Any]] = []
    for assignment in candidates[:ELEMENT_DEADLINE_MAX_ASSIGNMENTS]:
        try:
            elements = _dump(list[SubmissionElementRead], _call(
                submission_routes.list_elements, assignment_id=uuid.UUID(str(assignment["id"])), db=db, user=user,
            ))
        except HTTPException as exc:
            # Abgabe zwischen Liste und Elementen gelöscht oder Zuweisung entzogen: überspringen
            if exc.status_code == 404:
                continue
            raise
        own_deadline = str(assignment.get("deadline") or "")
        for element in elements:
            end = element.get("window_end")
            if not end or element.get("status") == "closed" or str(end) == own_deadline:
                continue
            if not today.isoformat() <= str(end) <= until.isoformat():
                continue
            label = element.get("label") or ""
            items.append({
                "kind": "deadline", "id": assignment["id"], "title": assignment["title"], "date": str(end),
                "end_date": None, "time": None, "sub": "", "category_id": None, "quiet": False,
                # Element nur nennen, wenn es nicht die Abgabe selbst ist (Standard-Element einer Einzelabgabe)
                "element": label if label and label != assignment["title"] else None, "element_ref": element["element_ref"],
                "submitted": 1 if element.get("status") == "submitted" else 0, "total": 1,
            })
    return items


def _assignments(db: Session, user: CurrentUser) -> list[dict[str, Any]]:
    from app.api.routes import submission_assignments as submission_routes
    from app.schemas.submission import SubmissionAssignmentRead

    return _dump(list[SubmissionAssignmentRead], _call(submission_routes.list_assignments, db=db, user=user))


def _myfines(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.core.security import require_feature
    from app.repositories.fines_repository import FinesRepository
    from app.schemas.fines import AttendanceFineListItem
    from app.services.access_service import AccessService

    # Eigene Bussen: wie GET /api/fines ohne reports.personal (eigene Daten, Feature lesend)
    require_feature(user, "finance", write=False)
    require_feature(user, "fines", write=False)
    rows = _dump(list[AttendanceFineListItem], FinesRepository().list_fines_for_user(
        db, user.current_tenant_id, user.user_id, skip=0, limit=50, status="pending",
        # Protokollnummer/-datum nur aus lesbaren Protokollen (1.12.2, B-10)
        protocol_scope=AccessService().protocol_read_scope(db, user),
    ))
    # Anzahl und Summe über alle offenen Bussen der Person (serverseitig), nicht aus der Seite der Liste
    summary = FinesRepository().open_fines_summary(db, user.current_tenant_id, user_id=user.user_id)
    totals = [{"currency_label": row["currency_label"], "amount": round(float(row["amount"] or 0), 2)} for row in summary["totals"]]
    return {"items": rows[:LIST_LIMIT], "count": summary["count"], "totals": totals, "empty": not summary["count"]}


def _fines(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import fines as fine_routes
    from app.schemas.fines import AttendanceFineListItem, OpenFinesSummary

    # Recht ohne Abo-Schreibprüfung (can() verlangt das Schreib-Abo): im Nur-Lesen-Zustand bleibt die
    # Liste sichtbar, die Fach-Routen prüfen das Lese-Abo selbst; Aktionen kommen aus widget_actions
    if P.FINES_MANAGE not in user.permissions:
        raise HTTPException(status_code=403)
    summary = _dump(OpenFinesSummary, _call(fine_routes.open_fines_summary, db=db, user=user))
    rows = _dump(list[AttendanceFineListItem], _call(fine_routes.list_fines, skip=0, limit=LIST_LIMIT, fine_status="pending", db=db, user=user))
    return {"items": rows, "summary": summary, "empty": not summary.get("count")}


def _cash(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import finance as finance_routes
    from app.schemas.finance import FinanceAccountRead

    accounts = _dump(list[FinanceAccountRead], _call(finance_routes.list_accounts, db=db, user=user))
    return {"accounts": accounts, "empty": not accounts}


def _tx(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import finance as finance_routes
    from app.schemas.finance import FinanceAccountRead, FinanceTransactionRead

    # Je Konto über die Fach-Route (inkl. Maskierung gebüsster Namen ohne reports.personal)
    accounts = _dump(list[FinanceAccountRead], _call(finance_routes.list_accounts, db=db, user=user))
    items: list[dict[str, Any]] = []
    for account in accounts[:TX_MAX_ACCOUNTS]:
        rows = _dump(list[FinanceTransactionRead], _call(
            finance_routes.list_transactions, account_id=uuid.UUID(str(account["id"])), skip=0, limit=LIST_LIMIT, year=None, db=db, user=user,
        ))
        for row in rows:
            items.append({**row, "account_name": account["name"], "currency_label": account["currency_label"]})
    items.sort(key=lambda row: (str(row["transaction_date"]), str(row["created_at"])), reverse=True)
    return {"items": items[:LIST_LIMIT], "empty": not items}


def chart_period(db: Session, tenant_id: int, today: date) -> dict[str, Any]:
    """Zeitraum des Widgets «Einnahmen und Ausgaben»: die heutige Periode des Hauptzyklus
    (Geschäftsjahr, 1.11), sonst die letzten ``CHART_FALLBACK_MONTHS`` Monate bis heute."""
    from app.core.cycle_utils import cycle_bounds, get_cycle_year

    cycle = db.scalar(
        select(CycleConfig).where(CycleConfig.tenant_id == tenant_id, CycleConfig.is_primary.is_(True)).limit(1)
    )
    if cycle is not None:
        start, end = cycle_bounds(get_cycle_year(today, cycle.reset_month, cycle.reset_day), cycle.reset_month, cycle.reset_day)
        return {"basis": "cycle", "start": start, "end": end, "cycle_name": cycle.name}
    start = today.replace(day=1)
    for _ in range(CHART_FALLBACK_MONTHS - 1):
        start = (start - timedelta(days=1)).replace(day=1)
    return {"basis": "rolling", "start": start, "end": today, "cycle_name": None}


def _chart(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.core.security import require_permission
    from app.services.todo_fine_service import today as today_local

    require_permission(user, P.FINANCES_READ)  # wie GET /api/finance/accounts/{id}/summary
    tenant = db.get(Tenant, user.current_tenant_id)
    currency = (tenant.finance_currency if tenant is not None else None) or "CHF"
    # Schweizer «heute» wie bei den Zyklus-Diagrammen (statistics_common.chart_cycle_bounds)
    period = chart_period(db, user.current_tenant_id, today_local())
    start, end = period["start"], period["end"]
    month = func.date_trunc("month", FinanceTransaction.transaction_date)
    rows = db.execute(
        select(
            month.label("month"),
            func.coalesce(func.sum(case((FinanceTransaction.amount > 0, FinanceTransaction.amount), else_=0)), 0).label("income"),
            func.coalesce(func.sum(case((FinanceTransaction.amount < 0, -FinanceTransaction.amount), else_=0)), 0).label("expense"),
        )
        .join(FinanceAccount, and_(FinanceAccount.id == FinanceTransaction.account_id, FinanceAccount.tenant_id == user.current_tenant_id))
        .where(FinanceAccount.currency_label == currency, FinanceTransaction.transaction_date >= start, FinanceTransaction.transaction_date <= end)
        .group_by(month)
    ).all()
    by_month = {row.month.date().isoformat()[:7]: row for row in rows}
    months = []
    cursor = start.replace(day=1)
    while cursor <= end:
        key = cursor.isoformat()[:7]
        row = by_month.get(key)
        months.append({"month": key, "income": float(row.income) if row else 0.0, "expense": float(row.expense) if row else 0.0})
        cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    return {
        "currency_label": currency, "months": months, "empty": not rows, "basis": period["basis"],
        "period_start": start.isoformat(), "period_end": end.isoformat(),
        # Name des Jahreszyklus nur, wer Zyklen sonst auch sieht (GET /api/cycle-configs)
        "cycle_name": period["cycle_name"] if user.can(P.MEETINGS_READ) else None,
    }


def _protocols(db: Session, user: CurrentUser, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
    from app.api.routes import protocols as protocol_routes
    from app.schemas.protocol import ProtocolRead

    # Je Status abfragen: die Liste ordnet nach Anlage-Reihenfolge, ein Filter erst danach übersähe
    # (und zählte nicht) ältere Protokolle hinter den 60 neuesten (z. B. eine vergessene Genehmigung)
    picked = [
        row
        for status in statuses
        for row in _dump(list[ProtocolRead], _call(protocol_routes.list_protocols, q=None, status_filter=status, skip=0, limit=PROTOCOL_WIDGET_LIMIT, db=db, user=user))
    ]
    picked.sort(key=lambda row: str(row.get("protocol_date") or ""))
    return [
        {"id": row["id"], "title": row.get("title") or row.get("protocol_number"), "protocol_number": row.get("protocol_number"),
         "protocol_date": row.get("protocol_date"), "status": row.get("status")}
        for row in picked
    ]


def _drafts(db: Session, user: CurrentUser) -> dict[str, Any]:
    if not user.can(P.MEETINGS_EDIT):
        raise HTTPException(status_code=403)
    items = _protocols(db, user, ("vorbereitet", "durchgeführt"))
    return {"items": items[:LIST_LIMIT], "count": len(items), "empty": not items}


def _approve(db: Session, user: CurrentUser) -> dict[str, Any]:
    if not user.can(P.MEETINGS_APPROVE):
        raise HTTPException(status_code=403)
    items = _protocols(db, user, ("durchgeführt",))
    return {"items": items[:LIST_LIMIT], "count": len(items), "empty": not items}


def _packages(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import task_packages as package_routes
    from app.schemas.task_package import TaskPackageRead

    rows = _dump(list[TaskPackageRead], _call(package_routes.list_task_packages, db=db, user=user))
    items = [
        {"id": row["id"], "name": row.get("name"), "item_count": len(row.get("items") or []), "open_todo_count": row.get("open_todo_count", 0),
         "next_due": row.get("next_due")}
        for row in rows if row.get("is_active")
    ]
    return {"items": items[:LIST_LIMIT], "count": len(items), "empty": not items}


def _subs(db: Session, user: CurrentUser) -> dict[str, Any]:
    if P.SUBMISSIONS_MANAGE not in user.permissions:  # wie _fines: Lese-Abo prüfen die Fach-Routen
        raise HTTPException(status_code=403)
    open_items = [row for row in _assignments(db, user) if not row.get("completed_at")]
    open_items.sort(key=lambda row: str(row.get("deadline") or "9999-12-31"))
    summaries = _submission_summaries(db, user)
    items = [
        {"id": row["id"], "title": row["title"], "deadline": row.get("deadline"),
         "submitted": (summaries.get(row["id"]) or {}).get("submitted", 0), "total": (summaries.get(row["id"]) or {}).get("total", 0)}
        for row in open_items[:LIST_LIMIT]
    ]
    return {"items": items, "count": len(open_items), "empty": not open_items}


def _submission_summaries(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import submission_assignments as submission_routes
    from app.schemas.submission import SubmissionSummaryRead

    return _dump(dict[str, SubmissionSummaryRead], _call(submission_routes.get_assignment_summaries, db=db, user=user))


def _review(db: Session, user: CurrentUser) -> dict[str, Any]:
    if not user.can(P.SUBMISSIONS_REVIEW):
        raise HTTPException(status_code=403)
    summaries = _submission_summaries(db, user)
    items = []
    for row in _assignments(db, user):
        summary = summaries.get(row["id"]) or {}
        if row.get("completed_at") or not summary.get("submitted"):
            continue
        items.append({"id": row["id"], "title": row["title"], "submitted": summary.get("submitted", 0), "total": summary.get("total", 0)})
    return {"items": items[:LIST_LIMIT], "count": len(items), "empty": not items}


def _files(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import files as file_routes
    from app.schemas.files import FileOverviewItem

    rows = _dump(list[FileOverviewItem], _call(file_routes.list_files, skip=0, limit=LIST_LIMIT, sort_by="created_at", sort_dir="desc", db=db, user=user))
    items = [
        {"id": row["id"], "original_name": row["original_name"], "created_at": row["created_at"], "is_image": row["is_image"],
         "mime_type": row.get("mime_type"), "ref_label": row.get("ref_label")}
        for row in rows
    ]
    return {"items": items, "empty": not items}


def _org(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import dpa as dpa_routes
    from app.core.security import require_permission
    from app.repositories.file_repository import StoredFileRepository
    from app.services.setup import service as setup_service

    require_permission(user, P.SETTINGS_MANAGE)  # wie GET /api/storage/usage, /api/dpa
    setup = setup_service.summary(db, user)
    tenant = db.get(Tenant, user.current_tenant_id)
    quota = tenant.storage_quota_bytes if tenant is not None else None
    storage = None
    if quota:
        used = StoredFileRepository().total_bytes_for_tenant(db, user.current_tenant_id)
        percent = int(used * 100 / quota) if quota > 0 else 0
        storage = {"used_bytes": used, "quota_bytes": quota, "percent": percent, "warning": percent >= STORAGE_HINT_PERCENT}
    dpa_pending = bool(_call(dpa_routes.get_dpa_state, db=db, user=user).pending)
    setup_open = setup["mode"] != "off" and setup["progress"]["open"] > 0
    hints = (1 if setup_open else 0) + (1 if storage and storage["warning"] else 0) + (1 if dpa_pending else 0)
    return {
        "setup": {"open": setup_open, "done": setup["progress"]["done"], "total": setup["progress"]["total"], "mode": setup["mode"]},
        "storage": storage, "dpa_pending": dpa_pending, "empty": hints == 0,
    }


def _access(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.api.routes import users as user_routes

    rows = _call(user_routes.list_users, db=db, user=user)
    logins = [row for row in rows if row.login_enabled]
    return {
        "logins": len(logins), "with_mfa": sum(1 for row in logins if row.mfa_enabled),
        "pending_email": sum(1 for row in rows if row.pending_email), "empty": not logins,
    }


def _security(db: Session, user: CurrentUser) -> dict[str, Any]:
    from app.auth_security import read_service
    from app.core.security import require_permission

    require_permission(user, P.SECURITY_READ)  # wie GET /api/auth-security/activity
    summary = read_service.tenant_summary(db, user.current_tenant_id)
    warnings = read_service.tenant_warnings(db, user.current_tenant_id)
    data = {key: int(value or 0) for key, value in summary.items()}
    data["warnings"] = len(warnings)
    data["empty"] = data["warnings"] == 0 and data.get("failures_24h", 0) == 0
    return data


def _attend(db: Session, user: CurrentUser) -> dict[str, Any]:
    # Kennzahl lädt das Widget über GET /api/statistics/overview?year=…&cached=1 (gleicher Cache wie
    # die Statistik); hier nur die Sichtbarkeit. Die Statistik verlangt meetings.read - ohne (eigene
    # Rolle nur mit reports.personal) bekäme das Widget 403 und bliebe auf «Wird geladen …» (1.12.2).
    if not user.can(P.MEETINGS_READ):
        return {"year": swiss_today().year, "empty": True}
    return {"year": swiss_today().year, "empty": False}


COUNT_FIELDS = ("participant_count", "spezial_count1", "spezial_count2", "spezial_count3")


def _counts(db: Session, user: CurrentUser) -> dict[str, Any]:
    """Anzahlen je Termin (1.12): Teilnehmende und Zahlen-Spezialfelder der nächsten Termine (ab
    vor 30 Tagen), z. B. Kinder im Lager aus hitobito. Ohne Ferien/Feiertage und Absagen."""
    today = swiss_today()
    has_numbers = (
        (Event.participant_count > 0) | Event.spezial_count1.is_not(None) | Event.spezial_count2.is_not(None)
        | Event.spezial_count3.is_not(None)
    )
    rows = db.scalars(
        select(Event).where(
            event_read_scope(user).clause(), Event.event_category_id != HOLIDAY_CATEGORY_ID, Event.is_cancelled.is_(False),
            func.coalesce(Event.event_end_date, Event.event_date) >= today - timedelta(days=30), has_numbers,
            _not_bare_session_marker(),
        ).order_by(Event.event_date, Event.id).limit(8)
    ).all()
    events = [
        {
            "id": str(event.public_id), "title": event.title, "event_date": event.event_date.isoformat(),
            "values": {field: getattr(event, field) for field in COUNT_FIELDS if getattr(event, field) is not None},
        }
        for event in rows
    ]
    return {"events": events, "empty": not events}


SUMMARIES: dict[str, Callable[[Session, CurrentUser], dict[str, Any]]] = {
    "session": _session, "todos": _todos, "agenda": _agenda, "drafts": _drafts, "approve": _approve, "packages": _packages,
    "attend": _attend, "counts": _counts, "cash": _cash, "fines": _fines, "tx": _tx, "chart": _chart, "myfines": _myfines, "subs": _subs,
    "review": _review, "files": _files, "org": _org, "access": _access, "security": _security,
}


@dataclass
class WidgetResult:
    state: str
    actions: list[str]
    data: dict[str, Any] | None
    error: Exception | None = None


def build_widget(db: Session, user: CurrentUser, widget_id: str) -> WidgetResult:
    widget = WIDGETS[widget_id]
    if widget["requires_mfa"] and not user.mfa_verified:
        return WidgetResult("step_up", [], None)
    actions = widget_actions(user, widget_id)
    try:
        # Eigener Savepoint je Widget; der Fach-Code darf die Anfrage-Transaktion nicht beenden
        # (Prod 1.12.x: Commit beim Nachführen der Anwesenheit -> 500 «This transaction is closed»)
        data = run_in_savepoint(db, lambda: SUMMARIES[widget_id](db, user), on_reset=apply_statement_timeout)
    except HTTPException as exc:
        # Unerwarteter Fehler, den die Fach-Route als HTTPException ... from exc weiterwirft: wie der
        # globale Handler protokollieren (CLAUDE.md «Zentrale Fehlererfassung»)
        if exc.__cause__ is not None and not isinstance(exc.__cause__, ValueError) and isinstance(exc.__cause__, Exception):
            return WidgetResult("error", [], None, exc.__cause__)
        # Erwartete Ablehnung (Recht, Feature): darf nach der Vorprüfung nicht vorkommen
        _logger.warning("Dashboard-Widget %s: Fach-Endpunkt lehnt ab (%s)", widget_id, exc.status_code)
        return WidgetResult("error", [], None)
    except Exception as exc:  # noqa: BLE001 - je Widget isoliert; protokolliert in record_errors
        return WidgetResult("error", [], None, exc)
    empty = bool(data.pop("empty", False))
    if _feature_read_only(user, widget["feature"]):
        state = "read_only"
    else:
        state = "empty" if empty else "normal"
    return WidgetResult(state, actions, data)


def setup_open_for(db: Session, user: CurrentUser, errors: list[tuple[str, Exception]] | None = None) -> bool:
    """Einrichtung des Mandanten offen (Hero «Organisation» im Schwerpunkt Verwaltung)? Nur für
    Konten mit settings.manage relevant; sonst False ohne Abfrage. Ein Fehler wählt den Hero ohne
    Einrichtung und landet in ``errors`` (die Route protokolliert ihn)."""
    if not user.can(P.SETTINGS_MANAGE):
        return False
    from app.services.setup import service as setup_service

    try:
        summary = run_in_savepoint(db, lambda: setup_service.summary(db, user), on_reset=apply_statement_timeout)
    except Exception as exc:  # noqa: BLE001 - Hero-Wahl ist best effort; Fehler geht ins Fehlerprotokoll
        _logger.exception("Dashboard: Einrichtungsstand nicht lesbar")
        if errors is not None and not _is_timeout(exc):
            errors.append(("setup", exc))
        return False
    return summary["mode"] != "off" and summary["progress"]["open"] > 0


def dashboard(
    db: Session, user: CurrentUser, timings: dict[str, float] | None = None,
) -> tuple[dict[str, Any], list[tuple[str, Exception]]]:
    """``GET /api/dashboard``: Schwerpunkt, Layout und je Widget im Layout Zustand, Aktionen und
    kleine Zusammenfassung. Gibt zusätzlich die unerwarteten Fehler zurück (die Route protokolliert).
    ``timings`` bekommt je Widget die Laufzeit in ms (Server-Timing-Header der Route)."""
    # Sichtbarkeits-Bausteine (Lesekreise, Aufträge über der Clearance) je Anfrage einmal laden
    # statt in jedem Widget neu (1.17, TTFB); reine Lese-Anfrage, der Speicher endet mit ihr
    with request_memo(db):
        return _dashboard(db, user, timings)


def _dashboard(
    db: Session, user: CurrentUser, timings: dict[str, float] | None,
) -> tuple[dict[str, Any], list[tuple[str, Exception]]]:
    apply_statement_timeout(db)
    errors: list[tuple[str, Exception]] = []
    setup_open = setup_open_for(db, user, errors)
    resolved = resolve(user, _preference_or_default(db, user, errors), setup_open=setup_open)
    widgets: dict[str, Any] = {}
    # Gesamtbudget der Anfrage (Security-Review M1): der Statement-Timeout gilt je Abfrage; ist das
    # Budget aufgebraucht, bekommen die übrigen Widgets «Fehler» (Erneut laden) statt gerechnet zu werden.
    deadline = time.monotonic() + REQUEST_BUDGET_SECONDS
    for item in resolved["layout"]:
        if time.monotonic() > deadline:
            runtime_metrics.count("dashboard_widget_budget_exceeded")
            widgets[item["id"]] = {"state": "error", "actions": [], "data": None}
            continue
        started = time.monotonic()
        result = build_widget(db, user, item["id"])
        elapsed_ms = (time.monotonic() - started) * 1000
        if timings is not None:
            timings[item["id"]] = elapsed_ms
        runtime_metrics.observe_max("dashboard_widget_max_ms", elapsed_ms)
        if elapsed_ms > SLOW_WIDGET_LOG_MS:
            _logger.info("Dashboard-Widget %s: langsam (%d ms)", item["id"], elapsed_ms)
        if result.error is not None:
            if _is_timeout(result.error):
                runtime_metrics.count("dashboard_widget_timeouts")
                _logger.info("Dashboard-Widget %s: Zeitlimit erreicht", item["id"])
            else:
                # Nur Widget-Code und Fehlerart, nie Daten; der Grund steht im Fehlerprotokoll
                _logger.warning("Dashboard-Widget %s: nicht verfügbar (%s)", item["id"], type(result.error).__name__)
                errors.append((item["id"], result.error))
        widgets[item["id"]] = {"state": result.state, "actions": result.actions, "data": result.data}
    return {
        "layout_version": LAYOUT_VERSION,
        "focus": resolved["focus"],
        "foci": resolved["foci"],
        "customized": resolved["customized"],
        "setup_open": setup_open,
        "layout": resolved["layout"],
        "available": [{"id": wid, "sizes": WIDGETS[wid]["sizes"], "default_size": WIDGETS[wid]["default_size"]} for wid in resolved["allowed"]],
        "quick_actions": quick_actions(user, resolved["focus"]),
        "widgets": widgets,
    }, errors


def _preference_or_default(db: Session, user: CurrentUser, errors: list[tuple[str, Exception]]) -> dict[str, Any]:
    """Gespeichertes Layout; ist es nicht lesbar (Zeitlimit, Datenbankfehler), gilt der Standard des
    Schwerpunkts statt die ganze Übersicht scheitern zu lassen (1.12.2)."""
    try:
        return run_in_savepoint(db, lambda: load_preference(db, user), on_reset=apply_statement_timeout)
    except Exception as exc:  # noqa: BLE001 - Standard-Layout statt Fehlerseite; Grund ins Fehlerprotokoll
        _logger.warning("Dashboard: persönliches Layout nicht lesbar (%s)", type(exc).__name__)
        if not _is_timeout(exc):
            errors.append(("layout", exc))
        return {}


def apply_statement_timeout(db: Session) -> None:
    """Nur für diese Transaktion (Request): langsame Zusammenfassungen brechen ab statt zu blockieren.

    JIT ist seit 1.17 für jede Verbindung der App aus (``app.core.db.APP_CONNECTION_OPTIONS``); das
    frühere ``set_config('jit', 'off', true)`` je Transaktion (TTFB-Fix) ist damit überflüssig."""
    db.execute(text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": str(SUMMARY_STATEMENT_TIMEOUT_MS)})


def _is_timeout(exc: Exception) -> bool:
    return isinstance(exc, DBAPIError) and getattr(getattr(exc, "orig", None), "sqlstate", None) == "57014"
