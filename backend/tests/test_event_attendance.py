"""Anwesenheit pro Termin (1.16, A1-A4): Kreis -> Liste, Rückmeldung mit Frist und Grund, Sicht und
Rechte, Protokoll-Bindung, Statistik, Verschieben, Matrix-Spalten (Q9)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import event_attendance as routes
from app.api.routes import events as event_routes
from app.models import (
    Circle,
    CircleMember,
    Event,
    EventAttendance,
    EventAttendanceReason,
    Notification,
    Protocol,
)
from app.schemas.event import EventUpdate
from app.schemas.event_attendance import AttendanceSettingsUpdate, RsvpUpdate, StatusUpdate
from app.services import event_attendance_service as svc
from app.services.event_service import EventService
from app.services.protocol_service import ProtocolService
from app.services.statistics_common import aggregate_attendance, fetch_attendance_blocks
from tests.factories import (
    make_app_user,
    make_current_user,
    make_event,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_template_participant,
    make_tenant,
    system_role,
)
from app.core.swiss_date import swiss_today


def _future(days: int = 10) -> date:
    return swiss_today() + timedelta(days=days)


def _org(db, *, visible: bool = True):
    tenant = make_tenant(db, "Anwesenheit Org")
    tenant.attendance_list_visible_to_invited = visible
    anna = make_app_user(db, "anna-att@example.com", first_name="Anna", last_name="Muster", tenant_id=tenant.id, role_code="reader")
    beat = make_app_user(db, "beat-att@example.com", first_name="Beat", last_name="Keller", tenant_id=tenant.id, role_code="writer")
    carla = make_app_user(db, "carla-att@example.com", first_name="Carla", last_name="Lang", tenant_id=tenant.id, role_code="kassier")
    circle = Circle(tenant_id=tenant.id, name="Vorstand")
    db.add(circle)
    db.flush()
    db.add(CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="role", role_id=system_role(db, tenant.id, "writer").id))
    db.add(CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="user", user_id=anna.id))
    event = make_event(db, tenant.id, "Training", event_date=_future(), event_category_id=2)
    event.attendance_enabled = True
    event.invitation_circle_id = circle.id
    event.start_time = time(19, 0)
    db.flush()
    return tenant, circle, event, anna, beat, carla


def _user(person, role: str, **kwargs):
    return make_current_user(person.tenant_id, role, user_id=person.id, **kwargs)


def test_circle_resolves_to_rows_and_follows_changes(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    rows = {row.participant_id: row for row in svc.sync_rows(db, event)}
    assert set(rows) == {anna.id, beat.id}
    assert rows[anna.id].participant_name_snapshot == "Anna Muster"
    # Anna meldet sich ab, dann fällt sie aus dem Kreis: Zeile bleibt mit Vermerk
    svc.set_rsvp(db, event, rows[anna.id], "declined", actor_id=anna.id, channel="app")
    db.query(CircleMember).filter(CircleMember.user_id == anna.id).delete()
    db.flush()
    rows = {row.participant_id: row for row in svc.sync_rows(db, event)}
    assert rows[anna.id].no_longer_invited is True
    # Beat ohne Rückmeldung fällt still weg, sobald die Rolle nicht mehr im Kreis ist
    db.query(CircleMember).filter(CircleMember.kind == "role", CircleMember.circle_id == circle.id).delete()
    db.flush()
    assert beat.id not in {row.participant_id for row in svc.sync_rows(db, event)}


def test_decline_in_deadline_prefills_excused_and_hides_reason_from_others(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    item = routes.set_my_rsvp(
        event.public_id, RsvpUpdate(rsvp="declined", reason_category="health", reason_note="Grippe"), db=db, user=_user(anna, "reader"),
    )
    assert item.rsvp == "declined" and item.status == "excused" and item.rsvp_late is False
    assert item.reason.category == "health"
    # Beat (eingeladen, writer ohne attendance.manage? writer hat es) sieht den Grund als Leitung
    manager = routes.get_event_attendance(event.public_id, db=db, user=_user(beat, "writer"))
    anna_row = next(row for row in manager.rows if row.name == "Anna Muster")
    assert anna_row.reason is not None and anna_row.reason.note == "Grippe"
    # Leser ohne «Anwesenheit erfassen» sieht die Liste ohne Grund
    reader = make_current_user(tenant.id, "reader", user_id=carla.id)
    view = routes.get_event_attendance(event.public_id, db=db, user=reader)
    assert view.list_visible and all(row.reason is None for row in view.rows)
    assert view.can_manage is False


def test_late_decline_keeps_status_open(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    event.event_date = swiss_today() + timedelta(days=1)
    event.start_time = time(23, 59)
    event.rsvp_deadline_hours = 72
    db.flush()
    item = routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="declined"), db=db, user=_user(anna, "reader"))
    assert item.rsvp_late is True and item.status is None
    # Wieder zusagen nimmt nichts Bewusstes zurück, Grund fällt weg
    item = routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="accepted"), db=db, user=_user(anna, "reader"))
    assert item.rsvp == "accepted" and item.reason is None


def test_withdrawing_decline_removes_prefilled_excuse(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="declined"), db=db, user=_user(anna, "reader"))
    item = routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="accepted"), db=db, user=_user(anna, "reader"))
    assert item.status is None


def test_invited_without_meetings_read_sees_only_with_org_setting(db):
    tenant, circle, event, anna, beat, carla = _org(db, visible=False)
    invited = make_current_user(tenant.id, permissions=frozenset(), user_id=anna.id)
    view = routes.get_event_attendance(event.public_id, db=db, user=invited)
    assert view.me is not None and view.rows == [] and view.list_visible is False
    assert view.protocols == []
    tenant.attendance_list_visible_to_invited = True
    db.flush()
    view = routes.get_event_attendance(event.public_id, db=db, user=invited)
    assert {row.name for row in view.rows} == {"Anna Muster", "Beat Keller"}


def test_registration_deadline_blocks_invited_not_leader(db):
    """Entscheid 1 (1.18): nach dem Anmeldeschluss ist An-/Abmelden für normale Eingeladene gesperrt
    (Server erzwingt es, 409); wer den Termin verwaltet (Leitung/Recht) trägt weiter nach."""
    tenant, circle, event, anna, beat, carla = _org(db)
    event.rsvp_deadline_at = svc._now() - timedelta(hours=1)  # Schluss vorbei, Termin aber erst in 10 Tagen
    db.flush()
    with pytest.raises(HTTPException) as exc:
        routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="accepted"), db=db, user=_user(anna, "reader"))
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "attendance_deadline_passed"
    # Beat hat «Anwesenheit erfassen» (writer) und darf nachtragen
    item = routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="accepted"), db=db, user=_user(beat, "writer"))
    assert item.rsvp == "accepted"


def test_registration_deadline_reflected_in_my_item(db):
    """Der Anmeldeschluss erscheint als Frist (deadline_at) und steuert can_respond/contact (Design 1.18)."""
    tenant, circle, event, anna, beat, carla = _org(db)
    event.leadership_ids = [beat.id]
    event.rsvp_deadline_at = svc._now() + timedelta(days=1)
    db.flush()
    pairs = svc.my_upcoming(db, _user(anna, "reader"), today=swiss_today())
    item = next(routes._my_item(db, ev, row) for ev, row in pairs if ev.id == event.id)
    assert item.deadline_at == event.rsvp_deadline_at and item.can_respond is True and item.contact is None
    # Schluss vorbei: kein Antworten mehr, Ansprechperson sichtbar
    event.rsvp_deadline_at = svc._now() - timedelta(minutes=1)
    db.flush()
    closed = routes._my_item(db, event, svc.own_view(db, event, anna.id))
    assert closed.can_respond is False and closed.contact == "Beat Keller"
    # Leitung darf trotz Schluss noch antworten
    leader = routes._my_item(db, event, svc.own_view(db, event, beat.id), can_manage=True)
    assert leader.can_respond is True


def test_read_contact_after_deadline(db):
    """An-/Abmelde-Ansicht (Design 1.18): nach dem Anmeldeschluss trägt EventAttendanceRead.contact die
    Leitung («Fragen an …»), vorher nicht; die Leitung behält can_manage und sieht keine Ansprechperson."""
    tenant, circle, event, anna, beat, carla = _org(db)
    svc.sync_rows(db, event)
    event.leadership_ids = [beat.id]
    event.rsvp_deadline_at = svc._now() + timedelta(days=1)
    db.flush()
    invited = _user(anna, "reader")
    # Offen: keine Ansprechperson, Rückmeldung möglich
    assert routes.get_event_attendance(event.public_id, db=db, user=invited).contact is None
    # Schluss vorbei: normales Mitglied kann nicht mehr antworten -> Ansprechperson sichtbar
    event.rsvp_deadline_at = svc._now() - timedelta(minutes=1)
    db.flush()
    assert routes.get_event_attendance(event.public_id, db=db, user=invited).contact == "Beat Keller"
    # Leitung trägt weiter nach: für sie keine «Fragen an …»-Zeile
    assert routes.get_event_attendance(event.public_id, db=db, user=_user(beat, "writer")).contact is None


def test_per_event_visibility_overrides_org_default(db):
    """Entscheid 3 (1.18): die Sichtbarkeit der Liste ist pro Termin wählbar und wird serverseitig
    durchgesetzt (keine fremde Zeile, kein Existenz-Orakel)."""
    tenant, circle, event, anna, beat, carla = _org(db, visible=True)
    invited = make_current_user(tenant.id, permissions=frozenset(), user_id=anna.id)
    # Eine fremde Zusage liegt vor (würde sonst in rows/counts auftauchen)
    rows = {row.participant_id: row for row in svc.sync_rows(db, event)}
    svc.set_rsvp(db, event, rows[beat.id], "accepted", actor_id=beat.id, channel="leitung")
    db.flush()
    # Trotz Organisations-Vorgabe «sichtbar»: am Termin ausgeschaltet -> nur die eigene Zeile, keine
    # Gesamtzahlen (Entscheid 3: «nur den EIGENEN Status»)
    event.attendance_list_visible = False
    db.flush()
    view = routes.get_event_attendance(event.public_id, db=db, user=invited)
    assert view.list_visible is False and view.rows == [] and view.me is not None
    assert view.counts.accepted == 0 and view.counts.invited == 0  # keine Aggregat-Leckage
    assert view.attendance_list_visible is False and view.attendance_list_visible_effective is False
    # Die Leitung (writer, «Anwesenheit erfassen») sieht Liste und Zahlen unverändert
    manager_view = routes.get_event_attendance(event.public_id, db=db, user=_user(beat, "writer"))
    assert manager_view.list_visible is True and manager_view.counts.accepted == 1
    # Am Termin eingeschaltet, obwohl die Organisation es sonst verbirgt
    event.attendance_list_visible = True
    tenant.attendance_list_visible_to_invited = False
    db.flush()
    view = routes.get_event_attendance(event.public_id, db=db, user=invited)
    assert {row.name for row in view.rows} == {"Anna Muster", "Beat Keller"}
    assert view.attendance_list_visible_effective is True


def test_settings_route_writes_deadline_and_visibility(db):
    """Die Einstellungen am Termin schreiben Anmeldeschluss (lokal -> Europe/Zurich) und Sichtbarkeit."""
    tenant, circle, event, anna, beat, carla = _org(db)
    naive = datetime(2027, 1, 20, 17, 30)
    result = routes.put_attendance_settings(
        event.public_id,
        AttendanceSettingsUpdate(rsvp_deadline_at=naive, attendance_list_visible=False),
        db=db, user=_user(beat, "writer"),
    )
    db.refresh(event)
    assert event.rsvp_deadline_at == svc.localize_deadline(naive)
    assert event.rsvp_deadline_at.tzinfo is not None
    assert event.attendance_list_visible is False
    assert result.rsvp_deadline_at == event.rsvp_deadline_at and result.attendance_list_visible is False
    # Zurücksetzen auf die Vorgabe der Organisation
    routes.put_attendance_settings(
        event.public_id, AttendanceSettingsUpdate(rsvp_deadline_at=None, attendance_list_visible=None),
        db=db, user=_user(beat, "writer"),
    )
    db.refresh(event)
    assert event.rsvp_deadline_at is None and event.attendance_list_visible is None


def test_not_invited_without_read_and_foreign_tenant_are_rejected(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    outsider = make_current_user(tenant.id, permissions=frozenset(), user_id=carla.id)
    with pytest.raises(HTTPException) as exc:
        routes.get_event_attendance(event.public_id, db=db, user=outsider)
    assert exc.value.status_code == 404  # wie fremd/unbekannt, kein Existenz-Orakel
    with pytest.raises(HTTPException) as exc:
        routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="declined"), db=db, user=_user(carla, "kassier"))
    assert exc.value.status_code == 404
    other = make_tenant(db, "Fremd")
    stranger = make_current_user(other.id, "admin", user_id=999_999)
    for call in (
        lambda: routes.get_event_attendance(event.public_id, db=db, user=stranger),
        lambda: routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="declined"), db=db, user=stranger),
        lambda: routes.close_attendance(event.public_id, db=db, user=stranger),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404


def test_manage_requires_permission_or_event_leadership(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    reader = _user(anna, "reader")
    with pytest.raises(HTTPException) as exc:
        routes.set_attendance_status(event.public_id, beat.public_id, StatusUpdate(status="present"), db=db, user=reader)
    assert exc.value.status_code == 403
    event.leadership_ids = [anna.id]
    db.flush()
    result = routes.set_attendance_status(event.public_id, beat.public_id, StatusUpdate(status="present"), db=db, user=reader)
    assert result.can_manage and result.counts.present == 1


def test_close_counts_in_statistics_and_locks_rows(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    event.event_date = date(2026, 3, 5)
    db.flush()
    manager = _user(beat, "writer")
    routes.set_attendance_status(event.public_id, anna.public_id, StatusUpdate(status="present"), db=db, user=manager)
    routes.close_attendance(event.public_id, db=db, user=manager)
    with pytest.raises(HTTPException) as exc:
        routes.set_attendance_status(event.public_id, anna.public_id, StatusUpdate(status="late"), db=db, user=manager)
    assert exc.value.status_code == 409
    monthly, people = aggregate_attendance(fetch_attendance_blocks(db, tenant.id, (date(2026, 1, 1), date(2026, 12, 31))))
    # Anna anwesend, Beat erwartet ohne Status = abwesend (E6 b)
    assert monthly["2026-03"].present == 1 and monthly["2026-03"].absent == 1
    routes.reopen_attendance(event.public_id, db=db, user=manager)
    assert fetch_attendance_blocks(db, tenant.id, (date(2026, 1, 1), date(2026, 12, 31))) == []


def test_reschedule_resets_responses_and_notifies(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="declined", reason_note="Ferien"), db=db, user=_user(anna, "reader"))
    EventService().update_event(db, event.id, EventUpdate(event_date=_future(20)))
    row = svc.own_row(db, event, anna.id)
    assert row.rsvp is None and row.status is None
    assert db.get(EventAttendanceReason, row.id) is None
    kinds = set(db.scalars(select(Notification.kind).where(Notification.tenant_id == tenant.id, Notification.recipient_id == anna.id)))
    assert "event.rescheduled" in kinds


def test_protocol_binds_event_and_block_shows_event_rows(db):
    tenant = make_tenant(db, "Sitzung Org")
    template = make_template(db, tenant.id, "Vorstandssitzung")
    anna = make_app_user(db, "anna-p@example.com", first_name="Anna", last_name="Muster", tenant_id=tenant.id)
    beat = make_app_user(db, "beat-p@example.com", first_name="Beat", last_name="Keller", tenant_id=tenant.id)
    make_template_participant(db, template.id, anna.id)
    make_template_participant(db, template.id, beat.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_date=_future())
    assert protocol.event_id is not None  # trg_protocol_ensure_event
    event = db.get(Event, protocol.event_id)
    assert event.event_category_id == 2 and event.title == "Vorstandssitzung"
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="attendance")
    # Beat meldet sich vorab ab
    event.attendance_enabled = True
    db.flush()
    row = next(r for r in svc.sync_rows(db, event) if r.participant_id == beat.id)
    svc.set_rsvp(db, event, row, "declined", actor_id=beat.id, channel="app")
    ProtocolService().refresh_membership_blocks(db, protocol.id)
    entries = {entry["participant_id"]: entry for entry in db.get(type(block), block.id).configuration_snapshot_json["attendance_entries"]}
    assert set(entries) == {anna.id, beat.id}
    assert entries[beat.id]["status"] == "excused" and entries[beat.id]["rsvp"] == "declined"
    assert "status" not in entries[anna.id]  # offen
    # Status im Protokoll schreibt in die Zeile
    from app.services.protocol_element_service import ProtocolElementService

    ProtocolElementService().set_attendance_status(db, block.id, anna.id, "Anna Muster", "late", actor_id=anna.id)
    assert svc.own_row(db, event, anna.id).status == "late"
    # Abschluss des Protokolls schliesst die Anwesenheit des Termins
    svc.on_protocol_status(db, _set_status(db, protocol, "abgeschlossen"), "durchgeführt", "abgeschlossen")
    assert db.get(Event, event.id).attendance_closed_at is not None


def _set_status(db, protocol, value):
    protocol.status = value
    db.add(protocol)
    db.flush()
    return protocol


def test_event_with_protocol_cannot_be_deleted(db):
    tenant = make_tenant(db, "Löschen Org")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    with pytest.raises(HTTPException) as exc:
        event_routes.delete_event(db.get(Event, protocol.event_id).public_id, db=db, user=make_current_user(tenant.id, "admin"))
    assert exc.value.status_code == 409


def test_matrix_column_with_event_writes_event_rows(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_date=_future(2))
    element = make_protocol_element(db, protocol.id)
    config = {
        "rows": [{"id": "r-event", "row_type": "event"}, {"id": "r-att", "row_type": "9"}],
        "columns": [{"id": "c1", "row_values": {
            "r-event": {"event_id": event.id},
            "r-att": {"embedded_block": {"element_type_id": 9, "configuration_snapshot_json": {"attendance_entries": []}}},
        }}],
    }
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json=config, element_type_code="matrix")
    new_config = {**config, "columns": [{"id": "c1", "row_values": {
        "r-event": {"event_id": event.id},
        "r-att": {"embedded_block": {"element_type_id": 9, "configuration_snapshot_json": {"attendance_entries": [
            {"participant_id": str(anna.public_id), "participant_name": "Anna Muster", "status": "present"},
        ]}}},
    }}]}
    block.configuration_snapshot_json = new_config
    db.flush()
    svc.on_block_saved(db, protocol, block, config, actor_id=beat.id)
    assert svc.own_row(db, event, anna.id).status == "present"
    # Beim Öffnen zeigt die Matrix-Spalte die Liste des Termins
    ProtocolService().refresh_membership_blocks(db, protocol.id)
    embedded = db.get(type(block), block.id).configuration_snapshot_json["columns"][0]["row_values"]["r-att"]["embedded_block"]
    names = {entry["participant_name"]: entry.get("status") for entry in embedded["configuration_snapshot_json"]["attendance_entries"]}
    assert names == {"Anna Muster": "present", "Beat Keller": None}


def test_settings_and_purge(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    manager = _user(beat, "writer")
    view = routes.put_attendance_settings(event.public_id, AttendanceSettingsUpdate(rsvp_deadline_hours=24), db=db, user=manager)
    assert view.effective_deadline_hours == 24 and view.deadline_at is not None
    routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="declined", reason_note="Arzt"), db=db, user=_user(anna, "reader"))
    row = svc.own_row(db, event, anna.id)
    reason = db.get(EventAttendanceReason, row.id)
    assert reason.note_delete_after == event.event_date + timedelta(days=svc.NOTE_RETENTION_DAYS)
    assert svc.purge_expired_notes(db, today=reason.note_delete_after) >= 1
    db.refresh(reason)
    assert reason.note is None and reason.category == "none"


def test_my_events_lists_only_own_invitations(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    other = make_event(db, tenant.id, "Ohne Einladung", event_date=_future(3))
    other.attendance_enabled = True
    db.flush()
    items = routes.list_my_events(db=db, user=_user(anna, "reader"))
    assert [item.event_id for item in items] == [event.public_id]
    assert items[0].can_respond is True
    assert routes.list_my_events(db=db, user=_user(carla, "kassier")) == []
    assert isinstance(items[0].deadline_at, datetime | type(None))


def test_my_upcoming_include_closed_and_contact(db):
    """Design 1.18: geschlossene Anmeldungen bleiben über ``include_closed`` sichtbar und tragen die
    Ansprechperson (Leitung); solange offen, keine Ansprechperson."""
    tenant, circle, event, anna, beat, carla = _org(db)
    svc.sync_rows(db, event)
    event.leadership_ids = [beat.id]
    db.flush()
    assert svc.leader_names(db, event) == "Beat Keller"

    user = _user(anna, "reader")
    # Offen: Aufgabe erscheint, ohne Ansprechperson
    open_items = routes.list_my_events(db=db, user=user)
    assert [item.event_id for item in open_items] == [event.public_id]
    assert open_items[0].can_respond is True and open_items[0].contact is None

    # Abgeschlossen: ohne include_closed verschwindet der Termin, mit include_closed bleibt er
    svc.close(db, event, actor_id=beat.id)
    db.flush()
    assert routes.list_my_events(db=db, user=user) == []
    pairs = svc.my_upcoming(db, user, today=swiss_today(), include_closed=True)
    assert [event.public_id] == [ev.public_id for ev, _row in pairs]
    item = routes._my_item(db, event, pairs[0][1])
    assert item.can_respond is False and item.contact == "Beat Keller"


def test_reason_never_leaves_attendance_views(db):
    """Grund nur in der eigenen Tabelle: nicht im Block-Schnappschuss, nicht in der Statistik, nicht
    in Mitteilungen; kein Leserecht für den Claude-Connector; die eigene Auskunft enthält ihn."""
    from sqlalchemy import text

    from app.models import AppUser
    from app.services.data_export import personal

    tenant = make_tenant(db, "Grund Org")
    template = make_template(db, tenant.id)
    anna = make_app_user(db, "anna-r@example.com", first_name="Anna", last_name="Muster", tenant_id=tenant.id)
    make_template_participant(db, template.id, anna.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_date=_future())
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="attendance")
    event = db.get(Event, protocol.event_id)
    event.attendance_enabled = True
    db.flush()
    routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="declined", reason_category="health", reason_note="Grippe-Notiz"),
                       db=db, user=_user(anna, "reader"))
    ProtocolService().refresh_membership_blocks(db, protocol.id)
    snapshot = str(db.get(type(block), block.id).configuration_snapshot_json)
    assert "Grippe" not in snapshot and "health" not in snapshot
    payloads = [str(p) for p in db.scalars(select(Notification.payload).where(Notification.tenant_id == tenant.id))]
    assert all("Grippe" not in p and "health" not in p for p in payloads)
    if db.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = 'hocx_connector'")):
        assert db.scalar(text("SELECT has_table_privilege('hocx_connector', 'public.event_attendance_reason', 'SELECT')")) is False
    exported = personal.collect(db, db.get(AppUser, anna.id), absence_reasons=True)
    assert exported["event_attendance"][0]["note"] == "Grippe-Notiz"
    formal = personal.collect(db, db.get(AppUser, anna.id))
    assert formal["event_attendance"][0]["note"] is None and formal["event_attendance"][0]["category"] is None


def test_leader_without_permission_manages_but_does_not_see_reasons(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="declined", reason_note="Arzt"), db=db, user=_user(anna, "reader"))
    leader = make_current_user(tenant.id, permissions=frozenset({"meetings.read", "meetings.edit"}), user_id=carla.id)
    event.leadership_ids = [carla.id]
    db.flush()
    view = routes.get_event_attendance(event.public_id, db=db, user=leader)
    assert view.can_manage and all(row.reason is None for row in view.rows)


def _row_count(db, event) -> int:
    from sqlalchemy import func

    return db.scalar(select(func.count()).select_from(EventAttendance).where(EventAttendance.event_id == event.id))


def test_get_routes_never_write_rows(db):
    """SECURITY-RULES 3.1: Lesen legt keine Zeilen an; neu Eingeladene erscheinen virtuell."""
    tenant, circle, event, anna, beat, carla = _org(db)
    assert _row_count(db, event) == 0
    view = routes.get_event_attendance(event.public_id, db=db, user=_user(beat, "writer"))
    assert {row.name for row in view.rows} == {"Anna Muster", "Beat Keller"} and view.counts.invited == 2
    mine = routes.get_event_attendance(event.public_id, db=db, user=make_current_user(tenant.id, permissions=frozenset(), user_id=anna.id))
    assert mine.me is not None and mine.me.rsvp is None
    assert [item.event_id for item in routes.list_my_events(db=db, user=_user(anna, "reader"))] == [event.public_id]
    from app.api.routes import protocols as protocol_routes
    from app.schemas.protocol import NextSessionRead

    protocol_routes._with_own_rsvp(db, _user(anna, "reader"), [NextSessionRead()], [NextSessionRead()])
    assert _row_count(db, event) == 0
    assert not db.new and not db.dirty and not db.deleted


def test_job_and_write_paths_create_rows(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    assert svc.sync_open_events(db, today=swiss_today()) >= 1
    assert _row_count(db, event) == 2
    # Kreis ändern (Schreibpfad) führt den Termin sofort nach
    from app.schemas.reading_circle import CircleMemberRef
    from app.services import reading_circle_service

    admin = make_current_user(tenant.id, "admin", user_id=beat.id)
    reading_circle_service.replace_members(db, admin, circle, [CircleMemberRef(kind="user", id=carla.public_id)])
    rows = {row.participant_id for row in svc.rows_for(db, event)}
    assert rows == {carla.id}
    # Einstellungen ändern (Schreibpfad) ebenso
    routes.put_attendance_settings(event.public_id, AttendanceSettingsUpdate(invitation_circle_id=None), db=db, user=_user(beat, "writer"))
    assert _row_count(db, event) == 0


def test_mail_items_and_render_never_carry_the_reason(db):
    """Entscheid b: Mitteilungen auch per Mail (Einstellung der Person); nie mit dem Grund."""
    from app.notifications import events as event_mails
    from app.notifications.render import render

    tenant, circle, event, anna, beat, carla = _org(db)
    event.leadership_ids = [beat.id]
    db.flush()
    routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="declined", reason_category="health", reason_note="Grippe-Notiz"),
                       db=db, user=_user(anna, "reader"))
    declined = db.scalars(select(Notification).where(Notification.kind == "event.declined", Notification.recipient_id == beat.id)).all()
    assert declined and declined[0].status == "pending"  # Mail-Art, Versand über dispatch
    items = event_mails.items_for(db, declined, beat.id)
    assert list(items.values())[0]["name"] == "Anna Muster"
    mail = render(group="event.declined", lang="de", items=list(items.values()), recipient_name="Beat", tenant_name="Org",
                  base_url="https://example.org", can_login=True)
    assert "Grippe" not in mail.html and "Krankheit" not in mail.html and "Anna Muster" in mail.html
    # Termin verschoben: Anna bekommt eine Mail, solange sie nicht neu geantwortet hat
    EventService().update_event(db, event.id, EventUpdate(event_date=_future(30)))
    moved = db.scalars(select(Notification).where(Notification.kind == "event.rescheduled", Notification.recipient_id == anna.id)).all()
    assert event_mails.items_for(db, moved, anna.id)
    routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="accepted"), db=db, user=_user(anna, "reader"))
    assert event_mails.items_for(db, moved, anna.id) == {}


def test_reschedule_back_and_forth_notifies_every_time(db):
    """Hin- und zurückverschoben (A -> B -> A -> B): jede Verschiebung setzt die Rückmeldung zurück
    und meldet es der Person (Bug-Bounty 1.16)."""
    tenant, circle, event, anna, beat, carla = _org(db)
    first, second = event.event_date, event.event_date + timedelta(days=1)
    for target in (second, first, second):
        routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="accepted"), db=db, user=_user(anna, "reader"))
        EventService().update_event(db, event.id, EventUpdate(event_date=target))
        assert svc.own_row(db, event, anna.id).rsvp is None
    notifications = list(db.scalars(select(Notification.id).where(
        Notification.tenant_id == tenant.id, Notification.recipient_id == anna.id, Notification.kind == "event.rescheduled",
    )))
    assert len(notifications) == 3


def test_protocol_for_closed_event_reopens_attendance(db):
    """Anwesenheit am Termin (ohne Protokoll) abgeschlossen, danach Protokoll zum Termin: die Liste
    folgt der Vorlage und ein Status im Block bleibt erhalten (Bug-Bounty 1.16)."""
    tenant = make_tenant(db, "Abschluss Org")
    template = make_template(db, tenant.id, "Sitzung")
    anna = make_app_user(db, "anna-closed@example.com", first_name="Anna", last_name="Muster", tenant_id=tenant.id, role_code="writer")
    make_template_participant(db, template.id, anna.id)
    event = make_event(db, tenant.id, "Sitzung", event_date=_future(3), event_category_id=2)
    event.attendance_enabled = True
    db.flush()
    routes.close_attendance(event.public_id, db=db, user=_user(anna, "writer"))
    protocol = make_protocol(db, tenant.id, template.id, protocol_date=event.event_date)
    protocol.event_id = event.id
    db.flush()
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="attendance")
    # wie ProtocolService.create_from_template mit gewähltem Termin
    ProtocolService()._bind_new_protocol_event(db, protocol, created_event=False)
    assert db.get(Event, event.id).attendance_closed_at is None
    from app.services.protocol_element_service import ProtocolElementService

    ProtocolElementService().set_attendance_status(db, block.id, anna.id, "Anna Muster", "present", actor_id=anna.id)
    ProtocolService().refresh_membership_blocks(db, protocol.id)
    entries = db.get(type(block), block.id).configuration_snapshot_json["attendance_entries"]
    assert [(entry["participant_id"], entry.get("status")) for entry in entries] == [(anna.id, "present")]
    assert svc.own_row(db, event, anna.id).status == "present"


def test_statistics_count_recorded_status_of_person_no_longer_invited(db):
    """Anwesend erfasst, danach fällt die Person aus dem Kreis: die erfasste Anwesenheit zählt weiter
    (wie im Protokoll-Block, dort bleibt die Zeile mit Status erhalten)."""
    tenant, circle, event, anna, beat, carla = _org(db)
    event.event_date = date(2026, 3, 5)
    db.flush()
    manager = _user(beat, "writer")
    routes.set_attendance_status(event.public_id, anna.public_id, StatusUpdate(status="present"), db=db, user=manager)
    db.query(CircleMember).filter(CircleMember.user_id == anna.id).delete()
    db.flush()
    routes.close_attendance(event.public_id, db=db, user=manager)
    monthly, people = aggregate_attendance(fetch_attendance_blocks(db, tenant.id, (date(2026, 1, 1), date(2026, 12, 31))))
    assert monthly["2026-03"].present == 1


def test_reschedule_does_not_notify_people_no_longer_invited(db):
    """Wer nach der Zusage aus dem Einladungskreis gefallen ist (Zeile «nicht mehr eingeladen»), bekommt
    zur Verschiebung keine Mitteilung mehr und seine Rückmeldung bleibt als Nachweis stehen."""
    tenant, circle, event, anna, beat, carla = _org(db)
    routes.set_my_rsvp(event.public_id, RsvpUpdate(rsvp="accepted"), db=db, user=_user(anna, "reader"))
    db.query(CircleMember).filter(CircleMember.user_id == anna.id).delete()
    db.flush()
    assert {row.participant_id: row for row in svc.sync_rows(db, event)}[anna.id].no_longer_invited is True

    EventService().update_event(db, event.id, EventUpdate(event_date=_future(30)))

    moved = db.scalars(select(Notification).where(Notification.kind == "event.rescheduled", Notification.recipient_id == anna.id)).all()
    assert moved == []
    assert svc.own_row(db, event, anna.id).rsvp == "accepted"


def test_my_upcoming_finds_invitations_behind_many_other_events(db):
    """«Meine Termine»: das Limit von 200 Terminen gilt vor dem Einladungsfilter - bei vielen früheren
    Terminen mit Anmeldung anderer Kreise fehlten spätere Einladungen der Person ganz."""
    tenant, circle, event, anna, beat, carla = _org(db)
    other = Circle(tenant_id=tenant.id, name="Andere Gruppe")
    db.add(other)
    db.flush()
    db.add(CircleMember(tenant_id=tenant.id, circle_id=other.id, kind="user", user_id=beat.id))
    for index in range(210):
        filler = make_event(db, tenant.id, f"Training {index}", event_date=swiss_today() + timedelta(days=1), event_category_id=2)
        filler.attendance_enabled = True
        filler.invitation_circle_id = other.id
    event.event_date = swiss_today() + timedelta(days=5)  # Annas Termin liegt hinter allen anderen
    db.flush()

    found = svc.my_upcoming(db, _user(anna, "reader"), today=swiss_today())

    assert [item.id for item, _ in found] == [event.id]


def test_deadline_is_returned_as_swiss_wall_clock(db):
    """Die Oberfläche schneidet Datum und Uhrzeit aus dem ISO-Text des Anmeldeschlusses (slice): der Text muss
    die Schweizer Wanduhrzeit tragen, nicht UTC - sonst zeigt das Formular nach dem Neuladen 16:30 statt 17:30
    und jedes erneute Speichern schiebt den Schluss um eine Stunde (Sommer: zwei)."""
    import json

    tenant, circle, event, anna, beat, carla = _org(db)
    for naive in (datetime(2027, 1, 20, 17, 30), datetime(2027, 7, 20, 17, 30)):
        routes.put_attendance_settings(
            event.public_id, AttendanceSettingsUpdate(rsvp_deadline_at=naive), db=db, user=_user(beat, "writer"),
        )
        db.refresh(event)  # wie ein späterer Abruf: Wert kommt aus der Datenbank
        view = routes.get_event_attendance(event.public_id, db=db, user=_user(beat, "writer"))
        shown = json.loads(view.model_dump_json())["rsvp_deadline_at"]
        assert shown[:16] == naive.strftime("%Y-%m-%dT%H:%M"), shown
