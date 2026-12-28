"""Werkzeuge «Meine Aufgaben», «Mein Konto» und «Abgaben-Stand» (hocX 1.20, Analyse N11, N8, N4; nur Kanal assistant).

- ``my_obligations``: was ICH bis wann erledigen, abgeben oder beantworten muss - eigene offene Pendenzen gruppiert
  (Abgaben je Auftrag mit Anlässen, Sammelpendenzen, übrige), offene Einladungen mit Anmeldeschluss. Zahlen rechnet
  hocX. Anlass-Namen (Sponsoren, Firmen aus Listen) gehen wie bei ``todos_list`` durch ANON (Entscheid A14).
- ``my_account``: eigene Rollen und Rechte je Bereich, Schalter des Assistenten, Kontingent/Abo/Speicher/Zugangslinks
  (diese nur mit «Einstellungen verwalten», wie in der App). Werte bestimmt hocX vorab mit der App-Sitzung
  (``AssistantPrincipal.facts``, ``assistant/account_facts.py``); das Werkzeug liest keine Tabellen.
- ``submissions_status``: Stand der Abgaben (Frist, Anzahl Elemente offen/eingegangen, wer noch nicht abgegeben hat
  als Platzhalter) - nie Inhalte, Dateien oder Einreichende (Entscheid A4 b). Nur mit Leserecht Abgaben (Lesenachweis
  der vollen Rolle), Auswahl der Abgaben wie in der App (``AssistantPrincipal.submission_scope``).
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.claude_access.context import ToolContext
from app.claude_access.policy import NotFound, Output, ToolDenied
from app.claude_access.sources import mine as source
from app.claude_access.tools.common import masked, source_ref
from app.claude_access.tools.registry import tool
from app.core.permissions import P
from app.core.swiss_date import swiss_today

# Höchstens so viele Einträge je Gruppe gehen an das Modell (die Zahlen gelten immer für alle)
GROUP_ROWS = 15
OCCASIONS_PER_SUBMISSION = 12
PEOPLE_MAX = 30
HORIZON_MAX = 366


class MyObligationsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Nur, was in den nächsten n Tagen fällig ist (inkl. überfälliger und ohne Fälligkeit nicht); ohne Angabe alles Offene
    within_days: Annotated[int, Field(ge=0, le=HORIZON_MAX)] | None = None


def _todo_line(row, masker, today) -> dict:
    todo = row.ProtocolTodo
    due = row.resolved_due_date or todo.due_date
    due_day = due if due is None or not hasattr(due, "date") else due.date()
    return {"aufgabe": masked(masker, todo.task), "faellig": due_day.isoformat() if due_day else None,
            "ueberfaellig": bool(due_day and due_day < today),
            "quelle": source_ref(masked(masker, todo.task), due_day, f"/todos?todo={todo.public_id}")}


def due_of(row):
    """Wirksame Frist einer Pendenz als Datum (Frist des Anlasses oder eigene)."""
    due = row.resolved_due_date or row.ProtocolTodo.due_date
    return due.date() if due is not None and hasattr(due, "date") else due


@tool(
    name="my_obligations", group="todos", channels=("assistant",), title="hocX: Meine Aufgaben und Fristen", area="todos",
    permission=P.MEETINGS_READ, input_model=MyObligationsInput,
    description=(
        "Was die fragende Person selbst bis wann erledigen, abgeben oder beantworten muss: eigene offene Pendenzen, "
        "gruppiert in abgaben (je Abgabe: Titel, Frist, Anlässe/Listeneinträge), sammelpendenzen (x von y erledigt) und "
        "pendenzen (Aufgabe, fällig, überfällig), dazu einladungen (Termine ohne eigene Antwort mit Anmeldeschluss). "
        "Zahlen (offen, überfällig, Abgaben, Einladungen) rechnet hocX."
    ),
    assistant_description=(
        "MEINE Aufgaben mit Fristen in einem Aufruf: «Was muss ich (diese Woche) erledigen/abgeben?», «Welche Sponsoren muss "
        "ich anfragen und bis wann?», «Wo muss ich mich noch an- oder abmelden?». Liefert abgaben (titel, frist, anlaesse), "
        "sammelpendenzen, pendenzen und einladungen (Termin, anmeldeschluss) und zahlen (offen, ueberfaellig, "
        "abgaben_offen, einladungen_offen). «diese Woche» -> within_days=7. Pendenzen anderer Personen: todos_list."
    ),
)
def my_obligations(db, principal: ToolContext, args: MyObligationsInput) -> Output:
    today = swiss_today()
    until = today + timedelta(days=args.within_days) if args.within_days is not None else None
    data_rows = source.obligations(db, principal, today, invites_until=until)
    masker = principal.masker(db)

    rows = [row for row in data_rows.rows if until is None or (due_of(row) is not None and due_of(row) <= until)]
    submissions: dict[int, dict] = {}
    collective: list[dict] = []
    plain: list[dict] = []
    for row in rows:
        todo = row.ProtocolTodo
        assignment_id = getattr(todo, "submission_assignment_id", None)
        if assignment_id is not None and assignment_id in data_rows.submissions:
            title, kind = data_rows.submissions[assignment_id]
            entry = submissions.setdefault(assignment_id, {"titel": masked(masker, title), "art": kind, "frist": None,
                                                           "anlaesse": [], "anzahl": 0, "quelle": None})
            task = todo.task or ""
            occasion = task[len(title) + 2:] if title and task.startswith(f"{title}: ") else None
            entry["anzahl"] += 1
            if occasion and len(entry["anlaesse"]) < OCCASIONS_PER_SUBMISSION:
                entry["anlaesse"].append(masked(masker, occasion))
            due = due_of(row)
            if due is not None and (entry["frist"] is None or due.isoformat() < entry["frist"]):
                entry["frist"] = due.isoformat()
            if entry["quelle"] is None:
                entry["quelle"] = source_ref(masked(masker, title), due, f"/todos?todo={todo.public_id}")
            continue
        line = _todo_line(row, masker, today)
        if getattr(todo, "parent_id", None) is not None:
            line["sammelpendenz"] = {"erledigt": getattr(row, "collective_done", None) or 0,
                                     "personen": getattr(row, "collective_total", None) or 0}
            collective.append(line)
        else:
            plain.append(line)
    invites = [
        {"termin": masked(masker, event.title), "datum": event.event_date.isoformat(),
         "beginn": event.start_time.strftime("%H:%M") if event.start_time else None,
         "anmeldeschluss": deadline.strftime("%Y-%m-%dT%H:%M") if deadline else None,
         "quelle": source_ref(masked(masker, event.title), event.event_date, f"/events?event={event.public_id}")}
        for event, deadline in data_rows.invites
    ]
    overdue = sum(1 for row in rows if (due := due_of(row)) is not None and due < today)
    numbers = {"offen": len(rows) if until is not None else data_rows.total_todos, "ueberfaellig": overdue,
               "abgaben_offen": sum(entry["anzahl"] for entry in submissions.values()), "abgaben": len(submissions),
               "sammelpendenzen": len(collective), "pendenzen": len(plain), "einladungen_offen": len(invites)}
    data = {"stand": today.isoformat(), "zeitraum_bis": until.isoformat() if until else None, "zahlen": numbers,
            "abgaben": sorted(submissions.values(), key=lambda entry: entry["frist"] or "9999")[:GROUP_ROWS],
            "einladungen": invites[:GROUP_ROWS], "sammelpendenzen": collective[:GROUP_ROWS], "pendenzen": plain[:GROUP_ROWS]}
    return Output(data=data, area="todos",
                  items=[("todos", row.ProtocolTodo.public_id) for row in rows]
                  + [("events", event.public_id) for event, _ in data_rows.invites])


class MyAccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


@tool(
    name="my_account", group="settings", channels=("assistant",), title="hocX: Mein Konto und unsere Organisation",
    area="account", permission=P.ASSISTANT_DATA, input_model=MyAccountInput,
    description=(
        "Das eigene Konto und die Einstellungen der Organisation (von hocX bestimmt, keine Daten anderer Personen): "
        "eigene Rollen, eigene Rechte je Bereich (lesen/bearbeiten), zweiter Faktor, Schalter des Assistenten "
        "(Datenfragen, Datenbereiche, Finanzzahlen, vertraulich, Verlauf, Import); mit «Einstellungen verwalten» "
        "zusätzlich Abo (Name, Funktionen), Kontingent des Assistenten, Speicher und Anzahl aktiver Zugangslinks."
    ),
    assistant_description=(
        "Eigenes Konto und Organisation: «Was darf ich alles?», «Welche Rolle habe ich?», «Welches Abo haben wir?», "
        "«Wie viele Fragen haben wir diesen Monat noch?», «Wie viel Speicher brauchen wir?», «Ist der Assistent für Daten "
        "eingeschaltet?», «Welche öffentlichen Links sind aktiv?». Zahlen in zahlen (kontingent_fragen_verbleibend, "
        "speicher_belegt_mb, speicher_limit_mb, zugangslinks_aktiv) nur als Platzhalter {{z1.feld}}. Fehlt ein Wert, steht "
        "er in nur_mit_einstellungen_verwalten. Rechte ANDERER Personen: person_access."
    ),
)
def my_account(db, principal: ToolContext, args: MyAccountInput) -> Output:
    provider = getattr(principal, "facts", None)
    if provider is None:
        raise ToolDenied("not_available")
    facts = dict(provider() or {})
    numbers = facts.pop("zahlen", {}) or {}
    data = {"stand": swiss_today().isoformat(), "zahlen": numbers, **facts,
            "quelle": source_ref("Einstellungen", None, "/tenant-settings")}
    return Output(data=data, area="account")


class SubmissionsStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_id: uuid.UUID | None = None
    include_inactive: bool = False


@tool(
    name="submissions_status", group="submissions", channels=("assistant",), title="hocX: Stand der Abgaben",
    area="submission_status", permission=P.ASSISTANT_DATA, input_model=SubmissionsStatusInput,
    description=(
        "Stand der Abgaben (Abgabebox), die die Person in der App sieht: Titel, Frist, aktiv, Anzahl Elemente, davon "
        "eingegangen/abgeschlossen/offen und wer noch nicht abgegeben hat (offene Abgabe-Pendenzen, Platzhalter). Nur "
        "Stand und Zahlen - nie Inhalte, Dateien oder einreichende Personen. Eine Abgabe genauer: assignment_id."
    ),
    assistant_description=(
        "Stand der Abgaben: «Wie viele haben die Lageranmeldung schon abgegeben?», «Wer hat die Einverständniserklärung "
        "noch nicht abgegeben?», «Bis wann läuft die Abgabe Fotowettbewerb?», «Sind neue Abgaben eingegangen?». Liefert je "
        "Abgabe frist, zahlen (elemente, eingegangen, abgeschlossen, offen, personen_offen) und noch_nicht_abgegeben "
        "([Person n]). Inhalte der Abgaben liest der Assistent nie. Eigene Abgaben: my_obligations."
    ),
)
def submissions_status(db, principal: ToolContext, args: SubmissionsStatusInput) -> Output:
    if P.SUBMISSIONS_READ.value not in principal.read_proofs:
        raise ToolDenied("permission_missing")
    provider = getattr(principal, "submission_scope", None)
    scope = provider() if provider is not None else set()
    rows = source.visible_assignments(db, principal, scope, active_only=not args.include_inactive and args.assignment_id is None,
                                      limit=200 if args.assignment_id else principal.budget.list_rows)
    if args.assignment_id is not None:
        rows = [row for row in rows if row.public_id == args.assignment_id]
        if not rows:
            raise NotFound()
    masker = principal.masker(db)
    items = []
    for row in rows:
        status = source.assignment_status(db, principal, row)
        open_elements = max(0, status.elements_total - status.elements_submitted - status.elements_closed)
        items.append({
            "id": str(row.public_id), "titel": masked(masker, row.title),
            "frist": row.deadline.isoformat() if row.deadline else None, "aktiv": bool(row.is_active),
            "zahlen": {"elemente": status.elements_total, "eingegangen": status.elements_submitted,
                       "abgeschlossen": status.elements_closed, "offen": open_elements,
                       "personen_offen": status.open_people_total},
            "noch_nicht_abgegeben": [masker.label(person) for person in status.open_people[:PEOPLE_MAX]],
            "quelle": source_ref(masked(masker, row.title), row.deadline, f"/submission-assignments?assignment={row.public_id}"),
        })
    totals = {"abgaben": len(items), "personen_offen": sum(item["zahlen"]["personen_offen"] for item in items),
              "eingegangen": sum(item["zahlen"]["eingegangen"] for item in items)}
    # Summen zuerst (emit kürzt am Ende), danach je Abgabe
    data = {"stand": swiss_today().isoformat(), "zahlen": totals, "abgaben": items,
            "hinweis": "Nur Stand und Zahlen; Inhalte der Abgaben liest der Assistent nicht."}
    return Output(data=data, area="submission_status", items=[("submission_status", row.public_id) for row in rows])
