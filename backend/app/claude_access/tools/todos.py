"""Werkzeuge «Pendenzen»: Liste und Zahlen (nur lesend, ohne Bussen, Namen je nach Maskierung)."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.swiss_date import swiss_today
from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.search_text import excerpt, resolve_query, terms
from app.claude_access.sources import todos as source
from app.claude_access import source_anchor
from app.claude_access.tools.common import Cursor, Limit, SearchText, TagText, next_cursor, offset_of, source_ref
from app.claude_access.tools.registry import tool
from app.core.permissions import P

# Längster relativer Zeitraum (Tage) für overdue/due_within_days/completed_within_days
RELATIVE_DAYS_MAX = 366
_STATUS_TEXT = {"open": "offen", "in_progress": "in Arbeit", "done": "erledigt", "cancelled": "abgebrochen"}


class TodosListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["open", "done"] | None = None
    only_mine: bool = False
    due_before: date | None = None
    # Relative Zeiträume (1.18): hocX rechnet ab heute, das Modell muss kein Datum rechnen
    overdue: bool = False
    due_within_days: Annotated[int, Field(ge=0, le=RELATIVE_DAYS_MAX)] | None = None
    completed_within_days: Annotated[int, Field(ge=0, le=RELATIVE_DAYS_MAX)] | None = None
    # Nächste Sitzung (1.19): hocX löst die nächste Sitzung auf, das Modell rechnet kein Datum
    until_next_session: bool = False
    at_next_session: bool = False
    # 1.19 (QW10): nur Pendenzen aus Abgaben («was muss ich abgeben»)
    only_submissions: bool = False
    # 1.20 (F2/F1): ohne zuständige Person; erfasst seit der letzten Sitzung bzw. in den letzten n Tagen
    unassigned: bool = False
    since_last_session: bool = False
    created_within_days: Annotated[int, Field(ge=0, le=RELATIVE_DAYS_MAX)] | None = None
    tag: TagText | None = None
    query: SearchText | None = None
    assignee: TagText | None = None
    cursor: Cursor | None = None
    limit: Limit = 30


# Personenfilter mit unbekanntem Platzhalter bzw. Namen: keine Treffer (keine ID ist negativ)
NO_PERSON = -1
NO_NEXT_SESSION = ("In hocX ist keine nächste Sitzung erfasst (keine Vorlage mit einem kommenden Termin «nächste Sitzung»); "
                   "geliefert sind nur die offenen Pendenzen mit Fälligkeit «nächste Sitzung». Sage das so, statt «keine "
                   "Pendenzen» zu antworten.")
ASSIGNEE_UNKNOWN = ("Die Person im Filter assignee ist unbekannt (nur Platzhalter aus dieser Unterhaltung bzw. Namen "
                    "ohne Maskierung); es wurden keine Pendenzen gefunden.")


def _assignee_id(db, principal: ToolContext, masked: bool, value: str) -> int:
    """Personen-ID für den Filter ``assignee``. Mit Namensmaskierung nur über einen Platzhalter, den hocX
    in dieser Frage bzw. Antwort selbst vergeben hat («[Person 3]», «Person 3»): hocX löst ihn auf, das
    Modell nennt nie einen Klarnamen. Ein Name im Filter trifft dann nie (kein Orakel: dieselbe Antwort
    wie ein unbekannter Platzhalter). Ohne Maskierung der Name einer Person des Mandanten."""
    masker = principal.masker(db)
    if masked:
        person_id = masker.person_for_label(value)
    else:
        person_id = masker.person_for_label(masker.mask(value).strip())
    return person_id if person_id is not None else NO_PERSON


def _created_on(todo) -> date | None:
    created = getattr(todo, "created_at", None)
    return created.date() if created else None


def _submission(todo, infos: dict[int, tuple[str, str]], due, text) -> dict | None:
    """Abgabe als eigene Felder (1.19, QW10): Titel der Abgabe, Anlass (Listeneintrag oder Termin - Firmen- und
    Sponsorennamen gehen als [Eintrag n] hinaus, Entscheid A14), Art und Frist. Die Aufgabe heisst
    «<Abgabe>: <Anlass>» (``submission_service.sync_submission_todos``)."""
    assignment_id = getattr(todo, "submission_assignment_id", None)
    if assignment_id is None or assignment_id not in infos:
        return None
    title, kind = infos[assignment_id]
    task = todo.task or ""
    occasion = task[len(title) + 2:] if title and task.startswith(f"{title}: ") else None
    return {"titel": text(title), "anlass": text(occasion), "art": kind, "frist": due.isoformat() if due else None}


def _item(row, masker, words: list[str] | None = None, submissions: dict[int, tuple[str, str]] | None = None,
          principal=None, takeovers: dict | None = None) -> dict:
    todo = row.ProtocolTodo
    due = row.resolved_due_date or todo.due_date

    def text(value: str | None) -> str | None:
        return masker.mask(value) if masker is not None and value else value

    submission = _submission(todo, submissions or {}, due, text)
    return {
        "id": str(todo.public_id),
        "aufgabe": text(todo.task),
        "status": _STATUS_TEXT.get(row.todo_status_code or "", row.todo_status_code),
        "faellig": due.isoformat() if due else None,
        # Fälligkeit aus einem Bezug («nächste Sitzung», Termin): der Text auch mit aufgelöstem Datum (1.19)
        "faellig_text": text(row.resolved_due_label) if row.resolved_due_label and todo.due_date is None else None,
        "erledigt_am": todo.completed_at.date().isoformat() if todo.completed_at else None,
        "tags": [text(str(tag)) for tag in (todo.tags or [])],
        "protokoll": {"nummer": row.protocol_number, "datum": row.protocol_date.isoformat() if row.protocol_date else None}
        if row.protocol_number else None,
        "abschnitt": text(row.block_title),
        **({"abgabe": submission} if submission else {}),
        # 1.20: aus einem früheren Termin übernommen (nur wenn die Verbindung den Termin zeigt)
        **({"uebernommen_aus": {"termin": text(takeover[0]), "datum": takeover[1].isoformat()}}
           if (takeover := (takeovers or {}).get(getattr(todo, "id", None))) else {}),
        # Mit Textsuche: Auszug aus der Beschreibung, falls vorhanden (maskiert, dann gekürzt)
        **({"beschreibung": excerpt(todo.notes, words, masker=masker)} if words and todo.notes else {}),
        # Strukturierte Namen: mit Maskierung über die Personen-IDs als stabile Platzhalter («Person 1»,
        # dieselbe Nummer wie im Freitext) - nie über die Namen, sonst blieben kurze Namen («Li») stehen
        "zustaendig": [masker.label(person_id) for person_id in source.assignee_ids(row)] if masker is not None
        else source.assignee_names(row),
        # Teil einer Sammelpendenz: nur die Zahlen, nie Namen oder Status der anderen Personen
        "sammelpendenz": {"erledigt": getattr(row, "collective_done", None) or 0, "personen": getattr(row, "collective_total", None) or 0}
        if getattr(todo, "parent_id", None) is not None else None,
        # Quelle (W9): Datum der Sitzung, sonst der Erfassung; der Pfad öffnet die Pendenz in der Liste
        "quelle": source_anchor.attach(
            source_ref(text(todo.task), row.protocol_date or _created_on(todo), f"/todos?todo={todo.public_id}"), principal,
            # Fundstelle (1.19): Aufgabe und Beschreibung im Rohtext
            [source_anchor.candidate(todo.task, field="task"), source_anchor.candidate(getattr(todo, "notes", None), field="notes")],
            focus=list(words or []), kind="todo"),
    }


@tool(
    name="todos_list", group="todos", channels=("connector", "assistant"), title="hocX: Pendenzen auflisten", area="todos", permission=P.MEETINGS_READ, input_model=TodosListInput,
    description=(
        "Listet Pendenzen (Aufgaben) des Vereins, die diese Verbindung freigibt: Aufgabe, Status, Fälligkeit, Tags, "
        "Protokoll (Nummer/Datum) und Zuständige (je nach Verbindung maskiert, «Person 1»). Bussen sind nie enthalten; "
        "Pendenzen aus Protokoll-Entwürfen ebenfalls nicht. Filter: status (open/done), only_mine, due_before (JJJJ-MM-TT), "
        "tag (bei Namensmaskierung nicht verfügbar), query (Textsuche: alle Wörter in Aufgabe, Beschreibung oder Tags, "
        "Gross/klein und Akzente egal; Personen nur als Platzhalter), assignee (zuständige Person: bei Namensmaskierung "
        "nur der Platzhalter aus Frage oder Antwort, z. B. «[Person 3]», nie ein Name; die eigenen über only_mine), "
        "overdue (offen und überfällig, älteste zuerst), due_within_days (offen und fällig in den nächsten n Tagen ab heute), "
        "completed_within_days (erledigt in den letzten n Tagen) - hocX rechnet diese Zeiträume ab heute. "
        "until_next_session (offen und fällig bis und mit der nächsten Sitzung, inklusive überfälliger und Fälligkeit "
        "«nächste Sitzung»), at_next_session (offen mit Fälligkeit «nächste Sitzung»); naechste_sitzung nennt das Datum. "
        "due_before gilt inklusive. only_submissions: nur Pendenzen aus Abgaben (Feld abgabe: Titel, Anlass, Frist). "
        "uebernommen_aus: Termin (Titel, Datum), aus dem die Pendenz beim Übernehmen in einen neuen Termin stammt. "
        "zahlen.insgesamt: Anzahl aller passenden Pendenzen (von hocX gezählt, auch über diese Seite hinaus). "
        "Mit cursor aus next_cursor weiterblättern."
    ),
    assistant_description=(
        "Pendenzen (Aufgaben) als Liste mit Aufgabe, Status, Fälligkeit, Zuständigen und Protokoll. Für «welche/wer/bis "
        "wann»-Fragen zu Pendenzen. query: 1 bis 3 Stichwörter zum Thema, um eine bestimmte Pendenz zu finden (z. B. «Wurde "
        "die Hütte reserviert?» -> query=«Hütte», dann status prüfen); bei Namensmaskierung nicht verfügbar. Zeiträume "
        "rechnet hocX, nie selbst ein Datum ausrechnen: «überfällig» -> overdue=true (älteste zuerst); «in den nächsten 30 "
        "Tagen fällig» -> due_within_days=30; «in den letzten 14 Tagen erledigt» -> completed_within_days=14; «bis zur "
        "nächsten Sitzung» -> until_next_session=true; «an der nächsten Sitzung fällig» -> at_next_session=true (hocX kennt "
        "das Datum der Sitzung, nie zuerst events_list); «bis» ist immer inklusive; «meine» -> "
        "only_mine=true; erledigte -> status=done. Nach einer zuständigen Person (nur Platzhalter «[Person 3]»): assignee. "
        "Eigene Aufgaben, Abgaben und Fristen («was muss ich bis wann erledigen/abgeben/anfragen», «welche Sponsoren muss "
        "ich anfragen») -> only_mine=true, status=open, ohne query: Abgaben erscheinen hier als Pendenzen mit Feld abgabe "
        "(titel, anlass, frist); nur Abgaben -> only_submissions=true. Feld uebernommen_aus: aus welchem früheren Termin die Pendenz übernommen "
        "wurde («Welche Pendenzen wurden vom letzten Leiteranlass übernommen?»). Für Anzahlen todo_stats nehmen. «ohne Zuständige» -> "
        "unassigned=true; «seit der letzten Sitzung dazugekommen» -> since_last_session=true (hocX kennt das Datum); "
        "«in den letzten 14 Tagen erfasst» -> created_within_days=14. Eigene Aufgaben mit Abgaben und Anmeldungen gruppiert: "
        "my_obligations."
    ),
)
def todos_list(db, principal: ToolContext, args: TodosListInput) -> Output:
    offset = offset_of(args.cursor)
    masked = principal.mask_names_for("todos")
    # Mit Namensmaskierung kein frei gewählter Tag-Filter: Tags können Namen enthalten, die Treffer
    # verrieten sonst, welche Pendenzen einen bestimmten Namen als Tag tragen (wie files_search, N1).
    # Die Tags der Verbindung gelten weiter.
    tag = None if masked else args.tag
    # Textsuche wie protocol_search: Platzhalter werden aufgelöst, Klarnamen im Suchtext abgelehnt
    # (Connector) bzw. treffen nie (Assistent, kein Orakel). Suche über Aufgabe, Beschreibung und Tags
    # (hocx_search_fold); Themenwörter («Hütte») bleiben erlaubt.
    words = tuple(terms(resolve_query(db, principal, "todos", args.query))) if args.query else ()
    assignee_id = _assignee_id(db, principal, masked, args.assignee) if args.assignee else None
    # Relative Zeiträume (1.18): hocX rechnet ab heute (Schweizer Datum), nie das Modell
    today = swiss_today()
    by_session = args.until_next_session or args.at_next_session
    next_session = source.next_session_date(db, principal, today) if by_session else None
    last_session = source.last_session_date(db, principal, today) if args.since_last_session else None
    created_from = None
    if args.created_within_days is not None:
        created_from = today - timedelta(days=args.created_within_days)
    if last_session is not None:
        created_from = max(created_from, last_session) if created_from else last_session
    list_args = source.ListArgs(status=args.status, only_mine=args.only_mine, due_before=args.due_before, tag=tag,
                                words=words, assignee_id=assignee_id, overdue=args.overdue,
                                due_within_days=args.due_within_days, completed_within_days=args.completed_within_days,
                                today=today, until_next_session=args.until_next_session, at_next_session=args.at_next_session,
                                next_session=next_session, only_submissions=args.only_submissions,
                                unassigned=args.unassigned, created_from=created_from)
    rows = source.list_todos(db, principal, list_args, offset=offset, limit=args.limit)
    masker = principal.masker(db) if masked else None
    # Auszug: im maskierten Text zuerst nach den Wörtern der Anfrage suchen (Platzhalter stehen dort maskiert)
    locate = terms(args.query) + list(words) if args.query else None
    submissions = source.submission_infos(db, rows)
    takeovers = source.takeover_infos(db, principal, rows)
    items = [_item(row, masker, locate, submissions, principal, takeovers) for row in rows]
    # Zähler zuerst (die Ausgabe wird am Ende gekürzt), gezählt von hocX mit denselben Filtern
    total = source.count(db, principal, list_args) if (offset or len(items) >= args.limit) else offset + len(items)
    data = {"zahlen": {"insgesamt": total}, "pendenzen": items, "namen_maskiert": masked,
            "next_cursor": next_cursor(offset, args.limit, len(items))}
    if by_session:
        data = {"naechste_sitzung": {"datum": next_session.isoformat() if next_session else None}, **data}
        if next_session is None:
            data["hinweis"] = NO_NEXT_SESSION
    if args.overdue or args.due_within_days is not None or args.completed_within_days is not None or by_session:
        data = {"stand": today.isoformat(), **data}
    if args.since_last_session:
        data = {"letzte_sitzung": {"datum": last_session.isoformat() if last_session else None}, **data}
        if last_session is None:
            data["hinweis"] = "In hocX ist keine abgeschlossene Sitzung erfasst; geliefert sind alle passenden Pendenzen."
    if masked and args.tag:
        data["hinweis"] = "Der Tag-Filter ist bei Namensmaskierung nicht verfügbar; es wurden alle passenden Pendenzen geliefert."
    if assignee_id == NO_PERSON:
        data["hinweis"] = ASSIGNEE_UNKNOWN
    return Output(
        data=data,
        area="todos", items=[("todos", row.ProtocolTodo.public_id) for row in rows],
    )


class TodoStatsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    only_mine: bool = False
    tag: TagText | None = None
    per_day_days: Annotated[int, Field(ge=0, le=source.STATS_PER_DAY_MAX)] = 0
    window_days: Annotated[int, Field(ge=0, le=RELATIVE_DAYS_MAX)] = 0
    # 1.20 (F2): offene und überfällige je zuständiger Person (Platzhalter) und ohne Zuständige
    per_person: bool = False


# Personen je Rangliste
PER_PERSON_MAX = 15


@tool(
    name="todo_stats", group="todos", channels=("connector", "assistant"), title="hocX: Pendenzen zählen", area="todos", permission=P.MEETINGS_READ, input_model=TodoStatsInput,
    description=(
        "Zählt die Pendenzen, die todos_list liefern würde (von hocX gerechnet): gesamt, offen, in Arbeit, erledigt, "
        "abgebrochen, überfällig, ohne Fälligkeit, fällig in 7 und 30 Tagen, erledigt in den letzten 30 Tagen. "
        "Filter: only_mine, tag (bei Namensmaskierung nicht verfügbar). per_day_days (bis 60): offene je Fälligkeitstag ab heute. "
        "window_days: zusätzlich fällig in den nächsten bzw. erledigt in den letzten n Tagen. Nur Zahlen, keine Namen; Bussen nie."
    ),
    assistant_description=(
        "Zählt Pendenzen (hocX rechnet): gesamt, offen, in_arbeit, erledigt, abgebrochen, ueberfaellig, ohne_faelligkeit, "
        "faellig_7_tage, faellig_30_tage, erledigt_letzte_30_tage. Für jede «wie viele Pendenzen»-Frage. Anderer Zeitraum: "
        "window_days=n liefert faellig_im_fenster (nächste n Tage) und erledigt_im_fenster (letzte n Tage). «meine» -> "
        "only_mine=true. Beispiel: «Wie viele Pendenzen sind überfällig?» -> todo_stats, Antwort mit {z1.ueberfaellig}. "
        "«Wer hat am meisten offene Pendenzen?», «Wie viele haben keinen Zuständigen?» -> per_person=true (je_person mit "
        "Platzhalter und zahlen.offen/ueberfaellig, zahlen.ohne_zustaendige)."
    ),
)
def todo_stats(db, principal: ToolContext, args: TodoStatsInput) -> Output:
    masked = principal.mask_names_for("todos")
    # Wie todos_list: mit Namensmaskierung kein frei gewählter Tag (die Zahl verriete sonst, welche
    # Pendenzen einen bestimmten Namen als Tag tragen)
    tag = None if masked else args.tag
    today = swiss_today()
    numbers = source.stats(db, principal, source.ListArgs(only_mine=args.only_mine, tag=tag), today=today, per_day_days=args.per_day_days,
                           window_days=args.window_days)
    per_person = None
    if args.per_person and principal.channel == "assistant":
        # Nur im Kanal assistant (Personen als ANON-Platzhalter); der Connector bleibt bei Zahlen ohne Personen
        people, unassigned = source.per_person_open(db, principal, source.ListArgs(only_mine=args.only_mine, tag=tag), today=today,
                                                    limit=min(PER_PERSON_MAX, principal.budget.list_rows))
        numbers = {**numbers, "ohne_zustaendige": unassigned}
        masker = principal.masker(db) if masked else None
        me = principal.user.user_id
        per_person = [{"person": masker.label(person) if masker is not None else str(person), "ich": person == me,
                       "zahlen": {"offen": open_count, "ueberfaellig": overdue}} for person, open_count, overdue in people]
    data = {"stand": today.isoformat(), "zahlen": numbers, "nur_offene_freigegeben": bool(principal.filters("todos") and principal.filters("todos").only_open)}
    if masked and args.tag:
        data["hinweis"] = "Der Tag-Filter ist bei Namensmaskierung nicht verfügbar; gezählt wurden alle passenden Pendenzen."
    if per_person is not None:
        data["je_person"] = per_person
    # Keine Objekte in der Ausgabe: nichts nachzuprüfen; die Zählung nutzt dieselbe Abfrage wie todos_list
    return Output(data=data, area="todos")
