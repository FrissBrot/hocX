"""Projekt-Kern (1.19 P1): Dienst, Routen, Rechte/Feature, Sicht (Kreis + Stufe), Status/Abschluss,
typisierte Verknüpfungen mit Entscheid 7 («nur, was man ohnehin sehen darf»), Löschsperre,
Mandantentrennung (Routen + RLS), Auskunft, Export/Import/Klon.

Nur erfundene Testdaten. Läuft in der äusseren Testtransaktion (conftest.db).
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.api.routes import projects as routes
from app.core.permissions import SYSTEM_ROLE_PERMISSIONS, P
from app.core.tenant_scope import bind_tenant_scope
from app.models import Circle, CircleMember, Event, Tenant
from app.models.partner_entities import BusinessPartner
from app.models.project_entities import Project, ProjectType
from app.schemas import project as sch
from app.services import business_partner_service, project_service as svc
from app.services.data_export import personal
from tests.factories import DEFAULT_TEST_FEATURES, make_app_user, make_current_user, make_event, make_template, make_tenant

FEATURES = DEFAULT_TEST_FEATURES | {"projects"}
READ = frozenset({P.PROJECTS_READ.value})
MANAGE = frozenset({P.PROJECTS_READ.value, P.PROJECTS_MANAGE.value})
EDITOR = MANAGE | {P.MEETINGS_READ.value, P.MEETINGS_EDIT.value}


def _user(tenant_id: int, permissions: frozenset[str], *, user_id: int, features=FEATURES, level: int | None = None, mfa: bool = True):
    user = make_current_user(tenant_id, user_id=user_id, permissions=permissions, features=features, max_classification=level)
    user.mfa_verified = mfa
    return user


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Projekt Verein")
    actor = make_app_user(db, email="p1-leitung@example.com", tenant_id=tenant.id, role_code="writer")
    return tenant, actor


def _audit(db, tenant_id: int, action: str) -> list[dict]:
    return [row[0] or {} for row in db.execute(
        text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"), {"t": tenant_id, "a": action})]


def _db_rejects(db, statement, params) -> None:
    """Direktes SQL scheitert an einer Regel der Datenbank (Savepoint auf der Verbindung, wie GP1)."""
    connection = db.connection()
    connection.execute(text("SAVEPOINT p1_check"))
    with pytest.raises(DBAPIError):
        connection.execute(statement, params)
    connection.execute(text("ROLLBACK TO SAVEPOINT p1_check"))


def _create(db, user, **values):
    return routes.create_project(sch.ProjectCreate(**{"title": "Sommerlager", **values}), db=db, user=user)


def _list(db, user, **kwargs):
    params = {"q": None, "status": None, "archived": "active", "type_id": None, "leader_id": None, "partner_id": None,
              "limit": 50, "offset": 0}
    params.update(kwargs)
    return routes.list_projects(**params, db=db, user=user)


# ── Rechte, Feature, Arten ───────────────────────────────────────────────


def test_standard_roles_get_project_rights():
    for role in ("president", "writer"):
        assert {P.PROJECTS_READ, P.PROJECTS_MANAGE} <= SYSTEM_ROLE_PERMISSIONS[role], role
    # Entscheid 22.12.2026 (Migration 2030): Kassier und Leser lesen Projekte, verwalten sie aber nicht
    for role in ("kassier", "reader"):
        assert P.PROJECTS_READ in SYSTEM_ROLE_PERMISSIONS[role], role
        assert P.PROJECTS_MANAGE not in SYSTEM_ROLE_PERMISSIONS[role], role


def test_routes_need_permission_and_feature(db, org):
    tenant, actor = org
    with pytest.raises(HTTPException) as denied:
        _list(db, _user(tenant.id, frozenset(), user_id=actor.id))
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as no_feature:
        _list(db, _user(tenant.id, READ, user_id=actor.id, features=DEFAULT_TEST_FEATURES))
    assert no_feature.value.status_code == 403
    with pytest.raises(HTTPException) as read_only:
        _create(db, _user(tenant.id, READ, user_id=actor.id))
    assert read_only.value.status_code == 403


def test_system_types_are_seeded_for_new_tenants(db, org):
    tenant, actor = org
    types = routes.list_project_types(include_archived=False, db=db, user=_user(tenant.id, READ, user_id=actor.id))
    assert [row.system_key for row in types] == ["camp", "event", "general", "customer_order", "internal"]
    assert all(row.name is None for row in types)
    assert {row.system_key: row.term for row in types}["customer_order"] == "order"


def test_project_types_crud(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE, user_id=actor.id)
    created = routes.create_project_type(sch.ProjectTypeCreate(name="Mandat", term="mandate", tabs=["overview", "todos"]), db=db, user=user)
    assert created.tabs == ["overview", "todos"] and created.term == "mandate"
    updated = routes.update_project_type(created.id, sch.ProjectTypeUpdate(name="Beratung", lock_version=1), db=db, user=user)
    assert updated.name == "Beratung" and updated.lock_version == 2
    with pytest.raises(HTTPException) as bad_tab:
        routes.update_project_type(created.id, sch.ProjectTypeUpdate(tabs=["kaffee"], lock_version=2), db=db, user=user)
    assert bad_tab.value.detail["code"] == "project_tab_invalid"
    system = routes.list_project_types(include_archived=False, db=db, user=user)[0]
    with pytest.raises(HTTPException) as system_delete:
        routes.delete_project_type(system.id, db=db, user=user)
    assert system_delete.value.detail["code"] == "project_type_is_system"
    _create(db, user, type_id=created.id)
    with pytest.raises(HTTPException) as in_use:
        routes.delete_project_type(created.id, db=db, user=user)
    assert in_use.value.detail["code"] == "project_type_in_use"
    archived = routes.archive_project_type(created.id, db=db, user=user)
    assert archived.archived_at is not None
    with pytest.raises(HTTPException) as archived_type:
        _create(db, user, type_id=created.id)
    assert archived_type.value.detail["code"] == "project_type_archived"


# ── Anlegen, Nummer, Ändern ──────────────────────────────────────────────


def test_create_numbers_and_defaults(db, org):
    tenant, actor = org
    # Kostenziel und Stundenbudget sieht/ändert nur, wer die Nachkalkulation liest (Fund BB 1.19)
    user = _user(tenant.id, MANAGE | {P.FINANCES_READ.value}, user_id=actor.id,
                 features=FEATURES | {"accounting", "time_tracking", "project_billing"})
    first = _create(db, user, leader_id=actor.public_id, tags=["Lager", "lager", " Sommer "], budget_minutes=600, budget_rappen=150000)
    second = _create(db, user, title="Herbstanlass")
    assert (first.number, second.number) == (1, 2)
    assert first.type.system_key == "general" and first.status == "planned"
    assert first.leader.id == actor.public_id and first.tags == ["Lager", "Sommer"]
    assert first.budget_minutes == 600 and first.budget_rappen == 150000
    other = make_tenant(db, "Projekt Andere")
    other_actor = make_app_user(db, email="p1-andere@example.com", tenant_id=other.id)
    assert _create(db, _user(other.id, MANAGE, user_id=other_actor.id)).number == 1
    details = _audit(db, tenant.id, "project.created")
    assert len(details) == 2 and "Sommerlager" not in str(details)


def test_validation_errors(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE, user_id=actor.id)
    cases = [
        ({"title": "   "}, "project_required"),
        ({"title": "A" * 201}, "project_too_long"),
        ({"title": "Lager‮"}, "project_invalid_characters"),
        ({"start_date": date(2026, 7, 10), "end_date": date(2026, 7, 1)}, "project_end_before_start"),
        ({"tags": [f"t{i}" for i in range(21)]}, "project_too_many_tags"),
        ({"budget_minutes": 10 ** 9}, "project_out_of_range"),
        ({"classification": 2}, "project_classification_invalid"),  # über der eigenen Clearance (intern)
        ({"leader_id": uuid.uuid4()}, "project_person_not_found"),
        ({"type_id": uuid.uuid4()}, "project_type_not_found"),
    ]
    for values, code in cases:
        with pytest.raises(HTTPException) as exc:
            _create(db, user, **values)
        assert exc.value.detail["code"] == code, code


def test_update_with_lock_version(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE, user_id=actor.id)
    created = _create(db, user)
    updated = routes.update_project(created.id, sch.ProjectUpdate(location="Kandersteg", description="Zeile 1\nZeile 2",
                                                                   lock_version=1), db=db, user=user)
    assert updated.location == "Kandersteg" and updated.lock_version == 2
    with pytest.raises(HTTPException) as stale:
        routes.update_project(created.id, sch.ProjectUpdate(location="Bern", lock_version=1), db=db, user=user)
    assert stale.value.status_code == 409 and stale.value.detail["code"] == "project_conflict"
    assert _audit(db, tenant.id, "project.updated")[-1] == {"fields": ["description", "location"]}


def test_partner_is_real_foreign_key_and_needs_partner_right(db, org):
    tenant, actor = org
    partner = business_partner_service.create(db, tenant_id=tenant.id, kind="organization", values={"name": "Kunde AG"},
                                              roles={"customer"}, actor=None)
    plain = _user(tenant.id, MANAGE, user_id=actor.id)
    with pytest.raises(HTTPException) as no_right:
        _create(db, plain, partner_id=partner.public_id)
    assert no_right.value.status_code == 403
    with_partner = _user(tenant.id, MANAGE | {P.PARTNERS_READ.value}, user_id=actor.id, features=FEATURES | {"business_partners"})
    created = _create(db, with_partner, partner_id=partner.public_id)
    assert created.partner.display_name == "Kunde AG"
    # Ohne Partner-Recht: Partner verborgen, nicht geleert
    hidden = routes.get_project(created.id, db=db, user=plain)
    assert hidden.partner is None and hidden.partner_hidden is True
    # Partner mit Projekt lässt sich nicht löschen (Verweis)
    assert business_partner_service.references(db, partner) == {"invoices": 0, "projects": 1, "payer_links": 0, "dues_run_items": 0, "supplier_invoices": 0}
    with pytest.raises(business_partner_service.PartnerError):
        business_partner_service.delete_partner(db, partner, actor=None)
    # Fremder Partner: wie unbekannt
    other = make_tenant(db, "Projekt Partner fremd")
    foreign = business_partner_service.create(db, tenant_id=other.id, kind="organization", values={"name": "Fremd AG"},
                                              roles=set(), actor=None)
    with pytest.raises(HTTPException) as foreign_partner:
        _create(db, with_partner, partner_id=foreign.public_id)
    assert foreign_partner.value.status_code == 404
    # Datenbank: mandantengleicher Fremdschlüssel
    _db_rejects(db, text("UPDATE project SET partner_id = :p WHERE public_id = :id"), {"p": foreign.id, "id": created.id})


# ── Status, Abschluss, Archiv, Löschen ───────────────────────────────────


def test_status_close_reopen_archive(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE, user_id=actor.id)
    created = _create(db, user)
    active = routes.set_project_status(created.id, sch.ProjectStatusUpdate(status="active", lock_version=1), db=db, user=user)
    assert active.status == "active"
    with pytest.raises(HTTPException) as cancel_without_reason:
        routes.cancel_project(created.id, sch.ProjectClose(reason=" ", lock_version=2), db=db, user=user)
    assert cancel_without_reason.value.detail["code"] == "project_required"
    with pytest.raises(HTTPException) as archive_open:
        routes.archive_project(created.id, db=db, user=user)
    assert archive_open.value.detail["code"] == "project_archive_needs_end"
    closed = routes.close_project(created.id, sch.ProjectClose(lock_version=2), db=db, user=user)
    assert closed.status == "closed" and closed.closed_at is not None
    # Eingefroren: kein Ändern, kein Statuswechsel
    with pytest.raises(HTTPException) as frozen:
        routes.update_project(created.id, sch.ProjectUpdate(location="X", lock_version=3), db=db, user=user)
    assert frozen.value.detail["code"] == "project_ended"
    with pytest.raises(HTTPException) as no_reason:
        routes.reopen_project(created.id, sch.ProjectReopen(reason="", lock_version=3), db=db, user=user)
    assert no_reason.value.detail["code"] == "project_required"
    reopened = routes.reopen_project(created.id, sch.ProjectReopen(reason="Nachtrag Abrechnung", lock_version=3), db=db, user=user)
    assert reopened.status == "active" and reopened.closed_at is None and reopened.reopened_reason == "Nachtrag Abrechnung"
    cancelled = routes.cancel_project(created.id, sch.ProjectClose(reason="Abgesagt", lock_version=4), db=db, user=user)
    archived = routes.archive_project(created.id, db=db, user=user)
    assert cancelled.status == "cancelled" and archived.archived_at is not None
    assert _list(db, user).total == 0 and _list(db, user, archived="archived").total == 1
    with pytest.raises(HTTPException) as reopen_archived:
        routes.reopen_project(created.id, sch.ProjectReopen(reason="x", lock_version=archived.lock_version), db=db, user=user)
    assert reopen_archived.value.detail["code"] == "project_archived"
    # Audit ohne Begründungstexte
    assert "Nachtrag" not in str(_audit(db, tenant.id, "project.reopened")) and _audit(db, tenant.id, "project.closed")


def test_db_checks_status_and_number(db, org):
    tenant, actor = org
    created = _create(db, _user(tenant.id, MANAGE, user_id=actor.id))
    _db_rejects(db, text("UPDATE project SET status = 'closed' WHERE public_id = :id"), {"id": created.id})
    _db_rejects(db, text("UPDATE project SET number = 99 WHERE public_id = :id"), {"id": created.id})


def test_delete_only_without_links(db, org):
    tenant, actor = org
    user = _user(tenant.id, EDITOR, user_id=actor.id)
    created = _create(db, user)
    event = make_event(db, tenant.id, title="Vorbereitung")
    routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="event", item_id=event.public_id), db=db, user=user)
    with pytest.raises(HTTPException) as referenced:
        routes.delete_project(created.id, db=db, user=user)
    assert referenced.value.status_code == 409 and referenced.value.detail["code"] == "project_referenced"
    routes.unlink_project_item(created.id, "event", event.public_id, db=db, user=user)
    routes.delete_project(created.id, db=db, user=user)
    assert db.scalar(select(Project).where(Project.public_id == created.id)) is None


# ── Sicht: Kreis und Stufe ───────────────────────────────────────────────


def test_circle_and_classification_limit_visibility(db, org):
    tenant, actor = org
    manager = _user(tenant.id, MANAGE, user_id=actor.id, level=2)
    member = make_app_user(db, email="p1-kreis@example.com", tenant_id=tenant.id)
    outsider = make_app_user(db, email="p1-draussen@example.com", tenant_id=tenant.id)
    circle = Circle(tenant_id=tenant.id, name="Lagerleitung")
    db.add(circle)
    db.flush()
    db.add(CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="user", user_id=member.id))
    db.flush()
    in_circle = _create(db, manager, title="Leitungsprojekt", circle_id=circle.public_id)
    confidential = _create(db, manager, title="Vertraulich", classification=2)
    open_project = _create(db, manager, title="Offen")
    led = _create(db, manager, title="Geleitet", circle_id=circle.public_id, leader_id=outsider.public_id)
    reader_member = _user(tenant.id, READ, user_id=member.id, level=1)
    reader_outsider = _user(tenant.id, READ, user_id=outsider.id, level=1)
    assert {item.title for item in _list(db, reader_member).items} == {"Leitungsprojekt", "Offen", "Geleitet"}
    assert {item.title for item in _list(db, reader_outsider).items} == {"Offen", "Geleitet"}
    assert _list(db, manager).total == 4
    for hidden in (in_circle.id, confidential.id):
        with pytest.raises(HTTPException) as exc:
            routes.get_project(hidden, db=db, user=reader_outsider)
        assert exc.value.status_code == 404
    # Vertraulich ohne MFA-Nachweis der Sitzung: nicht sichtbar, auch nicht für die Verwaltung
    no_mfa = _user(tenant.id, MANAGE, user_id=actor.id, level=2, mfa=False)
    with pytest.raises(HTTPException):
        routes.get_project(confidential.id, db=db, user=no_mfa)
    assert routes.get_project(open_project.id, db=db, user=reader_outsider).title == "Offen"
    assert routes.get_project(led.id, db=db, user=reader_outsider).title == "Geleitet"
    # Ein Kreis mit Projekt lässt sich nicht löschen (sonst sähen es alle)
    from app.services import reading_circle_service

    with pytest.raises(HTTPException) as in_use:
        reading_circle_service.delete_circle(db, manager, circle)
    assert in_use.value.detail["code"] == "circle_in_use"


# ── Verknüpfungen (Entscheid 7) ──────────────────────────────────────────


def test_link_needs_write_right_on_item_and_is_audited(db, org):
    tenant, actor = org
    manager = _user(tenant.id, MANAGE, user_id=actor.id)
    editor = _user(tenant.id, READ | {P.MEETINGS_READ.value, P.MEETINGS_EDIT.value, P.TEMPLATES_MANAGE.value}, user_id=actor.id)
    created = _create(db, manager)
    event = make_event(db, tenant.id, title="Elternabend")
    template = make_template(db, tenant.id, name="Lagersitzung")
    # Nur projects.manage, ohne Recht am Termin: 404 wie unbekannt
    with pytest.raises(HTTPException) as no_item_right:
        routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="event", item_id=event.public_id), db=db, user=manager)
    assert no_item_right.value.status_code == 404
    routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="event", item_id=event.public_id), db=db, user=editor)
    routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="template", item_id=template.public_id), db=db, user=editor)
    db.refresh(event)
    assert event.project_id is not None
    listed = routes.list_project_links(created.id, kind="event", db=db, user=editor)
    assert [item.title for item in listed.items] == ["Elternabend"]
    details = _audit(db, tenant.id, "project.linked")
    assert details[0]["kind"] == "event" and "Elternabend" not in str(details)
    routes.unlink_project_item(created.id, "event", event.public_id, db=db, user=editor)
    db.refresh(event)
    assert event.project_id is None and _audit(db, tenant.id, "project.unlinked")


def test_links_show_only_what_one_may_see(db, org):
    """Entscheid 7: ein vertraulicher Termin am Projekt bleibt für «intern» unsichtbar."""
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id, level=2)
    created = _create(db, boss)
    visible = make_event(db, tenant.id, title="Ausflug")
    secret = make_event(db, tenant.id, title="Personalgespräch")
    secret.classification = 2
    db.flush()
    for event in (visible, secret):
        routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="event", item_id=event.public_id), db=db, user=boss)
    assert {item.title for item in routes.list_project_links(created.id, kind="event", db=db, user=boss).items} == {"Ausflug", "Personalgespräch"}
    member = make_app_user(db, email="p1-intern@example.com", tenant_id=tenant.id)
    internal = _user(tenant.id, READ | {P.MEETINGS_READ.value}, user_id=member.id, level=1)
    assert [item.title for item in routes.list_project_links(created.id, kind="event", db=db, user=internal).items] == ["Ausflug"]
    # Ohne Leserecht der Art: leer statt Fehler
    no_meetings = _user(tenant.id, READ, user_id=member.id, level=1)
    assert routes.list_project_links(created.id, kind="event", db=db, user=no_meetings).items == []
    # Unsichtbares Objekt verknüpfen/lösen: 404 wie unbekannt
    internal_editor = _user(tenant.id, EDITOR, user_id=member.id, level=1)
    with pytest.raises(HTTPException) as hidden_item:
        routes.unlink_project_item(created.id, "event", secret.public_id, db=db, user=internal_editor)
    assert hidden_item.value.status_code == 404


def test_moving_link_needs_sight_of_other_project_and_closed_project_is_frozen(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id, level=2)
    hidden_project = _create(db, boss, title="Geheim", classification=2)
    target = _create(db, boss, title="Ziel")
    event = make_event(db, tenant.id, title="Termin")
    routes.link_project_item(hidden_project.id, sch.ProjectLinkRequest(kind="event", item_id=event.public_id), db=db, user=boss)
    member = make_app_user(db, email="p1-verschieben@example.com", tenant_id=tenant.id)
    internal_editor = _user(tenant.id, EDITOR, user_id=member.id, level=1)
    with pytest.raises(HTTPException) as elsewhere:
        routes.link_project_item(target.id, sch.ProjectLinkRequest(kind="event", item_id=event.public_id), db=db, user=internal_editor)
    assert elsewhere.value.detail["code"] == "project_linked_elsewhere"
    routes.close_project(target.id, sch.ProjectClose(lock_version=1), db=db, user=boss)
    with pytest.raises(HTTPException) as ended:
        routes.link_project_item(target.id, sch.ProjectLinkRequest(kind="event", item_id=make_event(db, tenant.id).public_id), db=db, user=boss)
    assert ended.value.detail["code"] == "project_ended"


def test_file_links_only_for_ablage_and_db_check(db, org):
    tenant, actor = org
    created = _create(db, _user(tenant.id, MANAGE, user_id=actor.id))
    project_id = db.scalar(select(Project.id).where(Project.public_id == created.id))
    _db_rejects(db, text(
                "INSERT INTO stored_file (tenant_id, context_type, original_name, storage_path, mime_type, file_size_bytes, project_id) "
                "VALUES (:t, 'protokoll', 'a.pdf', 'x/a.pdf', 'application/pdf', 1, :p)"), {"t": tenant.id, "p": project_id})


# ── Mandantentrennung ────────────────────────────────────────────────────


def test_foreign_tenant_ids_give_404(db, org):
    tenant, actor = org
    created = _create(db, _user(tenant.id, MANAGE, user_id=actor.id))
    own_type = routes.list_project_types(include_archived=False, db=db, user=_user(tenant.id, READ, user_id=actor.id))[0]
    own_event = make_event(db, tenant.id, title="Eigener Termin")
    other = make_tenant(db, "Projekt Fremd")
    intruder_row = make_app_user(db, email="p1-fremd@example.com", tenant_id=other.id)
    intruder = _user(other.id, EDITOR | {P.TEMPLATES_MANAGE.value}, user_id=intruder_row.id, level=2)
    intruder_project = _create(db, intruder, title="Fremdprojekt")
    calls = [
        lambda: routes.get_project(created.id, db=db, user=intruder),
        lambda: routes.update_project(created.id, sch.ProjectUpdate(title="Gekapert", lock_version=1), db=db, user=intruder),
        lambda: routes.set_project_status(created.id, sch.ProjectStatusUpdate(status="active", lock_version=1), db=db, user=intruder),
        lambda: routes.close_project(created.id, sch.ProjectClose(lock_version=1), db=db, user=intruder),
        lambda: routes.reopen_project(created.id, sch.ProjectReopen(reason="x", lock_version=1), db=db, user=intruder),
        lambda: routes.archive_project(created.id, db=db, user=intruder),
        lambda: routes.restore_project(created.id, db=db, user=intruder),
        lambda: routes.delete_project(created.id, db=db, user=intruder),
        lambda: routes.list_project_links(created.id, kind="event", db=db, user=intruder),
        lambda: routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="event", item_id=own_event.public_id), db=db, user=intruder),
        # Eigenes Projekt, fremdes Objekt
        lambda: routes.link_project_item(intruder_project.id, sch.ProjectLinkRequest(kind="event", item_id=own_event.public_id), db=db, user=intruder),
        lambda: routes.update_project_type(own_type.id, sch.ProjectTypeUpdate(name="x", lock_version=1), db=db, user=intruder),
        lambda: routes.delete_project_type(own_type.id, db=db, user=intruder),
        lambda: _create(db, intruder, type_id=own_type.id),
        lambda: _create(db, intruder, leader_id=actor.public_id),
        lambda: routes.get_project(uuid.uuid4(), db=db, user=intruder),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    assert _list(db, intruder).total == 1
    # Fremde Filter-IDs filtern auf nichts statt zu verraten, dass es sie gibt
    assert _list(db, intruder, type_id=own_type.id).total == 0
    db.refresh(own_event)
    assert own_event.project_id is None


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


def test_rls_hides_other_tenants_and_blocks_cross_tenant_links(db, org):
    tenant, actor = org
    created = _create(db, _user(tenant.id, MANAGE, user_id=actor.id))
    project_id = db.scalar(select(Project.id).where(Project.public_id == created.id))
    other = make_tenant(db, "Projekt RLS")
    with _as_app(db, other.id):
        assert db.scalar(text("SELECT count(*) FROM project WHERE id = :id"), {"id": project_id}) == 0
        assert db.scalar(text("SELECT count(*) FROM project_type WHERE tenant_id = :t"), {"t": tenant.id}) == 0
    with _as_app(db, tenant.id):
        assert db.scalar(text("SELECT count(*) FROM project WHERE id = :id"), {"id": project_id}) == 1
    # Termin eines anderen Mandanten an dieses Projekt: mandantengleicher Fremdschlüssel verhindert es
    foreign_event = make_event(db, other.id, title="Fremd")
    _db_rejects(db, text("UPDATE event SET project_id = :p WHERE id = :e"), {"p": project_id, "e": foreign_event.id})


@pytest.mark.parametrize("role", ["hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"])
def test_service_roles_cannot_read_project_tables(db, role):
    for table in ("project", "project_type"):
        assert db.scalar(text("SELECT has_table_privilege(:r, :t, 'SELECT')"), {"r": role, "t": f"public.{table}"}) is False


def test_new_functions_not_executable_by_public(db):
    for name in ("hocx_project_number", "hocx_project_guard", "hocx_seed_project_types", "hocx_tenant_seed_project_types_trigger"):
        public = db.scalar(text(
            "SELECT EXISTS (SELECT 1 FROM pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
            "WHERE p.proname = :n AND a.grantee = 0 AND a.privilege_type = 'EXECUTE')"), {"n": name})
        assert public is False, name


# ── Auskunft, Export/Import/Klon ─────────────────────────────────────────


def test_person_disclosure_lists_led_projects(db, org):
    tenant, actor = org
    deputy = make_app_user(db, email="p1-stv@example.com", tenant_id=tenant.id)
    _create(db, _user(tenant.id, MANAGE, user_id=actor.id), leader_id=actor.public_id, deputy_id=deputy.public_id, description="Mit Dritten")
    rows = personal.collect(db, deputy)["projects"]
    assert rows == [{"number": 1, "title": "Sommerlager", "role": "deputy", "status": "planned", "start_date": None, "end_date": None}]
    assert "projects" in personal._SECTIONS


def test_clone_carries_types_projects_and_links(db, org):
    tenant, actor = org
    user = _user(tenant.id, EDITOR, user_id=actor.id)
    custom = routes.create_project_type(sch.ProjectTypeCreate(name="Kurs"), db=db, user=user)
    created = _create(db, user, type_id=custom.id, leader_id=actor.public_id)
    event = make_event(db, tenant.id, title="Kurstag")
    routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="event", item_id=event.public_id), db=db, user=user)
    from app.services import tenant_clone_service as clone

    new_tenant = Tenant(name="Projekt Klon")
    db.add(new_tenant)
    db.flush()
    service = clone.TenantCloneService()
    service._circle_map = {}
    token = clone._PROJECT_MAP.set({})
    try:
        type_map = service._clone_project_types(db, tenant.id, new_tenant.id)
        service._clone_projects(db, tenant.id, new_tenant.id, participant_map={}, type_map=type_map)
        cloned_event = clone._copy_row(db.get(Event, event.id), {"tenant_id": new_tenant.id})
        db.add(cloned_event)
        db.flush()
    finally:
        clone._PROJECT_MAP.reset(token)
    cloned = db.scalar(select(Project).where(Project.tenant_id == new_tenant.id))
    assert cloned.title == "Sommerlager" and cloned.number == 1 and cloned.leader_user_id is None
    assert db.get(ProjectType, cloned.project_type_id).name == "Kurs"
    assert cloned_event.project_id == cloned.id
    # Mitgelieferte Arten nicht doppelt
    assert db.scalar(select(text("count(*)")).select_from(ProjectType).where(ProjectType.tenant_id == new_tenant.id)) == 6
    # Ohne Zuordnung (Struktur-Klon): Verknüpfung fällt weg, nie ein Verweis aufs Original
    orphan = clone._copy_row(db.get(Event, event.id), {"tenant_id": new_tenant.id})
    assert orphan.project_id is None


def test_export_and_import_carry_projects(db, org):
    tenant, actor = org
    user = _user(tenant.id, EDITOR, user_id=actor.id)
    created = _create(db, user, leader_id=actor.public_id, tags=["Lager"])
    event = make_event(db, tenant.id, title="Lagertag")
    routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="event", item_id=event.public_id), db=db, user=user)
    from app.services.tenant_export_service import FORMAT_VERSION, TenantExportService

    assert FORMAT_VERSION >= 19
    service = TenantExportService()
    tables: dict = {}
    service._user_cache = type("Cache", (), {"reference_for": staticmethod(lambda user_id: f"u{user_id}" if user_id else None)})()
    service._export_projects(db, tenant.id, tables, include_projects=False)
    assert "project" not in tables and len(tables["project_type"]) == 5
    service._export_projects(db, tenant.id, tables, include_projects=True)
    exported = tables["project"][0]
    assert exported["title"] == "Sommerlager" and exported["leader_user_id"] == f"u{actor.id}" and "tenant_id" not in exported


def test_import_maps_projects_and_never_keeps_archive_ids(db, org):
    tenant, actor = org
    from app.services.tenant_import_service import TenantImportService

    target = make_tenant(db, "Projekt Import")
    service = TenantImportService.__new__(TenantImportService)
    service.db = db
    service.warnings = []
    service._user_id_map = {}
    service._circle_map = {}
    service._partner_map = {}
    service.user_cache = type("Cache", (), {"id_for": staticmethod(lambda reference: None)})()
    service.manifest = {"tables": {
        "project_type": [{"id": 7, "system_key": "camp", "name": "Sola", "term": "event", "tabs": ["overview"]},
                         {"id": 8, "system_key": None, "name": "Kurs‮", "term": "project"}],
        "project": [{"id": 41, "project_type_id": 7, "title": "Lager 2026", "status": "closed", "number": 12, "tags": ["Sola"],
                     "circle_id": None},
                    {"id": 42, "project_type_id": 7, "title": "Geheimkreis", "status": "active", "circle_id": 99}],
    }}
    service._t = lambda name: service.manifest["tables"].get(name, [])
    project_map = service._import_projects(target.id)
    imported = db.get(Project, project_map[41])
    assert imported.number == 12 and imported.status == "closed" and imported.closed_at is not None
    assert db.get(ProjectType, imported.project_type_id).name == "Sola"
    # Kreis ohne Gegenstück: Projekt entfällt (sonst sähen es alle); Name mit Steuerzeichen: Art entfällt
    assert 42 not in project_map and len(service.warnings) == 2
    service._project_map = project_map
    from app.models import Event as EventModel

    row = service._build(EventModel, {"title": "T", "event_date": "2026-07-01", "event_category_id": 1, "project_id": 41},
                         {"tenant_id": target.id})
    assert row.project_id == project_map[41]
    stray = service._build(EventModel, {"title": "T", "event_date": "2026-07-01", "event_category_id": 1, "project_id": 999},
                           {"tenant_id": target.id})
    assert stray.project_id is None


# ── Security-Review P1 ───────────────────────────────────────────────────


def test_submission_album_link_needs_sight_of_assignment(db, org, monkeypatch):
    """Automatische Alben nennen den Auftrag: in der Projektakte nur mit Sicht auf den Auftrag (Review M1)."""
    from app.models import SubmissionAssignment
    from app.models.entities import PhotoAlbum
    from app.services import context_visibility_service
    from tests.factories import make_list_definition

    tenant, actor = org
    photos = READ | {P.PHOTOS_READ.value, P.PHOTOS_MANAGE.value}
    user = _user(tenant.id, MANAGE | photos, user_id=actor.id)
    created = _create(db, user)
    definition = make_list_definition(db, tenant.id)
    assignment = SubmissionAssignment(tenant_id=tenant.id, title="Fotos Sommerlager", public_slug="p1-fotos",
                                      source_type="list", list_definition_id=definition.id)
    db.add(assignment)
    db.flush()
    album = PhotoAlbum(tenant_id=tenant.id, name="Fotos Sommerlager", kind="submission", submission_assignment_id=assignment.id)
    db.add(album)
    db.flush()
    routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="album", item_id=album.id), db=db, user=user)
    assert [item.title for item in routes.list_project_links(created.id, kind="album", db=db, user=user).items] == ["Fotos Sommerlager"]
    monkeypatch.setattr(context_visibility_service, "readable_assignment_ids", lambda _db, _user: set())
    assert routes.list_project_links(created.id, kind="album", db=db, user=user).items == []
    with pytest.raises(HTTPException) as hidden:
        routes.unlink_project_item(created.id, "album", album.id, db=db, user=user)
    assert hidden.value.status_code == 404


def test_todo_of_closed_protocol_stays_frozen(db, org):
    from tests.factories import make_protocol, make_protocol_element, make_protocol_element_block, make_protocol_todo

    tenant, actor = org
    user = _user(tenant.id, EDITOR, user_id=actor.id, level=2)
    created = _create(db, user)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {})
    todo = make_protocol_todo(db, block.id, task="Material")
    protocol.status = "abgeschlossen"
    db.flush()
    with pytest.raises(HTTPException) as frozen:
        routes.link_project_item(created.id, sch.ProjectLinkRequest(kind="todo", item_id=todo.public_id), db=db, user=user)
    assert frozen.value.detail["code"] == "project_link_item_frozen"


def test_app_role_may_seed_project_types(db):
    """Der Mandanten-Trigger ruft die Seed-Funktion mit den Rechten der App-Rolle auf (Review L5)."""
    assert db.scalar(text("SELECT has_function_privilege('hocx_app', 'public.hocx_seed_project_types(bigint)', 'EXECUTE')")) is True


def test_project_type_counts_only_for_managers(db, org):
    tenant, actor = org
    manager = _user(tenant.id, MANAGE, user_id=actor.id)
    camp = next(row for row in routes.list_project_types(include_archived=False, db=db, user=manager) if row.system_key == "camp")
    for title in ("Sommerlager", "Pfingstlager"):
        routes.create_project(sch.ProjectCreate(title=title, type_id=camp.id), db=db, user=manager)
    counts = {row.system_key: row.project_count for row in routes.list_project_types(include_archived=False, db=db, user=manager)}
    assert counts["camp"] == 2 and counts["event"] == 0
    # Wer nicht alle Projekte sieht, bekommt keine Zahl (verborgene zählten sonst mit)
    reader = routes.list_project_types(include_archived=False, db=db, user=_user(tenant.id, READ, user_id=actor.id))
    assert all(row.project_count is None for row in reader)
