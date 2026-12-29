"""Sitzungen ausserhalb von Lesekreis bzw. Stufe bleiben neutral (K3-O2, 1.17).

Wie «Kommende Sitzungen» (``protocols._as_slots``): wer das Protokoll einer Sitzung nicht lesen darf,
sieht zum Termin weder die Anwesenheit anderer (Zahlen in Termin-Anwesenheit und Terminliste) noch
Titel oder Nummer der Sitzung in Mitteilungen zu einer eigenen Busse.
"""
from __future__ import annotations

from datetime import date, timedelta

from app.api.routes import event_attendance as routes
from app.models import Circle, CircleMember, Event, Notification
from app.notifications import fines as fine_notifications
from app.notifications import inbox
from app.services import event_attendance_service as svc
from tests.factories import (
    make_app_user,
    make_current_user,
    make_finance_account,
    make_fine,
    make_protocol,
    make_template,
    make_template_participant,
    make_tenant,
)
from app.core.swiss_date import swiss_today


def _session(db, *, in_circle_for_reader: bool):
    tenant = make_tenant(db, "Sitzung neutral")
    template = make_template(db, tenant.id, "Vorstandssitzung")
    anna = make_app_user(db, f"anna-k3o2-{in_circle_for_reader}@example.com", first_name="Anna", tenant_id=tenant.id, role_code="reader")
    beat = make_app_user(db, f"beat-k3o2-{in_circle_for_reader}@example.com", first_name="Beat", tenant_id=tenant.id, role_code="writer")
    make_template_participant(db, template.id, anna.id)
    make_template_participant(db, template.id, beat.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_date=swiss_today() + timedelta(days=7))
    circle = Circle(tenant_id=tenant.id, name="Vorstand")
    db.add(circle)
    db.flush()
    db.add(CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="user", user_id=beat.id))
    if in_circle_for_reader:
        db.add(CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="user", user_id=anna.id))
    protocol.reading_circle_id = circle.id
    protocol.status = "abgeschlossen"
    event = db.get(Event, protocol.event_id)
    event.attendance_enabled = True
    db.flush()
    row = next(r for r in svc.sync_rows(db, event) if r.participant_id == beat.id)
    svc.set_rsvp(db, event, row, "declined", actor_id=beat.id, channel="app")
    return tenant, protocol, event, anna, beat


def _reader(person):
    return make_current_user(person.tenant_id, "reader", user_id=person.id)


def test_attendance_of_others_stays_hidden_outside_the_circle(db):
    _tenant, _protocol, event, anna, beat = _session(db, in_circle_for_reader=False)
    read = routes.get_event_attendance(event.public_id, db=db, user=_reader(anna))
    assert read.protocols == [] and read.rows == []
    assert read.counts.declined == 0 and read.counts.invited == 0
    summary = routes.attendance_summary(ids=[event.public_id], db=db, user=_reader(anna))
    assert summary and summary[0].counts.declined == 0 and summary[0].counts.invited == 0
    # Im Kreis: Zahlen wie bisher
    member = routes.get_event_attendance(event.public_id, db=db, user=make_current_user(beat.tenant_id, "writer", user_id=beat.id))
    assert member.counts.declined == 1


def test_attendance_counts_stay_for_readers_of_the_session(db):
    _tenant, _protocol, event, anna, _beat = _session(db, in_circle_for_reader=True)
    assert routes.get_event_attendance(event.public_id, db=db, user=_reader(anna)).counts.declined == 1
    assert routes.attendance_summary(ids=[event.public_id], db=db, user=_reader(anna))[0].counts.declined == 1


def test_fine_notifications_do_not_name_a_session_outside_the_circle(db):
    from app.services.protocol_service import ProtocolService

    tenant, protocol, _event, anna, beat = _session(db, in_circle_for_reader=False)
    protocol.title = "Geheime Klausur"
    account = make_finance_account(db, tenant.id)
    hidden = make_fine(db, protocol.id, account.id, fine_type="absent")
    hidden.participant_id = anna.id
    visible = make_fine(db, protocol.id, account.id, fine_type="late")
    visible.participant_id = beat.id
    db.flush()

    # Beim Abschluss bestimmt: Anna (ausserhalb des Kreises) neutral, Beat (im Kreis) mit Titel
    fine_notifications.on_protocol_closed(db, protocol, readable_for=ProtocolService()._readable_for(db, protocol.id))
    db.flush()
    notes = {n.recipient_id: n for n in db.query(Notification).filter(Notification.kind == "fine.issued", Notification.tenant_id == tenant.id)}
    assert notes[anna.id].payload.get("neutral") is True and not notes[beat.id].payload.get("neutral")

    subject = inbox._fine_subject(db, tenant.id, hidden.id, notes[anna.id].payload)
    assert subject.title == "" and subject.params.get("confidential") == "yes"
    assert inbox._fine_subject(db, tenant.id, visible.id, notes[beat.id].payload).title == "Geheime Klausur"

    items = fine_notifications.issued_items_for(db, [notes[anna.id]], anna.id)
    assert items[notes[anna.id].id]["protocol_title"] == "" and items[notes[anna.id].id]["protocol_number"] == ""
    assert items[notes[anna.id].id]["protocol_date"] == protocol.protocol_date
