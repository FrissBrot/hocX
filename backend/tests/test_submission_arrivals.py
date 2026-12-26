"""Meldung bei neuen Abgaben (1.19, Roadmap D4, Entscheide R12-R14).

Je Abgabe aus/sofort/täglich 18:00; nur saubere, nicht zurückgezogene Dateien nach dem Einschalten,
jede genau einmal; Empfänger Prüfer -> Verwaltung -> bestimmte Personen, immer nur mit Leserecht
(Prüfer-Reichweite); Mail nur Titel und Zahl; beim Versand neu geprüft.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import submission_assignments as routes
from app.core.permissions import P
from app.core.security import build_current_user
from app.core.swiss_date import SWISS_TZ
from app.models import InboxItem, Notification, StoredFile, SubmissionAssignment, SubmissionUpload, SubmissionUploadFile
from app.notifications import dispatch, email_transport
from app.notifications import submissions as arrivals
from app.schemas.role import RoleCreate
from app.schemas.submission import SubmissionAssignmentCreate, SubmissionAssignmentUpdate
from app.services import role_service
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import GRANDFATHERED_FEATURES, make_app_user, make_tenant

FEATURES = GRANDFATHERED_FEATURES + ("abgabebox",)


@pytest.fixture
def sent():
    mails: list = []
    email_transport.override_transport(lambda config, email: mails.append(email))
    yield mails
    email_transport.override_transport(None)


def _enable_email(db):
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.email_link_base_url = "https://app.example.com"
    db.flush()


def _assignment(db, tenant_id: int, title: str, mode: str = "instant", cursor: datetime | None = None) -> SubmissionAssignment:
    assignment = SubmissionAssignment(
        tenant_id=tenant_id, title=title, public_slug=f"a-{uuid.uuid4().hex[:8]}", source_type="manual",
        notify_mode=mode, notify_cursor_at=cursor or datetime.now(UTC) - timedelta(hours=1),
    )
    db.add(assignment)
    db.flush()
    return assignment


def _file(db, assignment: SubmissionAssignment, name: str = "anmeldung.pdf", *, scan: str = "clean", withdrawn: bool = False) -> SubmissionUploadFile:
    upload = SubmissionUpload(assignment_id=assignment.id, status="submitted")
    db.add(upload)
    db.flush()
    stored = StoredFile(
        tenant_id=assignment.tenant_id, original_name=name, mime_type="application/pdf",
        storage_path=f"abgabebox/{uuid.uuid4().hex}.pdf", scan_status=scan,
    )
    db.add(stored)
    db.flush()
    row = SubmissionUploadFile(upload_id=upload.id, stored_file_id=stored.id, sort_index=0, withdrawn_at=datetime.now(UTC) if withdrawn else None)
    db.add(row)
    db.flush()
    return row


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Pfadi Eingang", features=FEATURES)
    other = make_tenant(db, "Fremde Org", features=FEATURES)
    admin = make_app_user(db, "admin@eingang.example", tenant_id=tenant.id, role_code="admin", first_name="Ada")
    admin_user = build_current_user(db, admin)
    reviewer = make_app_user(db, "pruefer@eingang.example", tenant_id=tenant.id, role_code="reader", first_name="Paul")
    role = role_service.create_role(db, admin_user, RoleCreate(name="Prüfer", permissions=["submissions.review"], scopes={"submissions.review": "assigned"}))
    db.flush()
    role_service.set_user_roles(db, None, reviewer, [role])
    reader = make_app_user(db, "leser@eingang.example", tenant_id=tenant.id, role_code="reader", first_name="Lea")
    stranger = make_app_user(db, "fremd@fremd.example", tenant_id=other.id, role_code="admin")
    db.flush()
    return dict(tenant=tenant, other=other, admin=admin, admin_user=admin_user, reviewer=reviewer, reader=reader, stranger=stranger)


def _rows(db, assignment):
    return db.scalars(select(Notification).where(Notification.kind == "submission.received", Notification.subject_id == assignment.id)).all()


def test_without_reviewers_managers_get_one_notification_per_file_once(db, org):
    assignment = _assignment(db, org["tenant"].id, "Lageranmeldung")
    _file(db, assignment)
    _file(db, assignment)
    first = arrivals.scan_arrivals(db)
    assert first["files"] == 2
    rows = _rows(db, assignment)
    assert [row.recipient_id for row in rows] == [org["admin"].id]  # «Abgaben verwalten», nicht Leser/Prüfer
    assert rows[0].payload == {"files": 2}
    # Zweiter Lauf: nichts Neues, nichts doppelt
    assert arrivals.scan_arrivals(db)["files"] == 0
    assert len(_rows(db, assignment)) == 1


def test_only_clean_not_withdrawn_files_after_switching_on(db, org):
    cursor = datetime.now(UTC) - timedelta(hours=1)
    assignment = _assignment(db, org["tenant"].id, "Fotos", cursor=cursor)
    old = _file(db, assignment, "alt.pdf")
    old.created_at = cursor - timedelta(days=1)
    pending = _file(db, assignment, "scan.pdf", scan="pending")
    infected = _file(db, assignment, "virus.pdf", scan="infected")
    withdrawn = _file(db, assignment, "zurueck.pdf", withdrawn=True)
    db.flush()
    assert arrivals.scan_arrivals(db)["files"] == 0
    assert _rows(db, assignment) == []
    db.refresh(old), db.refresh(pending), db.refresh(infected), db.refresh(withdrawn)
    assert old.arrival_notified_at and infected.arrival_notified_at and withdrawn.arrival_notified_at
    assert pending.arrival_notified_at is None
    # Scan fertig -> jetzt gemeldet
    db.get(StoredFile, pending.stored_file_id).scan_status = "clean"
    db.flush()
    assert arrivals.scan_arrivals(db)["files"] == 1


def test_off_and_unbooked_assignments_are_ignored(db, org):
    off = _assignment(db, org["tenant"].id, "Aus", mode="off")
    _file(db, off)
    unbooked_tenant = make_tenant(db, "Ohne Abgabebox")
    make_app_user(db, "a@ohne.example", tenant_id=unbooked_tenant.id, role_code="admin")
    unbooked = _assignment(db, unbooked_tenant.id, "Ohne")
    _file(db, unbooked)
    arrivals.scan_arrivals(db)
    assert _rows(db, off) == [] and _rows(db, unbooked) == []


def test_reviewers_replace_managers_and_daily_waits_for_18(db, org):
    assignment = _assignment(db, org["tenant"].id, "Berichte", mode="daily")
    routes.patch_assignment(assignment.public_id, SubmissionAssignmentUpdate(reviewer_ids=[org["reviewer"].public_id]), db=db, user=org["admin_user"])
    _file(db, assignment)
    now = datetime(2027, 7, 5, 8, 0, tzinfo=UTC)  # 10:00 Sommerzeit
    arrivals.scan_arrivals(db, now=now)
    rows = _rows(db, assignment)
    assert [row.recipient_id for row in rows] == [org["reviewer"].id]
    local = rows[0].deliver_after.astimezone(SWISS_TZ)
    assert (local.date().isoformat(), local.hour, local.minute) == ("2027-07-05", 18, 0)


def test_chosen_recipients_need_read_access(db, org):
    tenant_id = org["tenant"].id
    # Admin (Reichweite alle) ist wählbar; Prüfer nur für die eigene Abgabe; fremdes Konto nie
    assert arrivals.resolve_notify_recipients(db, tenant_id, [org["admin"].public_id]) == [org["admin"].id]
    assert arrivals.resolve_notify_recipients(db, tenant_id, [org["reviewer"].public_id], reviewer_ids={org["reviewer"].id}) == [org["reviewer"].id]
    for person in (org["stranger"], org["reviewer"]):
        with pytest.raises(ValueError):
            arrivals.resolve_notify_recipients(db, tenant_id, [person.public_id])
    with pytest.raises(ValueError):
        arrivals.resolve_notify_recipients(db, tenant_id, [uuid.uuid4()])
    assignment = _assignment(db, tenant_id, "Gewählt")
    routes.patch_assignment(assignment.public_id, SubmissionAssignmentUpdate(notify_recipients=[org["admin"].public_id]), db=db, user=org["admin_user"])
    db.refresh(assignment)
    assert assignment.notify_recipient_ids == [org["admin"].id]
    _file(db, assignment)
    arrivals.scan_arrivals(db)
    assert [row.recipient_id for row in _rows(db, assignment)] == [org["admin"].id]


def test_create_defaults_to_daily_and_sets_cursor(db, org):
    payload = SubmissionAssignmentCreate(title="Neu", public_slug=f"neu-{uuid.uuid4().hex[:6]}", source_type="manual", link_ids=[])
    created = routes.create_assignment(payload, db=db, user=org["admin_user"])
    assert created.notify_mode == "daily" and created.notify_recipients == []
    row = db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == created.id))
    assert row.notify_cursor_at is not None
    # Ausschalten und wieder ein: Cursor neu (ältere Eingänge nie nachträglich)
    routes.patch_assignment(created.id, SubmissionAssignmentUpdate(notify_mode="off"), db=db, user=org["admin_user"])
    before = row.notify_cursor_at
    routes.patch_assignment(created.id, SubmissionAssignmentUpdate(notify_mode="instant"), db=db, user=org["admin_user"])
    db.refresh(row)
    assert row.notify_mode == "instant" and row.notify_cursor_at > before


def test_mail_names_only_title_and_count(db, org, sent):
    _enable_email(db)
    assignment = _assignment(db, org["tenant"].id, "Lageranmeldung")
    _file(db, assignment, "Anna_Muster_Gesundheit.pdf")
    arrivals.scan_arrivals(db)
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    dispatch.run(db)
    assert len(sent) == 1 and sent[0].to == "admin@eingang.example"
    body = sent[0].subject + sent[0].text + sent[0].html
    assert "Lageranmeldung" in body and "Anna_Muster" not in body and "Gesundheit" not in body
    assert "/submission-assignments" in sent[0].text


def test_daily_mail_sums_runs_of_the_day(db, org, sent):
    _enable_email(db)
    assignment = _assignment(db, org["tenant"].id, "Fotos", mode="daily")
    _file(db, assignment)
    arrivals.scan_arrivals(db)
    _file(db, assignment)
    _file(db, assignment)
    arrivals.scan_arrivals(db)
    assert len(_rows(db, assignment)) == 2
    dispatch.run(db)
    assert sent == []  # wartet auf 18:00
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    dispatch.run(db)
    assert len(sent) == 1 and "3" in sent[0].subject


def test_send_time_recheck_drops_switched_off_or_unreadable(db, org, sent):
    _enable_email(db)
    assignment = _assignment(db, org["tenant"].id, "Später aus")
    _file(db, assignment)
    arrivals.scan_arrivals(db)
    assignment.notify_mode = "off"
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    dispatch.run(db)
    assert sent == []
    assert {row.skip_reason for row in _rows(db, assignment)} == {"obsolete"}


def test_inbox_entry_without_file_names(db, org):
    assignment = _assignment(db, org["tenant"].id, "Lageranmeldung")
    _file(db, assignment, "geheim-name.pdf")
    arrivals.scan_arrivals(db)
    item = db.scalar(select(InboxItem).where(InboxItem.user_id == org["admin"].id, InboxItem.kind == "submission.received"))
    assert item is not None and item.title == "Lageranmeldung" and "geheim" not in str(item.params)


def test_connector_counts_new_files(db, org):
    assignment = _assignment(db, org["tenant"].id, "Zählen")
    _file(db, assignment)
    _file(db, assignment, scan="pending")
    _file(db, assignment, withdrawn=True)
    _file(db, assignment).delete_comment = "gelöscht"
    db.flush()
    counts = arrivals.new_file_counts(db, [assignment.id], since=datetime.now(UTC) - timedelta(hours=24))
    assert counts == {assignment.id: 1}
