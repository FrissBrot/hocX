"""Einzelabgabe aus einer Pendenz («Als Abgabe einsammeln», ein Klick).

Die bestehende Pendenz wird selbst die Pendenz des Standard-Elements der neuen Einzelabgabe
(keine Doppel-Pendenz): Sie wird im selben Commit mit Abgabe und Element verknüpft
(``submission_assignment_id`` + ``element_ref`` «manual»), danach übernimmt sie der normale
Abgleich (SubmissionService.sync_submission_todos über todos_by_ref). Der Abgleich führt ab dann
Aufgabe, Fälligkeit, Link, Verantwortliche und Status; Notizen, Dateien, Tags, Busse und der
Protokoll-Bezug bleiben.

Standardwerte wie der Abgabe-Assistent im Frontend (submission-assignment-form.tsx, initialForm).
"""
from __future__ import annotations

import re
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Participant, ProtocolTodo, SubmissionAssignment, SubmissionManualElement, TodoStatus
from app.repositories.protocol_todo_repository import ProtocolTodoRepository
from app.repositories.submission_repository import MANUAL_ELEMENT_REF, manual_element_ref
from app.schemas.protocol import TodoSubmissionCollective, TodoSubmissionFile, TodoSubmissionStatus
from app.schemas.submission import MAX_ELEMENT_RESPONSIBLE, MAX_MANUAL_ELEMENTS, SubmissionAssignmentCreate, SubmissionManualElementWrite
from app.services import submission_link_service, submission_upload_rules, todo_collective_service
from app.services.upload_pipeline import MAX_UPLOAD_BYTES
from app.services.submission_service import INTERNAL, LINK, SubmissionService, local_today, lock_submission_element
from app.services.task_package_service import set_todo_assignees, todo_assignee_ids

# Elementname (ManualElementName) ist auf 200 Zeichen begrenzt; der Titel bleibt gleich lang, damit
# der Abgleich die Pendenz nur nach dem Titel benennt (Standard-Element heisst wie die Abgabe)
TITLE_MAX_LENGTH = 200
SLUG_MAX_LENGTH = 60
FALLBACK_SLUG = "abgabe"
# Grösste Datei beim Hochladen aus der Pendenz (wie der persönliche Link: Upload-Pipeline)
MAX_UPLOAD_MB = MAX_UPLOAD_BYTES // (1024 * 1024)


class TodoSubmissionError(ValueError):
    """Erwartete Ablehnung mit stabilem Code (Route: 400/409, nicht ins Fehlerprotokoll)."""

    def __init__(self, code: str, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass
class TodoSubmissionResult:
    assignment: SubmissionAssignment
    element_url: str | None


def slugify(title: str) -> str:
    """Wie slugify() im Abgabe-Assistenten (submission-assignment-form.tsx), dazu gekürzt."""
    value = title.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value[:SLUG_MAX_LENGTH].strip("-") or FALLBACK_SLUG


def unique_slug(db: Session, tenant_id: int, title: str) -> str:
    """Slug aus dem Titel, im Mandanten eindeutig (Kollision: -2, -3, ...). Ein gleichzeitig
    angelegter gleicher Slug scheitert an uq_submission_assignment_tenant_slug (Route: 409)."""
    base = slugify(title)
    taken = set(
        db.scalars(
            select(SubmissionAssignment.public_slug).where(
                SubmissionAssignment.tenant_id == tenant_id,
                SubmissionAssignment.public_slug.like(f"{base}%"),
            )
        )
    )
    if base not in taken:
        return base
    suffix = 2
    while f"{base}-{suffix}" in taken:
        suffix += 1
    return f"{base}-{suffix}"


def _title_from_task(task: str) -> tuple[str, str | None]:
    """Titel aus der Aufgabe (eine Zeile, höchstens TITLE_MAX_LENGTH); bei gekürzter Aufgabe
    steht der volle Text in der Beschreibung, damit nichts verloren geht."""
    flat = " ".join((task or "").split())
    if len(flat) <= TITLE_MAX_LENGTH:
        return flat or "Abgabe", None
    return flat[: TITLE_MAX_LENGTH - 1].rstrip() + "…", flat


def _responsible_ids(db: Session, todo: ProtocolTodo) -> list[int]:
    """Alle Verantwortlichen der Pendenz (Reihenfolge wie protocol_todo_assignee), nur Personen
    des Mandanten der Pendenz."""
    ids = todo_assignee_ids(db, todo.id) or ([todo.assigned_participant_id] if todo.assigned_participant_id else [])
    if not ids:
        return []
    own = set(
        db.scalars(select(Participant.id).where(Participant.id.in_(ids), Participant.tenant_id == todo.tenant_id))
    )
    return [participant_id for participant_id in dict.fromkeys(ids) if participant_id in own]


def ensure_convertible(db: Session, todo: ProtocolTodo) -> None:
    """Prüfungen vor jedem Schreiben (Route ruft sie auch für einen klaren Fehler vor dem Anlegen)."""
    if todo.submission_assignment_id is not None:
        raise TodoSubmissionError("todo_already_submission", "Diese Pendenz gehört schon zu einer Abgabe.")
    if todo.pending_delete:
        raise TodoSubmissionError("todo_pending_delete", "Diese Pendenz ist zum Löschen markiert.")
    if todo.task_package_item_id is not None:
        raise TodoSubmissionError(
            "todo_from_task_package", "Pendenzen aus einem Aufgabenpaket lassen sich nicht als Abgabe einsammeln."
        )
    status_code = db.scalar(select(TodoStatus.code).where(TodoStatus.id == todo.todo_status_id))
    if status_code in ("done", "cancelled"):
        raise TodoSubmissionError("todo_closed", "Erledigte oder abgebrochene Pendenzen lassen sich nicht als Abgabe einsammeln.")


@dataclass
class CollectOptions:
    """Wahl im Dialog «Als Abgabe einsammeln» (1.14): Standard «nur intern» (P6), Link zuschaltbar."""

    access_mode: str = INTERNAL
    allowed_file_types: list[str] | None = None
    max_files_per_element: int | None = None


def _ensure_link_available(db: Session, tenant_id: int, options: CollectOptions) -> None:
    if options.access_mode == LINK and not submission_link_service.default_links(db, tenant_id):
        raise TodoSubmissionError(
            "submission_no_default_link", "Es gibt keinen Standard-Link für Abgaben. Bitte zuerst unter Abgaben einen Link anlegen."
        )


def _common_payload(options: CollectOptions, *, title: str, description: str | None, slug: str, due: date | None, elements: list[SubmissionManualElementWrite]) -> SubmissionAssignmentCreate:
    link = options.access_mode == LINK
    return SubmissionAssignmentCreate(
        title=title,
        description=description,
        public_slug=slug,
        source_type="manual",
        access_mode=options.access_mode,
        allowed_file_types=list(options.allowed_file_types or []),
        max_files_per_element=options.max_files_per_element or 5,
        max_file_size_mb=20,
        auto_close="never",
        # Schon überfällig: offen halten, sonst schlösse das abgelaufene Fenster das Element
        # sofort und der Abgleich bräche die Pendenz ab
        keep_open_after_end=due is not None and due < local_today(),
        # Persönlicher Link nur, wenn auch über einen Link eingereicht wird (intern: Pendenz)
        owner_access="manage" if link else "off",
        owner_access_days=30,
        link_ids=None if link else [],  # Standard-Links des Mandanten bzw. keiner
        manual_elements=elements,
    )


def create_from_todo(
    db: Session, todo: ProtocolTodo, *, tenant_id: int, service: SubmissionService | None = None, options: CollectOptions | None = None,
) -> TodoSubmissionResult:
    """Einzelabgabe aus der Pendenz anlegen und die Pendenz verknüpfen (ein Commit), danach
    gleicht create_assignment die Pendenzen ab. ``todo`` ist schon im Mandanten aufgelöst."""
    service = service or SubmissionService()
    options = options or CollectOptions()
    if todo.tenant_id != tenant_id:  # Defense in depth: Aufrufer löst per public_id mit tenant_id auf
        raise TodoSubmissionError("todo_not_found", "Todo not found", status_code=404)
    ensure_convertible(db, todo)

    responsible = _responsible_ids(db, todo)
    if not responsible:
        # Ohne Verantwortliche führt der Abgleich keine Pendenz für das Element: die Pendenz
        # bliebe unverknüpft stehen. Darum vorher verlangen.
        raise TodoSubmissionError(
            "todo_without_assignee", "Die Pendenz braucht eine verantwortliche Person, um sie als Abgabe einzusammeln.",
            status_code=400,
        )
    if len(responsible) > MAX_ELEMENT_RESPONSIBLE:
        raise TodoSubmissionError(
            "todo_too_many_assignees", f"Eine Abgabe hat höchstens {MAX_ELEMENT_RESPONSIBLE} Verantwortliche je Element.",
            status_code=400,
        )
    _ensure_link_available(db, tenant_id, options)

    row = ProtocolTodoRepository().get_row(db, todo.id)
    # Fälligkeit wie angezeigt: festes Datum, Termin oder «nächste/letzte Sitzung» → festes Datum
    due: date | None = row.resolved_due_date if row is not None else todo.due_date
    title, full_task = _title_from_task(todo.task)
    public_ids = {pid: public_id for pid, public_id in db.execute(
        select(Participant.id, Participant.public_id).where(Participant.id.in_(responsible))
    ).all()}
    payload = _common_payload(
        options, title=title, description=full_task, slug=unique_slug(db, tenant_id, title), due=due,
        elements=[
            SubmissionManualElementWrite(
                name=title, window_end=due, responsible_participant_ids=[public_ids[pid] for pid in responsible if pid in public_ids],
            )
        ],
    )

    # Pendenz vorbereiten (gleicher Commit wie die Abgabe): feste Fälligkeit, Verantwortliche als
    # protocol_todo_assignee-Zeilen - sonst hielte der Abgleich sie für neu und meldete sie erneut
    todo.due_date = due
    todo.due_event_id = None
    todo.due_marker = None
    if todo_assignee_ids(db, todo.id) != responsible:
        set_todo_assignees(db, todo, responsible)
    created = service.create_assignment(db, payload, tenant_id=tenant_id, link_todo=todo)
    assignment = db.get(SubmissionAssignment, _internal_id(db, created.id, tenant_id))
    return TodoSubmissionResult(assignment=assignment, element_url=element_url(db, assignment, MANUAL_ELEMENT_REF))


def ensure_collective_convertible(db: Session, parent: ProtocolTodo, members: list[ProtocolTodo]) -> None:
    """Prüfungen vor «Als Abgabe einsammeln» einer Sammelpendenz (vor jedem Schreiben)."""
    if parent.submission_assignment_id is not None or any(child.submission_assignment_id is not None for child in members):
        raise TodoSubmissionError("todo_already_submission", "Diese Sammelpendenz gehört schon zu einer Abgabe.")
    if parent.pending_delete:
        raise TodoSubmissionError("todo_pending_delete", "Diese Pendenz ist zum Löschen markiert.")
    if parent.task_package_item_id is not None:
        raise TodoSubmissionError(
            "todo_from_task_package", "Pendenzen aus einem Aufgabenpaket lassen sich nicht als Abgabe einsammeln."
        )
    status_code = db.scalar(select(TodoStatus.code).where(TodoStatus.id == parent.todo_status_id))
    if status_code in ("done", "cancelled"):
        raise TodoSubmissionError("todo_closed", "Erledigte oder abgebrochene Pendenzen lassen sich nicht als Abgabe einsammeln.")
    if not members:
        raise TodoSubmissionError(
            "todo_without_assignee", "Die Pendenz braucht eine verantwortliche Person, um sie als Abgabe einzusammeln.", status_code=400,
        )
    if len(members) > MAX_MANUAL_ELEMENTS:
        raise TodoSubmissionError(
            "todo_too_many_assignees", f"Eine Abgabe hat höchstens {MAX_MANUAL_ELEMENTS} Abgabefelder.", status_code=400,
        )


def collective_members(db: Session, parent: ProtocolTodo) -> list[ProtocolTodo]:
    """Kinder mit Person (ohne zum Löschen markierte), in ihrer Reihenfolge."""
    return [
        child for child in todo_collective_service.children(db, parent.id)
        if not child.pending_delete and child.assigned_participant_id is not None
    ]


def _element_name(name: str, used: set[str]) -> str:
    """Abgabefeld nach der Person; gleiche Namen bekommen eine Nummer (Namen sind im Formular sichtbar)."""
    base = (" ".join((name or "").split()) or "Person")[:190]
    candidate, suffix = base, 2
    while candidate.lower() in used:
        candidate, suffix = f"{base} ({suffix})", suffix + 1
    used.add(candidate.lower())
    return candidate


def create_from_collective(
    db: Session, parent: ProtocolTodo, *, tenant_id: int, service: SubmissionService | None = None, options: CollectOptions | None = None,
) -> TodoSubmissionResult:
    """«Als Abgabe einsammeln» einer Sammelpendenz (P5): einmalige Sammlung mit einem Abgabefeld je
    Person, jede Kind-Pendenz wird die Pendenz ihres Felds. Schon erledigte behalten ihren Status,
    ihr Feld ist gleich geschlossen (in Abgaben wieder zu öffnen). Ein Commit; die Eltern-Pendenz
    bleibt, wie sie ist (Notizen, Dateien, Herkunft), ihr Status folgt weiter den Kindern."""
    service = service or SubmissionService()
    options = options or CollectOptions()
    if parent.tenant_id != tenant_id or not todo_collective_service.is_parent(parent):
        raise TodoSubmissionError("todo_not_found", "Todo not found", status_code=404)
    # Doppelklick/zwei Personen gleichzeitig: die zweite Anfrage wartet und sieht die verknüpften Kinder
    db.execute(select(ProtocolTodo.id).where(ProtocolTodo.id == parent.id).with_for_update())
    db.refresh(parent)
    members = collective_members(db, parent)
    for child in members:
        db.refresh(child)
    ensure_collective_convertible(db, parent, members)
    _ensure_link_available(db, tenant_id, options)

    row = ProtocolTodoRepository().get_row(db, parent.id)
    due: date | None = row.resolved_due_date if row is not None else parent.due_date
    title, full_task = _title_from_task(parent.task)
    people = {pid: (public_id, name) for pid, public_id, name in db.execute(
        select(Participant.id, Participant.public_id, Participant.display_name).where(
            Participant.id.in_([child.assigned_participant_id for child in members]), Participant.tenant_id == tenant_id,
        )
    ).all()}
    members = [child for child in members if child.assigned_participant_id in people]
    if not members:
        raise TodoSubmissionError(
            "todo_without_assignee", "Die Pendenz braucht eine verantwortliche Person, um sie als Abgabe einzusammeln.", status_code=400,
        )
    used: set[str] = set()
    elements = [
        SubmissionManualElementWrite(
            name=_element_name(people[child.assigned_participant_id][1], used), window_end=due,
            responsible_participant_ids=[people[child.assigned_participant_id][0]],
        )
        for child in members
    ]
    payload = _common_payload(options, title=title, description=full_task, slug=unique_slug(db, tenant_id, title), due=due, elements=elements)
    # Feste Fälligkeit für alle (der Abgleich führt sie ab jetzt aus dem Abgabefeld)
    for item in [parent, *members]:
        item.due_date = due
        item.due_event_id = None
        item.due_marker = None
        db.add(item)
    created = service.create_assignment(db, payload, tenant_id=tenant_id, element_todos=members)
    assignment = db.get(SubmissionAssignment, _internal_id(db, created.id, tenant_id))
    return TodoSubmissionResult(assignment=assignment, element_url=None)


def collective_assignment(db: Session, parent: ProtocolTodo) -> SubmissionAssignment | None:
    """Abgabe einer Sammelpendenz: eigene (Termin-/Listen-Abgabe) oder die ihrer Kinder (aus der
    Sammelpendenz eingesammelt), nur im Mandanten der Pendenz."""
    if not todo_collective_service.is_parent(parent):
        return None
    assignment_id = parent.submission_assignment_id or db.scalar(
        select(ProtocolTodo.submission_assignment_id).where(
            ProtocolTodo.parent_id == parent.id, ProtocolTodo.submission_assignment_id.is_not(None),
        ).limit(1)
    )
    if assignment_id is None:
        return None
    assignment = db.get(SubmissionAssignment, assignment_id)
    if assignment is None or assignment.tenant_id != parent.tenant_id:
        return None
    return assignment


def ensure_extendable(db: Session, parent: ProtocolTodo, assignment: SubmissionAssignment, participant_ids: list[int]) -> None:
    """Vor «Person hinzufügen» an einer eingesammelten Sammelpendenz: Platz für die neuen Felder
    (sonst bekämen Kinder kein Abgabefeld). Sperrt die Sammelpendenz bis zum Commit."""
    db.execute(select(ProtocolTodo.id).where(ProtocolTodo.id == parent.id).with_for_update())
    if assignment.source_type != "manual":
        raise TodoSubmissionError("todo_collective_submission_parent", "Die Personen dieser Sammelpendenz kommen aus der Abgabe.")
    existing = set(collective_member_ids(db, parent))
    fresh = [pid for pid in dict.fromkeys(participant_ids) if pid not in existing]
    current = db.scalar(select(func.count()).select_from(SubmissionManualElement).where(SubmissionManualElement.assignment_id == assignment.id)) or 0
    if current + len(fresh) > MAX_MANUAL_ELEMENTS:
        raise TodoSubmissionError("todo_too_many_assignees", f"Eine Abgabe hat höchstens {MAX_MANUAL_ELEMENTS} Abgabefelder.", status_code=400)


def collective_member_ids(db: Session, parent: ProtocolTodo) -> list[int]:
    return [child.assigned_participant_id for child in collective_members(db, parent)]


def extend_collective(db: Session, parent: ProtocolTodo, created: list[ProtocolTodo], *, service: SubmissionService | None = None) -> int:
    """«Person hinzufügen» an einer eingesammelten Sammelpendenz: je neue Person ein Abgabefeld,
    verknüpft mit ihrer neuen Kind-Pendenz (danach Abgleich). Liefert die Zahl neuer Felder."""
    assignment = collective_assignment(db, parent)
    if assignment is None or assignment.source_type != "manual" or not created:
        db.commit()
        return 0
    service = service or SubmissionService()
    lock_submission_element(db, assignment.id)
    current = service.manual_elements_read(db, assignment)
    used = {element.name.lower() for element in current}
    people = {pid: (public_id, name) for pid, public_id, name in db.execute(
        select(Participant.id, Participant.public_id, Participant.display_name).where(
            Participant.id.in_([child.assigned_participant_id for child in created]), Participant.tenant_id == assignment.tenant_id,
        )
    ).all()}
    fresh = [child for child in created if child.assigned_participant_id in people]
    if not fresh:
        db.commit()
        return 0
    if len(current) + len(fresh) > MAX_MANUAL_ELEMENTS:
        raise ValueError("Zu viele Abgabefelder")
    due = _usual_window_end(current, parent.due_date)
    items = [
        SubmissionManualElementWrite(
            id=element.id, name=element.name, window_start=element.window_start, window_end=element.window_end,
            responsible_participant_ids=element.responsible_participant_ids,
        )
        for element in current
    ] + [
        SubmissionManualElementWrite(
            name=_element_name(people[child.assigned_participant_id][1], used), window_end=due,
            responsible_participant_ids=[people[child.assigned_participant_id][0]],
        )
        for child in fresh
    ]
    service._sync_manual_elements(db, assignment, items)
    known = {element.id for element in current}
    elements = [element for element in service.repository.list_manual_elements(db, assignment_id=assignment.id) if element.public_id not in known]
    # Neue Felder über die verantwortliche Person zuordnen (nicht über die Position)
    by_person = {int(element.responsible_participant_ids[0]): element for element in elements if element.responsible_participant_ids}
    for child in fresh:
        element = by_person.get(child.assigned_participant_id)
        if element is None:
            raise ValueError("Abgabefeld der neuen Person fehlt")
        child.submission_assignment_id = assignment.id
        child.element_ref = manual_element_ref(element)
        # Frist des eigenen Abgabefelds (nicht die erste der Abgabe); die Bussen-Einstellung hat das
        # Kind schon von der Eltern-Pendenz (todo_collective_service._new_child)
        child.due_date = element.window_end if element.window_end is not None else due
        db.add(child)
    db.commit()
    service.sync_todos_if_tracked(db, assignment)
    return len(fresh)


def _usual_window_end(elements: list, fallback: date | None) -> date | None:
    """Frist für das Feld einer neuen Person: die Frist, die die meisten Felder haben (einzelne
    verlängerte Felder sind Ausnahmen), bei Gleichstand die spätere. Früher galt die Frist des ersten
    Felds - war das eine Verlängerung oder ein schon abgelaufenes Feld, bekam die neue Person sie."""
    counts = Counter(element.window_end for element in elements if element.window_end is not None)
    if not counts:
        return fallback
    return max(counts, key=lambda day: (counts[day], day))


def element_url(db: Session, assignment: SubmissionAssignment, element_ref: str) -> str | None:
    """Öffentliche Abgabebox-URL eines Elements über den bevorzugten Link (wie der Abgleich sie
    als reference_link setzt). Enthält den Link-Token: nur an Leute mit Leserecht auf die Abgabe."""
    link = submission_link_service.preferred_link(assignment)
    if link is None:
        return None
    base = submission_link_service.link_url(submission_link_service.abgabebox_base_url(db, assignment.tenant_id), link)
    return f"{base}/{assignment.public_slug}/{element_ref}"


def linked_assignment(db: Session, todo: ProtocolTodo) -> SubmissionAssignment | None:
    """Abgabe der Pendenz, nur im Mandanten der Pendenz (Defense in depth zum FK)."""
    if todo.submission_assignment_id is None or not todo.element_ref:
        return None
    assignment = db.get(SubmissionAssignment, todo.submission_assignment_id)
    if assignment is None or assignment.tenant_id != todo.tenant_id:
        return None
    return assignment


def submission_status(db: Session, todo: ProtocolTodo, assignment: SubmissionAssignment, *, service: SubmissionService | None = None) -> TodoSubmissionStatus:
    """Stand der Abgabe einer Pendenz für «Pendenz bearbeiten» › Dateien (Statuskarte, eingereichte
    Dateien). ``can_stop`` sagt nur, ob «Beenden» fachlich geht; die Rechte prüft die Route."""
    service = service or SubmissionService()
    elements = service.get_assignment_elements(db, assignment)
    element = next((item for item in elements if item.element_ref == todo.element_ref), None)
    files = [
        TodoSubmissionFile(
            id=file.id, original_name=file.original_name, mime_type=file.mime_type,
            file_size_bytes=file.file_size_bytes, content_url=file.content_url, scan_status=file.scan_status,
        )
        for file in (element.files if element is not None else [])
    ]
    rules = submission_upload_rules.load_rules(db, assignment, todo.element_ref) if element is not None else None
    return TodoSubmissionStatus(
        assignment_id=assignment.public_id,
        title=assignment.title,
        created_at=assignment.created_at,
        element_status=element.status if element is not None else "closed",
        submitted_at=element.submitted_at if element is not None else None,
        element_url=element_url(db, assignment, todo.element_ref) if element is not None else None,
        files=files,
        can_stop=_stoppable(db, assignment, elements),
        access_mode=assignment.access_mode,
        window_start=element.window_start if element is not None else None,
        window_end=element.window_end if element is not None else None,
        upload_open=element is not None and upload_open(assignment, element),
        allowed_file_types=[str(item) for item in (assignment.allowed_file_types or [])],
        max_file_size_mb=min(assignment.max_file_size_mb, MAX_UPLOAD_MB),
        remaining_files=rules.remaining if rules is not None else None,
    )


def collective_status(db: Session, parent: ProtocolTodo, assignment: SubmissionAssignment, *, service: SubmissionService | None = None) -> TodoSubmissionStatus:
    """Stand der Abgabe einer Sammelpendenz («Abgabe läuft»): Zahl der Abgabefelder nach Zustand."""
    service = service or SubmissionService()
    elements = service.get_assignment_elements(db, assignment)
    counts = {"open": 0, "submitted": 0, "closed": 0}
    for element in elements:
        counts[element.status] = counts.get(element.status, 0) + 1
    return TodoSubmissionStatus(
        assignment_id=assignment.public_id,
        title=assignment.title,
        created_at=assignment.created_at,
        element_status="open" if counts["open"] else "closed",
        access_mode=assignment.access_mode,
        allowed_file_types=[str(item) for item in (assignment.allowed_file_types or [])],
        max_file_size_mb=min(assignment.max_file_size_mb, MAX_UPLOAD_MB),
        collective=TodoSubmissionCollective(total=len(elements), **counts),
    )


def upload_open(assignment: SubmissionAssignment, element) -> bool:
    """Hochladen aus der Pendenz (1.14, B1): wie die Abgabebox und der persönliche Link - Element
    nicht geschlossen, im Zeitfenster; nach dem Ende nur mit «offen halten» oder nach Zurückziehen."""
    if element.status == "closed" or not assignment.is_active:
        return False
    today = local_today()
    if element.window_start is not None and today < element.window_start:
        return False
    if element.window_end is None or today <= element.window_end:
        return True
    return bool(assignment.keep_open_after_end or element.withdrawn_count)


def _stoppable(db: Session, assignment: SubmissionAssignment, elements: list) -> bool:
    """«Beenden» löscht die Abgabe: nur eine Einzelabgabe mit genau einem Element, in die noch
    nichts eingegangen ist (keine Einreichung, keine Datei, auch keine zurückgezogene)."""
    from app.services import deletion_service

    if assignment.source_type != "manual" or len(elements) != 1:
        return False
    if any(element.files or element.withdrawn_count for element in elements):
        return False
    # Hängt noch eine weitere Pendenz an der Abgabe (z. B. Verlauf eines früheren Elements),
    # löschte ON DELETE CASCADE sie mit: dann nicht hier beenden
    others = db.scalar(
        select(func.count()).select_from(ProtocolTodo).where(ProtocolTodo.submission_assignment_id == assignment.id)
    ) or 0
    if others > 1:
        return False
    return not deletion_service.assignment_preview(db, assignment)


def stop_collecting(db: Session, todo: ProtocolTodo, *, actor_user_id: int | None, service: SubmissionService | None = None) -> SubmissionAssignment:
    """«Beenden»: Einsammeln abbrechen. Die Pendenz verliert den Bezug zur Abgabe und behält ihren
    Status, ihre Fälligkeit, Notizen und Dateien; die (leere) Einzelabgabe wird gelöscht.

    Bewusst nicht über DELETE /submission-assignments: dort löschte ON DELETE CASCADE eine Pendenz
    ohne Protokoll mit. Und nicht über «Element schliessen»: das bräche die Pendenz ab. Dateien
    werden nie gelöscht - kam zwischen Prüfung und Löschen doch eine an, bleibt sie in der
    Galerie (delete_file_ids leer)."""
    from app.services import deletion_service

    service = service or SubmissionService()
    assignment = linked_assignment(db, todo)
    if assignment is None:
        raise TodoSubmissionError("todo_not_submission", "Diese Pendenz gehört zu keiner Abgabe.", status_code=404)
    # Gleichzeitiger Abgleich der Abgabe wartet (er legte sonst die Pendenz neu an)
    lock_submission_element(db, assignment.id)
    if not _stoppable(db, assignment, service.get_assignment_elements(db, assignment)):
        raise TodoSubmissionError(
            "submission_not_stoppable",
            "Diese Abgabe lässt sich hier nicht beenden (schon eingereicht oder mehrere Elemente). Bitte unter Abgaben bearbeiten.",
        )
    todo.submission_assignment_id = None
    todo.element_ref = None
    todo.reference_link = None
    db.add(todo)
    db.flush()
    deletion_service.delete_assignment(db, assignment, delete_file_ids=set(), actor_user_id=actor_user_id)
    return assignment


def _internal_id(db: Session, public_id: uuid.UUID, tenant_id: int) -> int:
    from app.services import public_id_service

    internal_id = public_id_service.resolve_internal_id(db, SubmissionAssignment, public_id, tenant_id=tenant_id)
    if internal_id is None:  # gerade angelegt - nur bei einem Fehler im Ablauf
        raise RuntimeError("Neu angelegte Abgabe nicht gefunden")
    return internal_id
