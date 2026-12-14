"""Kreis beim Abschluss einfrieren (hocX 1.16, Paket L2; Konzept 2026-12-12 §1.5, Entscheid 4 a).

- Abschluss: Kreis mit Liste -> eingefrorene Kopie, Protokoll zeigt darauf; Listenänderungen danach
  ändern Vergangenes nicht. Rollen und von Hand gesetzte Personen bleiben lebend.
- Gleicher Stand wird wiederverwendet (Hash), Wiedereröffnen zeigt zurück auf den Ursprung.
- Nachträglich zulassen/entfernen nur mit Kreis-Recht, auditiert, Mandantentrennung.
- Kreise ohne Liste verhalten sich unverändert; Connector sieht nie mehr als die Person.
"""
from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm.attributes import flag_modified

from app.api.routes import reading_circles as routes
from app.claude_access.rights import cut_user
from app.claude_access.sources.photos import protocol_scope_for_user
from app.core.permissions import P
from app.models import Circle, CircleMember, ListEntry, Protocol
from app.schemas.circle_source import CircleSourceBind
from app.schemas.protocol import ProtocolUpdate
from app.schemas.reading_circle import CircleCreate, CircleMemberRef, CircleMembersUpdate, CircleUpdate, FrozenMemberAdmit, ReadingCircleAssignment
from app.services import circle_freeze, circle_source_service, role_service
from app.services.access_service import AccessService
from app.services.protocol_service import ProtocolService
from tests.factories import make_app_user, make_current_user, make_list_definition, make_list_entry, make_protocol, make_template, make_tenant

access = AccessService()
READ = frozenset({P.MEETINGS_READ})
EDIT = READ | {P.MEETINGS_EDIT, P.MEETINGS_READ_DRAFTS}
MANAGE = EDIT | {P.READING_CIRCLES_MANAGE}


def _proof(user):
    return dataclasses.replace(user, mfa_verified=True, auth_time=datetime.now(UTC))


def _persons(*people):
    return {"participant_ids": [p.id for p in people]}


def _code(exc: pytest.ExceptionInfo) -> str:
    detail = exc.value.detail
    return detail.get("code") if isinstance(detail, dict) else str(detail)


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Einfrier-Organisation")
    template = make_template(db, tenant.id, "TK-Sitzung")
    people = {
        key: make_app_user(db, f"{key}-frieren@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Frieren", role_code=role)
        for key, role in (("anna", "reader"), ("beat", "reader"), ("cora", "reader"), ("kasse", "kassier"), ("verwalter", "admin"))
    }
    groups = make_list_definition(db, tenant.id, "Gruppen", first_title="Name", second_title="Mitglieder", second_type="participants")
    entry = make_list_entry(db, groups.id, 10, values={"k1": {"text_value": "TK"}, "k2": _persons(people["anna"])})
    circle = Circle(tenant_id=tenant.id, name="TK")
    db.add(circle)
    db.flush()

    other = make_tenant(db, "Fremde Einfrier-Organisation")
    stranger = make_app_user(db, "fremd-frieren@example.com", tenant_id=other.id, role_code="admin")

    def user(key, permissions=READ):
        return make_current_user(tenant.id, user_id=people[key].id, permissions=frozenset(permissions))

    users = {key: user(key) for key in ("anna", "beat", "cora", "kasse")}
    users["verwalter"] = _proof(user("verwalter", MANAGE))
    users["schreiber"] = user("verwalter", EDIT)
    users["fremd"] = _proof(make_current_user(other.id, user_id=stranger.id, permissions=MANAGE))
    org = SimpleNamespace(tenant=tenant, other=other, template=template, people=people, groups=groups, entry=entry, circle=circle,
                          users=users, stranger=stranger)
    routes.bind_reading_circle_source(
        circle_id=circle.public_id, payload=CircleSourceBind(list_id=groups.public_id, person_column="k2"), db=db, user=users["verwalter"],
    )
    db.refresh(circle)
    return org


def _set_list(db, org, *people):
    entry = db.get(ListEntry, org.entry.id)
    entry.values_json = {**entry.values_json, "k2": _persons(*people)}
    flag_modified(entry, "values_json")
    db.flush()
    circle_source_service.after_list_change(db, None, org.groups, reason="test")


def _protocol(db, org, number, *, circle=None, day=1):
    protocol = make_protocol(db, org.tenant.id, org.template.id, number, date(2026, 11, day), status="durchgeführt")
    protocol.reading_circle_id = (circle or org.circle).id
    db.flush()
    return protocol


def _close(db, protocol):
    ProtocolService().update_protocol(db, protocol.id, ProtocolUpdate(status="abgeschlossen"))
    db.refresh(protocol)
    return protocol


def _reopen(db, protocol):
    ProtocolService().update_protocol(db, protocol.id, ProtocolUpdate(status="durchgeführt"))
    db.refresh(protocol)
    return protocol


def _reads(db, org, protocol):
    return {key for key in ("anna", "beat", "cora", "kasse") if access.can_read_protocol(db, org.users[key], protocol.id)}


def _audits(db, tenant_id, action):
    return db.execute(text("SELECT entity_id, details_json FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"),
                      {"t": tenant_id, "a": action}).all()


# ── Abschluss und Wirkung ────────────────────────────────────────────────────────────────────


def test_close_freezes_list_members_and_later_list_changes_do_not_reach_back(db, org):
    protocol = _close(db, _protocol(db, org, "F-1"))
    copy = db.get(Circle, protocol.reading_circle_id)
    assert copy.id != org.circle.id and copy.frozen_from_id == org.circle.id and copy.frozen_at is not None
    assert copy.name == "TK" and copy.source_id is None and copy.member_hash == circle_freeze.member_hash({org.people["anna"].id})
    assert set(db.scalars(select(CircleMember.user_id).where(CircleMember.circle_id == copy.id, CircleMember.frozen.is_(True)))) == {org.people["anna"].id}
    assert _reads(db, org, protocol) == {"anna"}
    # Umteilung in der Liste: Anna raus, Beat rein - das abgeschlossene Protokoll bleibt bei Anna
    _set_list(db, org, org.people["beat"])
    assert _reads(db, org, protocol) == {"anna"}
    # Ein neues Protokoll (Ursprungskreis) folgt der Liste
    later = _close(db, _protocol(db, org, "F-2", day=2))
    assert _reads(db, org, later) == {"beat"}
    frozen = _audits(db, org.tenant.id, "circle.frozen")
    assert [row.entity_id for row in frozen] == [org.circle.id, org.circle.id]
    assert frozen[0].details_json["protocol"] == str(protocol.public_id) and frozen[0].details_json["reused"] is False


def test_roles_and_manual_entries_stay_live(db, org):
    protocol = _close(db, _protocol(db, org, "L-1"))
    kassier = role_service.system_role(db, org.tenant.id, "kassier")
    members = [CircleMemberRef(kind="role", id=kassier.public_id), CircleMemberRef(kind="user", id=org.people["cora"].public_id)]
    routes.replace_reading_circle_members(org.circle.public_id, CircleMembersUpdate(members=members), db=db, user=org.users["verwalter"])
    # Neu von Hand bzw. über eine Rolle im Kreis: liest auch das abgeschlossene Protokoll (Entscheid 4 a)
    assert _reads(db, org, protocol) == {"anna", "cora", "kasse"}
    routes.replace_reading_circle_members(org.circle.public_id, CircleMembersUpdate(members=[]), db=db, user=org.users["verwalter"])
    assert _reads(db, org, protocol) == {"anna"}


def test_manual_entry_also_in_list_is_frozen(db, org):
    # Anna steht von Hand UND in der Liste (Vorrang von Hand): sie kommt beim Abschluss aus der Liste
    routes.replace_reading_circle_members(
        org.circle.public_id, CircleMembersUpdate(members=[CircleMemberRef(kind="user", id=org.people["anna"].public_id)]),
        db=db, user=org.users["verwalter"],
    )
    protocol = _close(db, _protocol(db, org, "M-1"))
    routes.replace_reading_circle_members(org.circle.public_id, CircleMembersUpdate(members=[]), db=db, user=org.users["verwalter"])
    _set_list(db, org)
    assert _reads(db, org, protocol) == {"anna"}


def test_same_state_is_reused_and_changed_state_gets_new_copy(db, org):
    first = _close(db, _protocol(db, org, "R-1"))
    second = _close(db, _protocol(db, org, "R-2", day=2))
    assert first.reading_circle_id == second.reading_circle_id
    assert _audits(db, org.tenant.id, "circle.frozen")[-1].details_json["reused"] is True
    _set_list(db, org, org.people["anna"], org.people["beat"])
    third = _close(db, _protocol(db, org, "R-3", day=3))
    assert third.reading_circle_id not in (first.reading_circle_id, org.circle.id)
    assert len(circle_freeze.frozen_states(db, org.circle)) == 2


def test_reopen_points_back_to_origin_and_drops_unused_copy(db, org):
    protocol = _close(db, _protocol(db, org, "W-1"))
    copy_id = protocol.reading_circle_id
    _reopen(db, protocol)
    assert protocol.reading_circle_id == org.circle.id
    assert db.get(Circle, copy_id) is None
    # Erneut abschliessen friert den dann aktuellen Stand ein; zweimal freigeben ist ohne Wirkung
    _set_list(db, org, org.people["beat"])
    _close(db, protocol)
    assert _reads(db, org, protocol) == {"beat"}
    circle_freeze.release_protocol(db, protocol)
    circle_freeze.release_protocol(db, protocol)
    assert protocol.reading_circle_id == org.circle.id
    assert [row.details_json["deleted"] for row in _audits(db, org.tenant.id, "circle.frozen_released")] == [True, True]


def test_reopen_keeps_copy_shared_with_other_protocol_and_freeze_is_idempotent(db, org):
    first = _close(db, _protocol(db, org, "S-1"))
    second = _close(db, _protocol(db, org, "S-2", day=2))
    copy_id = first.reading_circle_id
    assert circle_freeze.freeze_protocol(db, first) is None  # schon eingefroren
    _reopen(db, second)
    assert db.get(Circle, copy_id) is not None and first.reading_circle_id == copy_id


def test_circle_without_source_is_not_frozen(db, org):
    plain = routes.create_reading_circle(CircleCreate(name="Vorstand", members=[CircleMemberRef(kind="user", id=org.people["cora"].public_id)]),
                                         db=db, user=org.users["verwalter"])
    circle = db.scalar(select(Circle).where(Circle.public_id == plain.id))
    protocol = _close(db, _protocol(db, org, "P-1", circle=circle))
    assert protocol.reading_circle_id == circle.id
    assert circle_freeze.frozen_states(db, circle) == []


def test_frozen_copies_do_not_block_names_and_are_not_selectable(db, org):
    protocol = _close(db, _protocol(db, org, "N-1"))
    copy = db.get(Circle, protocol.reading_circle_id)
    # Abgleich benennt den Ursprung nicht in «TK (2)» um
    _set_list(db, org, org.people["beat"])
    db.refresh(org.circle)
    assert org.circle.name == "TK"
    routes.update_reading_circle(org.circle.public_id, CircleUpdate(name="Technik"), db=db, user=org.users["verwalter"])
    routes.create_reading_circle(CircleCreate(name="TK"), db=db, user=org.users["verwalter"])
    assert all(c.frozen is False for c in routes.list_reading_circles(include_archived=True, db=db, user=org.users["verwalter"]))
    other = _protocol(db, org, "N-2", day=2)
    with pytest.raises(HTTPException) as exc:
        routes.set_protocol_reading_circle(other.public_id, ReadingCircleAssignment(circle_id=copy.public_id), db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_frozen"


def test_resaving_origin_on_closed_protocol_changes_nothing(db, org):
    protocol = _close(db, _protocol(db, org, "O-1"))
    copy_id = protocol.reading_circle_id
    _set_list(db, org, org.people["beat"])
    # Auch ohne Kreis-Recht: der Ursprung des Stands gilt als unverändert (kein Neu-Einfrieren auf heute)
    routes.set_protocol_reading_circle(protocol.public_id, ReadingCircleAssignment(circle_id=org.circle.public_id), db=db, user=org.users["schreiber"])
    db.refresh(protocol)
    assert protocol.reading_circle_id == copy_id and _reads(db, org, protocol) == {"anna"}


def test_fines_of_closed_protocol_only_from_same_state(db, org):
    first = _close(db, _protocol(db, org, "B-1"))
    _set_list(db, org, org.people["beat"])
    second = _close(db, _protocol(db, org, "B-2", day=2))
    assert circle_freeze.fines_circle_ids(db, org.tenant.id, second.reading_circle_id) == {second.reading_circle_id}
    assert circle_freeze.fines_circle_ids(db, org.tenant.id, org.circle.id) == {org.circle.id, first.reading_circle_id, second.reading_circle_id}


def test_assigning_list_circle_to_closed_protocol_freezes_it(db, org):
    plain = Circle(tenant_id=org.tenant.id, name="Leer")
    db.add(plain)
    db.flush()
    protocol = _close(db, _protocol(db, org, "A-1", circle=plain))
    routes.set_protocol_reading_circle(protocol.public_id, ReadingCircleAssignment(circle_id=org.circle.public_id), db=db, user=org.users["verwalter"])
    db.refresh(protocol)
    copy = db.get(Circle, protocol.reading_circle_id)
    assert copy.frozen_from_id == org.circle.id
    # Zurück auf den Kreis ohne Liste: der nicht mehr verwendete Stand fällt weg
    routes.set_protocol_reading_circle(protocol.public_id, ReadingCircleAssignment(circle_id=plain.public_id), db=db, user=org.users["verwalter"])
    assert db.get(Circle, copy.id) is None


# ── Nachträglich zulassen / entfernen ───────────────────────────────────────────────────────


def test_admit_and_remove_frozen_member(db, org):
    protocol = _close(db, _protocol(db, org, "Z-1"))
    copy = db.get(Circle, protocol.reading_circle_id)
    read = routes.admit_frozen_member(copy.public_id, FrozenMemberAdmit(person_id=org.people["beat"].public_id), db=db, user=org.users["verwalter"])
    assert {m.label for m in read.circle.members if m.frozen} == {"Anna Frieren", "Beat Frieren"}
    assert [p.protocol_number for p in read.protocols] == ["Z-1"]  # wen das Zulassen betrifft
    assert _reads(db, org, protocol) == {"anna", "beat"}
    db.refresh(copy)
    assert copy.member_hash == circle_freeze.member_hash({org.people["anna"].id, org.people["beat"].id})
    # zweimal zulassen ist ohne Wirkung
    routes.admit_frozen_member(copy.public_id, FrozenMemberAdmit(person_id=org.people["beat"].public_id), db=db, user=org.users["verwalter"])
    assert len(_audits(db, org.tenant.id, "circle.frozen_member_admitted")) == 1
    routes.remove_frozen_member(copy.public_id, org.people["anna"].public_id, db=db, user=org.users["verwalter"])
    assert _reads(db, org, protocol) == {"beat"}
    removed = _audits(db, org.tenant.id, "circle.frozen_member_removed")
    assert removed[0].entity_id == org.circle.id and removed[0].details_json["removed"] == [str(org.people["anna"].public_id)]
    # Verlauf des Ursprungs zeigt die Stände
    actions = {entry.action for entry in routes.reading_circle_history(org.circle.public_id, db=db, user=org.users["verwalter"])}
    assert {"circle.frozen", "circle.frozen_member_admitted", "circle.frozen_member_removed"} <= actions


def test_live_member_cannot_be_removed_from_frozen_state(db, org):
    routes.replace_reading_circle_members(
        org.circle.public_id, CircleMembersUpdate(members=[CircleMemberRef(kind="user", id=org.people["cora"].public_id)]),
        db=db, user=org.users["verwalter"],
    )
    copy = db.get(Circle, _close(db, _protocol(db, org, "Z-2")).reading_circle_id)
    with pytest.raises(HTTPException) as exc:
        routes.remove_frozen_member(copy.public_id, org.people["cora"].public_id, db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_member_live"
    # Fest UND von Hand am Ursprung: Entfernen hätte keine Wirkung -> 409
    routes.admit_frozen_member(copy.public_id, FrozenMemberAdmit(person_id=org.people["cora"].public_id), db=db, user=org.users["verwalter"])
    with pytest.raises(HTTPException) as exc:
        routes.remove_frozen_member(copy.public_id, org.people["cora"].public_id, db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_member_live"
    # Lebende Person fest zulassen: bleibt nach dem Entfernen am Ursprung
    routes.admit_frozen_member(copy.public_id, FrozenMemberAdmit(person_id=org.people["cora"].public_id), db=db, user=org.users["verwalter"])
    routes.replace_reading_circle_members(org.circle.public_id, CircleMembersUpdate(members=[]), db=db, user=org.users["verwalter"])
    assert "cora" in _reads(db, org, db.scalar(select(Protocol).where(Protocol.reading_circle_id == copy.id)))


def test_frozen_member_routes_need_manage_and_own_tenant(db, org):
    copy = db.get(Circle, _close(db, _protocol(db, org, "Z-3")).reading_circle_id)
    payload = FrozenMemberAdmit(person_id=org.people["beat"].public_id)
    with pytest.raises(HTTPException) as exc:
        routes.admit_frozen_member(copy.public_id, payload, db=db, user=org.users["schreiber"])
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        routes.admit_frozen_member(copy.public_id, payload, db=db, user=org.users["fremd"])
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        routes.list_frozen_states(org.circle.public_id, db=db, user=org.users["fremd"])
    assert exc.value.status_code == 404
    # Person eines fremden Mandanten = unbekannt
    with pytest.raises(HTTPException) as exc:
        routes.admit_frozen_member(copy.public_id, FrozenMemberAdmit(person_id=org.stranger.public_id), db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_member_unknown"
    # Nur eingefrorene Stände
    with pytest.raises(HTTPException) as exc:
        routes.admit_frozen_member(org.circle.public_id, payload, db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_not_frozen"


# ── Lesen für die Oberfläche (L3) ────────────────────────────────────────────────────────────


def test_protocol_reading_circle_reports_state_and_origin(db, org):
    protocol = _close(db, _protocol(db, org, "U-1"))
    managed = routes.get_protocol_reading_circle(protocol.public_id, db=db, user=org.users["verwalter"])
    assert managed.frozen is True and managed.frozen_at is not None
    assert managed.origin_id == org.circle.public_id and managed.origin_name == "TK"
    assert managed.circle.frozen_from_id == org.circle.public_id and managed.circle.members
    editor = routes.get_protocol_reading_circle(protocol.public_id, db=db, user=org.users["schreiber"])
    assert editor.frozen is True and editor.circle.members == []
    with pytest.raises(HTTPException):
        routes.get_protocol_reading_circle(protocol.public_id, db=db, user=org.users["anna"])
    with pytest.raises(HTTPException) as exc:
        routes.get_protocol_reading_circle(protocol.public_id, db=db, user=org.users["fremd"])
    assert exc.value.status_code == 404
    states = routes.list_frozen_states(org.circle.public_id, db=db, user=org.users["verwalter"])
    assert [p.protocol_number for p in states[0].protocols] == ["U-1"]
    # Offenes Protokoll: Ursprungskreis, nicht eingefroren
    open_one = _protocol(db, org, "U-2", day=2)
    plain = routes.get_protocol_reading_circle(open_one.public_id, db=db, user=org.users["verwalter"])
    assert plain.frozen is False and plain.origin_id == org.circle.public_id


# ── Übernahme aus dem Vorgänger, Connector ──────────────────────────────────────────────────


def test_carry_over_treats_frozen_state_like_origin(db, org):
    closed = _close(db, _protocol(db, org, "C-1"))
    following = _protocol(db, org, "C-2", day=2)
    service = ProtocolService()
    assert service._carry_over_compatible(db, source_protocol_id=closed.id, target_protocol_id=following.id)
    other = Circle(tenant_id=org.tenant.id, name="Anderer")
    db.add(other)
    db.flush()
    following.reading_circle_id = other.id
    db.flush()
    assert not service._carry_over_compatible(db, source_protocol_id=closed.id, target_protocol_id=following.id)


def test_connector_follows_frozen_state(db, org):
    protocol = _close(db, _protocol(db, org, "K-1"))
    _set_list(db, org, org.people["beat"])
    for who, expected in (("anna", True), ("beat", False)):
        connector_user = cut_user(org.users[who])
        scope = protocol_scope_for_user(db, connector_user)
        assert (protocol.id in set(db.scalars(select(Protocol.id).where(scope.readable(Protocol.id))))) is expected, who
        assert access.can_read_protocol(db, connector_user, protocol.id) is expected, who


# ── Export/Import und Klon ──────────────────────────────────────────────────────────────────


def test_clone_and_export_import_keep_frozen_state(db, org):
    from app.services.tenant_clone_service import TenantCloneService
    from tests.test_tenant_export_import import _export_import

    protocol = _close(db, _protocol(db, org, "E-1"))
    routes.admit_frozen_member(db.get(Circle, protocol.reading_circle_id).public_id, FrozenMemberAdmit(person_id=org.people["beat"].public_id),
                               db=db, user=org.users["verwalter"])
    cloned = TenantCloneService().clone_full(db, org.tenant.id, "Einfrier-Organisation (Kopie)")
    imported, _warnings = _export_import(db, org.tenant.id, new_name="Einfrier-Organisation (Import)")
    for target in (cloned, imported):
        target_protocol = db.scalar(select(Protocol).where(Protocol.tenant_id == target.id, Protocol.protocol_number == "E-1"))
        copy = db.get(Circle, target_protocol.reading_circle_id)
        assert copy.frozen_from_id is not None and copy.frozen_at is not None and copy.name == "TK"
        origin = db.get(Circle, copy.frozen_from_id)
        assert origin.tenant_id == target.id and origin.frozen_from_id is None
        fixed = set(db.scalars(select(CircleMember.user_id).where(CircleMember.circle_id == copy.id, CircleMember.frozen.is_(True))))
        assert copy.member_hash == circle_freeze.member_hash(fixed)
        assert all(member.tenant_id == target.id for member in db.scalars(select(CircleMember).where(CircleMember.circle_id == copy.id)))
    # Klon übernimmt die Personen: beide festen Personen bleiben fest
    clone_protocol = db.scalar(select(Protocol).where(Protocol.tenant_id == cloned.id, Protocol.protocol_number == "E-1"))
    assert len(set(db.scalars(select(CircleMember.user_id).where(
        CircleMember.circle_id == clone_protocol.reading_circle_id, CircleMember.frozen.is_(True))))) == 2


def test_database_rejects_frozen_role_row(db, org):
    from sqlalchemy.exc import IntegrityError

    kassier = role_service.system_role(db, org.tenant.id, "kassier")
    savepoint = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.execute(text("INSERT INTO circle_member (tenant_id, circle_id, kind, role_id, frozen) VALUES (:t, :c, 'role', :r, TRUE)"),
                   {"t": org.tenant.id, "c": org.circle.id, "r": kassier.id})
    savepoint.rollback()


def test_database_rejects_cross_tenant_copy(db, org):
    from sqlalchemy.exc import IntegrityError

    savepoint = db.begin_nested()
    with pytest.raises(IntegrityError):
        db.execute(text("INSERT INTO circle (tenant_id, name, frozen_from_id, frozen_at) VALUES (:t, 'Fremdkopie', :c, now())"),
                   {"t": org.other.id, "c": org.circle.id})
    savepoint.rollback()


def test_protocol_read_carries_circle_name_and_state_date(db, org):
    from app.api.routes import protocols as protocol_routes

    protocol = _close(db, _protocol(db, org, "H-1"))
    copy = db.get(Circle, protocol.reading_circle_id)
    editor = protocol_routes.get_protocol(protocol.public_id, db=db, user=org.users["schreiber"])
    assert editor.reading_circle_id == copy.public_id
    assert editor.reading_circle_name == "TK" and editor.reading_circle_frozen_at == copy.frozen_at
    # Leser ohne Kreis-Auswahl: «Stand vom» ja, Name nein (wie GET /reading-circles)
    reader = protocol_routes.get_protocol(protocol.public_id, db=db, user=org.users["anna"])
    assert reader.reading_circle_name is None and reader.reading_circle_frozen_at == copy.frozen_at
    # Offenes Protokoll mit Ursprungskreis: Name, kein Stand
    open_one = protocol_routes.get_protocol(_protocol(db, org, "H-2", day=2).public_id, db=db, user=org.users["schreiber"])
    assert open_one.reading_circle_name == "TK" and open_one.reading_circle_frozen_at is None
