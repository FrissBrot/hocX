"""1.12.2, Berechtigungs-Konsistenz Klasse A: Daten in der minimal nötigen Form für Leser.

Wer etwas sehen darf, bekommt die dafür nötigen Daten vom Server - ohne Kontaktdaten:
- A-1: GET /protocols/{id}/attendance-roster - Anwesenheitsliste (Namen) für Leser des Protokolls
  ohne participants.manage; Entwürfe nur mit meetings.read_drafts, fremde Mandanten 404.
- A-5: GET /events/people - Namen der in Terminen eingetragenen Personen (meetings.read).
- A-6: Abgabe-Elemente liefern die Namen der Verantwortlichen mit.
- A-10: Abgaben liefern Listen- bzw. Zyklusnamen mit.
- A-9: Widget «Meine Pendenzen» sagt ohne meetings.read, dass das Recht fehlt.
"""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException

from app.api.routes import events as event_routes
from app.api.routes import participants as participant_routes
from app.api.routes import submission_assignments as submission_routes
from app.models import Event, SubmissionAssignment
from app.schemas.submission import SubmissionAssignmentCreate, SubmissionLinkCreate, SubmissionManualElementWrite
from app.services import dashboard_service
from app.services.submission_link_service import SubmissionLinkService
from tests.factories import (
    make_current_user,
    make_cycle_config,
    make_list_definition,
    make_participant,
    make_protocol,
    make_template,
    make_template_participant,
    make_tenant,
)

READ_ONLY = frozenset({"meetings.read"})
CONTACT_FIELDS = {"email", "login_enabled", "roles", "pending_email", "joined_at", "left_at", "tenant_id"}


def _person(db, tenant_id: int, name: str, *, email: str | None = None, left_at: date | None = None):
    person = make_participant(db, tenant_id, name)
    person.first_name, person.last_name = name.split(" ", 1) if " " in name else (name, None)
    person.email = email
    person.left_at = left_at
    db.flush()
    return person


@pytest.fixture
def roster_org(db):
    tenant = make_tenant(db, "Roster-Verein")
    other = make_tenant(db, "Roster-Fremd")
    template = make_template(db, tenant.id)
    anna = _person(db, tenant.id, "Anna Muster", email="anna@example.org")
    ben = _person(db, tenant.id, "Ben Beispiel", email="ben@example.org")
    # Vor dem Sitzungsdatum ausgetreten: gehört nicht zur Anwesenheit dieser Sitzung
    gone = _person(db, tenant.id, "Gina Gegangen", left_at=date(2025, 12, 1))
    stranger = _person(db, tenant.id, "Sara Separat")  # nicht in der Vorlage
    make_template_participant(db, template.id, anna.id)
    make_template_participant(db, template.id, ben.id, exclude_from_attendance=True)
    make_template_participant(db, template.id, gone.id)
    final = make_protocol(db, tenant.id, template.id, protocol_number="P-1", status="abgeschlossen", protocol_date=date(2026, 1, 10))
    draft = make_protocol(db, tenant.id, template.id, protocol_number="P-2", status="durchgeführt", protocol_date=date(2026, 1, 10))
    return {"tenant": tenant, "other": other, "final": final, "draft": draft, "anna": anna, "ben": ben, "gone": gone, "stranger": stranger}


def test_roster_lists_template_names_for_plain_reader(db, roster_org):
    reader = make_current_user(roster_org["tenant"].id, permissions=READ_ONLY)

    rows = participant_routes.list_protocol_attendance_roster(roster_org["final"].public_id, db=db, user=reader)

    assert [row.display_name for row in rows] == ["Anna Muster", "Ben Beispiel"]
    assert {row.id for row in rows} == {roster_org["anna"].public_id, roster_org["ben"].public_id}
    assert [row.exclude_from_attendance for row in rows] == [False, True]
    dumped = rows[0].model_dump()
    # Nur Namen - keine E-Mail, kein Login, keine Mitgliedschaftsdaten
    assert not CONTACT_FIELDS & set(dumped)
    assert "anna@example.org" not in str([row.model_dump() for row in rows])


def test_roster_of_draft_needs_read_drafts(db, roster_org):
    reader = make_current_user(roster_org["tenant"].id, permissions=READ_ONLY)
    with pytest.raises(HTTPException) as exc:
        participant_routes.list_protocol_attendance_roster(roster_org["draft"].public_id, db=db, user=reader)
    assert exc.value.status_code == 404

    # Kassier (meetings.read_drafts, ohne participants.*) sieht die Anwesenheit des offenen Protokolls
    kassier = make_current_user(roster_org["tenant"].id, role="kassier")
    assert "participants.manage" not in kassier.permissions
    rows = participant_routes.list_protocol_attendance_roster(roster_org["draft"].public_id, db=db, user=kassier)
    assert [row.display_name for row in rows] == ["Anna Muster", "Ben Beispiel"]


def test_roster_is_tenant_scoped_and_needs_meetings_read(db, roster_org):
    foreign = make_current_user(roster_org["other"].id, role="admin")
    with pytest.raises(HTTPException) as exc:
        participant_routes.list_protocol_attendance_roster(roster_org["final"].public_id, db=db, user=foreign)
    assert exc.value.status_code == 404

    nobody = make_current_user(roster_org["tenant"].id, permissions=frozenset({"settings.manage"}))
    with pytest.raises(HTTPException) as exc:
        participant_routes.list_protocol_attendance_roster(roster_org["final"].public_id, db=db, user=nobody)
    assert exc.value.status_code == 403


def test_event_people_returns_names_of_entered_people_only(db):
    tenant = make_tenant(db, "Termin-Verein")
    other = make_tenant(db, "Termin-Fremd")
    anna = _person(db, tenant.id, "Anna Muster", email="anna@example.org")
    ben = _person(db, tenant.id, "Ben Beispiel")
    _person(db, tenant.id, "Nina Nirgends")  # in keinem Termin
    foreign = _person(db, other.id, "Fremde Person")
    db.add(Event(tenant_id=tenant.id, title="Höck", event_date=date(2026, 2, 1), event_category_id=1,
                 organizer_ids=[anna.id], participant_ids=[anna.id, ben.id], spezial2_ids=[foreign.id]))
    db.add(Event(tenant_id=other.id, title="Fremd", event_date=date(2026, 2, 1), event_category_id=1, organizer_ids=[foreign.id]))
    db.flush()

    reader = make_current_user(tenant.id, permissions=READ_ONLY)
    rows = event_routes.list_event_people(db=db, user=reader)

    # Fremde Person-ID im eigenen Termin (Altlast) verrät keinen fremden Namen
    assert [row.display_name for row in rows] == ["Anna Muster", "Ben Beispiel"]
    assert not CONTACT_FIELDS & set(rows[0].model_dump())

    foreign_reader = make_current_user(other.id, permissions=READ_ONLY)
    assert [row.display_name for row in event_routes.list_event_people(db=db, user=foreign_reader)] == ["Fremde Person"]

    with pytest.raises(HTTPException) as exc:
        event_routes.list_event_people(db=db, user=make_current_user(tenant.id, permissions=frozenset({"settings.manage"})))
    assert exc.value.status_code == 403


@pytest.fixture
def submission_org(db):
    tenant = make_tenant(db, "Abgabe-Verein")
    anna = _person(db, tenant.id, "Anna Muster", email="anna@example.org")
    ben = _person(db, tenant.id, "Ben Beispiel")
    link = SubmissionLinkService().create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    admin = make_current_user(tenant.id, role="admin")
    return {"tenant": tenant, "anna": anna, "ben": ben, "link": link, "admin": admin}


def test_submission_elements_carry_responsible_names(db, submission_org):
    payload = SubmissionAssignmentCreate(
        title="Lager", public_slug="lager-namen", source_type="manual", link_ids=[submission_org["link"].id],
        manual_elements=[SubmissionManualElementWrite(name="Packliste", responsible_participant_ids=[submission_org["ben"].public_id, submission_org["anna"].public_id])],
    )
    read = submission_routes.create_assignment(payload, db=db, user=submission_org["admin"])

    # Kassier-Rolle mit submissions.read, aber ohne participants.read (die Standardrolle hat es seit 2030
    # über «Kontaktdaten ansehen»)
    from app.core.permissions import SYSTEM_ROLE_PERMISSIONS

    without = frozenset(key.value for key in SYSTEM_ROLE_PERMISSIONS["kassier"]) - {"participants.read", "participants.contact_details"}
    kassier = make_current_user(submission_org["tenant"].id, permissions=without, max_classification=2)
    assert "participants.read" not in kassier.permissions
    elements = submission_routes.list_elements(read.id, db=db, user=kassier)

    assert elements[0].responsible_participant_ids == [submission_org["ben"].public_id, submission_org["anna"].public_id]
    assert elements[0].responsible_participant_names == ["Ben Beispiel", "Anna Muster"]
    assert "anna@example.org" not in elements[0].model_dump_json()


def test_submission_assignments_carry_list_and_cycle_names(db, submission_org):
    tenant = submission_org["tenant"]
    definition = make_list_definition(db, tenant.id, name="Leiterliste")
    cycle = make_cycle_config(db, tenant.id, name="Pfadijahr")
    db.add(SubmissionAssignment(tenant_id=tenant.id, title="Aus Liste", public_slug="aus-liste", source_type="list", list_definition_id=definition.id))
    db.add(SubmissionAssignment(tenant_id=tenant.id, title="Aus Terminen", public_slug="aus-terminen", source_type="events", tag_filter="Höck",
                                cycle_config_id=cycle.id, cycle_offsets=[0]))
    db.flush()

    kassier = make_current_user(tenant.id, role="kassier")
    assert "meetings.edit" not in kassier.permissions
    by_title = {item.title: item for item in submission_routes.list_assignments(db=db, user=kassier)}

    assert by_title["Aus Liste"].list_name == "Leiterliste"
    assert by_title["Aus Liste"].cycle_config_name is None
    assert by_title["Aus Terminen"].cycle_config_name == "Pfadijahr"
    assert by_title["Aus Terminen"].list_name is None


def test_todos_widget_says_permission_is_missing(db):
    tenant = make_tenant(db, "Widget-Verein")
    without_read = make_current_user(tenant.id, permissions=frozenset({"todos.complete_own", "finances.read"}))
    data = dashboard_service._todos(db, without_read)
    assert data["restricted"] is True and data["items"] == []

    reader = make_current_user(tenant.id, permissions=READ_ONLY)
    data = dashboard_service._todos(db, reader)
    assert not data.get("restricted")
    # Ohne «Entwürfe ansehen» erscheinen Pendenzen aus Protokollen erst nach dem Abschluss
    assert data["drafts_hidden"] is True
    assert dashboard_service._todos(db, make_current_user(tenant.id, role="writer"))["drafts_hidden"] is False


# ── Zusatzfund: Protokoll-PDF einer anderen Sicht in der Ablage ───────────────────────────────

@pytest.fixture
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))


def _full_export_document(db):
    from app.services import document_service
    from tests.test_protocol_pdf_view_leak import _setup

    protocol, reader, full = _setup(db)
    result = document_service.record_protocol_export(
        db, tenant_id=protocol.tenant_id, protocol_id=protocol.id, export_kind="protocol", display_name="Sitzung",
        stored_file=full, fingerprint="voll", label="v1.0",
    )
    db.flush()
    return protocol, reader, full, result


@pytest.mark.usefixtures("_isolated_storage")
def test_export_of_other_view_is_marked_restricted_not_failed(db):
    from app.api.routes import managed_documents as managed_routes

    protocol, reader, full, result = _full_export_document(db)
    # Rolle wie «nur Sitzungen ansehen» + Ablage + Abgaben (ohne Bussen/Kasse)
    viewer = make_current_user(protocol.tenant_id, user_id=reader.user_id,
                               permissions=frozenset({"meetings.read", "meetings.read_drafts", "files.read", "submissions.read", "submissions.review"}))
    for user in (reader, viewer):
        detail = managed_routes.get_document(result.document.public_id, db=db, user=user)
        assert detail.versions == []
        assert detail.view_restricted is True
        # Status der Verarbeitung, nicht «fehlgeschlagen» nur weil die Version verborgen ist
        assert detail.status != "failed"
        assert detail.can_reprocess is False

    admin = make_current_user(protocol.tenant_id, role="admin", user_id=reader.user_id + 100000)
    assert managed_routes.get_document(result.document.public_id, db=db, user=admin).view_restricted is False


@pytest.mark.usefixtures("_isolated_storage")
def test_files_list_marks_export_of_other_view_without_urls(db):
    from types import SimpleNamespace

    from app.services import document_read_service

    protocol, reader, full, result = _full_export_document(db)
    summaries = document_read_service.summaries_for_files(db, protocol.tenant_id, [full.id])
    summary = summaries[full.id]
    summary.pdf_url = summary.preview_url = summary.pdf_download_url = "/api/documents/x"
    item = SimpleNamespace(id=full.public_id, document=summary)

    document_read_service.mark_restricted_exports(db, reader, [item])
    assert summary.view_restricted is True
    assert summary.pdf_url is None and summary.preview_url is None and summary.pdf_download_url is None

    admin_summary = document_read_service.summaries_for_files(db, protocol.tenant_id, [full.id])[full.id]
    admin = make_current_user(protocol.tenant_id, role="admin", user_id=reader.user_id + 100000)
    document_read_service.mark_restricted_exports(db, admin, [SimpleNamespace(id=full.public_id, document=admin_summary)])
    assert admin_summary.view_restricted is False

    # Fremder Mandant: nichts wird nachgeschlagen oder markiert
    foreign = make_current_user(make_tenant(db, "Fremd-Ablage").id, role="reader")
    other_summary = document_read_service.summaries_for_files(db, protocol.tenant_id, [full.id])[full.id]
    document_read_service.mark_restricted_exports(db, foreign, [SimpleNamespace(id=full.public_id, document=other_summary)])
    assert other_summary.view_restricted is False
