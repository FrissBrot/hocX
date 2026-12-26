"""Einladung und Protokoll versenden (1.19, Roadmap D3; Entscheide R9-R11, SECURITY-RULES 4.4 Ausnahme 1.19).

Empfänger nur serverseitig (Einladungskreis bzw. Leser des Protokolls), Abwahlen, Test an mich mit
Limit, eine Mail je Empfänger und Versand, Kalenderdatei, Traktanden nur bis «intern», PDF-Anhang nur
abgeschlossen bis «intern» und auditiert ohne Inhalt, vertraulich nur neutral, Rechte, Wiederholung.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import meeting_dispatch as routes
from app.core.security import build_current_user
from app.models import Event, EventAttendance, MeetingDispatchRecipient, Notification
from app.notifications import dispatch, email_transport
from app.services import meeting_dispatch_service as service
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import make_app_user, make_event, make_protocol, make_template, make_tenant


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


def _deliver(db):
    db.flush()
    db.execute(Notification.__table__.update().where(Notification.status == "pending").values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    return dispatch.run(db)


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Pfadi Versand")
    other = make_tenant(db, "Fremde Org")
    admin = make_app_user(db, "admin@versand.example", tenant_id=tenant.id, role_code="admin", first_name="Ada", last_name="Admin")
    writer = make_app_user(db, "writer@versand.example", tenant_id=tenant.id, role_code="writer", first_name="Wim", last_name="Writer")
    reader = make_app_user(db, "reader@versand.example", tenant_id=tenant.id, role_code="reader", first_name="Rea", last_name="Reader")
    stranger = make_app_user(db, "fremd@fremd.example", tenant_id=other.id, role_code="admin")
    event = make_event(db, tenant.id, title="Höck Leitungsteam", event_date=date(2027, 3, 19))
    event.start_time, event.location, event.attendance_enabled = time(19, 30), "Pfarreiheim", True
    for person in (writer, reader):
        db.add(EventAttendance(tenant_id=tenant.id, event_id=event.id, participant_id=person.id, participant_name_snapshot=person.display_name))
    db.flush()
    return dict(tenant=tenant, admin=admin, writer=writer, reader=reader, stranger=stranger, event=event)


def _user(db, person):
    return build_current_user(db, person, mfa_verified=True)


def test_invitation_goes_to_invited_minus_excluded_one_mail_each(db, org, sent):
    _enable_email(db)
    admin = _user(db, org["admin"])
    preview = service.preview_invitation(db, org["event"])
    assert {candidate.participant.id for candidate in preview.candidates} == {org["writer"].id, org["reader"].id}
    result = service.send(db, admin, event=org["event"], subject="Einladung Höck", body="Bitte <b>pünktlich</b>.\nDanke",
                          options={"ics": True}, excluded={org["writer"].public_id})
    assert result.recipient_count == 1
    _deliver(db)
    assert [mail.to for mail in sent] == ["reader@versand.example"]
    mail = sent[0]
    assert mail.subject == "Einladung Höck"
    assert "&lt;b&gt;pünktlich&lt;/b&gt;" in mail.html and "<b>pünktlich" not in mail.html
    assert [a.content_type for a in mail.attachments] == ["text/calendar"] and b"BEGIN:VCALENDAR" in mail.attachments[0].content
    assert "Pfarreiheim" in mail.text
    rows = db.scalars(select(MeetingDispatchRecipient).where(MeetingDispatchRecipient.dispatch_id == result.id)).all()
    assert {row.participant_id for row in rows} == {org["reader"].id}
    assert service.summary(db, result)["sent"] == 1


def test_two_dispatches_never_merge(db, org, sent):
    _enable_email(db)
    admin = _user(db, org["admin"])
    for subject in ("Erste", "Zweite"):
        service.send(db, admin, event=org["event"], subject=subject, body="", options={}, excluded={org["writer"].public_id})
    _deliver(db)
    assert sorted(mail.subject for mail in sent) == ["Erste", "Zweite"]


def test_client_cannot_add_recipients_and_foreign_ids_are_ignored(db, org, sent):
    _enable_email(db)
    admin = _user(db, org["admin"])
    # Eine fremde ID in den Abwahlen ändert nichts; Adressen kann der Client gar nicht schicken
    result = service.send(db, admin, event=org["event"], subject="Höck", body="", options={}, excluded={org["stranger"].public_id})
    assert result.recipient_count == 2
    _deliver(db)
    assert "fremd@fremd.example" not in [mail.to for mail in sent]


def test_protocol_recipients_are_only_readers(db, org):
    template = make_template(db, org["tenant"].id)
    draft = make_protocol(db, org["tenant"].id, template.id, protocol_number="P-7", status="durchgeführt")
    candidates = {candidate.participant.id for candidate in service.preview_protocol(db, draft).candidates}
    # Entwurf: nur mit «Entwürfe lesen» (Schreiber/Admin), nie der Leser
    assert org["reader"].id not in candidates and org["writer"].id in candidates and org["admin"].id in candidates
    assert org["stranger"].id not in candidates
    draft.status = "abgeschlossen"
    db.flush()
    final = {candidate.participant.id for candidate in service.preview_protocol(db, draft).candidates}
    assert org["reader"].id in final and org["stranger"].id not in final


def test_confidential_protocol_never_attaches_pdf_or_agenda(db, org, sent, monkeypatch):
    _enable_email(db)
    template = make_template(db, org["tenant"].id)
    protocol = make_protocol(db, org["tenant"].id, template.id, protocol_number="P-8", status="abgeschlossen")
    protocol.title, protocol.classification = "Personalfragen", 2
    db.flush()
    assert service.final_pdf(db, protocol, None) == "confidential"
    called = []
    monkeypatch.setattr(service, "agenda_titles", lambda *a, **k: called.append(1) or ["1. Geheimes Traktandum"])
    admin = _user(db, org["admin"])
    service.send(db, admin, protocol=protocol, subject="Protokoll", body="", options={"pdf": True}, excluded=set(), test=True)
    _deliver(db)
    assert sent, "neutraler Hinweis kommt an"
    mail = sent[0]
    assert mail.attachments == ()
    assert "Personalfragen" not in mail.subject + mail.text + mail.html and "Geheimes" not in mail.text


def test_pdf_attachment_is_audited_without_content(db, org, sent, monkeypatch):
    _enable_email(db)
    template = make_template(db, org["tenant"].id)
    protocol = make_protocol(db, org["tenant"].id, template.id, protocol_number="P-9", status="abgeschlossen")
    protocol.title = "Vorstandssitzung März"
    db.flush()
    monkeypatch.setattr(service, "final_pdf", lambda db_, protocol_, reader: ("Protokoll-P-9.pdf", b"%PDF-1.4 x") if reader is not None else ("", b""))
    admin = _user(db, org["admin"])
    response = routes.send_protocol(protocol.public_id, routes.DispatchSend(subject="Protokoll März", options={"pdf": True}, test=True), db=db, user=admin)
    assert response.recipient_count == 1
    details = db.scalar(text("SELECT details_json FROM audit_log WHERE action = 'protocol.mail_exported' AND entity_id = :id"), {"id": protocol.id})
    assert details is not None and details["encrypted"] is False and set(details) <= {"count", "encrypted", "test"}
    _deliver(db)
    assert sent and [a.content_type for a in sent[0].attachments] == ["application/pdf"]
    assert sent[0].to == "admin@versand.example"


def test_draft_never_attaches_pdf(db, org):
    template = make_template(db, org["tenant"].id)
    protocol = make_protocol(db, org["tenant"].id, template.id, protocol_number="P-10", status="durchgeführt")
    assert service.final_pdf(db, protocol, None) == "not_final"
    preview = service.preview_protocol(db, protocol)
    assert preview.draft and service._options("protocol", {"pdf": True}, preview) == {"pdf": False}


def test_rights(db, org):
    reader = _user(db, org["reader"])
    with pytest.raises(HTTPException) as error:
        routes.preview_invitation(org["event"].public_id, db=db, user=reader)
    assert error.value.status_code == 403
    # Leitung des Termins darf einladen
    org["event"].leadership_ids = [org["reader"].id]
    db.flush()
    assert service.can_send_invitation(_user(db, org["reader"]), org["event"])
    # fremder Mandant: 404 wie unbekannt
    with pytest.raises(HTTPException) as error:
        routes.preview_invitation(org["event"].public_id, db=db, user=_user(db, org["stranger"]))
    assert error.value.status_code == 404


def test_test_mail_limit(db, org):
    admin = _user(db, org["admin"])
    for _ in range(service.TEST_LIMIT_PER_HOUR):
        service.send(db, admin, event=org["event"], subject="Test", body="", options={}, excluded=set(), test=True)
    with pytest.raises(service.DispatchError) as error:
        service.send(db, admin, event=org["event"], subject="Test", body="", options={}, excluded=set(), test=True)
    assert error.value.code == "test_limit"


def test_cancelled_event_at_send_time_is_obsolete(db, org, sent):
    _enable_email(db)
    service.send(db, _user(db, org["admin"]), event=org["event"], subject="Höck", body="", options={}, excluded=set())
    org["event"].is_cancelled = True
    _deliver(db)
    assert sent == []


def test_retry_only_failed(db, org, sent):
    _enable_email(db)
    result = service.send(db, _user(db, org["admin"]), event=org["event"], subject="Höck", body="", options={}, excluded=set())
    db.flush()
    rows = db.scalars(select(MeetingDispatchRecipient).where(MeetingDispatchRecipient.dispatch_id == result.id)).all()
    failed_row = next(row for row in rows if row.participant_id == org["reader"].id)
    db.execute(Notification.__table__.update().where(Notification.id == failed_row.notification_id).values(status="failed"))
    other = next(row for row in rows if row.participant_id == org["writer"].id)
    db.execute(Notification.__table__.update().where(Notification.id == other.notification_id).values(status="sent"))
    assert service.retry_failed(db, result) == 1
    _deliver(db)
    assert [mail.to for mail in sent] == ["reader@versand.example"]


def test_skipped_person_without_email_is_recorded(db, org):
    org["reader"].email = "keine adresse"
    db.flush()
    preview = service.preview_invitation(db, org["event"])
    reasons = {candidate.participant.id: candidate.reason for candidate in preview.candidates}
    assert reasons[org["reader"].id] == "invalid_email"
    result = service.send(db, _user(db, org["admin"]), event=org["event"], subject="Höck", body="", options={}, excluded=set())
    assert result.recipient_count == 1
    row = db.scalar(select(MeetingDispatchRecipient).where(
        MeetingDispatchRecipient.dispatch_id == result.id, MeetingDispatchRecipient.participant_id == org["reader"].id,
    ))
    assert (row.status, row.reason) == ("skipped", "invalid_email")


def test_event_lookup_is_tenant_scoped(db, org):
    assert db.get(Event, org["event"].id).tenant_id == org["tenant"].id


def test_agenda_only_for_people_who_may_read_the_protocol(db, org, monkeypatch):
    """Security-Review D3: Traktanden eines Entwurfs sieht nur, wer Entwürfe lesen darf."""
    from app.models import Protocol

    protocol = db.scalar(select(Protocol).where(Protocol.event_id == org["event"].id))
    if protocol is None:
        template = make_template(db, org["tenant"].id)
        protocol = make_protocol(db, org["tenant"].id, template.id, protocol_number="P-11", status="durchgeführt")
        protocol.event_id = org["event"].id
    protocol.status = "durchgeführt"
    db.flush()
    monkeypatch.setattr(service, "agenda_titles", lambda db_, protocol_: ["1. Begrüssung"])
    monkeypatch.setattr(service, "event_protocol", lambda db_, event_: protocol)
    assert service.agenda_for(db, protocol, _user(db, org["writer"])) == ["1. Begrüssung"]
    assert service.agenda_for(db, protocol, _user(db, org["reader"])) == []
    # Leitung ohne Leserecht auf den Entwurf: keine Traktanden in der Vorschau
    assert service.preview_invitation(db, org["event"], _user(db, org["reader"])).agenda == []


def test_invitation_rsvp_buttons_only_for_open_invitees(db, org, sent, monkeypatch):
    """D1-Knöpfe in der Einladung: nur wer noch nicht geantwortet hat; Link im Fragment."""
    from app.services import event_rsvp_link_service

    _enable_email(db)
    monkeypatch.setattr(event_rsvp_link_service, "_invited", lambda db_, event_, participant_id: True)
    row = db.scalar(select(EventAttendance).where(EventAttendance.event_id == org["event"].id, EventAttendance.participant_id == org["writer"].id))
    row.rsvp = "accepted"
    db.flush()
    assert service.preview_invitation(db, org["event"], _user(db, org["admin"])).rsvp_available
    service.send(db, _user(db, org["admin"]), event=org["event"], subject="Höck", body="", options={"rsvp": True}, excluded=set())
    _deliver(db)
    by_to = {mail.to: mail for mail in sent}
    assert "#token=" in by_to["reader@versand.example"].text and "answer=no" in by_to["reader@versand.example"].text
    assert "#token=" not in by_to["writer@versand.example"].text
