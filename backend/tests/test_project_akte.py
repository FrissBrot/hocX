"""Projektakte (1.19 P2/P4): Übersicht mit Ampel, Prüfliste «Abschliessen», Auswahl «Bestehende zuordnen», Verlauf.

Entscheid 7: Alles zählt und zeigt nur, was die Person ohnehin sieht.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app.api.routes import projects as routes
from app.core.permissions import P
from app.schemas import project as sch
from app.services import project_akte_service as akte
from app.services.event_service import swiss_today
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    make_app_user,
    make_current_user,
    make_event,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)

FEATURES = DEFAULT_TEST_FEATURES | {"projects"}
READ = frozenset({P.PROJECTS_READ.value})
MANAGE = frozenset({P.PROJECTS_READ.value, P.PROJECTS_MANAGE.value})
EDITOR = MANAGE | {P.MEETINGS_READ.value, P.MEETINGS_READ_DRAFTS.value, P.MEETINGS_EDIT.value, P.TODOS_READ_ALL.value}


def _user(tenant_id: int, permissions: frozenset[str], *, user_id: int, level: int | None = 2):
    user = make_current_user(tenant_id, user_id=user_id, permissions=permissions, features=FEATURES, max_classification=level)
    user.mfa_verified = True
    return user


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Akte Verein")
    actor = make_app_user(db, email="akte-leitung@example.com", tenant_id=tenant.id, role_code="writer")
    return tenant, actor


def _create(db, user, **values):
    return routes.create_project(sch.ProjectCreate(**{"title": "Sommerlager", **values}), db=db, user=user)


def _link(db, user, project_id, kind, item_id):
    routes.link_project_item(project_id, sch.ProjectLinkRequest(kind=kind, item_id=item_id), db=db, user=user)


def _todo(db, tenant_id, task, due: date | None):
    protocol = make_protocol(db, tenant_id, make_template(db, tenant_id, name=f"V {task}").id, protocol_number=f"P-{task}")
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {})
    todo = make_protocol_todo(db, block.id, task=task)
    todo.due_date = due
    db.flush()
    return todo


# ── Ampel (reine Funktion) ────────────────────────────────────────────────


def test_traffic_light_rules():
    today = date(2027, 6, 1)
    base = {"status": "active", "today": today, "end_date": None, "todos_open": 0, "todos_overdue": 0,
            "minutes_recorded": None, "budget_minutes": None, "has_data": True}
    assert akte.traffic_light(**base).level == "green"
    assert akte.traffic_light(**{**base, "has_data": False}).level == "grey"
    assert akte.traffic_light(**{**base, "status": "closed", "todos_overdue": 3}).level == "grey"
    overdue = akte.traffic_light(**{**base, "todos_open": 3, "todos_overdue": 3})
    assert overdue.level == "yellow" and overdue.reasons[0].code == "todos_overdue" and overdue.reasons[0].count == 3
    hours = akte.traffic_light(**{**base, "minutes_recorded": 92 * 60, "budget_minutes": 100 * 60})
    assert hours.level == "yellow" and hours.reasons[0].code == "hours_high" and hours.reasons[0].percent == 92
    assert akte.traffic_light(**{**base, "minutes_recorded": 84 * 60, "budget_minutes": 100 * 60}).level == "green"
    over = akte.traffic_light(**{**base, "minutes_recorded": 101 * 60, "budget_minutes": 100 * 60})
    assert over.level == "red" and over.reasons[0].code == "hours_over"
    passed = akte.traffic_light(**{**base, "end_date": today - timedelta(days=2)})
    assert passed.level == "red" and passed.reasons[0].days == 2
    soon = akte.traffic_light(**{**base, "end_date": today + timedelta(days=5), "todos_open": 1})
    assert soon.level == "yellow" and soon.reasons[0].code == "end_soon" and soon.reasons[0].days == 5
    # Ende bald, aber nichts offen: kein Grund
    assert akte.traffic_light(**{**base, "end_date": today + timedelta(days=5)}).level == "green"


# ── Übersicht ─────────────────────────────────────────────────────────────


def test_overview_counts_only_visible_items(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    created = _create(db, boss)
    today = swiss_today()
    visible = make_event(db, tenant.id, title="Vorweekend")
    visible.event_date = today + timedelta(days=10)
    secret = make_event(db, tenant.id, title="Personalgespräch")
    secret.event_date = today + timedelta(days=3)
    secret.classification = 2
    db.flush()
    late = _todo(db, tenant.id, "Material bestellen", today - timedelta(days=1))
    later = _todo(db, tenant.id, "Zelte prüfen", today + timedelta(days=4))
    for kind, item in (("event", visible), ("event", secret), ("todo", late), ("todo", later)):
        _link(db, boss, created.id, kind, item.public_id)

    full = routes.project_overview(created.id, db=db, user=boss)
    assert full.counts["event"] == 2 and full.counts["todo"] == 2
    assert full.todos_open == 2 and full.todos_overdue == 1
    assert [item.title for item in full.next_todos] == ["Material bestellen", "Zelte prüfen"]
    assert [item.title for item in full.next_events] == ["Personalgespräch", "Vorweekend"]
    assert full.traffic_light.level == "yellow" and full.traffic_light.reasons[0].code == "todos_overdue"

    member = make_app_user(db, email="akte-intern@example.com", tenant_id=tenant.id)
    internal = _user(tenant.id, READ | {P.MEETINGS_READ.value}, user_id=member.id, level=1)
    seen = routes.project_overview(created.id, db=db, user=internal)
    # Der vertrauliche Termin zählt nicht und wird nicht angedeutet
    assert seen.counts["event"] == 1 and [item.title for item in seen.next_events] == ["Vorweekend"]
    # Ohne Leserecht der Art: keine Zahl (Reiter fehlt), nicht 0
    no_files = routes.project_overview(created.id, db=db, user=_user(tenant.id, READ, user_id=member.id, level=1))
    assert no_files.counts["file"] is None and no_files.counts["event"] is None
    # Ohne Zeiterfassung keine Stunden
    assert full.minutes_recorded is None and full.budget_minutes is None


def test_linked_items_carry_status_level_and_writable(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    created = _create(db, boss)
    todo = _todo(db, tenant.id, "Programm", None)
    _link(db, boss, created.id, "todo", todo.public_id)
    item = routes.list_project_links(created.id, kind="todo", db=db, user=boss).items[0]
    assert item.status == "open" and item.writable is True
    reader = make_app_user(db, email="akte-leser@example.com", tenant_id=tenant.id)
    only_read = _user(tenant.id, READ | {P.MEETINGS_READ.value, P.MEETINGS_READ_DRAFTS.value, P.TODOS_READ_ALL.value}, user_id=reader.id)
    assert routes.list_project_links(created.id, kind="todo", db=db, user=only_read).items[0].writable is False


# ── Prüfliste ─────────────────────────────────────────────────────────────


def test_close_check_needs_edit_right_and_counts(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    created = _create(db, boss)
    _link(db, boss, created.id, "todo", _todo(db, tenant.id, "Abrechnung", None).public_id)
    check = routes.project_close_check(created.id, db=db, user=boss)
    assert check.todos_open == 1 and check.blocked is False
    # Ohne Zeiterfassung/Verrechnung/Finanzen: Zeilen fehlen (None), nicht 0
    assert check.time_draft is None and check.unbilled_rappen is None and check.invoices_open is None
    reader = make_app_user(db, email="akte-pruef@example.com", tenant_id=tenant.id)
    with pytest.raises(HTTPException) as denied:
        routes.project_close_check(created.id, db=db, user=_user(tenant.id, READ, user_id=reader.id))
    assert denied.value.status_code == 403


def test_close_check_blocks_on_open_time():
    check = akte.CloseCheck(todos_open=0, time_draft=2, time_submitted=0, unbilled_minutes=None, unbilled_rappen=None,
                            invoices_open=None, supplier_invoices_open=None)
    assert check.blocked is True
    assert akte.CloseCheck(todos_open=3, time_draft=0, time_submitted=0, unbilled_minutes=0, unbilled_rappen=0,
                           invoices_open=0, supplier_invoices_open=0).blocked is False


# ── Bestehende zuordnen ───────────────────────────────────────────────────


def test_link_candidates_need_write_right_and_skip_linked(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    created = _create(db, boss)
    other = _create(db, boss, title="Herbstlager")
    first = make_event(db, tenant.id, title="Elternabend")
    second = make_event(db, tenant.id, title="Elternhock")
    third = make_event(db, tenant.id, title="Waldtag")
    _link(db, boss, created.id, "event", first.public_id)
    _link(db, boss, other.id, "event", second.public_id)
    found = routes.project_link_candidates(created.id, kind="event", q="Eltern", db=db, user=boss)
    assert [(row.title, row.linked_elsewhere) for row in found] == [("Elternhock", True)]
    assert {row.title for row in routes.project_link_candidates(created.id, kind="event", q=None, db=db, user=boss)} == {"Elternhock", "Waldtag"}
    assert third.public_id in {row.id for row in routes.project_link_candidates(created.id, kind="event", q="wald", db=db, user=boss)}
    # Nur Leserecht am Termin: nichts zum Zuordnen
    reader = make_app_user(db, email="akte-wahl@example.com", tenant_id=tenant.id)
    assert routes.project_link_candidates(created.id, kind="event", q=None, db=db,
                                          user=_user(tenant.id, MANAGE | {P.MEETINGS_READ.value}, user_id=reader.id)) == []


def test_link_candidates_foreign_tenant_items_never_listed(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    created = _create(db, boss)
    stranger = make_tenant(db, "Fremder Verein")
    make_event(db, stranger.id, title="Fremdtermin")
    assert routes.project_link_candidates(created.id, kind="event", q="Fremd", db=db, user=boss) == []


# ── Verlauf ───────────────────────────────────────────────────────────────


def test_history_lists_changes_and_hides_invisible_links(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    created = _create(db, boss)
    routes.update_project(created.id, sch.ProjectUpdate(title="Sommerlager 2027", location="Zeltplatz", lock_version=created.lock_version),
                          db=db, user=boss)
    visible = make_event(db, tenant.id, title="Ausflug")
    secret = make_event(db, tenant.id, title="Personalgespräch")
    secret.classification = 2
    db.flush()
    _link(db, boss, created.id, "event", visible.public_id)
    _link(db, boss, created.id, "event", secret.public_id)
    entries = routes.project_history(created.id, db=db, user=boss)
    actions = [entry.action for entry in entries]
    assert actions.count("linked") == 2 and "created" in actions and "updated" in actions
    updated = next(entry for entry in entries if entry.action == "updated")
    assert updated.fields == ["location", "title"]
    member = make_app_user(db, email="akte-verlauf@example.com", tenant_id=tenant.id)
    internal = _user(tenant.id, READ | {P.MEETINGS_READ.value}, user_id=member.id, level=1)
    seen = routes.project_history(created.id, db=db, user=internal)
    linked = [entry for entry in seen if entry.action == "linked"]
    assert [entry.item_title for entry in linked] == ["Ausflug"]


def test_budget_fields_only_with_project_finances_right(db, org):
    """Fund BB 1.19: Detail und Verlauf zeigen Kostenziel/Verrechnungsart einheitlich nur mit Recht auf die
    Nachkalkulation (Reiter Finanzen oder Verrechnung lesen); ändern ebenso nur damit."""
    tenant, actor = org
    finance_features = FEATURES | {"accounting"}
    boss = make_current_user(tenant.id, user_id=actor.id, permissions=MANAGE | {P.FINANCES_READ.value},
                             features=finance_features, max_classification=2)
    boss.mfa_verified = True
    created = _create(db, boss, budget_rappen=120_000)
    assert created.budget_rappen == 120_000 and created.billing_mode == "none" and created.finances_visible
    routes.update_project(created.id, sch.ProjectUpdate(budget_rappen=90_000, location="Zeltplatz", lock_version=created.lock_version),
                          db=db, user=boss)
    fields = next(e for e in routes.project_history(created.id, db=db, user=boss) if e.action == "updated").fields
    assert fields == ["budget_rappen", "location"]

    member = make_app_user(db, email="akte-budget@example.com", tenant_id=tenant.id)
    leader = _user(tenant.id, MANAGE, user_id=member.id)
    seen = routes.get_project(created.id, db=db, user=leader)
    assert seen.budget_rappen is None and seen.billing_mode is None and not seen.finances_visible
    assert seen.budget_minutes is None and not seen.hours_visible
    fields = next(e for e in routes.project_history(created.id, db=db, user=leader) if e.action == "updated").fields
    assert fields == ["location"]
    for change in ({"budget_rappen": 1}, {"billing_mode": "effort"}):
        with pytest.raises(HTTPException) as denied:
            routes.update_project(created.id, sch.ProjectUpdate(**change, lock_version=seen.lock_version), db=db, user=leader)
        assert denied.value.status_code == 403 and denied.value.detail["code"] == "project_finances_forbidden"
    with pytest.raises(HTTPException) as denied:
        _create(db, leader, title="Ohne Recht", budget_rappen=5)
    assert denied.value.status_code == 403
    # Ohne Kostenziel-Felder speichert die Leitung weiter normal
    routes.update_project(created.id, sch.ProjectUpdate(location="Kandersteg", lock_version=seen.lock_version), db=db, user=leader)


# ── Zeit sperrt den Abschluss (Security-Review: auch im Backend, Anzahlen nur mit Zeit-Sicht) ─────────────────


@pytest.mark.serial
def test_open_time_blocks_close_and_counts_need_time_sight(db):
    from tests.test_project_billing import _entry, _org

    org = _org(db, "Akte Zeit")
    _entry(db, org, 60, approve=False)
    lead = org["user"]
    check = routes.project_close_check(org["project"].id, db=db, user=lead)
    assert check.blocked is True and check.time_draft == 1
    manager = make_app_user(db, email=f"akte-mgr-{org['tenant'].id}@example.com", tenant_id=org["tenant"].id)
    plain = make_current_user(org["tenant"].id, user_id=manager.id, permissions=MANAGE,
                              features=frozenset({"projects", "time_tracking"}), max_classification=2)
    plain.mfa_verified = True
    hidden = routes.project_close_check(org["project"].id, db=db, user=plain)
    assert hidden.blocked is True and hidden.time_draft is None and hidden.time_submitted is None
    project = routes.get_project(org["project"].id, db=db, user=lead)
    with pytest.raises(HTTPException) as blocked:
        routes.close_project(org["project"].id, sch.ProjectClose(reason=None, lock_version=project.lock_version), db=db, user=lead)
    assert blocked.value.status_code == 409 and blocked.value.detail["code"] == "project_time_open"
    # Abbrechen bleibt möglich (mit Begründung)
    routes.cancel_project(org["project"].id, sch.ProjectClose(reason="Kunde hat abgesagt", lock_version=project.lock_version), db=db, user=lead)


# ── Übernahme aus Lagerbudgets (Brief 70) ─────────────────────────────────


def test_adoption_candidates_list_budget_events_without_project(db):
    from app.api.routes import finance_project_budget as budget_routes
    from app.schemas.project_budget import ProjectBudgetLineWrite
    from tests.test_project_budget_api import _setup as budget_setup

    tenant, admin, _book, member_fees, camp = budget_setup(db, "Akte Übernahme")
    budget_routes.set_project_budget_line(camp.public_id, member_fees.public_id, ProjectBudgetLineWrite(amount_rappen=50_000, note=None),
                                          db=db, user=admin)
    other = make_event(db, tenant.id, title="Ohne Budget")
    boss = make_current_user(tenant.id, user_id=admin.user_id, features=frozenset(FEATURES | {"accounting", "finance"}),
                             permissions=EDITOR | {P.FINANCES_READ.value}, max_classification=2)
    boss.mfa_verified = True
    rows = routes.project_adoption_candidates(db=db, user=boss)
    assert [row.title for row in rows] == ["Pfingstlager"]
    assert rows[0].booking_count >= 1 and rows[0].budgets[0].year_closed is False
    assert other.public_id not in {row.event_id for row in rows}
    # Angelegt und verknüpft: kein Vorschlag mehr
    created = _create(db, boss, title="Pfingstlager 2027")
    _link(db, boss, created.id, "event", camp.public_id)
    assert routes.project_adoption_candidates(db=db, user=boss) == []
    # Ohne Leserecht Finanzen: 403
    with pytest.raises(HTTPException) as denied:
        routes.project_adoption_candidates(db=db, user=_user(tenant.id, EDITOR, user_id=admin.user_id))
    assert denied.value.status_code == 403


# ── Feld «Projekt» (Brief 67) ─────────────────────────────────────────────


def test_item_project_shows_only_visible_project(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    secret_project = _create(db, boss, title="Geheimprojekt", classification=2)
    event = make_event(db, tenant.id, title="Sitzung")
    loose = make_event(db, tenant.id, title="Ohne Projekt")
    _link(db, boss, secret_project.id, "event", event.public_id)
    seen = routes.project_of_item(kind="event", item_id=event.public_id, db=db, user=boss)
    assert seen.project is not None and seen.project.title == "Geheimprojekt" and seen.can_change is True
    member = make_app_user(db, email="akte-feld@example.com", tenant_id=tenant.id)
    internal = _user(tenant.id, EDITOR, user_id=member.id, level=1)
    hidden = routes.project_of_item(kind="event", item_id=event.public_id, db=db, user=internal)
    assert hidden.project is None and hidden.hidden is True and hidden.can_change is False
    free = routes.project_of_item(kind="event", item_id=loose.public_id, db=db, user=internal)
    assert free.project is None and free.hidden is False and free.can_change is True
    stranger = make_tenant(db, "Fremd Feld")
    foreign = make_event(db, stranger.id, title="Fremd")
    with pytest.raises(HTTPException) as missing:
        routes.project_of_item(kind="event", item_id=foreign.public_id, db=db, user=boss)
    assert missing.value.status_code == 404
    reader = _user(tenant.id, READ | {P.MEETINGS_READ.value}, user_id=member.id, level=1)
    quiet = routes.project_of_item(kind="event", item_id=event.public_id, db=db, user=reader)
    assert quiet.project is None and quiet.hidden is False and quiet.can_change is False


# ── Projektliste mit Stand (Mockup 1.19 «Projektliste und Anlässe») ─────────


def _list(db, user, **values):
    params = {"q": None, "status": None, "archived": "active", "type_id": None, "leader_id": None, "partner_id": None,
              "stats": False, "limit": 50, "offset": 0, **values}
    return routes.list_projects(**params, db=db, user=user)


def test_list_stats_match_overview_and_count_only_visible(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    created = _create(db, boss)
    today = swiss_today()
    soon = make_event(db, tenant.id, title="Rekognoszieren")
    soon.event_date = today + timedelta(days=6)
    secret = make_event(db, tenant.id, title="Personalgespräch")
    secret.event_date = today + timedelta(days=2)
    secret.classification = 2
    db.flush()
    late = _todo(db, tenant.id, "Material bestellen", today - timedelta(days=1))
    for kind, item in (("event", soon), ("event", secret), ("todo", late)):
        _link(db, boss, created.id, kind, item.public_id)

    # Ohne «stats» bleibt die Liste schlank
    assert _list(db, boss).items[0].stats is None
    row = _list(db, boss, stats=True).items[0].stats
    overview = routes.project_overview(created.id, db=db, user=boss)
    assert row.light == overview.traffic_light.level == "yellow"
    assert row.reason.code == "todos_overdue" and row.reason.count == 1
    assert row.todos_open == overview.todos_open == 1
    assert row.next_event.title == "Personalgespräch"
    # Ohne Zeiterfassung keine Stunden
    assert row.minutes_recorded is None and row.budget_minutes is None

    member = make_app_user(db, email="akte-liste@example.com", tenant_id=tenant.id)
    internal = _user(tenant.id, READ | {P.MEETINGS_READ.value}, user_id=member.id, level=1)
    seen = _list(db, internal, stats=True).items[0].stats
    # Der vertrauliche Termin ist nicht der nächste
    assert seen.next_event.title == "Rekognoszieren"
    # Ohne Leserecht der Bereiche keine Zahl (nicht 0) und kein Termin
    bare = _list(db, _user(tenant.id, READ, user_id=member.id, level=1), stats=True).items[0].stats
    assert bare.todos_open is None and bare.next_event is None


def test_list_stats_red_reason_wins(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    today = swiss_today()
    _create(db, boss, start_date=today - timedelta(days=30), end_date=today - timedelta(days=3))
    created = _list(db, boss, stats=True).items[0]
    late = _todo(db, tenant.id, "Abrechnung", today - timedelta(days=5))
    _link(db, boss, created.id, "todo", late.public_id)
    row = _list(db, boss, stats=True).items[0].stats
    assert row.light == "red" and row.reason.code == "end_passed" and row.reason.days == 3


# ── Art fix, sobald Zeit oder Rechnungen bestehen (Mockup «Projekt anlegen») ─


def test_type_locked_with_time_and_closed_by(db):
    from app.models.project_entities import ProjectType
    from sqlalchemy import select

    from tests.test_project_billing import _entry, _org

    org = _org(db, "Akte Art fix")
    lead = org["user"]
    project = routes.get_project(org["project"].id, db=db, user=lead)
    assert project.type_locked is False
    other = db.scalars(select(ProjectType).where(ProjectType.tenant_id == org["tenant"].id,
                                                 ProjectType.public_id != project.type.id,
                                                 ProjectType.archived_at.is_(None))).first()
    _entry(db, org, 60)
    project = routes.get_project(org["project"].id, db=db, user=lead)
    assert project.type_locked is True
    with pytest.raises(HTTPException) as locked:
        routes.update_project(org["project"].id, sch.ProjectUpdate(type_id=other.public_id, lock_version=project.lock_version),
                              db=db, user=lead)
    assert locked.value.status_code == 409 and locked.value.detail["code"] == "project_type_locked"
    # Andere Felder bleiben änderbar, auch mit unveränderter Art im Formular
    saved = routes.update_project(org["project"].id, sch.ProjectUpdate(title="Umbau Nord", type_id=project.type.id,
                                                                        lock_version=project.lock_version), db=db, user=lead)
    assert saved.title == "Umbau Nord" and saved.closed_by is None
    cancelled = routes.cancel_project(org["project"].id, sch.ProjectClose(reason="Kunde hat abgesagt", lock_version=saved.lock_version),
                                      db=db, user=lead)
    assert cancelled.closed_by is not None and cancelled.closed_by.id == org["lead"].public_id


def test_overview_billing_figures_need_billing_right_and_match_close_check(db):
    from tests.test_project_billing import _charge, _entry, _org

    org = _org(db, "Akte Verrechnet")
    _entry(db, org, 90)  # freigegeben, Montage CHF 120.00/h
    _charge(db, org, 300, 350)  # 3 × CHF 3.50
    lead = org["user"]
    overview = routes.project_overview(org["project"].id, db=db, user=lead)
    # Unabhängig nachgerechnet: 1.5 h × 120.00 = 180.00 und 3 × 3.50 = 10.50 → 190.50 offen, nichts verrechnet
    assert overview.unbilled_rappen == 90 * 12000 // 60 + 3 * 350 == 19050
    assert overview.billed_rappen == 0
    check = routes.project_close_check(org["project"].id, db=db, user=lead)
    assert check.unbilled_rappen == overview.unbilled_rappen
    manager = make_app_user(db, email=f"akte-vr-{org['tenant'].id}@example.com", tenant_id=org["tenant"].id)
    plain = make_current_user(org["tenant"].id, user_id=manager.id, permissions=MANAGE,
                              features=frozenset({"projects", "time_tracking", "project_billing"}), max_classification=2)
    plain.mfa_verified = True
    hidden = routes.project_overview(org["project"].id, db=db, user=plain)
    assert hidden.billed_rappen is None and hidden.unbilled_rappen is None
