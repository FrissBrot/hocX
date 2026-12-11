"""Sammelpendenz: eine Pendenz, die jede Person einzeln erledigt (hocX 1.14, Migration 0960).

Datenmodell (siehe Migration 0960_todo_collective):
- Eltern-Pendenz ``completion_mode = 'individual'``: trägt Aufgabe, Tags, Link, Notizen, Dateien und
  Bussen-Einstellung für alle, hat selbst aber keine verantwortliche Person (keine Bussen, keine
  Meldungen, nicht in «Meine Aufgaben»). Ihr Status folgt den Kindern (Trigger).
  Die Fälligkeit trägt sie nur bei einer Sammelpendenz aus einem Protokoll, solange sie nicht als
  Abgabe eingesammelt ist. Sammelpendenzen aus einer Abgabe (Termin-/Listen-Abgabe oder
  eingesammelt) haben je Kind eine eigene Frist aus dessen Abgabefeld (SubmissionService.
  sync_submission_todos); die Eltern-Pendenz hat dann kein Datum bzw. das Datum beim Einsammeln.
  Massgebend sind die Kinder: ``collective_due`` liefert die nächste offene Frist für die Liste.
- Kind-Pendenz je Person (``parent_id``): eine Person, eigener Status, eigene Notizen, bei einer
  Abgabe eigene Frist. Liegt im Protokollblock der Eltern-Pendenz und hat deren Position (gleiche
  Sichtbarkeit und Freigabe wie jede Protokoll-Pendenz: Meldung an die Person erst beim
  Protokollabschluss).

Felder «für alle» setzt nur die Eltern-Pendenz; ``propagate`` schreibt sie in die Kinder, damit
Bussen, Erinnerungen, Kalender und Statistik der Kinder ohne Sonderfall stimmen. Neue Kinder erben
die Bussen-Einstellung (``_new_child`` bzw. ``inherit_fine_settings`` im Abgleich der Abgabe); die
Busse jedes Kinds richtet sich nach seiner eigenen Frist. Statistik zählt die Kinder (die Arbeit
jeder Person), nie die Eltern-Pendenz (``counts_as_work``) - keine Doppelzählung.

Bestehende gemeinsame Pendenzen (Mehrfachzuweisung über protocol_todo_assignee) bleiben «shared»;
umgewandelt wird nur auf Wunsch (``make_collective``).
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models import Event, Participant, ProtocolTodo, ProtocolTodoAssignee, TodoFine, TodoStatus
from app.notifications import todos as todo_notifications

INDIVIDUAL = "individual"
SHARED = "shared"
# Felder, die die Eltern-Pendenz für alle Kinder festlegt (Status setzt jede Person selbst)
PROPAGATED_FIELDS = (
    "task", "due_date", "due_event_id", "due_marker", "reference_link", "tags",
    "fine_mode", "fine_rule_id", "fine_fixed_amount", "fine_split_mode",
)
# Was eine Kind-Pendenz selbst ändern darf (alles andere kommt von der Eltern-Pendenz)
CHILD_EDITABLE_FIELDS = frozenset({"todo_status_id", "completed_at", "closed_in_protocol_id"})
_CLOSED_CODES = ("done", "cancelled")
_OPEN_CODES = ("open", "in_progress")
# Bussen-Einstellung, die eine Kind-Pendenz von der Eltern-Pendenz erbt (Standard: automatisch)
FINE_FIELDS = ("fine_mode", "fine_rule_id", "fine_fixed_amount", "fine_split_mode")
_FINE_DEFAULTS = {"fine_mode": "auto", "fine_rule_id": None, "fine_fixed_amount": None, "fine_split_mode": None}


class CollectiveError(ValueError):
    """Erwartete Ablehnung mit stabilem Code (Route: 400/409)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def is_parent(todo: ProtocolTodo) -> bool:
    return todo.completion_mode == INDIVIDUAL


def is_child(todo: ProtocolTodo) -> bool:
    return todo.parent_id is not None


def is_submission_parent(todo: ProtocolTodo) -> bool:
    """Eltern-Pendenz einer Termin-/Listen-Abgabe (SubmissionService.sync_submission_todos): Aufgabe,
    Personen und Fälligkeit kommen aus der Abgabe, geändert wird dort."""
    return is_parent(todo) and todo.submission_assignment_id is not None


def counts_as_work(todo=ProtocolTodo):
    """SQL-Bedingung für Statistik/Zählungen: Eltern-Pendenzen sind nur Behälter, gezählt werden
    ihre Kinder (eine Zeile je Person) - sonst zählte eine Sammelpendenz für 8 Personen 9-mal."""
    return todo.completion_mode != INDIVIDUAL


def children(db: Session, parent_id: int) -> list[ProtocolTodo]:
    return list(db.scalars(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent_id).order_by(ProtocolTodo.id)))


def member_ids(db: Session, parent_id: int) -> list[int]:
    return [
        pid for pid in db.scalars(
            select(ProtocolTodo.assigned_participant_id)
            .where(ProtocolTodo.parent_id == parent_id, ProtocolTodo.pending_delete.is_(False))
            .order_by(ProtocolTodo.id)
        ) if pid is not None
    ]


def current_assignees(db: Session, todo: ProtocolTodo) -> list[int]:
    """Heutige Verantwortliche einer gemeinsamen Pendenz (Reihenfolge wie in der Liste)."""
    ids = list(db.scalars(
        select(ProtocolTodoAssignee.participant_id)
        .where(ProtocolTodoAssignee.protocol_todo_id == todo.id)
        .order_by(ProtocolTodoAssignee.sort_index, ProtocolTodoAssignee.participant_id)
    ))
    if not ids and todo.assigned_participant_id is not None:
        ids = [todo.assigned_participant_id]
    return list(dict.fromkeys(ids))


def validate_people(db: Session, todo: ProtocolTodo, participant_ids: list[int], *, repository) -> None:
    """Gleiche Prüfung wie beim Zuweisen (ProtocolTodoService.update_todo): Personen des Mandanten
    bzw. der Vorlage des Protokolls, am Protokolldatum aktiv."""
    for participant_id in participant_ids:
        allowed = (
            repository.participant_allowed_for_tenant(db, todo.tenant_id, participant_id)
            if todo.protocol_element_block_id is None
            else repository.participant_allowed_for_block(db, todo.protocol_element_block_id, participant_id)
        )
        if not allowed:
            raise CollectiveError("todo_assignee_unavailable", "Assigned participant is not available for this template")


def ensure_convertible(db: Session, todo: ProtocolTodo) -> None:
    """Was sich (noch) nicht in eine Sammelpendenz umwandeln lässt."""
    if is_child(todo):
        raise CollectiveError("todo_collective_child", "Diese Pendenz gehört schon zu einer Sammelpendenz.")
    if is_parent(todo):
        raise CollectiveError("todo_collective_already", "Diese Pendenz ist schon eine Sammelpendenz.")
    if todo.pending_delete:
        raise CollectiveError("todo_pending_delete", "Diese Pendenz ist zum Löschen markiert.")
    if todo.submission_assignment_id is not None:
        # Pendenz einer Abgabe: das Abgabefeld gehört genau dieser Pendenz (Sammelpendenz aus einer
        # Abgabe legt der Abgleich selbst an)
        raise CollectiveError("todo_collective_submission", "Eine Pendenz aus einer Abgabe lässt sich nicht umwandeln.")
    if todo.task_package_item_id is not None:
        # Aufgabenpakete setzen ihre Verantwortlichen selbst (task_package_service)
        raise CollectiveError("todo_collective_task_package", "Eine Pendenz aus einem Aufgabenpaket lässt sich nicht umwandeln.")
    if db.scalar(select(func.count(TodoFine.id)).where(TodoFine.protocol_todo_id == todo.id)):
        # Eingefrorene Bussen gehören zu den heutigen Verantwortlichen dieser Pendenz
        raise CollectiveError("todo_collective_fines", "Für diese Pendenz gibt es schon Bussen.")


def _new_child(parent: ProtocolTodo, participant_id: int, *, status_id: int, completed_at: datetime | None) -> ProtocolTodo:
    closed = completed_at is not None
    return ProtocolTodo(
        tenant_id=parent.tenant_id,
        protocol_element_block_id=parent.protocol_element_block_id,
        sort_index=parent.sort_index,
        parent_id=parent.id,
        completion_mode=SHARED,
        task=parent.task,
        assigned_participant_id=participant_id,
        todo_status_id=status_id,
        completed_at=completed_at,
        due_date=parent.due_date,
        due_event_id=parent.due_event_id,
        due_marker=parent.due_marker,
        reference_link=parent.reference_link,
        tags=list(parent.tags or []),
        created_by=parent.created_by,
        fine_mode=parent.fine_mode,
        fine_rule_id=parent.fine_rule_id,
        fine_fixed_amount=parent.fine_fixed_amount,
        fine_split_mode=parent.fine_split_mode,
        # Schon erledigt übernommen: die Eltern-Pendenz war bewertet, keine zweite Busse
        fine_evaluated_at=datetime.now(timezone.utc) if closed else None,
    )


def inherit_fine_settings(db: Session, parent: ProtocolTodo, child: ProtocolTodo) -> bool:
    """Bussen-Einstellung der Eltern-Pendenz in ein Kind übernehmen, das der Abgleich einer Abgabe
    angelegt oder angehängt hat (1.15; ``_new_child`` macht es für Kinder aus dem Protokoll).

    Gleicht auch den Bestand an (läuft bei jedem Abgleich und im Job submission_todo_sync, kein
    Knopf): nur ein Kind, das noch auf dem Standard steht, dessen Busse nicht eingefroren ist und das
    keine gespeicherte Busse hat - eine bewertete Pendenz wird nie nachträglich anders gebüsst.
    Ohne Commit. Liefert True bei einer Änderung."""
    wanted = {field: getattr(parent, field) for field in FINE_FIELDS}
    if wanted["fine_mode"] is None:
        wanted["fine_mode"] = _FINE_DEFAULTS["fine_mode"]
    if wanted == _FINE_DEFAULTS:
        return False
    current = {field: getattr(child, field) for field in FINE_FIELDS}
    if current["fine_mode"] is None:
        current["fine_mode"] = _FINE_DEFAULTS["fine_mode"]
    if current != _FINE_DEFAULTS or child.fine_evaluated_at is not None:
        return False
    if child.id is not None and db.scalar(select(TodoFine.id).where(TodoFine.protocol_todo_id == child.id).limit(1)) is not None:
        return False
    for field, value in wanted.items():
        setattr(child, field, value)
    db.add(child)
    return True


def _open_status_id(db: Session) -> int:
    return int(db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open")))


def make_collective(db: Session, todo: ProtocolTodo, participant_ids: list[int] | None, *, repository, actor_user_id: int | None) -> list[ProtocolTodo]:
    """Gemeinsame Pendenz -> Sammelpendenz. Ohne ``participant_ids`` die heutigen Verantwortlichen.
    Der heutige Status gilt für alle Kinder; Notizen, Dateien und Herkunft bleiben bei der Eltern-
    Pendenz. Alle Prüfungen laufen vor dem ersten Schreiben."""
    ensure_convertible(db, todo)
    people = list(dict.fromkeys(participant_ids if participant_ids is not None else current_assignees(db, todo)))
    if not people:
        raise CollectiveError("todo_collective_no_people", "Eine Sammelpendenz braucht mindestens eine Person.")
    validate_people(db, todo, people, repository=repository)
    status_code = db.scalar(select(TodoStatus.code).where(TodoStatus.id == todo.todo_status_id))
    completed_at = todo.completed_at if status_code in _CLOSED_CODES else None
    db.execute(delete(ProtocolTodoAssignee).where(ProtocolTodoAssignee.protocol_todo_id == todo.id))
    todo.completion_mode = INDIVIDUAL
    todo.assigned_participant_id = None
    todo.assigned_user_id = None
    db.add(todo)
    db.flush()
    created = [_new_child(todo, pid, status_id=todo.todo_status_id, completed_at=completed_at) for pid in people]
    db.add_all(created)
    db.flush()
    _notify(db, created, actor_user_id)
    db.commit()
    return created


def add_members(
    db: Session, parent: ProtocolTodo, participant_ids: list[int], *, repository, actor_user_id: int | None, commit: bool = True,
) -> list[ProtocolTodo]:
    """Personen hinzufügen: je Person eine neue, offene Kind-Pendenz (schon vorhandene übersprungen).
    Eine abgeschlossene Sammelpendenz wird dadurch wieder offen (Trigger)."""
    if not is_parent(parent):
        raise CollectiveError("todo_not_collective", "Diese Pendenz ist keine Sammelpendenz.")
    if parent.pending_delete:
        raise CollectiveError("todo_pending_delete", "Diese Pendenz ist zum Löschen markiert.")
    if is_submission_parent(parent):
        raise CollectiveError("todo_collective_submission_parent", "Die Personen dieser Sammelpendenz kommen aus der Abgabe.")
    people = list(dict.fromkeys(participant_ids))
    validate_people(db, parent, people, repository=repository)
    existing = set(member_ids(db, parent.id))
    status_id = _open_status_id(db)
    created = [_new_child(parent, pid, status_id=status_id, completed_at=None) for pid in people if pid not in existing]
    if created:
        db.add_all(created)
        db.flush()
        _notify(db, created, actor_user_id)
    if commit:
        db.commit()
    return created


def copy_members(db: Session, source: ProtocolTodo, target: ProtocolTodo) -> list[ProtocolTodo]:
    """Übernahme offener Pendenzen ins nächste Protokoll (ProtocolService): ``target`` (Kopie der
    Eltern-Pendenz ``source``, noch ohne Kinder) wird eine Sammelpendenz mit allen Personen von
    ``source``, der Status jeder Person bleibt erhalten (Nutzerentscheid 9.12.2026). Ohne Commit
    und ohne Meldung - wie jede übernommene Pendenz (Meldung erst beim Protokollabschluss)."""
    target.completion_mode = INDIVIDUAL
    target.assigned_participant_id = None
    target.assigned_user_id = None
    db.add(target)
    db.flush()
    members = [
        child for child in children(db, source.id)
        if not child.pending_delete and child.assigned_participant_id is not None
    ]
    created = [
        _new_child(target, child.assigned_participant_id, status_id=child.todo_status_id, completed_at=child.completed_at)
        for child in members
    ]
    db.add_all(created)
    db.flush()
    return created


def open_children(db: Session, parent_id: int) -> list[ProtocolTodo]:
    return list(db.scalars(
        select(ProtocolTodo)
        .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
        .where(ProtocolTodo.parent_id == parent_id, ProtocolTodo.pending_delete.is_(False), TodoStatus.code.in_(("open", "in_progress")))
        .order_by(ProtocolTodo.id)
    ))


def propagate(db: Session, parent_id: int, changes: dict) -> None:
    """Felder «für alle» der Eltern-Pendenz in die Kinder schreiben (ohne Commit; der Aufrufer
    committet mit der Eltern-Pendenz). Bussen-relevante Änderungen prüft der Aufrufer je Kind."""
    values = {field: value for field, value in changes.items() if field in PROPAGATED_FIELDS}
    if not values:
        return
    if "tags" in values:
        values["tags"] = list(values["tags"] or [])
    db.execute(update(ProtocolTodo).where(ProtocolTodo.parent_id == parent_id).values(**values).execution_options(synchronize_session=False))


def ensure_update_allowed(db: Session, todo: ProtocolTodo, values: dict, *, resolve_participant) -> None:
    """Schreibregeln für PATCH/CalDAV (ProtocolTodoService.update_todo), nach dem Auflösen der IDs.

    - Kind: nur der eigene Status; Aufgabe, Fälligkeit, Tags usw. kommen von der Eltern-Pendenz.
      Unveränderte Werte (das Popup schickt alles mit) sind erlaubt.
    - Eltern-Pendenz: keine eigenen Verantwortlichen (Personen über add_members bzw. Kind löschen),
      der Status folgt den Kindern («Offene abbrechen und abschliessen» über close_open)."""
    if is_child(todo):
        current_ids = [todo.assigned_participant_id] if todo.assigned_participant_id is not None else []
        for key, value in values.items():
            if key in CHILD_EDITABLE_FIELDS:
                continue
            if key == "assigned_participant_ids":
                if [resolve_participant(item) for item in (value or [])] != current_ids:
                    raise CollectiveError("todo_collective_child_locked", "Collective child fields are set on the parent")
                continue
            current = getattr(todo, key, None)
            if key == "tags":
                value, current = list(value or []), list(current or [])
            if value != current:
                raise CollectiveError("todo_collective_child_locked", "Collective child fields are set on the parent")
        # Unveränderte Felder nicht schreiben (kein protocol_todo_assignee am Kind, keine Überschreibung)
        for key in [key for key in values if key not in CHILD_EDITABLE_FIELDS]:
            values.pop(key)
        return
    if not is_parent(todo):
        return
    if is_submission_parent(todo):
        for key in PROPAGATED_FIELDS:
            if key not in values:
                continue
            value, current = values[key], getattr(todo, key, None)
            if key == "tags":
                value, current = list(value or []), list(current or [])
            if value != current:
                raise CollectiveError("todo_collective_submission_parent", "Collective parent of a submission follows the submission")
    if values.get("assigned_participant_ids") or values.get("assigned_participant_id") is not None or values.get("assigned_user_id") is not None:
        raise CollectiveError("todo_collective_assignees", "Collective parent has no direct assignees")
    for key in ("assigned_participant_ids", "assigned_participant_id", "assigned_user_id"):
        values.pop(key, None)
    if "todo_status_id" in values and values["todo_status_id"] != todo.todo_status_id:
        raise CollectiveError("todo_collective_status", "Collective parent status follows its members")


def mark_children_pending_delete(db: Session, parent_id: int) -> None:
    """Eltern-Pendenz im Änderungsmodus zum Löschen markiert: die Kinder verschwinden mit ihr aus
    Listen und Meldungen (gelöscht werden sie mit der Eltern-Pendenz, ON DELETE CASCADE)."""
    db.execute(
        update(ProtocolTodo).where(ProtocolTodo.parent_id == parent_id).values(pending_delete=True)
        .execution_options(synchronize_session=False)
    )


def _notify(db: Session, created: list[ProtocolTodo], actor_user_id: int | None) -> None:
    """Neue Kind-Pendenzen melden - wie jede neue Zuweisung erst, wenn sie freigegeben ist
    (ohne Protokoll sofort, sonst beim Protokollabschluss: notifications/todos.py)."""
    for child in created:
        todo_notifications.on_assignees_added(db, child, [child.assigned_participant_id], actor_user_id=actor_user_id)


def members_for(db: Session, parent_ids: list[int]) -> dict[int, list]:
    """Personen je Eltern-Pendenz (für collective_members): Kind-ID, Person, Status, erledigt am und
    Frist (festes Datum bzw. Termin des Kinds; ``None`` bei «nächste/letzte Sitzung» - die gilt wie
    bei der Eltern-Pendenz, siehe ``resolve_member_due``). ``submission`` (intern, nicht in der
    Antwort): das Kind gehört zu einem Abgabefeld."""
    result: dict[int, list] = {pid: [] for pid in parent_ids}
    if not parent_ids:
        return result
    rows = db.execute(
        select(
            ProtocolTodo.parent_id, ProtocolTodo.public_id, ProtocolTodo.completed_at, TodoStatus.code, Participant.public_id,
            Participant.display_name, ProtocolTodo.due_date, Event.event_date, ProtocolTodo.due_marker,
            ProtocolTodo.submission_assignment_id,
        )
        .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
        .outerjoin(Participant, Participant.id == ProtocolTodo.assigned_participant_id)
        # Termin als Frist nur im Mandanten der Pendenz (Defense in depth zum FK)
        .outerjoin(Event, (Event.id == ProtocolTodo.due_event_id) & (Event.tenant_id == ProtocolTodo.tenant_id))
        .where(ProtocolTodo.parent_id.in_(parent_ids), ProtocolTodo.pending_delete.is_(False))
        .order_by(ProtocolTodo.parent_id, ProtocolTodo.id)
    ).all()
    for parent_id, todo_public_id, completed_at, code, participant_public_id, name, due_date, event_date, marker, assignment_id in rows:
        result[parent_id].append({
            "todo_id": todo_public_id, "participant_id": participant_public_id, "name": name,
            "todo_status_code": code, "completed_at": completed_at,
            "due": due_date or event_date, "_session_due": due_date is None and event_date is None and marker is not None,
            "_submission": assignment_id is not None,
        })
    return result


def resolve_member_due(members: list[dict], parent_resolved_due: date | None) -> list[dict]:
    """Frist je Person für die Antwort: «nächste/letzte Sitzung» gilt für alle Kinder gleich (wie
    an der Eltern-Pendenz aufgelöst). Entfernt die internen Schlüssel."""
    resolved = []
    for member in members:
        item = {key: value for key, value in member.items() if not key.startswith("_")}
        if item.get("due") is None and member.get("_session_due"):
            item["due"] = parent_resolved_due
        resolved.append(item)
    return resolved


def collective_due(members: list[dict], parent_resolved_due: date | None, *, today: date) -> dict:
    """Nächste Frist der Sammelpendenz für die Liste (1.15): das früheste offene Kind ist massgebend,
    dazu die Zahl der offenen Kinder mit verpasster Frist und ob die Kinder zu Abgabefeldern gehören
    (eigene Frist je Feld). ``members`` aus ``members_for`` (mit den internen Schlüsseln)."""
    open_dues = [
        member["due"] for member in resolve_member_due(members, parent_resolved_due)
        if member.get("todo_status_code") in _OPEN_CODES and member.get("due") is not None
    ]
    return {
        "collective_next_due": min(open_dues) if open_dues else None,
        "collective_overdue": sum(1 for due in open_dues if due < today),
        "collective_with_submission": any(member.get("_submission") for member in members),
    }
