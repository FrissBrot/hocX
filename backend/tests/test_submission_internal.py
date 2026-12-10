"""Abgaben neu (1.14, PR3): «nur intern», Hochladen aus der Pendenz, Sammelpendenz ↔ Abgabe.

- «Nur intern» (0980): keine Abgabe-Links, kein persönlicher Link, Verantwortliche Pflicht;
  Umstellen entfernt Link-Zuordnungen (P7), zurück bekommt die Standard-Links.
- Warnung «können nicht einreichen»: Verantwortliche ohne Login bei «nur intern» (Übersicht, Vorschau).
- «Als Abgabe einsammeln»: Standard «nur intern» (P6); aus einer Sammelpendenz ein Abgabefeld je
  Person (P5), Erledigte bleiben erledigt (Feld gleich geschlossen), «Person hinzufügen» ergänzt ein Feld.
- POST /protocol-todos/{id}/submission-upload (B1): verantwortliche Person oder submissions.manage,
  sonst 404; geschlossenes Feld 409; Datei erledigt die Pendenz nach sauberem Scan.
- Sammelpendenz aus einer Termin-Abgabe: Eltern-Pendenz mit einem Kind je Anlass, Aufgabe/Personen
  nur in der Abgabe änderbar, Löschen abgelehnt.
- Pendenzen-Nachtrag (10.12.): eigene Notizen mit todos.complete_own nur bei Einzel-/Kind-Pendenz.
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api.routes import submission_assignments as assignment_routes
from app.api.routes import todos as todo_routes
from app.core.db import get_db
from app.core.security import get_current_user
from app.models import ProtocolTodo, SubmissionAssignment, SubmissionManualElement, TodoStatus
from app.models.entities import Event, TenantFeature, submission_assignment_link_table
from app.schemas.protocol import ProtocolTodoUpdate, TodoCollectiveCreate, TodoCollectiveMemberAdd, TodoDetailsUpdate, TodoSubmissionCreate
from app.schemas.submission import SubmissionAssignmentCreate, SubmissionAssignmentUpdate, SubmissionManualElementWrite, SubmissionPreviewRead, SubmissionPreviewRequest, SubmissionSummaryRead
from app.services import submission_access_service, submission_link_service
from app.services.submission_service import SubmissionService, local_today
from app.services.task_package_service import set_todo_assignees
from tests.factories import make_current_user, make_event, make_participant, make_tenant
from tests.test_submission_manual_elements import _upload
from tests.test_submission_upload_rules import PDF


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Organisation Intern")
    other = make_tenant(db, "Fremde Organisation")
    lea = _person(db, tenant.id, "Lea Huber", login=True)
    nico = _person(db, tenant.id, "Nico Bär", login=True)
    mia = _person(db, tenant.id, "Mia Frei", login=False)
    submission_link_service.create_default_link(db, tenant.id, commit=False)
    # Modul Abgabebox voll gebucht (Testmandanten haben es nicht von selbst)
    if db.scalar(select(TenantFeature.id).where(TenantFeature.tenant_id == tenant.id, TenantFeature.feature_code == "abgabebox")) is None:
        db.add(TenantFeature(tenant_id=tenant.id, feature_code="abgabebox", access="full"))
    db.flush()
    return {
        "tenant": tenant, "other": other, "lea": lea, "nico": nico, "mia": mia,
        "admin": make_current_user(tenant.id, role="admin"),
        "other_admin": make_current_user(other.id, role="admin"),
    }


def _person(db, tenant_id: int, name: str, *, login: bool):
    person = make_participant(db, tenant_id, display_name=name)
    if login:
        person.email = f"{name.split()[0].lower()}-{tenant_id}@example.com"
        person.password_hash = "x"
        person.login_enabled = True
        db.flush()
    return person


def _as(org, person, *permissions: str):
    return make_current_user(org["tenant"].id, user_id=person.id, permissions=frozenset(permissions))


def _status_id(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


def _status_code(db, todo_id: int) -> str:
    db.expire_all()
    return db.scalar(select(TodoStatus.code).join(ProtocolTodo, ProtocolTodo.todo_status_id == TodoStatus.id).where(ProtocolTodo.id == todo_id))


def _link_count(db, assignment_id: int) -> int:
    return db.scalar(select(func.count()).select_from(submission_assignment_link_table).where(submission_assignment_link_table.c.assignment_id == assignment_id))


def _create_internal(db, org, people, *, title="Budget", due=None, mode="internal") -> SubmissionAssignment:
    payload = SubmissionAssignmentCreate(
        title=title, public_slug=title.lower(), source_type="manual", access_mode=mode, owner_access="manage",
        manual_elements=[SubmissionManualElementWrite(name=title, window_end=due, responsible_participant_ids=[p.public_id for p in people])],
    )
    read = assignment_routes.create_assignment(payload, db=db, user=org["admin"])
    return db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == read.id))


def _element_todo(db, assignment) -> ProtocolTodo:
    db.expire_all()
    return db.scalar(select(ProtocolTodo).where(ProtocolTodo.submission_assignment_id == assignment.id, ProtocolTodo.element_ref.is_not(None)))


# --- «Nur intern» -------------------------------------------------------------------------------


def test_internal_assignment_has_no_links_no_owner_access_and_a_todo_without_link(db, org):
    assignment = _create_internal(db, org, [org["lea"]], due=local_today() + timedelta(days=5))
    assert (assignment.access_mode, assignment.owner_access) == ("internal", "off")
    assert _link_count(db, assignment.id) == 0
    todo = _element_todo(db, assignment)
    assert todo is not None and todo.assigned_participant_id == org["lea"].id and todo.reference_link is None
    # Persönlicher Link: gibt es für interne Abgaben nicht
    assert submission_access_service.issue(db, assignment=assignment, element_ref="manual", participant_id=org["lea"].id) is None


def test_internal_needs_responsible_people_and_no_links(db, org):
    # Direkt über den Dienst (die Route rollt bei 400 die ganze Test-Transaktion zurück)
    nobody = SubmissionAssignmentCreate(
        title="Niemand", public_slug="niemand", source_type="manual", access_mode="internal",
        manual_elements=[SubmissionManualElementWrite(name="x")],
    )
    with pytest.raises(ValueError):
        SubmissionService().create_assignment(db, nobody, tenant_id=org["tenant"].id)
    events = SubmissionAssignmentCreate(title="Anlass", public_slug="anlass", source_type="events", tag_filter="x", access_mode="internal")
    with pytest.raises(ValueError):
        SubmissionService().create_assignment(db, events, tenant_id=org["tenant"].id)
    link = submission_link_service.default_links(db, org["tenant"].id)[0]
    payload = SubmissionAssignmentCreate(
        title="Mit Link", public_slug="mit-link", source_type="manual", access_mode="internal", link_ids=[link.public_id],
        manual_elements=[SubmissionManualElementWrite(name="x", responsible_participant_ids=[org["lea"].public_id])],
    )
    with pytest.raises(ValueError):
        SubmissionService().create_assignment(db, payload, tenant_id=org["tenant"].id)


def test_switching_to_internal_removes_links_and_back_gets_default_links(db, org):
    assignment = _create_internal(db, org, [org["lea"]], mode="link")
    assert assignment.access_mode == "link" and _link_count(db, assignment.id) == 1
    assert _element_todo(db, assignment).reference_link

    assignment_routes.patch_assignment(assignment.public_id, SubmissionAssignmentUpdate(access_mode="internal"), db=db, user=org["admin"])
    db.expire_all()
    assignment = db.get(SubmissionAssignment, assignment.id)
    assert (assignment.access_mode, assignment.owner_access) == ("internal", "off")
    assert _link_count(db, assignment.id) == 0
    assert _element_todo(db, assignment).reference_link is None
    # Die Links selbst bleiben
    assert submission_link_service.default_links(db, org["tenant"].id)

    assignment_routes.patch_assignment(assignment.public_id, SubmissionAssignmentUpdate(access_mode="link"), db=db, user=org["admin"])
    db.expire_all()
    assert db.get(SubmissionAssignment, assignment.id).access_mode == "link"
    assert _link_count(db, assignment.id) == 1
    assert _element_todo(db, assignment).reference_link


def _summary(db, org, assignment) -> SubmissionSummaryRead:
    return SubmissionSummaryRead.model_validate(assignment_routes.get_assignment_summary(assignment.public_id, db=db, user=org["admin"]))


def test_summary_warns_about_responsible_people_without_login(db, org):
    assignment = _create_internal(db, org, [org["lea"], org["mia"]])
    summary = _summary(db, org, assignment)
    assert (summary.cannot_submit, summary.cannot_submit_names) == (1, ["Mia Frei"])
    linked = _create_internal(db, org, [org["mia"]], title="Linkabgabe", mode="link")
    assert _summary(db, org, linked).cannot_submit == 0


def test_summary_next_closes_on(db, org):
    due = local_today() + timedelta(days=5)
    assignment = _create_internal(db, org, [org["lea"]], due=due)
    summary = _summary(db, org, assignment)
    assert summary.outstanding.open == 1 and summary.outstanding.next_closes_on == due


def test_preview_counts_events_people_sources_and_people_without_login(db, org):
    for day, person in ((10, org["lea"]), (20, org["mia"]), (30, None)):
        event = make_event(db, org["tenant"].id, title=f"Anlass {day}", event_date=local_today() + timedelta(days=day))
        event.tag = "Teamanlass"
        event.leadership_ids = [person.id] if person else []
    db.flush()
    request = SubmissionPreviewRequest(source_type="events", tag_filter="Teamanlass", responsible_participant_source="leadership_ids", access_mode="internal")
    preview = SubmissionPreviewRead.model_validate(assignment_routes.preview_assignment(request, db=db, user=org["admin"]))
    assert preview.element_count == 3 and [sample.label for sample in preview.samples] == ["Anlass 10", "Anlass 20", "Anlass 30"]
    assert {source.key: source.filled for source in preview.responsible_sources}["leadership_ids"] == 2
    assert (preview.people, preview.cannot_submit_names) == (2, ["Mia Frei"])
    # Fremde Person: gleiche Ablehnung wie unbekannt
    stranger = make_participant(db, org["other"].id, display_name="Fremd")
    with pytest.raises(HTTPException) as foreign:
        assignment_routes.preview_assignment(
            SubmissionPreviewRequest(source_type="manual", responsible_participant_ids=[stranger.public_id]), db=db, user=org["admin"],
        )
    assert foreign.value.status_code == 400


# --- «Als Abgabe einsammeln»: Standard intern, aus einer Sammelpendenz ----------------------------


def _standalone(db, org, people, *, task="Kursbestätigung", due=None) -> ProtocolTodo:
    todo = ProtocolTodo(
        tenant_id=org["tenant"].id, protocol_element_block_id=None, sort_index=0, task=task,
        todo_status_id=_status_id(db, "open"), due_date=due, tags=["Ausbildung"],
    )
    db.add(todo)
    db.flush()
    set_todo_assignees(db, todo, [person.id for person in people])
    return todo


def test_collect_defaults_to_internal_without_a_link(db, org):
    todo = _standalone(db, org, [org["lea"]], due=local_today() + timedelta(days=7))
    result = todo_routes.create_submission_from_todo(todo.public_id, db=db, user=org["admin"])
    assignment = db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == result.assignment_id))
    assert (assignment.access_mode, assignment.owner_access, result.element_url) == ("internal", "off", None)
    assert _link_count(db, assignment.id) == 0


def _collective(db, org, people, *, due=None) -> ProtocolTodo:
    todo = _standalone(db, org, people, due=due)
    todo_routes.convert_todo_to_collective(todo.public_id, TodoCollectiveCreate(), db=db, user=org["admin"])
    db.expire_all()
    return db.get(ProtocolTodo, todo.id)


def test_collect_collective_creates_one_field_per_person_and_keeps_done_people(db, org):
    due = local_today() + timedelta(days=14)
    parent = _collective(db, org, [org["lea"], org["nico"], org["mia"]], due=due)
    children = {child.assigned_participant_id: child for child in db.scalars(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id))}
    done = children[org["nico"].id]
    done.todo_status_id = _status_id(db, "done")
    db.flush()

    result = todo_routes.create_submission_from_todo(
        parent.public_id, TodoSubmissionCreate(max_files_per_element=2, allowed_file_types=["pdf"]), db=db, user=org["admin"],
    )
    assignment = db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == result.assignment_id))
    assert (assignment.access_mode, assignment.source_type, assignment.max_files_per_element) == ("internal", "manual", 2)
    elements = list(db.scalars(select(SubmissionManualElement).where(SubmissionManualElement.assignment_id == assignment.id).order_by(SubmissionManualElement.sort_index)))
    assert [element.name for element in elements] == ["Lea Huber", "Nico Bär", "Mia Frei"]
    assert all(element.window_end == due for element in elements)
    db.expire_all()
    linked = list(db.scalars(select(ProtocolTodo).where(ProtocolTodo.submission_assignment_id == assignment.id)))
    # Keine neuen Pendenzen: die Kinder sind die Pendenzen ihrer Felder, die Eltern-Pendenz bleibt
    assert sorted(todo.id for todo in linked) == sorted(child.id for child in children.values())
    assert all(todo.parent_id == parent.id and todo.task == "Kursbestätigung" for todo in linked)
    assert _status_code(db, done.id) == "done"
    states = {element.element_ref: element.status for element in SubmissionService().get_assignment_elements(db, db.get(SubmissionAssignment, assignment.id))}
    assert states[db.get(ProtocolTodo, done.id).element_ref] == "closed"
    assert sorted(states.values()) == ["closed", "open", "open"]

    # «Abgabe läuft» an der Sammelpendenz
    status = todo_routes.get_todo_submission(parent.public_id, db=db, user=org["admin"])
    assert status.collective is not None and (status.collective.total, status.collective.open, status.collective.closed) == (3, 2, 1)

    # Person hinzufügen: neues Abgabefeld für die neue Kind-Pendenz
    anna = _person(db, org["tenant"].id, "Anna Meier", login=True)
    todo_routes.add_collective_members(parent.public_id, TodoCollectiveMemberAdd(participant_ids=[anna.public_id]), db=db, user=org["admin"])
    db.expire_all()
    new_child = db.scalar(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id, ProtocolTodo.assigned_participant_id == anna.id))
    assert new_child.submission_assignment_id == assignment.id and new_child.element_ref
    assert db.scalar(select(func.count()).select_from(SubmissionManualElement).where(SubmissionManualElement.assignment_id == assignment.id)) == 4

    # Kinder lassen sich nicht einzeln einsammeln
    with pytest.raises(HTTPException) as child_only:
        todo_routes.create_submission_from_todo(new_child.public_id, db=db, user=org["admin"])
    assert child_only.value.status_code == 409


# --- Hochladen aus der Pendenz (B1) ---------------------------------------------------------------


def _client(db, user) -> TestClient:
    app = FastAPI()
    app.include_router(todo_routes.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


@pytest.fixture
def clean_scan(monkeypatch):
    from app.services import file_service as file_service_module

    async def scan(contents, **kwargs):
        return ["clean"] * len(contents)

    monkeypatch.setattr(file_service_module.scanner, "scan_many", scan)
    monkeypatch.setattr("app.core.rate_limit.enforce_rate_limit", lambda *args, **kwargs: None)


def _upload_via_todo(db, user, todo):
    return _client(db, user).post(f"/api/protocol-todos/{todo.public_id}/submission-upload", files=[("files", ("bericht.pdf", PDF, "application/pdf"))])


def test_responsible_person_uploads_in_the_todo_and_it_gets_done(db, org, clean_scan):
    assignment = _create_internal(db, org, [org["lea"]], due=local_today() + timedelta(days=5))
    todo = _element_todo(db, assignment)
    lea = _as(org, org["lea"], "todos.complete_own")
    status = todo_routes.get_todo_submission(todo.public_id, db=db, user=lea)
    assert (status.access_mode, status.upload_open, status.can_upload) == ("internal", True, True)

    response = _upload_via_todo(db, lea, todo)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["errors"] == [] and [file["original_name"] for file in body["status"]["files"]] == ["bericht.pdf"]
    assert _status_code(db, todo.id) == "done"


def test_upload_needs_responsibility_or_manage_and_an_open_field(db, org, clean_scan):
    assignment = _create_internal(db, org, [org["lea"]], due=local_today() + timedelta(days=5))
    todo = _element_todo(db, assignment)
    # Andere Person mit «eigene erledigen» (sieht die Pendenz über alle Pendenzen): 404 wie fremd
    nico = _as(org, org["nico"], "todos.complete_own", "todos.read_all", "meetings.read")
    assert _upload_via_todo(db, nico, todo).status_code == 404
    # Ohne «eigene erledigen»: 403
    assert _upload_via_todo(db, _as(org, org["lea"], "meetings.read"), todo).status_code == 403
    # Fremder Mandant: 404
    assert _upload_via_todo(db, org["other_admin"], todo).status_code == 404
    # Ohne gebuchtes Modul: 403
    no_module = make_current_user(org["tenant"].id, user_id=org["lea"].id, features=frozenset(), permissions=frozenset({"todos.complete_own"}))
    assert _upload_via_todo(db, no_module, todo).status_code == 403

    # Geschlossenes Feld: 409
    SubmissionService().close_element(db, assignment, todo.element_ref)
    assert _upload_via_todo(db, _as(org, org["lea"], "todos.complete_own"), todo).status_code == 409
    SubmissionService().reopen_element(db, assignment, todo.element_ref)

    # Stellvertretend: wer Abgaben verwalten darf
    response = _upload_via_todo(db, org["admin"], todo)
    assert response.status_code == 200, response.text
    assert _status_code(db, todo.id) == "done"


# --- Sammelpendenz aus einer Termin-Abgabe ----------------------------------------------------------


def test_event_submission_groups_its_todos_under_a_collective_parent(db, org):
    events = []
    for day, person in ((3, org["lea"]), (10, org["nico"])):
        event = make_event(db, org["tenant"].id, title=f"Anlass {day}", event_date=local_today() + timedelta(days=day))
        event.tag = "Bericht"
        event.leadership_ids = [person.id]
        events.append(event)
    db.flush()
    payload = SubmissionAssignmentCreate(
        title="Anlassberichte", public_slug="anlassberichte", source_type="events", tag_filter="Bericht",
        offset_days_before=0, offset_days_after=14, responsible_participant_source="leadership_ids", access_mode="internal",
    )
    read = assignment_routes.create_assignment(payload, db=db, user=org["admin"])
    assignment = db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == read.id))
    db.expire_all()
    todos = list(db.scalars(select(ProtocolTodo).where(ProtocolTodo.submission_assignment_id == assignment.id)))
    [parent] = [todo for todo in todos if todo.element_ref is None]
    children = [todo for todo in todos if todo.element_ref is not None]
    assert parent.completion_mode == "individual" and parent.task == "Anlassberichte" and parent.assigned_participant_id is None
    assert len(children) == 2 and all(child.parent_id == parent.id for child in children)

    # Aufgabe/Fälligkeit nur in der Abgabe, Löschen und «Offene abbrechen» abgelehnt
    with pytest.raises(HTTPException) as locked:
        todo_routes.patch_todo(parent.public_id, ProtocolTodoUpdate(task="Anders"), db=db, user=org["admin"])
    assert locked.value.status_code == 409 and locked.value.detail["code"] == "todo_collective_submission_parent"
    for call in (todo_routes.delete_todo, todo_routes.close_collective):
        with pytest.raises(HTTPException) as refused:
            call(parent.public_id, db=db, user=org["admin"])
        assert refused.value.status_code == 409

    # Eingereicht: das Kind erledigt sich, die Eltern-Pendenz folgt (in Arbeit)
    first = next(child for child in children if child.assigned_participant_id == org["lea"].id)
    _upload_event(db, org, assignment, events[0])
    SubmissionService().sync_submission_todos(db, db.get(SubmissionAssignment, assignment.id))
    assert _status_code(db, first.id) == "done"
    assert _status_code(db, parent.id) == "in_progress"

    # Quelle weg (keine Verantwortlichen): offene Kinder fallen weg, die Eltern-Pendenz ohne Kinder auch
    assignment_routes.patch_assignment(
        assignment.public_id, SubmissionAssignmentUpdate(access_mode="link", responsible_participant_source=None), db=db, user=org["admin"],
    )
    db.expire_all()
    rest = list(db.scalars(select(ProtocolTodo).where(ProtocolTodo.submission_assignment_id == assignment.id, ProtocolTodo.element_ref.is_not(None))))
    # Die erledigte bleibt als Verlauf in der Sammelpendenz, die offene fällt weg
    assert [todo.id for todo in rest] == [first.id] and db.get(ProtocolTodo, first.id).parent_id == parent.id
    assert _status_code(db, parent.id) == "done"


def _upload_event(db, org, assignment, event: Event):
    from datetime import UTC, datetime

    from app.models import StoredFile, SubmissionUpload, SubmissionUploadFile

    upload = SubmissionUpload(assignment_id=assignment.id, event_id=event.id, status="submitted", submitted_at=datetime.now(UTC))
    db.add(upload)
    db.flush()
    stored = StoredFile(tenant_id=org["tenant"].id, original_name="bericht.pdf", mime_type="application/pdf", storage_path=f"tenant-{org['tenant'].id}/b.pdf", scan_status="clean")
    db.add(stored)
    db.flush()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=stored.id, sort_index=0))
    db.flush()


# --- Pendenzen-Nachtrag: eigene Notizen nur bei Einzel-/Kind-Pendenz -------------------------------


def test_own_notes_only_on_single_or_child_todos(db, org):
    shared = _standalone(db, org, [org["lea"], org["nico"]], task="Gemeinsam")
    single = _standalone(db, org, [org["lea"]], task="Allein")
    lea = _as(org, org["lea"], "todos.complete_own", "meetings.read")
    with pytest.raises(HTTPException) as denied:
        todo_routes.put_todo_details(shared.public_id, TodoDetailsUpdate(notes="meins"), db=db, user=lea)
    assert denied.value.status_code == 403
    assert todo_routes.put_todo_details(single.public_id, TodoDetailsUpdate(notes="meins"), db=db, user=lea).notes == "meins"
    # Kind einer Sammelpendenz: eigene Notizen erlaubt
    parent = _collective(db, org, [org["lea"], org["nico"]])
    child = db.scalar(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id, ProtocolTodo.assigned_participant_id == org["lea"].id))
    assert todo_routes.put_todo_details(child.public_id, TodoDetailsUpdate(notes="Kind"), db=db, user=lea).notes == "Kind"
    # Mit Bearbeitungsrecht weiterhin alles
    assert todo_routes.put_todo_details(shared.public_id, TodoDetailsUpdate(notes="alle"), db=db, user=org["admin"]).notes == "alle"
