"""Lesekreise (hocX 1.15, Paket K2) - Regel, Ausgänge, Verwaltung und Mandantentrennung.

Regel (services/protocol_read_scope.py, Entscheide F4 B / F5 A):
- Protokoll ohne Lesekreis: bisherige Regel (eingeschränkte Leser die zugeordneten, übrige Leser
  nur abgeschlossene, mit «Entwürfe ansehen» alle).
- Protokoll mit Lesekreis: für Leser ohne «Entwürfe ansehen» allein der Kreis - nur abgeschlossen
  und nur für Mitglieder (direkt oder über eine Rolle). Der Kreis sieht keine Entwürfe.
Geprüft über Einzelabruf, Protokollliste, Pendenzen, Text-SQL (Bussen-Statistik), Anliegen,
Auskunft und Claude-Connector (darf nie mehr sehen als die Person).
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.api.routes import protocols as protocol_routes
from app.api.routes import reading_circles as routes
from app.claude_access.rights import cut_user
from app.claude_access.sources.photos import protocol_scope_for_user
from app.core.permissions import P
from app.models import Circle, CircleMember, Protocol, StoredFile, Template, UserProtocolAccess, UserTemplateAccess
from app.schemas.protocol import ProtocolCreateFromTemplate
from app.schemas.reading_circle import CircleCreate, CircleMemberRef, CircleMembersUpdate, CircleUpdate, ReadingCircleAssignment
from app.services import role_service
from app.services.access_service import AccessService
from app.services.data_export import personal
from app.services.protocol_service import ProtocolService
from app.services.todo_visibility import visible_todo_ids
from tests.factories import (
    make_app_user,
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)

access = AccessService()
READ = frozenset({P.MEETINGS_READ, P.TODOS_COMPLETE_OWN})
EDIT = READ | {P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT, P.TEMPLATES_MANAGE, P.TEMPLATES_EDIT}
MANAGE = READ | {P.READING_CIRCLES_MANAGE}


def _circle(db, tenant_id: int, name: str, *, users=(), roles=()) -> Circle:
    circle = Circle(tenant_id=tenant_id, name=name)
    db.add(circle)
    db.flush()
    for user in users:
        db.add(CircleMember(tenant_id=tenant_id, circle_id=circle.id, kind="user", user_id=user.id))
    for role in roles:
        db.add(CircleMember(tenant_id=tenant_id, circle_id=circle.id, kind="role", role_id=role.id))
    db.flush()
    return circle


def _protocol(db, tenant_id, template_id, number, status, circle=None):
    protocol = make_protocol(db, tenant_id, template_id, number, date(2026, 3, 1), status=status)
    protocol.reading_circle_id = circle.id if circle is not None else None
    db.flush()
    return protocol


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Lesekreis-Organisation")
    template = make_template(db, tenant.id, "Vorstand")
    other_template = make_template(db, tenant.id, "TK")
    people = {
        key: make_app_user(db, f"{key}-kreis@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Kreis", role_code=role)
        for key, role in (("mitglied", "reader"), ("aussen", "reader"), ("kasse", "kassier"), ("schreiber", "writer"), ("eingeschraenkt", "reader"))
    }
    kassier_role = role_service.system_role(db, tenant.id, "kassier")
    vorstand = _circle(db, tenant.id, "Vorstand", users=[people["mitglied"]], roles=[kassier_role])
    protocols = {
        "offen_final": _protocol(db, tenant.id, template.id, "A-1", "abgeschlossen"),
        "offen_entwurf": _protocol(db, tenant.id, template.id, "A-2", "durchgeführt"),
        "kreis_final": _protocol(db, tenant.id, template.id, "K-1", "abgeschlossen", vorstand),
        "kreis_entwurf": _protocol(db, tenant.id, template.id, "K-2", "vorbereitet", vorstand),
        "kreis_tk": _protocol(db, tenant.id, other_template.id, "K-3", "abgeschlossen", vorstand),
    }
    # Eingeschränkter Leser: der Vorlage «Vorstand» zugeordnet (alle ihre Protokolle)
    restricted = people["eingeschraenkt"]
    db.add(UserTemplateAccess(user_id=restricted.id, tenant_id=tenant.id, template_id=template.id))
    for key in ("offen_final", "offen_entwurf", "kreis_final", "kreis_entwurf"):
        db.add(UserProtocolAccess(user_id=restricted.id, tenant_id=tenant.id, protocol_id=protocols[key].id))
    db.flush()

    other = make_tenant(db, "Fremde Lesekreis-Organisation")
    foreign_template = make_template(db, other.id, "Fremd")
    stranger = make_app_user(db, "fremd-kreis@example.com", tenant_id=other.id, role_code="reader")
    foreign_circle = _circle(db, other.id, "Fremdkreis", users=[stranger])
    foreign_protocol = _protocol(db, other.id, foreign_template.id, "F-1", "abgeschlossen", foreign_circle)

    def user(key, permissions=READ):
        return make_current_user(tenant.id, user_id=people[key].id, permissions=frozenset(permissions))

    users = {
        "mitglied": user("mitglied"),
        "aussen": user("aussen"),
        "kasse": user("kasse"),  # Mitglied über die Rolle kassier, ohne «Entwürfe ansehen» in diesem Test
        "schreiber": user("schreiber", EDIT),
        "eingeschraenkt": user("eingeschraenkt"),
        "verwalter": user("schreiber", EDIT | MANAGE),
        "fremd": make_current_user(other.id, user_id=stranger.id, permissions=EDIT | MANAGE),
    }
    return SimpleNamespace(tenant=tenant, other=other, template=template, other_template=other_template, people=people, circle=vorstand,
                           protocols=protocols, users=users, foreign_circle=foreign_circle, foreign_protocol=foreign_protocol,
                           foreign_template=foreign_template, kassier_role=kassier_role, stranger=stranger)


EXPECTED = {
    "mitglied": {"offen_final", "kreis_final", "kreis_tk"},
    "kasse": {"offen_final", "kreis_final", "kreis_tk"},
    "aussen": {"offen_final"},
    "schreiber": {"offen_final", "offen_entwurf", "kreis_final", "kreis_entwurf", "kreis_tk"},
    # Zuordnung über die Vorlage öffnet Protokolle mit Kreis nicht; Entwürfe ohne Kreis weiter
    "eingeschraenkt": {"offen_final", "offen_entwurf"},
}


@pytest.mark.parametrize("who", sorted(EXPECTED))
def test_single_read_and_list_follow_the_same_rule(db, org, who):
    user = org.users[who]
    single = {key for key, protocol in org.protocols.items() if access.can_read_protocol(db, user, protocol.id)}
    assert single == EXPECTED[who]
    listed = protocol_routes.list_protocols(q=None, status_filter=None, skip=0, limit=100, db=db, user=user)
    numbers = {row.protocol_number for row in listed}
    assert numbers == {org.protocols[key].protocol_number for key in EXPECTED[who]}
    scope = access.protocol_read_scope(db, user)
    visible = access.protocol_visibility(db, user)
    assert {key for key, protocol in org.protocols.items() if visible(protocol)} == EXPECTED[who]
    if scope is not None:
        in_sql = set(db.scalars(select(Protocol.id).where(scope.readable(Protocol.id))))
        assert in_sql == {org.protocols[key].id for key in EXPECTED[who]}
        # Text-Abfragen (Bussen-Statistik) mit derselben Regel
        fragment, params = scope.sql_fragment("p")
        by_text = set(db.execute(text("SELECT p.id FROM protocol p WHERE TRUE" + fragment), params).scalars())  # sql-ok: Fragment aus dem Code
        assert by_text == {org.protocols[key].id for key in EXPECTED[who]}
    # Nie ein Protokoll eines fremden Mandanten, auch nicht über eine fremde Kreis-ID
    assert not access.can_read_protocol(db, user, org.foreign_protocol.id)


def test_restricted_reader_member_reads_circle_protocol_of_other_template(db, org):
    db.add(CircleMember(tenant_id=org.tenant.id, circle_id=org.circle.id, kind="user", user_id=org.people["eingeschraenkt"].id))
    db.flush()
    user = org.users["eingeschraenkt"]
    readable = {key for key, protocol in org.protocols.items() if access.can_read_protocol(db, user, protocol.id)}
    assert readable == {"offen_final", "offen_entwurf", "kreis_final", "kreis_tk"}  # Kreis: nie Entwürfe


def test_todos_follow_circle(db, org):
    block = make_protocol_element_block(db, make_protocol_element(db, org.protocols["kreis_final"].id).id, {}, element_type_code="todo")
    todo = make_protocol_todo(db, block.id, task="Kreis-Pendenz")
    db.flush()
    assert visible_todo_ids(db, access.todo_read_scope(db, org.users["mitglied"]), [todo.id]) == {todo.id}
    assert visible_todo_ids(db, access.todo_read_scope(db, org.users["aussen"]), [todo.id]) == set()
    assert not access.can_read_todo(db, org.users["aussen"], todo.id)


def test_personal_export_mentions_only_readable_circle_protocols(db, org):
    allowed = personal.self_service_access(db, org.users["aussen"])
    assert org.protocols["kreis_final"].id not in allowed.protocol_ids
    assert org.protocols["offen_final"].id in allowed.protocol_ids
    member = personal.self_service_access(db, org.users["mitglied"])
    assert org.protocols["kreis_final"].id in member.protocol_ids and org.protocols["kreis_entwurf"].id not in member.protocol_ids


def test_connector_never_sees_more_than_the_person(db, org):
    # Schreiber hat in der App alles; der Connector kürzt «Entwürfe ansehen» weg -> Kreis gilt
    for who, expected in (("schreiber", {"offen_final"}), ("mitglied", {"offen_final", "kreis_final", "kreis_tk"}), ("aussen", {"offen_final"})):
        scope = protocol_scope_for_user(db, cut_user(org.users[who]))
        ids = set(db.scalars(select(Protocol.id).where(scope.readable(Protocol.id))))
        assert ids == {org.protocols[key].id for key in expected}, who
        connector_user = cut_user(org.users[who])
        assert {key for key, p in org.protocols.items() if access.can_read_protocol(db, connector_user, p.id)} <= EXPECTED[who]


def test_cache_token_differs_between_circles(db, org):
    tokens = {who: access.protocol_read_scope(db, org.users[who]).cache_token() for who in ("mitglied", "aussen")}
    assert tokens["mitglied"] != tokens["aussen"]


def test_agenda_items_bound_to_circle_protocol_hidden_for_assigned_reader(db, org):
    from app.models import AgendaItem

    bound = AgendaItem(tenant_id=org.tenant.id, template_id=org.template.id, protocol_id=org.protocols["kreis_final"].id, title="Geheim", earliest_date=date(2026, 1, 1))
    free = AgendaItem(tenant_id=org.tenant.id, template_id=org.template.id, title="Offen", earliest_date=date(2026, 1, 1))
    db.add_all([bound, free])
    db.flush()
    user = org.users["eingeschraenkt"]
    assert access.filter_readable_agenda_items(db, user, [bound, free]) == [free]
    assert not access.can_read_agenda_item(db, user, template_id=org.template.id, protocol_id=bound.protocol_id)
    assert access.can_read_agenda_item(db, user, template_id=org.template.id, protocol_id=None)


# ── Vorlage -> Protokoll (Trigger) ─────────────────────────────────────────


def test_new_protocol_takes_template_default_circle(db, org):
    org.template.default_reading_circle_id = org.circle.id
    db.flush()
    payload = ProtocolCreateFromTemplate(template_id=org.template.public_id, protocol_date=date(2026, 5, 1), protocol_number="N-1")
    protocol_id = ProtocolService().create_from_template(db, payload, tenant_id=org.tenant.id, created_by=org.people["schreiber"].id,
                                                         actor=org.users["schreiber"])
    assert db.get(Protocol, protocol_id).reading_circle_id == org.circle.id
    # Ohne Standard bleibt es bei der bisherigen Regel
    plain = make_protocol(db, org.tenant.id, org.other_template.id, "N-2", date(2026, 5, 2))
    db.refresh(plain)
    assert plain.reading_circle_id is None


def test_set_template_circle_route(db, org):
    read = routes.set_template_reading_circle(org.template.public_id, ReadingCircleAssignment(circle_id=org.circle.public_id), db=db,
                                              user=org.users["verwalter"])
    assert read.default_reading_circle_id == org.circle.public_id
    with pytest.raises(HTTPException) as exc:
        routes.set_template_reading_circle(org.template.public_id, ReadingCircleAssignment(circle_id=None), db=db, user=org.users["mitglied"])
    assert exc.value.status_code == 403


# ── Verwaltung und Rechte ──────────────────────────────────────────────────


def test_manage_requires_permission(db, org):
    with pytest.raises(HTTPException) as exc:
        routes.create_reading_circle(CircleCreate(name="TK"), db=db, user=org.users["schreiber"])
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        routes.list_reading_circles(include_archived=True, db=db, user=org.users["mitglied"])
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        routes.set_protocol_reading_circle(org.protocols["offen_final"].public_id, ReadingCircleAssignment(circle_id=None), db=db,
                                           user=org.users["mitglied"])
    assert exc.value.status_code == 403


def test_create_update_members_archive_delete(db, org):
    admin = org.users["verwalter"]
    reader_role = role_service.system_role(db, org.tenant.id, "reader")
    created = routes.create_reading_circle(
        CircleCreate(name=" TK ", description="Technische Kommission",
                     members=[CircleMemberRef(kind="role", id=reader_role.public_id), CircleMemberRef(kind="user", id=org.people["kasse"].public_id)]),
        db=db, user=admin,
    )
    assert created.name == "TK" and {m.kind for m in created.members} == {"role", "user"}
    with pytest.raises(HTTPException) as exc:
        routes.create_reading_circle(CircleCreate(name="tk"), db=db, user=admin)
    assert exc.value.status_code == 409
    updated = routes.replace_reading_circle_members(created.id, CircleMembersUpdate(members=[]), db=db, user=admin)
    assert updated.members == []
    listed = {circle.name: circle for circle in routes.list_reading_circles(include_archived=True, db=db, user=admin)}
    assert listed["Vorstand"].protocol_count == 3
    # Verwendeter Kreis: nur archivieren
    with pytest.raises(HTTPException) as exc:
        routes.delete_reading_circle(org.circle.public_id, db=db, user=admin)
    assert exc.value.status_code == 409
    archived = routes.update_reading_circle(org.circle.public_id, CircleUpdate(archived=True), db=db, user=admin)
    assert archived.archived
    # Archivierte Kreise wirken weiter ...
    assert not access.can_read_protocol(db, org.users["aussen"], org.protocols["kreis_final"].id)
    # ... sind aber nicht neu wählbar
    with pytest.raises(HTTPException) as exc:
        routes.set_protocol_reading_circle(org.protocols["offen_final"].public_id, ReadingCircleAssignment(circle_id=org.circle.public_id),
                                           db=db, user=admin)
    assert exc.value.status_code == 409
    routes.delete_reading_circle(created.id, db=db, user=admin)
    assert db.scalar(select(Circle).where(Circle.public_id == created.id)) is None


def test_set_protocol_circle_changes_visibility_and_is_audited(db, org):
    editor = org.users["schreiber"]
    protocol = org.protocols["offen_final"]
    read = routes.set_protocol_reading_circle(protocol.public_id, ReadingCircleAssignment(circle_id=org.circle.public_id), db=db, user=editor)
    assert read.reading_circle_id == org.circle.public_id
    assert not access.can_read_protocol(db, org.users["aussen"], protocol.id)
    assert access.can_read_protocol(db, org.users["mitglied"], protocol.id)
    logged = db.execute(text("SELECT count(*) FROM audit_log WHERE action = 'protocol.reading_circle_changed' AND entity_id = :id"),
                        {"id": protocol.id}).scalar()
    assert logged == 1
    routes.set_protocol_reading_circle(protocol.public_id, ReadingCircleAssignment(circle_id=None), db=db, user=org.users["verwalter"])
    assert access.can_read_protocol(db, org.users["aussen"], protocol.id)


# ── Mandantentrennung ──────────────────────────────────────────────────────


def test_foreign_ids_are_rejected_like_unknown(db, org):
    admin = org.users["verwalter"]
    # Fremder Kreis an eigenem Protokoll / eigener Vorlage: 404 wie unbekannt
    for call in (
        lambda: routes.set_protocol_reading_circle(org.protocols["offen_final"].public_id,
                                                   ReadingCircleAssignment(circle_id=org.foreign_circle.public_id), db=db, user=admin),
        lambda: routes.set_template_reading_circle(org.template.public_id, ReadingCircleAssignment(circle_id=org.foreign_circle.public_id),
                                                   db=db, user=admin),
        lambda: routes.update_reading_circle(org.foreign_circle.public_id, CircleUpdate(name="X"), db=db, user=admin),
        lambda: routes.delete_reading_circle(org.foreign_circle.public_id, db=db, user=admin),
        # Fremdes Protokoll / fremde Vorlage mit eigenem Kreis
        lambda: routes.set_protocol_reading_circle(org.foreign_protocol.public_id, ReadingCircleAssignment(circle_id=org.circle.public_id),
                                                   db=db, user=admin),
        lambda: routes.set_template_reading_circle(org.foreign_template.public_id, ReadingCircleAssignment(circle_id=None), db=db, user=admin),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    # Fremde Rolle oder Person als Mitglied: 400 wie unbekannt
    foreign_role = role_service.system_role(db, org.other.id, "reader")
    for member in (CircleMemberRef(kind="role", id=foreign_role.public_id), CircleMemberRef(kind="user", id=org.stranger.public_id)):
        with pytest.raises(HTTPException) as exc:
            routes.replace_reading_circle_members(org.circle.public_id, CircleMembersUpdate(members=[member]), db=db, user=admin)
        assert exc.value.status_code == 400
    # Liste nur eigene Kreise
    assert {c.name for c in routes.list_reading_circles(include_archived=True, db=db, user=admin)} == {"Vorstand"}
    assert {c.name for c in routes.list_reading_circles(include_archived=True, db=db, user=org.users["fremd"])} == {"Fremdkreis"}


def test_database_blocks_cross_tenant_references(db, org):
    foreign_role = role_service.system_role(db, org.other.id, "reader")
    for row in (
        CircleMember(tenant_id=org.tenant.id, circle_id=org.circle.id, kind="role", role_id=foreign_role.id),
        CircleMember(tenant_id=org.tenant.id, circle_id=org.circle.id, kind="user", user_id=org.stranger.id),
        CircleMember(tenant_id=org.tenant.id, circle_id=org.foreign_circle.id, kind="user", user_id=org.people["aussen"].id),
        CircleMember(tenant_id=org.tenant.id, circle_id=org.circle.id, kind="role", role_id=org.kassier_role.id, user_id=org.people["aussen"].id),
    ):
        with pytest.raises(IntegrityError), db.begin_nested():
            db.add(row)
            db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(text("UPDATE protocol SET reading_circle_id = :c WHERE id = :p"), {"c": org.foreign_circle.id, "p": org.protocols["offen_final"].id})
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(text("UPDATE template SET default_reading_circle_id = :c WHERE id = :t"), {"c": org.foreign_circle.id, "t": org.template.id})
    # Ein verwendeter Kreis lässt sich auch direkt nicht löschen (kein stilles Zurückfallen)
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(text("DELETE FROM circle WHERE id = :c"), {"c": org.circle.id})


# ── F-153: «Entwürfe ansehen» öffnet keine Ablage/Fotos ───────────────────


def test_read_drafts_alone_does_not_open_storage_files(db, org):
    stored = StoredFile(tenant_id=org.tenant.id, original_name="ablage.pdf", mime_type="application/pdf", storage_path="uploads/k2-ablage.pdf")
    photo = StoredFile(tenant_id=org.tenant.id, original_name="foto.jpg", mime_type="image/jpeg", storage_path="uploads/k2-foto.jpg")
    db.add_all([stored, photo])
    db.flush()
    drafts_only = make_current_user(org.tenant.id, user_id=org.people["kasse"].id, permissions=READ | {P.MEETINGS_READ_DRAFTS})
    for file in (stored, photo):
        with pytest.raises(HTTPException) as exc:
            access.ensure_can_read_stored_file(db, drafts_only, file.id)
        assert exc.value.status_code == 404
    access.ensure_can_read_stored_file(db, make_current_user(org.tenant.id, user_id=org.people["kasse"].id, permissions=READ | {P.FILES_READ}), stored.id)
    access.ensure_can_read_stored_file(db, make_current_user(org.tenant.id, user_id=org.people["kasse"].id, permissions=READ | {P.PHOTOS_READ}), photo.id)


def test_reading_circle_membership_interface(db, org):
    assert access.reading_circle_membership(db, org.users["mitglied"], org.protocols["kreis_final"].id) is True
    assert access.reading_circle_membership(db, org.users["kasse"], org.protocols["kreis_final"].id) is True  # über die Rolle
    assert access.reading_circle_membership(db, org.users["aussen"], org.protocols["kreis_final"].id) is False
    assert access.reading_circle_membership(db, org.users["aussen"], org.protocols["offen_final"].id) is None
    assert access.reading_circle_membership(db, org.users["mitglied"], org.foreign_protocol.id) is None


def test_member_options_only_own_tenant_and_need_manage(db, org):
    options = routes.list_reading_circle_member_options(db=db, user=org.users["verwalter"])
    people = {person["id"] for person in options["people"]}
    assert org.people["mitglied"].public_id in people and org.stranger.public_id not in people
    assert {role["system_key"] for role in options["roles"]} >= {"admin", "reader", "kassier"}
    with pytest.raises(HTTPException) as exc:
        routes.list_reading_circle_member_options(db=db, user=org.users["schreiber"])
    assert exc.value.status_code == 403


def test_loosening_circle_of_closed_protocol_needs_manage(db, org):
    editor = org.users["schreiber"]
    closed = org.protocols["kreis_final"]
    for target in (None, _circle(db, org.tenant.id, "Anderer").public_id):
        with pytest.raises(HTTPException) as exc:
            routes.set_protocol_reading_circle(closed.public_id, ReadingCircleAssignment(circle_id=target), db=db, user=editor)
        assert exc.value.status_code == 403
    # Offenes Protokoll: Protokollführung darf ändern; Verwaltung darf auch beim abgeschlossenen
    routes.set_protocol_reading_circle(org.protocols["kreis_entwurf"].public_id, ReadingCircleAssignment(circle_id=None), db=db, user=editor)
    routes.set_protocol_reading_circle(closed.public_id, ReadingCircleAssignment(circle_id=None), db=db, user=org.users["verwalter"])


def test_circle_list_shows_members_only_to_managers(db, org):
    editor_view = routes.list_reading_circles(include_archived=True, db=db, user=org.users["schreiber"])
    assert editor_view and all(circle.members == [] for circle in editor_view)
    manager_view = routes.list_reading_circles(include_archived=True, db=db, user=org.users["verwalter"])
    assert any(circle.members for circle in manager_view)


def test_frozen_pending_todos_filtered_by_circle(db, org):
    from app.schemas.protocol import TodoListItem

    items = [TodoListItem.model_construct(protocol_id=org.protocols["kreis_final"].public_id),
             TodoListItem.model_construct(protocol_id=org.protocols["offen_final"].public_id)]
    assert [i.protocol_id for i in protocol_routes._readable_pending(db, org.users["aussen"], items)] == [org.protocols["offen_final"].public_id]
    assert len(protocol_routes._readable_pending(db, org.users["mitglied"], items)) == 2


# ── Export/Import und Klon nehmen Kreise mit (nie «kein Kreis») ──────────


def _circle_state(db, tenant_id):
    protocols = {p.protocol_number: p.reading_circle_id for p in db.scalars(select(Protocol).where(Protocol.tenant_id == tenant_id))}
    circles = {c.id: c for c in db.scalars(select(Circle).where(Circle.tenant_id == tenant_id))}
    members = list(db.scalars(select(CircleMember).where(CircleMember.tenant_id == tenant_id)))
    return protocols, circles, members


def test_clone_and_export_import_keep_reading_circles(db, org):
    from app.services.tenant_clone_service import TenantCloneService
    from tests.test_tenant_export_import import _export_import

    org.template.default_reading_circle_id = org.circle.id
    db.flush()
    cloned = TenantCloneService().clone_full(db, org.tenant.id, "Lesekreis-Organisation (Kopie)")
    imported, warnings = _export_import(db, org.tenant.id, new_name="Lesekreis-Organisation (Import)")
    # Import in dieselbe Installation: Konten mit bestehender Adresse werden nicht übernommen - das
    # Personen-Mitglied fällt mit Warnung weg (der Kreis wird enger, nie weiter)
    assert any("Kreis-Mitglied" in warning for warning in warnings)
    for target, kinds in ((cloned, {"user", "role"}), (imported, {"role"})):
        protocols, circles, members = _circle_state(db, target.id)
        assert protocols["A-1"] is None
        assert protocols["K-1"] is not None and circles[protocols["K-1"]].name == "Vorstand"
        assert {m.kind for m in members if m.circle_id == protocols["K-1"]} == kinds
        assert all(m.tenant_id == target.id for m in members)
        templates = {t.name: t.default_reading_circle_id for t in db.scalars(select(Template).where(Template.tenant_id == target.id))}
        assert templates["Vorstand"] == protocols["K-1"]
