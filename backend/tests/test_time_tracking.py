"""Zeiterfassung (1.19 P6): Rechte/Feature, Tätigkeiten und Sätze, Rundung und Satz als Snapshot, Statusfluss
mit Freigabe (keine Selbstfreigabe), Korrektur, Guards (Projekt sichtbar/laufend/«Zeit an», Zukunft, gesperrter
Monat), Datenbank-Guard (Freigabe, Verrechnung, Sperre), Sicht und Satz-Sichtbarkeit, Auswertung mit
unabhängiger Nachrechnung (Fraction), verschlüsselter Export, Mandantentrennung (Routen + RLS), Auskunft,
Export/Import/Klon.

Nur erfundene Testdaten. Läuft in der äusseren Testtransaktion (conftest.db).
"""
from __future__ import annotations

import io
import uuid
from contextlib import contextmanager
from datetime import date, time, timedelta
from fractions import Fraction

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.routes import projects as project_routes
from app.api.routes import time_tracking as routes
from app.core.permissions import SYSTEM_ROLE_PERMISSIONS, P
from app.core.tenant_scope import bind_tenant_scope
from app.models import Circle
from app.models.project_entities import Project, ProjectType
from app.models.time_entities import ActivityType, TimeEntry, TimeSettings
from app.schemas import project as project_sch
from app.schemas import time_tracking as sch
from app.services import time_math, time_service as svc
from app.services.data_export import personal
from tests.factories import DEFAULT_TEST_FEATURES, make_app_user, make_current_user, make_participant, make_tenant

FEATURES = DEFAULT_TEST_FEATURES | {"projects", "time_tracking", "business_partners"}
PROJ = {P.PROJECTS_READ.value, P.PROJECTS_MANAGE.value}
TRACK = frozenset({P.PROJECTS_READ.value, P.TIME_TRACK.value})
TRACK_EVENTS = TRACK | {P.MEETINGS_READ.value}
LEAD = frozenset(PROJ | {P.TIME_TRACK.value, P.TIME_APPROVE.value})
ALL = frozenset(PROJ | {P.TIME_TRACK.value, P.TIME_APPROVE.value, P.TIME_READ_ALL.value, P.TIME_MANAGE.value, P.PARTNERS_READ.value})
MANAGE = frozenset({P.TIME_MANAGE.value, P.PROJECTS_READ.value})


def _user(tenant_id: int, permissions, *, user_id: int, features=FEATURES, level: int | None = None):
    user = make_current_user(tenant_id, user_id=user_id, permissions=frozenset(permissions), features=features, max_classification=level)
    user.mfa_verified = True
    return user


def _yesterday() -> date:
    return svc.today() - timedelta(days=1)


@pytest.fixture
def org(db):
    """Organisation mit Leitung (Anna), Stellvertretung (Beat), Mitarbeiterin (Carla), Helfer ohne Login (Dino),
    Kundenauftrag-Projekt mit «Zeit an» und eine Tätigkeit zu 120.00 je Stunde."""
    tenant = make_tenant(db, "Zeit Verein")
    anna = make_app_user(db, email="p6-anna@example.com", tenant_id=tenant.id, role_code="writer")
    beat = make_app_user(db, email="p6-beat@example.com", tenant_id=tenant.id, role_code="writer", first_name="Beat")
    carla = make_app_user(db, email="p6-carla@example.com", tenant_id=tenant.id, role_code="reader", first_name="Carla")
    dino = make_participant(db, tenant.id, display_name="Dino Helfer")
    admin = _user(tenant.id, ALL, user_id=anna.id)
    project = project_routes.create_project(project_sch.ProjectCreate(
        title="Kundenauftrag Müller", type_id=_type(db, tenant.id, "customer_order").public_id,
        leader_id=anna.public_id, deputy_id=beat.public_id), db=db, user=admin)
    activity = routes.create_activity(sch.ActivityCreate(name="Beratung", rate_rappen=12000), db=db, user=admin)
    return {"tenant": tenant, "anna": anna, "beat": beat, "carla": carla, "dino": dino, "project": project, "activity": activity}


def _type(db, tenant_id: int, key: str) -> ProjectType:
    return db.scalar(select(ProjectType).where(ProjectType.tenant_id == tenant_id, ProjectType.system_key == key))


def _entry(db, user, org, **values):
    payload = {"project_id": org["project"].id, "activity_id": org["activity"].id, "work_date": _yesterday(), "minutes": 50, **values}
    return routes.create_entry(sch.EntryCreate(**payload), db=db, user=user)


def _carla(org, permissions=TRACK):
    return _user(org["tenant"].id, permissions, user_id=org["carla"].id)


def _anna(org, permissions=LEAD):
    return _user(org["tenant"].id, permissions, user_id=org["anna"].id)


def _beat(org, permissions=LEAD):
    return _user(org["tenant"].id, permissions, user_id=org["beat"].id)


def _audit(db, tenant_id: int, action: str) -> list[dict]:
    return [row[0] or {} for row in db.execute(
        text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"), {"t": tenant_id, "a": action})]


def _db_rejects(db, statement, params, code: str | None = None) -> None:
    connection = db.connection()
    connection.execute(text("SAVEPOINT p6_check"))
    with pytest.raises(DBAPIError) as exc:
        connection.execute(statement, params)
    connection.execute(text("ROLLBACK TO SAVEPOINT p6_check"))
    if code:
        assert code in str(exc.value)


def _row(db, public_id) -> TimeEntry:
    db.expire_all()
    return db.scalar(select(TimeEntry).where(TimeEntry.public_id == public_id))


def _require_approval(db, org, required: bool = True) -> None:
    row = _type(db, org["tenant"].id, "customer_order")
    row.approval_required = required
    db.flush()


def _list(db, user, **kwargs):
    params = {"date_from": None, "date_to": None, "project_id": None, "person_id": None, "status": None, "mine": False,
              "limit": 100, "offset": 0}
    params.update(kwargs)
    return routes.list_entries(**params, db=db, user=user)


def _report(db, user, **kwargs):
    params = {"group_by": "project", "date_from": None, "date_to": None, "project_id": None, "person_id": None, "status": None}
    params.update(kwargs)
    return routes.time_report(**params, db=db, user=user)


# ── Rechte, Feature ──────────────────────────────────────────────────────


def test_standard_roles_get_time_rights():
    assert {P.TIME_TRACK, P.TIME_APPROVE, P.TIME_READ_ALL, P.TIME_MANAGE} <= SYSTEM_ROLE_PERMISSIONS["president"]
    assert {P.TIME_TRACK, P.TIME_APPROVE} <= SYSTEM_ROLE_PERMISSIONS["writer"]
    assert not {P.TIME_READ_ALL, P.TIME_MANAGE} & SYSTEM_ROLE_PERMISSIONS["writer"]
    for role in ("kassier", "reader"):
        assert not {P.TIME_TRACK, P.TIME_APPROVE, P.TIME_READ_ALL, P.TIME_MANAGE} & SYSTEM_ROLE_PERMISSIONS[role], role


def test_routes_need_permission_and_feature(db, org):
    tenant = org["tenant"]
    with pytest.raises(HTTPException) as denied:
        _list(db, _user(tenant.id, {P.PROJECTS_READ.value}, user_id=org["carla"].id))
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as no_feature:
        _list(db, _user(tenant.id, TRACK, user_id=org["carla"].id, features=FEATURES - {"time_tracking"}))
    assert no_feature.value.status_code == 403
    with pytest.raises(HTTPException) as no_manage:
        routes.create_activity(sch.ActivityCreate(name="Reise"), db=db, user=_anna(org))
    assert no_manage.value.status_code == 403
    with pytest.raises(HTTPException) as no_approve:
        routes.approve_entries(sch.BatchRequest(entry_ids=[uuid.uuid4()]), db=db, user=_carla(org))
    assert no_approve.value.status_code == 403
    with pytest.raises(HTTPException) as no_export:
        routes.export_entries(sch.ExportRequest(password="geheim-genug-123"), db=db, user=_carla(org))
    assert no_export.value.status_code == 403


# ── Tätigkeiten und Sätze ────────────────────────────────────────────────


def test_activities_crud_and_rate_visibility(db, org):
    manager = _user(org["tenant"].id, MANAGE, user_id=org["anna"].id)
    with pytest.raises(HTTPException) as taken:
        routes.create_activity(sch.ActivityCreate(name="beratung"), db=db, user=manager)
    assert taken.value.detail["code"] == "time_name_taken"
    updated = routes.update_activity(org["activity"].id, sch.ActivityUpdate(rate_rappen=13000, lock_version=1), db=db, user=manager)
    assert updated.rate_rappen == 13000 and updated.lock_version == 2
    assert _audit(db, org["tenant"].id, "activity_type.updated")[-1] == {"fields": ["rate_rappen"], "rate_from": 12000, "rate_to": 13000}
    # Grundsatz nur für Einrichtung/«Alle Zeiten», nicht für Erfassende
    assert routes.list_activities(include_archived=False, db=db, user=_carla(org))[0].rate_rappen is None
    assert routes.list_activities(include_archived=False, db=db, user=manager)[0].rate_rappen == 13000
    _entry(db, _carla(org), org)
    with pytest.raises(HTTPException) as in_use:
        routes.delete_activity(org["activity"].id, db=db, user=manager)
    assert in_use.value.detail["code"] == "time_activity_in_use"
    routes.archive_activity(org["activity"].id, db=db, user=manager)
    with pytest.raises(HTTPException) as archived:
        _entry(db, _carla(org), org)
    assert archived.value.detail["code"] == "time_activity_archived"


def test_rate_resolution_priority_and_history(db, org):
    """Projekt vor Partner vor Grundsatz-Historie vor Grundsatz; je Stufe die jüngste gültige Zeile."""
    from app.services import business_partner_service

    tenant = org["tenant"]
    admin = _user(tenant.id, ALL, user_id=org["anna"].id)
    partner = business_partner_service.create(db, tenant_id=tenant.id, kind="organization", values={"name": "Müller AG"},
                                              roles={"customer"}, actor=None)
    project_row = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    project_row.partner_id = partner.id
    db.flush()
    activity_row = db.scalar(select(ActivityType).where(ActivityType.public_id == org["activity"].id))
    d = date(2026, 3, 15)
    assert svc.resolve_rate(db, activity_row, project_row, d) == 12000
    for valid_from, rate, scope in ((date(2026, 1, 1), 12500, {}), (date(2026, 4, 1), 13000, {}),
                                    (date(2026, 2, 1), 11000, {"partner_id": partner.public_id}),
                                    (date(2026, 3, 16), 9000, {"project_id": org["project"].id})):
        routes.create_rate(org["activity"].id, sch.RateCreate(valid_from=valid_from, rate_rappen=rate, **scope), db=db, user=admin)
    assert svc.resolve_rate(db, activity_row, project_row, date(2025, 12, 31)) == 12000
    assert svc.resolve_rate(db, activity_row, project_row, date(2026, 1, 20)) == 12500
    assert svc.resolve_rate(db, activity_row, project_row, d) == 11000           # Partner vor Grundsatz
    assert svc.resolve_rate(db, activity_row, project_row, date(2026, 3, 16)) == 9000  # Projekt vor allem
    with pytest.raises(HTTPException) as duplicate:
        routes.create_rate(org["activity"].id, sch.RateCreate(valid_from=date(2026, 1, 1), rate_rappen=1), db=db, user=admin)
    assert duplicate.value.detail["code"] == "time_rate_exists"
    with pytest.raises(HTTPException) as both:
        routes.create_rate(org["activity"].id, sch.RateCreate(valid_from=date(2026, 5, 1), rate_rappen=1, project_id=org["project"].id,
                                                              partner_id=partner.public_id), db=db, user=admin)
    assert both.value.detail["code"] == "time_rate_one_scope"
    assert len(routes.list_rates(org["activity"].id, db=db, user=admin)) == 4


def test_pick_rate_ignores_other_projects_and_partners():
    from types import SimpleNamespace as Row

    rows = [Row(project_id=99, partner_id=None, valid_from=date(2026, 1, 1), rate_rappen=1),
            Row(project_id=None, partner_id=98, valid_from=date(2026, 1, 1), rate_rappen=2),
            Row(project_id=None, partner_id=None, valid_from=date(2026, 1, 1), rate_rappen=3),
            Row(project_id=None, partner_id=None, valid_from=date(2026, 2, 1), rate_rappen=4)]
    assert svc.pick_rate(rows, project_id=1, partner_id=None, base_rate=5) == 4
    assert svc.pick_rate(rows, project_id=1, partner_id=98, base_rate=5) == 2
    assert svc.pick_rate(rows, project_id=99, partner_id=98, base_rate=5) == 1
    assert svc.pick_rate([], project_id=1, partner_id=None, base_rate=5) == 5
    # Historie je Stufe: jüngste gültige Zeile; Partner-Zeile ohne Partner am Projekt zählt nicht
    history = [Row(project_id=1, partner_id=None, valid_from=date(2026, 1, 1), rate_rappen=10),
               Row(project_id=1, partner_id=None, valid_from=date(2026, 3, 1), rate_rappen=11),
               Row(project_id=None, partner_id=98, valid_from=date(2026, 6, 1), rate_rappen=12)]
    assert svc.pick_rate(history, project_id=1, partner_id=98, base_rate=5) == 11
    assert svc.pick_rate(history[2:], project_id=1, partner_id=None, base_rate=5) == 5


# ── Erfassen: Rundung, Snapshot, Guards ──────────────────────────────────


def test_create_rounds_and_snapshots(db, org):
    created = _entry(db, _carla(org), org, minutes=52, description="Offerte")
    assert (created.minutes, created.rounded_minutes, created.rounding_unit, created.status) == (52, 45, 15, "draft")
    assert created.person.name == "Carla User" and created.rate_rappen is None
    row = _row(db, created.id)
    assert row.rate_rappen == 12000 and row.entered_by == org["carla"].id
    # Organisation stellt auf 6 Minuten um: neue Einträge mit 6, bestehende behalten 15
    routes.update_time_settings(sch.TimeSettingsUpdate(rounding_unit=6, lock_version=0), db=db,
                                user=_user(org["tenant"].id, MANAGE, user_id=org["anna"].id))
    second = _entry(db, _carla(org), org, minutes=52)
    assert (second.rounded_minutes, second.rounding_unit) == (54, 6)
    assert _row(db, created.id).rounding_unit == 15
    # Von/bis/Pause
    span = _entry(db, _carla(org), org, minutes=None, start_time=time(8, 0), end_time=time(12, 10), break_minutes=20)
    assert span.minutes == 230
    details = _audit(db, org["tenant"].id, "time_entry.created")
    assert details[0] == {"project_id": row.project_id, "minutes": 52, "for_other": False} and "Offerte" not in str(details)


def test_create_guards(db, org):
    carla = _carla(org)
    cases = [
        ({"work_date": svc.today() + timedelta(days=1)}, "time_date_in_future"),
        ({"minutes": None, "start_time": time(9, 0), "end_time": time(8, 0)}, "time_end_before_start"),
        ({"minutes": 30, "start_time": time(9, 0), "end_time": time(10, 0)}, "time_span_mismatch"),
        ({"minutes": None, "break_minutes": 10}, "time_span_incomplete"),
        ({"project_id": uuid.uuid4()}, "time_project_not_found"),
        ({"activity_id": uuid.uuid4()}, "time_activity_not_found"),
        ({"person_id": org["dino"].public_id}, "time_person_not_found"),  # Carla leitet das Projekt nicht
    ]
    for values, code in cases:
        with pytest.raises(HTTPException) as exc:
            _entry(db, carla, org, **values)
        assert exc.value.detail["code"] == code, code
    # Projektart ohne «Zeit an»
    admin = _user(org["tenant"].id, ALL, user_id=org["anna"].id)
    general = project_routes.create_project(project_sch.ProjectCreate(title="Intern"), db=db, user=admin)
    with pytest.raises(HTTPException) as off:
        _entry(db, carla, org, project_id=general.id)
    assert off.value.detail["code"] == "time_time_off_for_project"
    # Pausiertes / abgeschlossenes Projekt
    project_routes.set_project_status(org["project"].id, project_sch.ProjectStatusUpdate(status="paused", lock_version=1), db=db, user=admin)
    with pytest.raises(HTTPException) as paused:
        _entry(db, carla, org)
    assert paused.value.detail["code"] == "time_project_not_open"


def test_project_with_circle_hides_it_for_tracking(db, org):
    tenant = org["tenant"]
    circle = Circle(tenant_id=tenant.id, name="Kernteam")
    db.add(circle)
    db.flush()
    row = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    row.circle_id = circle.id
    db.flush()
    with pytest.raises(HTTPException) as hidden:
        _entry(db, _carla(org), org)
    assert hidden.value.status_code == 404
    # Leitung sieht ihr Projekt trotz Kreis
    assert _entry(db, _anna(org), org).status == "draft"


def test_entry_for_person_without_login(db, org):
    created = _entry(db, _anna(org), org, person_id=org["dino"].public_id, minutes=120)
    assert created.person.name == "Dino Helfer" and created.entered_by_other is True
    assert _audit(db, org["tenant"].id, "time_entry.created")[-1]["for_other"] is True
    with pytest.raises(HTTPException) as with_login:
        _entry(db, _anna(org), org, person_id=org["carla"].public_id)
    assert with_login.value.detail["code"] == "time_person_not_found"  # dieselbe 404 wie unbekannt (kein Orakel)
    # Stellvertretung darf den Eintrag bearbeiten und freigeben (Anna hat ihn erfasst: keine Selbstfreigabe)
    _require_approval(db, org)
    routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=_anna(org))
    with pytest.raises(HTTPException) as self_approval:
        routes.approve_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=_anna(org))
    assert self_approval.value.detail["code"] == "time_self_approval"
    assert routes.approve_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=_beat(org)).count == 1
    # Fremde Organisation: dieselbe 404
    other = make_tenant(db, "Zeit Fremd")
    stranger = make_participant(db, other.id, display_name="Fremd")
    with pytest.raises(HTTPException) as foreign:
        _entry(db, _anna(org), org, person_id=stranger.public_id)
    assert foreign.value.status_code == 404


def test_other_leader_cannot_edit_proxy_entry_and_then_approve(db, org):
    """Security-Review P6 M1: die Stellvertretung ändert keinen Eintrag, den die Leitung für jemanden erfasst hat;
    wer einreicht, gibt nicht selbst frei."""
    _require_approval(db, org)
    created = _entry(db, _anna(org), org, person_id=org["dino"].public_id, minutes=120)
    with pytest.raises(HTTPException) as foreign_edit:
        routes.update_entry(created.id, sch.EntryUpdate(minutes=600, lock_version=1), db=db, user=_beat(org))
    assert foreign_edit.value.status_code == 403
    routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=_anna(org))
    row = _row(db, created.id)
    assert row.submitted_by == org["anna"].id
    row.entered_by = None  # z. B. Konto der Erfassenden gelöscht: Einreichende bleibt «selbst»
    db.flush()
    with pytest.raises(HTTPException) as self_submit:
        routes.approve_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=_anna(org))
    assert self_submit.value.detail["code"] == "time_self_approval"


def test_entries_on_hidden_project_show_no_title_and_take_no_changes(db, org):
    """Security-Review P6 L4: eigene Zeit bleibt sichtbar, der Projekttitel nicht; Ändern verlangt die Sicht."""
    carla = _carla(org)
    created = _entry(db, carla, org)
    circle = Circle(tenant_id=org["tenant"].id, name="Nur Leitung")
    db.add(circle)
    db.flush()
    db.scalar(select(Project).where(Project.public_id == org["project"].id)).circle_id = circle.id
    db.flush()
    assert routes.get_entry(created.id, db=db, user=carla).project is None
    assert _report(db, carla).groups[0].key is None
    with pytest.raises(HTTPException) as hidden:
        routes.update_entry(created.id, sch.EntryUpdate(minutes=10, lock_version=1), db=db, user=carla)
    assert hidden.value.status_code == 404
    with pytest.raises(HTTPException) as hidden_submit:
        routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=carla)
    assert hidden_submit.value.status_code == 404


def test_base_rates_only_for_manage_and_read_all(db, org):
    assert routes.list_activities(include_archived=False, db=db, user=_beat(org))[0].rate_rappen is None
    reader = _user(org["tenant"].id, {P.PROJECTS_READ.value, P.TIME_READ_ALL.value}, user_id=org["beat"].id)
    assert routes.list_activities(include_archived=False, db=db, user=reader)[0].rate_rappen == 12000


# ── Statusfluss ──────────────────────────────────────────────────────────


def test_submit_without_approval_type_approves_directly(db, org):
    created = _entry(db, _carla(org), org)
    result = routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=_carla(org))
    assert (result.submitted, result.approved) == (0, 1)
    row = _row(db, created.id)
    assert row.status == "approved" and row.decided_by is None and row.decided_at is not None
    assert _audit(db, org["tenant"].id, "time_entry.submitted")[-1] == {"auto_approved": True}


def test_approval_flow_reject_edit_resubmit(db, org):
    _require_approval(db, org)
    carla = _carla(org)
    created = _entry(db, carla, org, minutes=50)
    routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=carla)
    with pytest.raises(HTTPException) as frozen:
        routes.update_entry(created.id, sch.EntryUpdate(minutes=30, lock_version=2), db=db, user=carla)
    assert frozen.value.detail["code"] == "time_not_editable"
    with pytest.raises(HTTPException) as foreign_approver:
        routes.approve_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=_carla(org, TRACK | {P.TIME_APPROVE.value}))
    assert foreign_approver.value.status_code == 403
    with pytest.raises(HTTPException) as no_reason:
        routes.reject_entries(sch.RejectRequest(entry_ids=[created.id], reason="  "), db=db, user=_anna(org))
    assert no_reason.value.detail["code"] == "time_required"
    routes.reject_entries(sch.RejectRequest(entry_ids=[created.id], reason="Bitte Tätigkeit präzisieren"), db=db, user=_anna(org))
    row = _row(db, created.id)
    assert row.status == "rejected" and row.reject_reason
    assert "präzisieren" not in str(_audit(db, org["tenant"].id, "time_entry.rejected"))
    edited = routes.update_entry(created.id, sch.EntryUpdate(minutes=40, lock_version=row.lock_version), db=db, user=carla)
    assert edited.status == "draft" and edited.reject_reason is None and edited.rounded_minutes == 45
    routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=carla)
    routes.withdraw_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=carla)
    assert _row(db, created.id).status == "draft"
    routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=carla)
    assert routes.approve_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=_beat(org)).count == 1
    row = _row(db, created.id)
    assert row.status == "approved" and row.decided_by == org["beat"].id
    with pytest.raises(HTTPException) as delete_approved:
        routes.delete_entry(created.id, db=db, user=carla)
    assert delete_approved.value.detail["code"] == "time_not_editable"


def test_leader_cannot_approve_own_time(db, org):
    _require_approval(db, org)
    own = _entry(db, _anna(org), org)
    routes.submit_entries(sch.BatchRequest(entry_ids=[own.id]), db=db, user=_anna(org))
    with pytest.raises(HTTPException) as self_approval:
        routes.approve_entries(sch.BatchRequest(entry_ids=[own.id]), db=db, user=_anna(org))
    assert self_approval.value.detail["code"] == "time_self_approval"
    assert svc.SELF_APPROVAL_ALLOWED is False


def test_abilities_follow_the_write_rules(db, org):
    """can_edit/can_decide/can_correct (Benutzerführung der Freigabe-Ansicht) entsprechen den Schreibwegen:
    keine Selbstfreigabe, Leitung ändert fremde Entwürfe nicht, Korrektur nur nach Freigabe."""
    _require_approval(db, org)
    carla, anna = _carla(org), _anna(org)
    foreign = _entry(db, carla, org)
    own = _entry(db, anna, org)
    first = {item.id: item for item in _list(db, anna).items}
    assert (first[foreign.id].can_edit, first[foreign.id].can_decide) == (False, False)
    assert first[own.id].can_edit is True
    routes.submit_entries(sch.BatchRequest(entry_ids=[foreign.id]), db=db, user=carla)
    routes.submit_entries(sch.BatchRequest(entry_ids=[own.id]), db=db, user=anna)
    seen = {item.id: item for item in _list(db, anna).items}
    assert seen[foreign.id].can_decide is True and seen[foreign.id].can_edit is False
    assert seen[own.id].can_decide is False  # eigene Zeit: Vier-Augen
    assert _list(db, carla).items[0].can_decide is False
    routes.approve_entries(sch.BatchRequest(entry_ids=[foreign.id]), db=db, user=anna)
    approved = routes.get_entry(foreign.id, db=db, user=anna)
    assert (approved.can_correct, approved.can_decide, approved.can_edit) == (True, False, False)
    assert routes.get_entry(foreign.id, db=db, user=carla).can_correct is False


def test_batch_is_all_or_nothing(db, org):
    _require_approval(db, org)
    carla = _carla(org)
    first, second = _entry(db, carla, org), _entry(db, carla, org)
    routes.submit_entries(sch.BatchRequest(entry_ids=[first.id]), db=db, user=carla)
    with pytest.raises(HTTPException) as mixed:
        routes.approve_entries(sch.BatchRequest(entry_ids=[first.id, second.id]), db=db, user=_anna(org))
    assert mixed.value.detail["code"] == "time_not_submitted"
    assert _row(db, first.id).status == "submitted"


def test_rate_snapshot_is_fixed_at_approval(db, org):
    _require_approval(db, org)
    carla = _carla(org)
    created = _entry(db, carla, org, minutes=60)
    routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=carla)
    manager = _user(org["tenant"].id, MANAGE, user_id=org["anna"].id)
    routes.create_rate(org["activity"].id, sch.RateCreate(valid_from=date(2000, 1, 1), rate_rappen=15000), db=db, user=manager)
    routes.approve_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=_beat(org))
    assert _row(db, created.id).rate_rappen == 15000  # beim Freigeben neu bestimmt
    routes.create_rate(org["activity"].id, sch.RateCreate(valid_from=date(2001, 1, 1), rate_rappen=1), db=db, user=manager)
    assert _row(db, created.id).rate_rappen == 15000  # danach eingefroren


def test_correction_needs_reason_and_is_audited(db, org):
    carla = _carla(org)
    created = _entry(db, carla, org, minutes=50)
    routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=carla)
    row = _row(db, created.id)
    with pytest.raises(HTTPException) as by_owner:
        routes.correct_entry(created.id, sch.EntryCorrect(minutes=20, reason="x", lock_version=row.lock_version), db=db, user=carla)
    assert by_owner.value.status_code == 403
    with pytest.raises(HTTPException) as no_reason:
        routes.correct_entry(created.id, sch.EntryCorrect(minutes=20, reason=" ", lock_version=row.lock_version), db=db, user=_anna(org))
    assert no_reason.value.detail["code"] == "time_required"
    corrected = routes.correct_entry(created.id, sch.EntryCorrect(minutes=20, reason="Doppelt erfasst", lock_version=row.lock_version),
                                     db=db, user=_anna(org))
    assert corrected.status == "approved" and corrected.rounded_minutes == 15 and corrected.correction_reason == "Doppelt erfasst"
    assert _audit(db, org["tenant"].id, "time_entry.corrected")[-1] == {"fields": ["minutes", "rounded_minutes"]}


def test_unit_switch_never_changes_existing_snapshot(db, org):
    """Rundungseinheit umstellen: Änderung nur am Text behält Einheit und gerundete Minuten (Entwurf und Korrektur);
    erst neue Minuten runden mit der neuen Einheit. Eine Korrektur ohne neue Eingabe ist keine Korrektur."""
    carla = _carla(org)
    draft = _entry(db, carla, org, minutes=52)
    approved = _entry(db, carla, org, minutes=52)
    routes.submit_entries(sch.BatchRequest(entry_ids=[approved.id]), db=db, user=carla)
    routes.update_time_settings(sch.TimeSettingsUpdate(rounding_unit=6, lock_version=0), db=db,
                                user=_user(org["tenant"].id, MANAGE, user_id=org["anna"].id))
    edited = routes.update_entry(draft.id, sch.EntryUpdate(description="Nur Text", lock_version=1), db=db, user=carla)
    assert (edited.rounding_unit, edited.rounded_minutes) == (15, 45)
    row = _row(db, approved.id)
    corrected = routes.correct_entry(approved.id, sch.EntryCorrect(description="Nur Text", reason="Text", lock_version=row.lock_version),
                                     db=db, user=_anna(org))
    assert (corrected.rounding_unit, corrected.rounded_minutes) == (15, 45)
    assert _audit(db, org["tenant"].id, "time_entry.corrected")[-1] == {"fields": ["description"]}
    row = _row(db, approved.id)
    same = routes.correct_entry(approved.id, sch.EntryCorrect(description="Nur Text", reason="nochmals", lock_version=row.lock_version),
                                db=db, user=_anna(org))
    assert same.correction_reason == "Text" and len(_audit(db, org["tenant"].id, "time_entry.corrected")) == 1
    rounded = routes.update_entry(draft.id, sch.EntryUpdate(minutes=52 + 1, lock_version=edited.lock_version), db=db, user=carla)
    assert (rounded.rounding_unit, rounded.rounded_minutes) == (6, 54)


# ── Datenbank-Guard ──────────────────────────────────────────────────────


def test_db_guard_freezes_approved_and_billed(db, org):
    carla = _carla(org)
    created = _entry(db, carla, org, minutes=50)
    routes.submit_entries(sch.BatchRequest(entry_ids=[created.id]), db=db, user=carla)
    entry_id = _row(db, created.id).id
    _db_rejects(db, text("UPDATE time_entry SET minutes = 10, rounded_minutes = 15 WHERE id = :id"), {"id": entry_id}, "time_entry_immutable")
    _db_rejects(db, text("UPDATE time_entry SET status = 'draft' WHERE id = :id"), {"id": entry_id}, "time_entry_immutable")
    _db_rejects(db, text("DELETE FROM time_entry WHERE id = :id"), {"id": entry_id}, "time_entry_immutable")
    # Verrechnen (P8) ist ein reiner Statuswechsel; danach ist alles fest, zurück nur → freigegeben
    db.execute(text("UPDATE time_entry SET status = 'billed', billed_at = now() WHERE id = :id"), {"id": entry_id})
    _db_rejects(db, text("UPDATE time_entry SET correction_reason = 'x', corrected_at = now(), minutes = 10, rounded_minutes = 15 "
                         "WHERE id = :id"), {"id": entry_id}, "time_entry_immutable")
    db.execute(text("UPDATE time_entry SET status = 'approved', billed_at = NULL WHERE id = :id"), {"id": entry_id})
    # Entscheid- und Korrekturspalten nur mit ihrem Übergang (Security-Review P6 L7)
    other = org["beat"].id
    for statement in ("UPDATE time_entry SET decided_by = :o WHERE id = :id", "UPDATE time_entry SET submitted_by = :o WHERE id = :id",
                      "UPDATE time_entry SET correction_reason = 'neu', corrected_by = :o WHERE id = :id",
                      "UPDATE time_entry SET reject_reason = 'x' WHERE id = :id"):
        _db_rejects(db, text(statement), {"id": entry_id, "o": other}, "time_entry_immutable")
    db.execute(text("UPDATE time_entry SET decided_by = NULL WHERE id = :id"), {"id": entry_id})  # SET NULL (Person gelöscht)
    # Entwurf → verrechnet ist verboten
    draft = _entry(db, carla, org)
    _db_rejects(db, text("UPDATE time_entry SET status = 'billed', billed_at = now(), decided_at = now() WHERE public_id = :id"),
                {"id": draft.id}, "time_entry_immutable")
    # Rundung muss zur Einheit passen (CHECK)
    _db_rejects(db, text("UPDATE time_entry SET rounded_minutes = 40 WHERE public_id = :id"), {"id": draft.id})


def test_project_with_time_cannot_be_deleted(db, org):
    _entry(db, _carla(org), org)
    with pytest.raises(HTTPException) as referenced:
        project_routes.delete_project(org["project"].id, db=db, user=_user(org["tenant"].id, ALL, user_id=org["anna"].id))
    assert referenced.value.detail["code"] == "project_referenced"


# ── Monatssperre ─────────────────────────────────────────────────────────


def test_month_lock_blocks_changes_but_allows_billing(db, org):
    carla = _carla(org)
    manager = _user(org["tenant"].id, MANAGE, user_id=org["anna"].id)
    month = date(2026, 1, 1)
    done = _entry(db, carla, org, work_date=date(2026, 1, 10))
    routes.submit_entries(sch.BatchRequest(entry_ids=[done.id]), db=db, user=carla)
    draft = _entry(db, carla, org, work_date=date(2026, 1, 11))
    with pytest.raises(HTTPException) as open_entries:
        routes.lock_month(sch.LockRequest(month=month), db=db, user=manager)
    assert open_entries.value.detail == {"code": "time_period_has_open_entries", "message": "Ungültige Angabe",
                                         "params": {"open": 1, "field": "month"}}
    routes.lock_month(sch.LockRequest(month=month, include_open=True), db=db, user=manager)
    assert _audit(db, org["tenant"].id, "time_period.locked")[-1] == {"month": "2026-01-01", "open_entries": 1}
    with pytest.raises(HTTPException) as locked_create:
        _entry(db, carla, org, work_date=date(2026, 1, 20))
    assert locked_create.value.detail["code"] == "time_period_locked"
    with pytest.raises(HTTPException) as locked_move:
        _entry(db, carla, org, work_date=date(2026, 2, 2))
        routes.update_entry(draft.id, sch.EntryUpdate(minutes=10, lock_version=1), db=db, user=carla)
    assert locked_move.value.detail["code"] == "time_period_locked"
    # Datenbank: dieselbe Sperre ohne Dienst
    _db_rejects(db, text("UPDATE time_entry SET description = 'x' WHERE public_id = :id"), {"id": draft.id}, "time_period_locked")
    _db_rejects(db, text("DELETE FROM time_entry WHERE public_id = :id"), {"id": draft.id}, "time_period_locked")
    done_id = _row(db, done.id).id
    db.execute(text("UPDATE time_entry SET status = 'billed', billed_at = now() WHERE id = :id"), {"id": done_id})
    # Person löschen bleibt möglich (SET NULL, Namens-Snapshot bleibt) - auch im gesperrten Monat
    db.execute(text("UPDATE time_entry SET person_user_id = NULL WHERE id = :id"), {"id": done_id})
    assert _row(db, done.id).person_name == "Carla User"
    with pytest.raises(HTTPException) as twice:
        routes.lock_month(sch.LockRequest(month=month), db=db, user=manager)
    assert twice.value.detail["code"] == "time_period_locked"
    routes.unlock_month(month, db=db, user=manager)
    assert _audit(db, org["tenant"].id, "time_period.unlocked")
    routes.update_entry(draft.id, sch.EntryUpdate(minutes=10, lock_version=1), db=db, user=carla)


# ── Sicht ────────────────────────────────────────────────────────────────


def test_visibility_and_amounts(db, org):
    tenant = org["tenant"]
    carla_entry = _entry(db, _carla(org), org, minutes=60)
    other = make_app_user(db, email="p6-eva@example.com", tenant_id=tenant.id, first_name="Eva")
    eva = _user(tenant.id, TRACK, user_id=other.id)
    with pytest.raises(HTTPException) as hidden:
        routes.get_entry(carla_entry.id, db=db, user=eva)
    assert hidden.value.status_code == 404
    assert _list(db, eva).total == 0
    # Leitung sieht den Eintrag mit Satz/Betrag, Carla ohne
    lead_view = routes.get_entry(carla_entry.id, db=db, user=_anna(org))
    assert lead_view.rate_rappen == 12000 and "amount_rappen" not in lead_view.model_dump()
    own_view = routes.get_entry(carla_entry.id, db=db, user=_carla(org))
    assert own_view.rate_rappen is None
    # «Alle Zeiten ansehen» sieht alle sichtbaren Projekte
    reader = _user(tenant.id, {P.PROJECTS_READ.value, P.TIME_READ_ALL.value}, user_id=other.id)
    assert _list(db, reader).total == 1
    # ... aber nicht ein Projekt mit Kreis, in dem sie nicht ist
    circle = Circle(tenant_id=tenant.id, name="Geheim")
    db.add(circle)
    db.flush()
    db.scalar(select(Project).where(Project.public_id == org["project"].id)).circle_id = circle.id
    db.flush()
    assert _list(db, reader).total == 0
    # die eigene Zeit bleibt immer sichtbar
    assert _list(db, _carla(org)).total == 1


# ── Auswertung ───────────────────────────────────────────────────────────


def test_report_matches_independent_recalculation(db, org):
    tenant = org["tenant"]
    admin = _user(tenant.id, ALL, user_id=org["anna"].id)
    travel = routes.create_activity(sch.ActivityCreate(name="Reise", rate_rappen=1001, billable_default=False), db=db, user=admin)
    carla = _carla(org)
    specs = [(52, org["activity"].id, None), (7, org["activity"].id, None), (15, travel.id, True), (15, travel.id, True),
             (40, travel.id, None), (95, org["activity"].id, False)]
    for minutes, activity_id, billable in specs:
        values = {"minutes": minutes, "activity_id": activity_id}
        if billable is not None:
            values["billable"] = billable
        _entry(db, carla, org, **values)
    rejected = _entry(db, _beat(org), org, minutes=600)
    _require_approval(db, org)
    routes.submit_entries(sch.BatchRequest(entry_ids=[rejected.id]), db=db, user=_beat(org))
    routes.reject_entries(sch.RejectRequest(entry_ids=[rejected.id], reason="falsch"), db=db, user=_anna(org))
    report = _report(db, admin, group_by="activity")
    # Unabhängig: Rohzeilen aus der Datenbank, eigene Rundung über Fraction, ohne Zurückgewiesenes
    rows = db.execute(text("SELECT activity_type_id, minutes, rounding_unit, rate_rappen, billable FROM time_entry "
                           "WHERE tenant_id = :t AND status <> 'rejected'"), {"t": tenant.id}).all()
    exact: dict[tuple, Fraction] = {}
    minutes_total = 0
    for activity_id, minutes, unit, rate, billable in rows:
        q = Fraction(minutes, unit)
        rounded = int(q + Fraction(1, 2)) * unit  # floor(x + ½), x > 0
        minutes_total += rounded
        if billable:
            exact[(activity_id, rate)] = exact.get((activity_id, rate), Fraction(0)) + Fraction(rounded * rate, 60)
    expected = sum(int(value + Fraction(1, 2)) for value in exact.values())
    assert report.minutes == minutes_total == 45 + 0 + 15 + 15 + 45 + 90
    assert report.amount_rappen == expected == 9000 + 501  # 45 min × 120.00 + 30 min × 10.01 (500.5 → 501)
    by_name = {group.key.name: group for group in report.groups}
    assert by_name["Beratung"].billable_minutes == 45 and by_name["Reise"].billable_minutes == 30
    assert _report(db, admin, group_by="project").amount_rappen == expected
    # Erfassende ohne Satz-Recht: nur Minuten
    own = _report(db, carla)
    assert own.amount_rappen is None and own.groups[0].amount_rappen is None and own.minutes == minutes_total
    by_person = _report(db, admin, group_by="person", status=["draft", "rejected"])
    assert {group.key.name for group in by_person.groups} == {"Carla User", "Beat User"}


def test_export_is_encrypted_and_audited_without_content(db, org):
    import pyzipper

    carla = _carla(org)
    _entry(db, carla, org, minutes=52, description="Offerte Müller")
    response = routes.export_entries(sch.ExportRequest(password="geheim-genug-123", encryption="zip"), db=db, user=_anna(org))
    assert response.media_type == "application/zip"
    with pyzipper.AESZipFile(io.BytesIO(response.body)) as archive:
        archive.setpassword(b"geheim-genug-123")
        content = archive.read(archive.namelist()[0]).decode("utf-8-sig")
    lines = [line.split(";") for line in content.strip().splitlines()]
    # Kein Betrag je Zeile (Rundung nur je Position, wie Auswertung und Rechnung)
    assert lines[0][:2] == ["Datum", "Person"] and lines[0][-1] == "Satz je Stunde" and "Betrag" not in lines[0]
    assert lines[1][1] == "Carla User" and lines[1][5:8] == ["52", "45", "0.75"] and lines[1][-1] == "120.00"
    details = _audit(db, org["tenant"].id, "time_entry.exported")[-1]
    assert details == {"rows": 1, "encrypted": True, "encryption": "zip", "amounts": True}
    with pytest.raises(Exception):
        sch.ExportRequest(password="kurz")


# ── Mandantentrennung ────────────────────────────────────────────────────


def test_foreign_tenant_ids_give_404(db, org):
    carla_entry = _entry(db, _carla(org), org)
    other = make_tenant(db, "Zeit Andere")
    intruder_row = make_app_user(db, email="p6-fremd@example.com", tenant_id=other.id)
    intruder = _user(other.id, ALL, user_id=intruder_row.id)
    calls = [
        lambda: routes.get_entry(carla_entry.id, db=db, user=intruder),
        lambda: routes.update_entry(carla_entry.id, sch.EntryUpdate(minutes=1, lock_version=1), db=db, user=intruder),
        lambda: routes.delete_entry(carla_entry.id, db=db, user=intruder),
        lambda: routes.submit_entries(sch.BatchRequest(entry_ids=[carla_entry.id]), db=db, user=intruder),
        lambda: routes.approve_entries(sch.BatchRequest(entry_ids=[carla_entry.id]), db=db, user=intruder),
        lambda: routes.reject_entries(sch.RejectRequest(entry_ids=[carla_entry.id], reason="x"), db=db, user=intruder),
        lambda: routes.correct_entry(carla_entry.id, sch.EntryCorrect(minutes=1, reason="x", lock_version=1), db=db, user=intruder),
        lambda: routes.update_activity(org["activity"].id, sch.ActivityUpdate(name="x", lock_version=1), db=db, user=intruder),
        lambda: routes.delete_activity(org["activity"].id, db=db, user=intruder),
        lambda: routes.list_rates(org["activity"].id, db=db, user=intruder),
        lambda: routes.create_rate(org["activity"].id, sch.RateCreate(valid_from=date(2026, 1, 1), rate_rappen=1), db=db, user=intruder),
        lambda: routes.create_entry(sch.EntryCreate(project_id=org["project"].id, activity_id=org["activity"].id,
                                                    work_date=_yesterday(), minutes=10), db=db, user=intruder),
        lambda: routes.get_entry(uuid.uuid4(), db=db, user=intruder),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    assert _list(db, intruder).total == 0
    assert _list(db, intruder, project_id=org["project"].id).total == 0
    assert _report(db, intruder).entries == 0
    assert routes.list_activities(include_archived=True, db=db, user=intruder) == []


@contextmanager
def _as_app(db: Session, tenant_id: int | None):
    db.flush()
    db.expire_all()
    db.execute(text("SET LOCAL ROLE hocx_app"))
    bind_tenant_scope(db, tenant_id)
    try:
        yield
    finally:
        bind_tenant_scope(db, None)
        db.execute(text("RESET ROLE"))
        db.expire_all()


def test_rls_hides_other_tenants_and_blocks_cross_tenant_rows(db, org):
    created = _entry(db, _carla(org), org)
    entry_id = _row(db, created.id).id
    other = make_tenant(db, "Zeit RLS")
    with _as_app(db, other.id):
        for table in ("time_entry", "activity_type", "activity_rate", "time_period_lock", "time_settings"):
            assert db.scalar(text(f"SELECT count(*) FROM {table} WHERE tenant_id = :t"), {"t": org["tenant"].id}) == 0  # sql-ok: feste Tabellennamen im Test
    with _as_app(db, org["tenant"].id):
        assert db.scalar(text("SELECT count(*) FROM time_entry WHERE id = :id"), {"id": entry_id}) == 1
    # Eintrag eines anderen Mandanten auf dieses Projekt: mandantengleicher Fremdschlüssel verhindert es
    project_id = db.scalar(select(Project.id).where(Project.public_id == org["project"].id))
    activity_id = db.scalar(select(ActivityType.id).where(ActivityType.public_id == org["activity"].id))
    _db_rejects(db, text(
        "INSERT INTO time_entry (tenant_id, person_name, project_id, activity_type_id, work_date, minutes, rounding_unit, rounded_minutes) "
        "VALUES (:t, 'X', :p, :a, '2026-01-05', 15, 15, 15)"), {"t": other.id, "p": project_id, "a": activity_id})


@pytest.mark.parametrize("role", ["hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"])
def test_service_roles_cannot_read_time_tables(db, role):
    for table in ("time_entry", "activity_type", "activity_rate", "time_period_lock", "time_settings"):
        assert db.scalar(text("SELECT has_table_privilege(:r, :t, 'SELECT')"), {"r": role, "t": f"public.{table}"}) is False, table


def test_guard_function_not_executable_by_public(db):
    public = db.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE p.proname = 'hocx_time_entry_guard' AND a.grantee = 0 AND a.privilege_type = 'EXECUTE')"))
    assert public is False


# ── Auskunft, Export/Import/Klon ─────────────────────────────────────────


def test_person_disclosure_lists_own_entries_without_rates(db, org):
    _entry(db, _carla(org), org, minutes=52, description="Offerte")
    rows = personal.collect(db, org["carla"])["time_entries"]
    assert len(rows) == 1 and rows[0]["minutes"] == 52 and rows[0]["rounded_minutes"] == 45
    assert "rate_rappen" not in rows[0] and rows[0]["project"].endswith("Kundenauftrag Müller")
    assert set(personal._SECTIONS["time_entries"]) == set(rows[0])
    assert personal.collect(db, org["beat"])["time_entries"] == []


def test_export_import_and_clone_carry_time(db, org):
    from app.services import tenant_clone_service as clone
    from app.services.tenant_export_service import FORMAT_VERSION, TenantExportService
    from app.services.tenant_import_service import TenantImportService
    from app.models import Tenant
    from app.models.time_entities import ActivityRate, TimePeriodLock

    tenant = org["tenant"]
    carla = _carla(org)
    entry = _entry(db, carla, org, minutes=None, start_time=time(8, 0), end_time=time(9, 0), break_minutes=8, work_date=date(2026, 1, 10))
    routes.submit_entries(sch.BatchRequest(entry_ids=[entry.id]), db=db, user=carla)
    manager = _user(tenant.id, ALL, user_id=org["anna"].id)
    routes.create_rate(org["activity"].id, sch.RateCreate(valid_from=date(2026, 1, 1), rate_rappen=9000, project_id=org["project"].id),
                       db=db, user=manager)
    routes.lock_month(sch.LockRequest(month=date(2026, 1, 1)), db=db, user=manager)
    # «Text ist Pflicht»/Wochen-Erinnerung (Migration 2430) reisen mit Export, Import und Klon
    routes.update_time_settings(sch.TimeSettingsUpdate(lock_version=0, text_required=True, week_reminder=False), db=db, user=manager)
    assert FORMAT_VERSION >= 20
    service = TenantExportService()
    service._user_cache = type("Cache", (), {"reference_for": staticmethod(lambda user_id: f"u{user_id}" if user_id else None)})()
    tables: dict = {}
    service._export_time(db, tenant.id, tables, include_entries=False)
    assert "time_entry" not in tables and len(tables["activity_type"]) == 1 and tables["activity_rate"] == []
    service._export_time(db, tenant.id, tables, include_entries=True)
    assert len(tables["time_entry"]) == 1 and len(tables["activity_rate"]) == 1 and len(tables["time_period_lock"]) == 1
    exported = tables["time_entry"][0]
    import json

    exported = json.loads(json.dumps(exported))  # wie das Archiv (Von/bis als Text)
    assert exported["start_time"] == "08:00:00"
    assert exported["person_user_id"] == f"u{org['carla'].id}" and "tenant_id" not in exported
    # Import: Zuordnungen dieses Imports, Einträge vor der Sperre
    target = make_tenant(db, "Zeit Import")
    project_target = Project(tenant_id=target.id, title="P", project_type_id=_type(db, target.id, "customer_order").id)
    db.add(project_target)
    db.flush()
    importer = TenantImportService.__new__(TenantImportService)
    importer.db = db
    importer.warnings = []
    importer._user_id_map = {}
    importer._partner_map = {}
    importer._project_map = {tables["time_entry"][0]["project_id"]: project_target.id}
    importer.user_cache = type("Cache", (), {"id_for": staticmethod(lambda reference: None)})()
    importer.manifest = {"tables": {**tables, "time_entry": [exported, {**exported, "rounded_minutes": 40, "id": 999}]}}
    importer._t = lambda name: importer.manifest["tables"].get(name, [])
    importer._import_time(target.id)
    imported = db.scalars(select(TimeEntry).where(TimeEntry.tenant_id == target.id)).all()
    assert len(imported) == 1 and imported[0].status == "approved" and imported[0].person_user_id is None
    assert imported[0].person_name == "Carla User" and imported[0].rounded_minutes == 45
    assert (imported[0].start_time, imported[0].end_time, imported[0].break_minutes) == (time(8, 0), time(9, 0), 8)
    assert db.scalar(select(TimePeriodLock).where(TimePeriodLock.tenant_id == target.id)) is not None
    assert len(db.scalars(select(ActivityRate).where(ActivityRate.tenant_id == target.id)).all()) == 1
    assert any("time_entry" in warning for warning in importer.warnings)  # Zeile mit falscher Rundung
    imported_settings = db.get(TimeSettings, target.id)
    assert (imported_settings.text_required, imported_settings.week_reminder) == (True, False)
    # Struktur-Klon: nur Konfiguration
    new_tenant = Tenant(name="Zeit Klon")
    db.add(new_tenant)
    db.flush()
    token = clone._PROJECT_MAP.set({})
    try:
        clone.TenantCloneService()._clone_time(db, tenant.id, new_tenant.id, participant_map=None)
    finally:
        clone._PROJECT_MAP.reset(token)
    assert db.scalar(select(ActivityType.name).where(ActivityType.tenant_id == new_tenant.id)) == "Beratung"
    cloned_settings = db.get(TimeSettings, new_tenant.id)
    assert (cloned_settings.text_required, cloned_settings.week_reminder) == (True, False)
    assert db.scalars(select(TimeEntry).where(TimeEntry.tenant_id == new_tenant.id)).all() == []
    assert db.scalars(select(ActivityRate).where(ActivityRate.tenant_id == new_tenant.id)).all() == []


def test_time_math_constants_match_migration():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "2010_time_tracking.py"
    spec = importlib.util.spec_from_file_location("m2010", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.MAX_RATE_RAPPEN == time_math.MAX_RATE_RAPPEN
    # Kassier/Leser: 2030_kassier_reader_rights (Vergleich in test_migration_2030_kassier_reader_rights.py)
    # Präsident/Kassier: billing.manage aus 2390_project_billing
    later_for_role = {"kassier": {"participants.read", "participants.contact_details", "projects.read", "billing.manage"},
                      "reader": {"projects.read"}, "president": {"billing.manage"}}
    for role, keys in module.SYSTEM_ROLES.items():
        assert set(keys) == {key.value for key in SYSTEM_ROLE_PERMISSIONS[role]} - later_for_role.get(role, set()), role


# ── Oberfläche P7: Vorschläge aus Terminen, Stundennachweis ──────────────


def _project_row(db, org) -> Project:
    return db.scalar(select(Project).where(Project.public_id == org["project"].id))


def test_suggestions_from_events_of_own_projects(db, org):
    from tests.factories import make_event

    carla = _carla(org, TRACK_EVENTS)
    day = _yesterday()
    project = _project_row(db, org)
    mine = make_event(db, org["tenant"].id, title="Bausitzung", event_date=day)
    mine.project_id, mine.start_time, mine.end_time, mine.participant_ids = project.id, time(9, 0), time(10, 30), [org["carla"].id]
    open_end = make_event(db, org["tenant"].id, title="Begehung", event_date=day)
    open_end.project_id, open_end.start_time, open_end.organizer_ids = project.id, time(14, 0), [org["carla"].id]
    other = make_event(db, org["tenant"].id, title="Fremder Termin", event_date=day)
    other.project_id, other.participant_ids = project.id, [org["anna"].id]
    no_project = make_event(db, org["tenant"].id, title="Ohne Projekt", event_date=day)
    no_project.participant_ids = [org["carla"].id]
    cancelled = make_event(db, org["tenant"].id, title="Abgesagt", event_date=day, is_cancelled=True)
    cancelled.project_id, cancelled.participant_ids = project.id, [org["carla"].id]
    db.flush()

    rows = routes.time_suggestions(date_from=day - timedelta(days=6), date_to=day, db=db, user=carla)
    by_title = {row.title: row for row in rows}
    assert set(by_title) == {"Bausitzung", "Begehung"}
    assert by_title["Bausitzung"].minutes == 90 and by_title["Begehung"].minutes is None
    assert by_title["Bausitzung"].project.id == org["project"].id
    # Schon erfasst (Zeit am Tag auf dem Projekt): kein Vorschlag mehr
    # Ohne Terminrecht keine Termintitel
    assert routes.time_suggestions(date_from=day, date_to=day, db=db, user=_carla(org)) == []
    _entry(db, carla, org, work_date=day)
    assert routes.time_suggestions(date_from=day, date_to=day, db=db, user=carla) == []
    # Zeitraum begrenzt, nur mit Erfassungsrecht
    with pytest.raises(HTTPException) as too_long:
        routes.time_suggestions(date_from=day - timedelta(days=40), date_to=day, db=db, user=carla)
    assert too_long.value.status_code == 422
    with pytest.raises(HTTPException) as no_right:
        routes.time_suggestions(date_from=day, date_to=day, db=db, user=_carla(org, frozenset({P.PROJECTS_READ.value, P.TIME_READ_ALL.value})))
    assert no_right.value.status_code == 403


def test_timesheet_pdf_covers_visible_entries_only_and_is_audited(db, org, monkeypatch):
    from app.documents import timesheet_pdf

    captured = {}
    import pyzipper

    monkeypatch.setattr(timesheet_pdf, "compile_pdf", lambda data: captured.setdefault("data", data) and b"%PDF-1.7 test")
    monkeypatch.setattr(routes, "enforce_rate_limit", lambda *a, **k: None)
    secret = "geheim-genug-123"
    _require_approval(db, org)
    carla, anna = _carla(org), _anna(org)
    first = _entry(db, carla, org, minutes=50, description="Montage Küche")
    second = _entry(db, carla, org, minutes=20, description="Nachkontrolle")
    draft = _entry(db, carla, org, minutes=30, description="Noch Entwurf")
    routes.submit_entries(sch.BatchRequest(entry_ids=[first.id, second.id]), db=db, user=carla)
    routes.approve_entries(sch.BatchRequest(entry_ids=[first.id, second.id]), db=db, user=anna)
    day = _yesterday()
    response = routes.timesheet_report_pdf(sch.TimesheetRequest(date_from=day, date_to=day, project_id=org["project"].id,
                                                                with_signatures=True, password=secret), db=db, user=anna)
    assert response.media_type == "application/zip"
    with pyzipper.AESZipFile(io.BytesIO(response.body)) as archive:
        archive.setpassword(secret.encode())
        assert archive.read("Stundennachweis.pdf").startswith(b"%PDF")
    data = captured["data"]
    rows = [row for group in data["groups"] for row in group["rows"]]
    # Nur freigegeben/verrechnet (Standard), gerundete Stunden: 50 → 45, 20 → 15 Minuten
    assert sorted(row["hours"] for row in rows) == ["0.25", "0.75"] and data["total_hours"] == "1.00"
    assert all("Entwurf" not in row["text"] for row in rows)
    assert {row["person"] for row in rows} == {"Carla User"}
    assert any(m["value"] == f"{org['project'].number} · Kundenauftrag Müller" for m in data["meta"])
    assert data["signatures"]["left"] == "Auftragnehmer"
    assert "Satz" not in str(data) and "CHF" not in str(data)
    assert _audit(db, org["tenant"].id, "time_entry.timesheet_downloaded")[-1] == {"rows": 2, "persons": True, "texts": True, "encrypted": True}

    # Ohne Personen und Text; eine fremde Person sieht nur eigene Zeit (hier keine) → 409
    captured.clear()
    routes.timesheet_report_pdf(sch.TimesheetRequest(date_from=day, date_to=day, project_id=org["project"].id, with_persons=False,
                                                     with_texts=False, password=secret), db=db, user=anna)
    assert {row["person"] for group in captured["data"]["groups"] for row in group["rows"]} == {""}
    assert {row["text"] for group in captured["data"]["groups"] for row in group["rows"]} == {""}
    with pytest.raises(HTTPException) as nothing:
        routes.timesheet_report_pdf(sch.TimesheetRequest(date_from=day, date_to=day, project_id=org["project"].id, password=secret),
                                    db=db, user=_beat(org, TRACK))
    with pytest.raises(Exception):
        sch.TimesheetRequest(date_from=day, date_to=day, password="kurz")
    assert nothing.value.status_code == 409
    assert draft.status == "draft"
def test_app_role_can_write_time_entries_through_billing_triggers(db, org):
    """Regression 1.19 P7: die zurückgestellten Verrechnungs-Trigger (2390) riefen Prüffunktionen auf, die die
    Laufzeitrolle nicht ausführen durfte - jeder Zeiteintrag scheiterte beim Commit (2410 gibt EXECUTE)."""
    project_id = db.scalar(select(Project.id).where(Project.public_id == org["project"].id))
    activity_id = db.scalar(select(ActivityType.id).where(ActivityType.public_id == org["activity"].id))
    with _as_app(db, org["tenant"].id):
        db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        entry_id = db.scalar(text(
            "INSERT INTO time_entry (tenant_id, person_user_id, person_name, entered_by, project_id, activity_type_id, work_date, "
            "minutes, rounding_unit, rounded_minutes) VALUES (:t, :u, 'Carla', :u, :p, :a, :d, 20, 15, 15) RETURNING id"),
            {"t": org["tenant"].id, "u": org["carla"].id, "p": project_id, "a": activity_id, "d": _yesterday()})
        db.execute(text("UPDATE time_entry SET minutes = 25, rounded_minutes = 30 WHERE id = :id"), {"id": entry_id})
        db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    assert _row_by_id(db, entry_id).minutes == 25


def _row_by_id(db, entry_id: int) -> TimeEntry:
    db.expire_all()
    return db.get(TimeEntry, entry_id)


def test_timesheet_pdf_names_customer_of_project(db, org, monkeypatch):
    """Bug-Bounty 1.19: Stundennachweis eines Projekts mit Kunde (Partner) - mit «Geschäftspartner ansehen»
    steht der Kunde im Kopf (vorher AttributeError: BusinessPartner hat kein ``display_name`` → 500)."""
    from app.documents import timesheet_pdf
    from app.services import business_partner_service

    captured = {}
    monkeypatch.setattr(timesheet_pdf, "compile_pdf", lambda data: captured.setdefault("data", data) and b"%PDF-1.7 test")
    monkeypatch.setattr(routes, "enforce_rate_limit", lambda *a, **k: None)
    partner = business_partner_service.create(db, tenant_id=org["tenant"].id, kind="organization", values={"name": "Müller AG"},
                                              roles={"customer"}, actor=None)
    project_row = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    project_row.partner_id = partner.id
    db.flush()
    anna = _anna(org, LEAD | {P.PARTNERS_READ.value})
    _entry(db, anna, org, minutes=60)
    day = _yesterday()
    routes.timesheet_report_pdf(sch.TimesheetRequest(date_from=day, date_to=day, project_id=org["project"].id, status=["draft"],
                                                     password="geheim-genug-123"), db=db, user=anna)
    assert "Müller AG" in str(captured["data"]["meta"])


def test_rejected_time_blocks_project_close(db, org):
    """Bug-Bounty 1.19: Zurückgewiesene Zeit ist offen (wie ein Entwurf, Monatssperre zählt sie mit) - der Abschluss
    darf sie nicht einfrieren, sonst lässt sie sich danach weder ändern noch neu einreichen."""
    _require_approval(db, org)
    carla, anna = _carla(org), _anna(org)
    entry = _entry(db, carla, org, minutes=60)
    routes.submit_entries(sch.BatchRequest(entry_ids=[entry.id]), db=db, user=carla)
    routes.reject_entries(sch.RejectRequest(entry_ids=[entry.id], reason="Bitte Tätigkeit präzisieren"), db=db, user=anna)
    assert _row(db, entry.id).status == "rejected"
    check = project_routes.project_close_check(org["project"].id, db=db, user=anna)
    assert check.blocked is True and check.time_draft == 1
    project = project_routes.get_project(org["project"].id, db=db, user=anna)
    with pytest.raises(HTTPException) as blocked:
        project_routes.close_project(org["project"].id, project_sch.ProjectClose(reason=None, lock_version=project.lock_version),
                                     db=db, user=anna)
    assert blocked.value.status_code == 409 and blocked.value.detail["code"] == "project_time_open"


def test_cancelled_project_time_cannot_be_decided(db, org):
    """Bug-Bounty 1.19: Abbrechen lässt eingereichte Zeit zu (anders als Abschliessen). Danach ist sie eingefroren wie
    bei einem abgeschlossenen Projekt - weder freigeben noch zurückweisen, erst nach dem Wiederöffnen."""
    _require_approval(db, org)
    carla, anna = _carla(org), _anna(org)
    entry = _entry(db, carla, org, minutes=60)
    routes.submit_entries(sch.BatchRequest(entry_ids=[entry.id]), db=db, user=carla)
    project = project_routes.get_project(org["project"].id, db=db, user=anna)
    project_routes.cancel_project(org["project"].id, project_sch.ProjectClose(reason="Kunde springt ab", lock_version=project.lock_version),
                                  db=db, user=anna)
    for call in (
        lambda: routes.approve_entries(sch.BatchRequest(entry_ids=[entry.id]), db=db, user=anna),
        lambda: routes.reject_entries(sch.RejectRequest(entry_ids=[entry.id], reason="Projekt abgebrochen"), db=db, user=anna),
    ):
        with pytest.raises(HTTPException) as frozen:
            call()
        assert frozen.value.status_code == 409 and frozen.value.detail["code"] == "time_project_not_open"
    assert _row(db, entry.id).status == "submitted"
    project = project_routes.get_project(org["project"].id, db=db, user=anna)
    project_routes.reopen_project(org["project"].id, project_sch.ProjectReopen(reason="Doch weiter", lock_version=project.lock_version),
                                  db=db, user=anna)
    assert routes.approve_entries(sch.BatchRequest(entry_ids=[entry.id]), db=db, user=anna).count == 1


def test_approved_time_of_ended_project_cannot_be_corrected(db, org):
    """Security-Review PR #777: Korrektur hängt freigegebene Zeit eines beendeten Projekts nicht in ein offenes um."""
    carla, anna = _carla(org), _anna(org)
    entry = _entry(db, carla, org, minutes=30)
    routes.submit_entries(sch.BatchRequest(entry_ids=[entry.id]), db=db, user=carla)
    row = _row(db, entry.id)
    assert row.status == "approved"
    project = project_routes.get_project(org["project"].id, db=db, user=anna)
    project_routes.cancel_project(org["project"].id, project_sch.ProjectClose(reason="Abgesagt", lock_version=project.lock_version),
                                  db=db, user=anna)
    with pytest.raises(HTTPException) as frozen:
        routes.correct_entry(entry.id, sch.EntryCorrect(minutes=15, reason="Korrektur", lock_version=row.lock_version), db=db, user=anna)
    assert frozen.value.status_code == 409 and frozen.value.detail["code"] == "time_project_not_open"
