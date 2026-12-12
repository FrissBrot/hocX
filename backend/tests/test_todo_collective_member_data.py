"""Sammelpendenz, Daten je Person (1.15 Paket B «Pendenzen neu»): Anlass, «öffnet am», laufende Busse.

- Termin-Abgabe: je Person Anlass-Bezeichnung und -Datum, «öffnet am» nur bei noch nicht offenem Fenster.
- Laufende Busse: Flag mit Bussen-Schalter an; der Betrag nur mit Kassen-/Berichtsrecht (Entscheid 9);
  Schalter aus = keine Bussen-Spur.
- Sichtbarkeit: nur die Eltern-Pendenz trägt Personen und diese Felder; fremde Mandanten fliessen nie ein.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from app.api.routes import todos as todo_routes
from app.models import ProtocolTodo
from app.services import todo_collective_service
from app.services.submission_service import local_today
from tests.factories import make_current_user, make_event, make_participant, make_tenant
from tests.test_todo_collective_due_fines import (  # noqa: F401  (org ist die Fixture)
    FEATURES,
    _child,
    _event,
    _event_submission,
    _list_item,
    _parent,
    _set_parent_fine,
    _sync,
    org,
)


def _members(db, org, parent) -> dict:
    return {member.name: member for member in _list_item(db, org, parent.id).collective_members}


def test_event_submission_gives_occasion_and_opens_on(db, org):
    today = local_today()
    _event(db, org, org["Lea"], 5)    # Fenster ab 30 Tage vorher: offen
    _event(db, org, org["Nico"], 45)  # öffnet in 15 Tagen
    parent = _parent(db, _event_submission(db, org))

    members = _members(db, org, parent)
    lea, nico = members["Lea"], members["Nico"]
    assert (lea.occasion_title, lea.occasion_date, lea.opens_on) == ("Anlass Lea", today + timedelta(days=5), None)
    assert (nico.occasion_title, nico.occasion_date, nico.opens_on) == ("Anlass Nico", today + timedelta(days=45), today + timedelta(days=15))


def test_collective_without_submission_has_no_occasion(db, org):
    from tests.test_todo_collective_due_fines import _status_id
    from app.api.routes import todos as routes
    from app.schemas.protocol import TodoCollectiveCreate
    from app.services.task_package_service import set_todo_assignees

    todo = ProtocolTodo(tenant_id=org["tenant"].id, protocol_element_block_id=None, sort_index=0, task="Kurs", todo_status_id=_status_id(db, "open"), due_date=local_today())
    db.add(todo)
    db.flush()
    set_todo_assignees(db, todo, [org["Lea"].id])
    routes.convert_todo_to_collective(todo.public_id, TodoCollectiveCreate(), db=db, user=org["admin"])
    db.expire_all()
    [member] = _list_item(db, org, todo.id).collective_members
    assert (member.occasion_title, member.occasion_date, member.opens_on, member.fine_running) == (None, None, None, False)


def test_running_fine_flag_and_amount_need_a_right(db, org):
    _event(db, org, org["Lea"], -2)
    _event(db, org, org["Nico"], 5)
    parent = _parent(db, _event_submission(db, org))
    _set_parent_fine(db, org, parent)

    # Ohne Kassen-/Berichtsrecht: nur das Flag
    plain = make_current_user(org["tenant"].id, role="viewer", features=FEATURES, permissions=frozenset({"meetings.read"}))
    todo_routes.fine_amounts_for_request(db, plain)
    members = _members(db, org, parent)
    assert (members["Lea"].fine_running, members["Lea"].fine_running_amount) == (True, None)
    assert (members["Nico"].fine_running, members["Nico"].fine_running_amount) == (False, None)

    # Ohne Aufruf der Route (Kalender-Feed u. Ä.) ebenfalls kein Betrag
    db.info.pop(todo_collective_service.FINE_AMOUNTS_KEY, None)
    assert _members(db, org, parent)["Lea"].fine_running_amount is None

    # Mit Recht: Betrag
    todo_routes.fine_amounts_for_request(db, org["admin"])
    members = _members(db, org, parent)
    assert (members["Lea"].fine_running, members["Lea"].fine_running_amount) == (True, Decimal("5.00"))
    assert members["Nico"].fine_running_amount is None


def test_fine_switch_off_leaves_no_trace(db, org):
    _event(db, org, org["Lea"], -2)
    parent = _parent(db, _event_submission(db, org))
    _set_parent_fine(db, org, parent)
    org["tenant"].fines_enabled = False
    db.flush()
    todo_routes.fine_amounts_for_request(db, org["admin"])
    lea = _members(db, org, parent)["Lea"]
    assert (lea.fine_running, lea.fine_running_amount) == (None, None)


def test_closed_member_has_no_running_fine(db, org):
    from tests.test_submission_internal import _upload_event

    event = _event(db, org, org["Lea"], -2)
    assignment = _event_submission(db, org)
    parent = _parent(db, assignment)
    _set_parent_fine(db, org, parent)
    _upload_event(db, org, assignment, event)
    _sync(db, assignment)
    todo_routes.fine_amounts_for_request(db, org["admin"])
    lea = _members(db, org, parent)["Lea"]
    assert (lea.fine_running, lea.fine_running_amount) == (False, None)  # eingefroren, nicht mehr «läuft»


def test_member_holder_sees_neither_names_nor_new_fields(db, org):
    _event(db, org, org["Lea"], -2)
    _event(db, org, org["Nico"], 45)
    parent = _parent(db, _event_submission(db, org))
    child = _list_item(db, org, _child(db, parent, org["Nico"]).id)
    assert child.collective_members is None
    assert (child.collective_total, child.collective_done) == (2, 0)


def test_foreign_tenant_data_never_flows_in(db, org):
    other = make_tenant(db, "Fremder Verein")
    stranger = make_participant(db, other.id, display_name="Fremd")
    foreign_event = make_event(db, other.id, title="Fremder Anlass", event_date=local_today() + timedelta(days=45))
    foreign_event.tag = "Bericht"
    foreign_event.leadership_ids = [stranger.id]
    db.flush()
    _event(db, org, org["Lea"], 5)
    assignment = _event_submission(db, org)
    parent = _parent(db, assignment)

    # Abgabe eines anderen Mandanten an die Pendenz geklemmt: kein Anlass, keine Fenster aus fremden Daten
    from app.models import SubmissionAssignment

    foreign = SubmissionAssignment(
        tenant_id=other.id, title="Fremd", public_slug="fremd", source_type="events", tag_filter="Bericht",
        offset_days_before=30, offset_days_after=0, access_mode="internal", responsible_participant_source="leadership_ids",
    )
    db.add(foreign)
    db.flush()
    lea = _child(db, parent, org["Lea"])
    lea.submission_assignment_id = foreign.id
    db.flush()
    db.expire_all()
    member = _members(db, org, parent)["Lea"]
    assert (member.occasion_title, member.occasion_date, member.opens_on) == (None, None, None)
    assert "Fremd" not in {m.name for m in _list_item(db, org, parent.id).collective_members}
