"""Kreise aus Listen (hocX 1.16, Paket L1) - Bindung, Abgleich, Schutzregeln, Mandantentrennung.

Entscheide 12.12.2026 (alle nach Empfehlung a): Personenspalte (mit Filter) und Gruppenliste; eine
Listenänderung wirkt sofort mit MFA-Nachweis, Audit und Meldung, ohne Selbsteintrag; gebundene Listen
bearbeiten weiter Personen mit meetings.edit (nur mit MFA), Binden und Massenimport nur mit dem
Kreis-Recht; Personen ohne Login werden geführt und markiert.
"""
from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.api.routes import lists as list_routes
from app.api.routes import reading_circles as routes
from app.api.routes import todo_assign_groups as group_routes
from app.core.permissions import P
from app.models import Circle, CircleMember, InboxItem, ListDefinition, ListEntry
from app.models.entities import CircleSource
from app.schemas.circle_source import CircleSetCreate, CircleSourceBind, CircleSourcePreviewRequest
from app.schemas.list_definition import ListColumnUpdate, ListEntryCreate, ListEntryUpdate
from app.schemas.reading_circle import CircleMemberRef, CircleMembersUpdate, CircleUpdate
from app.services import circle_source_service
from tests.factories import make_app_user, make_current_user, make_list_definition, make_list_entry, make_participant, make_tenant

EDIT = frozenset({P.MEETINGS_READ, P.MEETINGS_EDIT})
MANAGE = EDIT | {P.READING_CIRCLES_MANAGE}


def _proof(user):
    """Sitzung mit zweitem Faktor und frischer Bestätigung (MFA-Nachweis)."""
    return dataclasses.replace(user, mfa_verified=True, auth_time=datetime.now(UTC))


def _persons(entry_people):
    return {"participant_ids": [p.id for p in entry_people]}


def _code(exc: pytest.ExceptionInfo) -> str:
    detail = exc.value.detail
    return detail.get("code") if isinstance(detail, dict) else str(detail)


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Kreisquelle-Organisation")
    people = {
        key: make_app_user(db, f"{key}-quelle@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Quelle", role_code=role)
        for key, role in (("anna", "reader"), ("beat", "reader"), ("cora", "writer"), ("verwalter", "admin"), ("dora", "reader"))
    }
    ohne_login = make_participant(db, tenant.id, "Ohne Login")
    # Gruppenliste: Name (Text) · Mitglieder (Personen) · Bereich (Text)
    groups = make_list_definition(db, tenant.id, "Gruppen", first_title="Name", second_title="Mitglieder", second_type="participants",
                                  extra_columns=[("Bereich", "text")])
    tk = make_list_entry(db, groups.id, 10, values={"k1": {"text_value": "TK"}, "k2": _persons([people["anna"], ohne_login]),
                                                    "k3": {"text_value": "Technik"}})
    leitung = make_list_entry(db, groups.id, 20, values={"k1": {"text_value": "Leitung"}, "k2": _persons([people["beat"]]),
                                                         "k3": {"text_value": "Leitung"}})
    circle = Circle(tenant_id=tenant.id, name="Technik")
    db.add(circle)
    db.flush()

    other = make_tenant(db, "Fremde Kreisquelle-Organisation")
    stranger = make_app_user(db, "fremd-quelle@example.com", tenant_id=other.id, role_code="admin")
    foreign_list = make_list_definition(db, other.id, "Fremdliste", second_title="Personen", second_type="participants")
    foreign_circle = Circle(tenant_id=other.id, name="Fremdkreis")
    db.add(foreign_circle)
    db.flush()

    def user(key, permissions=EDIT):
        return make_current_user(tenant.id, user_id=people[key].id, permissions=frozenset(permissions))

    users = {
        "cora": _proof(user("cora")),  # meetings.edit mit MFA-Nachweis
        "cora_ohne_mfa": user("cora"),
        "anna": _proof(user("anna")),
        "verwalter": _proof(user("verwalter", MANAGE)),
        "fremd": _proof(make_current_user(other.id, user_id=stranger.id, permissions=MANAGE)),
    }
    return SimpleNamespace(tenant=tenant, other=other, people=people, ohne_login=ohne_login, groups=groups, tk=tk, leitung=leitung,
                           circle=circle, foreign_list=foreign_list, foreign_circle=foreign_circle, users=users)


def _members(db, circle_id, *, derived=None):
    statement = select(CircleMember.user_id).where(CircleMember.circle_id == circle_id, CircleMember.kind == "user")
    if derived is True:
        statement = statement.where(CircleMember.source_id.is_not(None))
    elif derived is False:
        statement = statement.where(CircleMember.source_id.is_(None))
    return set(db.scalars(statement))


def _bind(db, org, *, filter_value="Technik"):
    return routes.bind_reading_circle_source(
        circle_id=org.circle.public_id,
        payload=CircleSourceBind(list_id=org.groups.public_id, person_column="k2",
                                 filter_column="k3" if filter_value else None, filter_value=filter_value),
        db=db, user=org.users["verwalter"],
    )


def _audits(db, tenant_id, action):
    return db.execute(
        text("SELECT entity_id, details_json, actor_user_id FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"),
        {"t": tenant_id, "a": action},
    ).all()


# ── Binden und Abgleich ──────────────────────────────────────────────────────────────────────


def test_bind_column_with_filter_materializes_members(db, org):
    read = _bind(db, org)
    assert read.source is not None and read.source.kind == "list_column" and read.source.filter_value == "Technik"
    assert _members(db, org.circle.id, derived=True) == {org.people["anna"].id, org.ohne_login.id}
    by_id = {member.id: member for member in read.members}
    # Personen ohne Login: geführt und markiert (Entscheid 6)
    assert by_id[org.ohne_login.public_id].from_source and by_id[org.ohne_login.public_id].lacks_login
    assert not by_id[org.people["anna"].public_id].lacks_login
    assert _audits(db, org.tenant.id, "circle.source_bound")
    synced = _audits(db, org.tenant.id, "circle.members_synced")
    assert synced and str(org.people["anna"].public_id) in synced[-1].details_json["added"]


def test_bind_without_filter_and_rebind_other_column(db, org):
    _bind(db, org, filter_value=None)
    assert _members(db, org.circle.id, derived=True) == {org.people["anna"].id, org.ohne_login.id, org.people["beat"].id}
    _bind(db, org, filter_value="Leitung")
    assert _members(db, org.circle.id, derived=True) == {org.people["beat"].id}


def test_list_edit_syncs_immediately_with_audit_and_notification(db, org):
    _bind(db, org)
    list_routes.patch_entry(
        list_entry_id=org.tk.public_id, payload=ListEntryUpdate(values={"k2": {"participant_ids": [str(org.people["dora"].public_id)]}}),
        db=db, user=org.users["cora"],
    )
    assert _members(db, org.circle.id, derived=True) == {org.people["dora"].id}
    last = _audits(db, org.tenant.id, "circle.members_synced")[-1]
    assert last.actor_user_id == org.people["cora"].id and last.details_json["reason"] == "entry_updated"
    assert last.details_json["added_count"] == 1 and last.details_json["removed_count"] == 2
    item = db.scalar(select(InboxItem).where(InboxItem.user_id == org.people["verwalter"].id, InboxItem.kind == "circle.members_changed"))
    assert item is not None and item.subject_ref == str(org.circle.public_id) and item.params == {"added": 1, "removed": 2, "renamed": 0}
    # Die handelnde Person bekommt keine Meldung über ihre eigene Änderung
    assert db.scalar(select(InboxItem.id).where(InboxItem.user_id == org.people["cora"].id, InboxItem.kind == "circle.members_changed")) is None


def test_bound_list_needs_mfa_proof_unbound_does_not(db, org):
    payload = ListEntryCreate(values={"k1": {"text_value": "Neu"}})
    # Nicht gebunden: wie bisher ohne Nachweis
    list_routes.create_entry(list_definition_id=org.groups.public_id, payload=payload, db=db, user=org.users["cora_ohne_mfa"])
    _bind(db, org)
    with pytest.raises(HTTPException) as exc:
        list_routes.create_entry(list_definition_id=org.groups.public_id, payload=payload, db=db, user=org.users["cora_ohne_mfa"])
    assert exc.value.status_code == 403 and _code(exc) == "list_bound_mfa_required"
    stale = dataclasses.replace(org.users["cora"], auth_time=datetime.now(UTC) - timedelta(hours=2))
    with pytest.raises(HTTPException) as exc:
        list_routes.create_entry(list_definition_id=org.groups.public_id, payload=payload, db=db, user=stale)
    assert _code(exc) == "step_up_required"
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_column(list_definition_id=org.groups.public_id, column_id="k1", payload=ListColumnUpdate(title="Gruppe"),
                                 db=db, user=org.users["cora_ohne_mfa"])
    assert _code(exc) == "list_bound_mfa_required"


def test_self_enrollment_is_blocked_without_circle_right(db, org):
    _bind(db, org)
    before = dict(db.get(ListEntry, org.tk.id).values_json)
    new_people = {"participant_ids": [str(org.people["anna"].public_id), str(org.people["cora"].public_id)]}
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_entry(list_entry_id=org.tk.public_id, payload=ListEntryUpdate(values={"k2": new_people}), db=db, user=org.users["cora"])
    assert exc.value.status_code == 403 and _code(exc) == "circle_self_enrollment"
    db.expire_all()
    assert db.get(ListEntry, org.tk.id).values_json == before
    assert org.people["cora"].id not in _members(db, org.circle.id)
    # Auch über einen neuen Eintrag, der den Filter erfüllt
    with pytest.raises(HTTPException) as exc:
        list_routes.create_entry(
            list_definition_id=org.groups.public_id,
            payload=ListEntryCreate(values={"k2": {"participant_ids": [str(org.people["cora"].public_id)]}, "k3": {"text_value": "technik "}}),
            db=db, user=org.users["cora"],
        )
    assert _code(exc) == "circle_self_enrollment"


def test_manager_may_enroll_self(db, org):
    _bind(db, org)
    me = org.people["verwalter"]
    list_routes.patch_entry(list_entry_id=org.tk.public_id, payload=ListEntryUpdate(values={"k2": {"participant_ids": [str(me.public_id)]}}),
                            db=db, user=org.users["verwalter"])
    assert _members(db, org.circle.id, derived=True) == {me.id}


def test_mass_change_needs_circle_right(db, org):
    _bind(db, org)
    many = [make_participant(db, org.tenant.id, f"Person {index}") for index in range(circle_source_service.MASS_LIMIT + 1)]
    payload = ListEntryUpdate(values={"k2": {"participant_ids": [str(p.public_id) for p in many]}})
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_entry(list_entry_id=org.tk.public_id, payload=payload, db=db, user=org.users["cora"])
    assert _code(exc) == "circle_mass_change"
    list_routes.patch_entry(list_entry_id=org.tk.public_id, payload=payload, db=db, user=org.users["verwalter"])
    assert len(_members(db, org.circle.id, derived=True)) == circle_source_service.MASS_LIMIT + 1


def test_bound_column_and_list_cannot_be_deleted(db, org):
    _bind(db, org)
    for column_id in ("k2", "k3"):
        with pytest.raises(HTTPException) as exc:
            list_routes.delete_column(list_definition_id=org.groups.public_id, column_id=column_id, db=db, user=org.users["cora"])
        assert exc.value.status_code == 409 and _code(exc) == "list_column_bound_to_circle"
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_column(list_definition_id=org.groups.public_id, column_id="k2", payload=ListColumnUpdate(value_type="text"),
                                 db=db, user=org.users["cora"])
    assert _code(exc) == "list_column_bound_to_circle"
    with pytest.raises(HTTPException) as exc:
        list_routes.delete_definition(list_definition_id=org.groups.public_id, db=db, user=org.users["cora"])
    assert exc.value.status_code == 409 and _code(exc) == "list_bound_to_circle"
    # Nicht gebundene Spalte bleibt löschbar (k1 ist hier ungenutzt)
    list_routes.delete_column(list_definition_id=org.groups.public_id, column_id="k1", db=db, user=org.users["cora"])


def test_database_blocks_deleting_bound_list_and_column(db, org):
    """Die Datenbank hält dasselbe fest (Fremdschlüssel ohne ON DELETE), auch an der API vorbei."""
    k2 = next(c.id for c in org.groups.columns if c.key == "k2")
    db.add(CircleSource(tenant_id=org.tenant.id, kind="list_column", list_definition_id=org.groups.id, person_column_id=k2))
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(text("DELETE FROM list_column WHERE id = :id"), {"id": k2})
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(text("DELETE FROM list_definition WHERE id = :id"), {"id": org.groups.id})


def test_manual_member_wins_and_replace_keeps_derived(db, org):
    _bind(db, org)
    anna, beat = org.people["anna"], org.people["beat"]
    routes.replace_reading_circle_members(
        circle_id=org.circle.public_id,
        payload=CircleMembersUpdate(members=[CircleMemberRef(kind="user", id=anna.public_id), CircleMemberRef(kind="user", id=beat.public_id)]),
        db=db, user=org.users["verwalter"],
    )
    assert _members(db, org.circle.id, derived=False) == {anna.id, beat.id}
    assert _members(db, org.circle.id, derived=True) == {org.ohne_login.id}
    # Von Hand entfernt: abgeleitet kommt Anna wieder (sie steht weiter in der Liste)
    routes.replace_reading_circle_members(circle_id=org.circle.public_id, payload=CircleMembersUpdate(members=[]), db=db, user=org.users["verwalter"])
    assert _members(db, org.circle.id, derived=True) == {anna.id, org.ohne_login.id}
    assert _members(db, org.circle.id, derived=False) == set()


@pytest.mark.parametrize("keep", [True, False])
def test_unbind_keeps_or_drops_members(db, org, keep):
    _bind(db, org)
    read = routes.unbind_reading_circle_source(circle_id=org.circle.public_id, keep_members=keep, db=db, user=org.users["verwalter"])
    assert read.source is None
    assert db.scalar(select(CircleSource.id).where(CircleSource.tenant_id == org.tenant.id)) is None
    expected = {org.people["anna"].id, org.ohne_login.id} if keep else set()
    assert _members(db, org.circle.id, derived=False) == expected
    assert _members(db, org.circle.id, derived=True) == set()
    # Danach ist die Liste wieder frei
    list_routes.delete_column(list_definition_id=org.groups.public_id, column_id="k3", db=db, user=org.users["cora_ohne_mfa"])


# ── Gruppenliste: je Eintrag ein Kreis ───────────────────────────────────────────────────────


def _set(db, org):
    return routes.create_circle_set(payload=CircleSetCreate(list_id=org.groups.public_id, label_column="k1", person_column="k2"),
                                    db=db, user=org.users["verwalter"])


def _set_circles(db, org):
    return {c.name: c for c in db.scalars(select(Circle).where(Circle.tenant_id == org.tenant.id, Circle.source_entry_id.is_not(None)))}


def test_group_list_creates_renames_and_archives_circles(db, org):
    read = _set(db, org)
    assert {c.name for c in read.circles} == {"TK", "Leitung"}
    circles = _set_circles(db, org)
    assert _members(db, circles["TK"].id) == {org.people["anna"].id, org.ohne_login.id}
    # Umbenennen in der Liste benennt den Kreis um
    list_routes.patch_entry(list_entry_id=org.tk.public_id, payload=ListEntryUpdate(values={"k1": {"text_value": "Technik-Team"}}),
                            db=db, user=org.users["cora"])
    db.refresh(circles["TK"])
    assert circles["TK"].name == "Technik-Team"
    # Gleicher Name wie ein anderer Kreis: ohne Kreis-Recht abgelehnt (kein «Vorstand» für den eigenen
    # Kreis), mit Kreis-Recht stabiler Zusatz
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_entry(list_entry_id=org.leitung.public_id, payload=ListEntryUpdate(values={"k1": {"text_value": "technik"}}),
                                db=db, user=org.users["cora"])
    assert _code(exc) == "circle_name_collision"
    list_routes.patch_entry(list_entry_id=org.leitung.public_id, payload=ListEntryUpdate(values={"k1": {"text_value": "technik"}}),
                            db=db, user=org.users["verwalter"])
    db.refresh(circles["Leitung"])
    assert circles["Leitung"].name == "technik (2)"
    # Neuer Eintrag: neuer Kreis
    list_routes.create_entry(list_definition_id=org.groups.public_id, payload=ListEntryCreate(values={"k1": {"text_value": "Kasse"}}),
                             db=db, user=org.users["cora"])
    assert "Kasse" in _set_circles(db, org)
    # Eintrag gelöscht: Kreis archiviert, Mitglieder bleiben
    tk_id = circles["TK"].id
    list_routes.delete_entry(list_entry_id=org.tk.public_id, db=db, user=org.users["cora"])
    archived = db.get(Circle, tk_id)
    db.refresh(archived)
    assert archived.archived_at is not None and archived.source_entry_id is None
    assert _members(db, tk_id) == {org.people["anna"].id, org.ohne_login.id}
    # Name kommt aus der Liste; Löschen nur über Archivieren
    leitung = db.get(Circle, circles["Leitung"].id)
    with pytest.raises(HTTPException) as exc:
        routes.update_reading_circle(circle_id=leitung.public_id, payload=CircleUpdate(name="Anders"), db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_name_from_list"
    with pytest.raises(HTTPException) as exc:
        routes.delete_reading_circle(circle_id=leitung.public_id, db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_from_set"


def test_group_list_new_entry_with_self_is_blocked(db, org):
    _set(db, org)
    with pytest.raises(HTTPException) as exc:
        list_routes.create_entry(
            list_definition_id=org.groups.public_id,
            payload=ListEntryCreate(values={"k1": {"text_value": "Meins"}, "k2": {"participant_ids": [str(org.people["cora"].public_id)]}}),
            db=db, user=org.users["cora"],
        )
    assert _code(exc) == "circle_self_enrollment"
    assert "Meins" not in _set_circles(db, org)


def test_delete_set_keeps_circles(db, org):
    read = _set(db, org)
    routes.delete_circle_source(source_id=read.id, keep_members=True, db=db, user=org.users["verwalter"])
    remaining = db.scalars(select(Circle).where(Circle.tenant_id == org.tenant.id, Circle.name.in_(["TK", "Leitung"]))).all()
    assert len(remaining) == 2 and all(c.source_id is None and c.source_entry_id is None for c in remaining)
    assert all(_members(db, c.id, derived=False) for c in remaining)


# ── Lesen, Vorschau, Kennzeichen ─────────────────────────────────────────────────────────────


def test_preview_counts_and_list_editors(db, org):
    preview = routes.preview_circle_source(
        payload=CircleSourcePreviewRequest(kind="list_column", list_id=org.groups.public_id, person_column="k2"),
        db=db, user=org.users["verwalter"],
    )
    assert preview.people_count == 3 and preview.lacks_login_count == 1
    assert preview.list_editor_count >= 2  # cora (writer) und verwalter (admin)
    sets = routes.preview_circle_source(
        payload=CircleSourcePreviewRequest(kind="list_entries", list_id=org.groups.public_id, person_column="k2", label_column="k1"),
        db=db, user=org.users["verwalter"],
    )
    assert [c.name for c in sets.circles] == ["TK", "Leitung"]
    assert db.scalar(select(CircleSource.id).where(CircleSource.tenant_id == org.tenant.id)) is None  # schreibt nichts


def test_list_bindings_marker_for_list_editors(db, org):
    _bind(db, org)
    bindings = list_routes.list_circle_bindings(db=db, user=org.users["cora_ohne_mfa"])
    assert len(bindings) == 1 and bindings[0].list_id == org.groups.public_id
    assert [c.name for c in bindings[0].circles] == ["Technik"] and set(bindings[0].columns) == {"k2", "k3"}


def test_history_shows_sync_with_people(db, org):
    _bind(db, org)
    entries = routes.reading_circle_history(circle_id=org.circle.public_id, db=db, user=org.users["verwalter"])
    synced = next(e for e in entries if e.action == "circle.members_synced")
    assert set(synced.added) == {org.people["anna"].public_id, org.ohne_login.public_id} and synced.reason == "bound"
    assert "list" not in synced.details


def test_non_managers_see_source_without_columns(db, org):
    _bind(db, org)
    circles = routes.list_reading_circles(include_archived=True, db=db, user=org.users["cora"])
    technik = next(c for c in circles if c.name == "Technik")
    assert technik.members == [] and technik.source is not None and technik.source.person_column is None


def test_todo_groups_show_list_circles_to_list_editors(db, org):
    _bind(db, org)
    manual = Circle(tenant_id=org.tenant.id, name="Von Hand")
    db.add(manual)
    db.flush()
    db.add(CircleMember(tenant_id=org.tenant.id, circle_id=manual.id, kind="user", user_id=org.people["beat"].id))
    # Von Hand gesetztes Mitglied im gebundenen Kreis bleibt für Nicht-Verwaltende verborgen
    db.add(CircleMember(tenant_id=org.tenant.id, circle_id=org.circle.id, kind="user", user_id=org.people["dora"].id))
    db.flush()
    editor = dataclasses.replace(org.users["cora"], permissions=EDIT | {P.PARTICIPANTS_READ})
    groups = group_routes.list_todo_assign_groups(db=db, user=editor)
    circles = {g.name: set(g.participant_ids) for g in groups if g.kind == "circle"}
    assert set(circles) == {"Technik"}
    assert circles["Technik"] == {org.people["anna"].public_id, org.ohne_login.public_id}
    # Beschriftung «aus Liste» in der Gruppenwahl (L3)
    assert all(g.from_list for g in groups if g.kind == "circle")
    manager = dataclasses.replace(org.users["verwalter"], permissions=org.users["verwalter"].permissions | EDIT | {P.PARTICIPANTS_READ})
    labels = {g.name: g.from_list for g in group_routes.list_todo_assign_groups(db=db, user=manager) if g.kind == "circle"}
    assert labels == {"Technik": True, "Von Hand": False}


# ── Mandantentrennung ────────────────────────────────────────────────────────────────────────


def test_foreign_list_circle_and_source_are_not_found(db, org):
    with pytest.raises(HTTPException) as exc:
        routes.bind_reading_circle_source(circle_id=org.circle.public_id,
                                          payload=CircleSourceBind(list_id=org.foreign_list.public_id, person_column="k2"),
                                          db=db, user=org.users["verwalter"])
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        routes.bind_reading_circle_source(circle_id=org.foreign_circle.public_id,
                                          payload=CircleSourceBind(list_id=org.groups.public_id, person_column="k2"),
                                          db=db, user=org.users["verwalter"])
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        routes.preview_circle_source(payload=CircleSourcePreviewRequest(kind="list_column", list_id=org.foreign_list.public_id, person_column="k2"),
                                     db=db, user=org.users["verwalter"])
    assert exc.value.status_code == 404
    read = _set(db, org)
    for call in (
        lambda: routes.sync_circle_source(source_id=read.id, db=db, user=org.users["fremd"]),
        lambda: routes.delete_circle_source(source_id=read.id, keep_members=False, db=db, user=org.users["fremd"]),
        lambda: routes.reading_circle_history(circle_id=org.circle.public_id, db=db, user=org.users["fremd"]),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    # Spalte einer anderen Liste (auch im eigenen Mandanten) ist unbekannt
    other_list = make_list_definition(db, org.tenant.id, "Andere", second_title="P", second_type="participant")
    with pytest.raises(HTTPException) as exc:
        routes.bind_reading_circle_source(circle_id=org.circle.public_id,
                                          payload=CircleSourceBind(list_id=org.groups.public_id, person_column=_key(other_list, "P") + "x"),
                                          db=db, user=org.users["verwalter"])
    assert exc.value.status_code == 400


def _key(definition: ListDefinition, title: str) -> str:
    return next(c.key for c in definition.columns if c.title == title)


def test_binding_routes_need_circle_right(db, org):
    for call in (
        lambda: _bind_as(db, org, org.users["cora"]),
        lambda: routes.list_circle_sources(db=db, user=org.users["cora"]),
        lambda: routes.create_circle_set(payload=CircleSetCreate(list_id=org.groups.public_id, label_column="k1", person_column="k2"),
                                         db=db, user=org.users["cora"]),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 403


def _bind_as(db, org, user):
    return routes.bind_reading_circle_source(circle_id=org.circle.public_id,
                                             payload=CircleSourceBind(list_id=org.groups.public_id, person_column="k2"), db=db, user=user)


def test_composite_fk_rejects_foreign_list(db, org):
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(CircleSource(tenant_id=org.tenant.id, kind="list_column", list_definition_id=org.foreign_list.id,
                            person_column_id=org.foreign_list.columns[1].id))
        db.flush()


# ── Nachtabgleich, Export/Import/Klon ────────────────────────────────────────────────────────


def test_nightly_job_corrects_deviations(db, org):
    _bind(db, org)
    # Person tritt aus (Weg ausserhalb der Listen-Routen) und eine Zeile fehlt (abgebrochener Abgleich)
    org.people["anna"].is_active = False
    db.execute(text("DELETE FROM circle_member WHERE circle_id = :c AND user_id = :u"), {"c": org.circle.id, "u": org.ohne_login.id})
    db.flush()
    stats = circle_source_service.run_job(db)
    assert stats["deviations"] >= 1 and stats["failed"] == 0
    assert _members(db, org.circle.id, derived=True) == {org.ohne_login.id}
    assert _audits(db, org.tenant.id, "circle.members_synced")[-1].details_json["reason"] == "nightly"
    # Zweiter Lauf: nichts mehr zu tun
    again = circle_source_service.run_job(db)
    assert again["deviations"] == 0


def test_clone_and_export_import_keep_sources(db, org):
    from app.services.tenant_clone_service import TenantCloneService
    from tests.test_tenant_export_import import _export_import

    _bind(db, org)
    _set(db, org)
    cloned = TenantCloneService().clone_full(db, org.tenant.id, "Kreisquelle (Kopie)")
    imported, _warnings = _export_import(db, org.tenant.id, new_name="Kreisquelle (Import)")
    for target in (cloned, imported):
        sources = db.scalars(select(CircleSource).where(CircleSource.tenant_id == target.id)).all()
        assert {s.kind for s in sources} == {"list_column", "list_entries"}
        assert all(s.list_definition_id is not None for s in sources)
        circles = {c.name: c for c in db.scalars(select(Circle).where(Circle.tenant_id == target.id))}
        assert circles["Technik"].source_id is not None
        assert circles["TK"].source_entry_id is not None
        # Mitglieder am Ziel neu gerechnet: nur Personen des Ziels, als abgeleitet markiert
        members = db.scalars(select(CircleMember).where(CircleMember.tenant_id == target.id, CircleMember.circle_id == circles["Technik"].id)).all()
        assert members and all(m.source_id is not None for m in members)


def test_restore_without_list_marks_source_missing(db, org):
    _bind(db, org)
    rows = circle_source_service.export_rows(db, org.tenant.id)
    target = make_tenant(db, "Ziel ohne Liste")
    copy = Circle(tenant_id=target.id, name="Technik")
    db.add(copy)
    db.flush()
    person = make_participant(db, target.id, "Geblieben")
    db.add(CircleMember(tenant_id=target.id, circle_id=copy.id, kind="user", user_id=person.id))
    db.flush()
    warnings: list[str] = []
    circle_source_service.restore_sources(
        db, target.id, rows, list_map={}, entry_map={}, circle_rows=[{"id": org.circle.id, "source_id": org.circle.source_id}],
        circle_map={org.circle.id: copy.id}, derived_members=[(org.circle.source_id, copy.id, person.id)], warnings=warnings,
    )
    db.refresh(copy)
    source = db.get(CircleSource, copy.source_id)
    assert source.list_definition_id is None and any("Quelle fehlt" in w for w in warnings)
    # Der Kreis behält die letzten Mitglieder (abgeleitet), es wird nichts weiter
    assert _members(db, copy.id, derived=True) == {person.id}
    assert circle_source_service.read_sources(db, target.id)[0].missing is True


def test_guard_does_not_reveal_manual_members_and_errors_carry_no_counts(db, org):
    """Die Prüfung zählt gegen die abgeleiteten Zeilen: ob jemand von Hand Mitglied ist, ändert die
    Antwort nicht (kein Orakel), und die Meldung nennt keine Anzahl."""
    _bind(db, org)
    many = [make_participant(db, org.tenant.id, f"Viele {index}") for index in range(circle_source_service.MASS_LIMIT + 1)]
    for person in many[:3]:
        db.add(CircleMember(tenant_id=org.tenant.id, circle_id=org.circle.id, kind="user", user_id=person.id))
    db.flush()
    payload = ListEntryUpdate(values={"k2": {"participant_ids": [str(p.public_id) for p in many]}})
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_entry(list_entry_id=org.tk.public_id, payload=payload, db=db, user=org.users["cora"])
    assert _code(exc) == "circle_mass_change" and "added" not in exc.value.detail.get("params", {})


def test_set_without_label_gets_stable_name_and_event_label_is_refused(db, org):
    entry = make_list_entry(db, org.groups.id, 30, values={"k2": _persons([org.people["dora"]])})
    _set(db, org)
    name = next(n for n in _set_circles(db, org) if n.startswith("Eintrag "))
    assert name == f"Eintrag {str(entry.public_id)[-8:]}"
    # Listenname ändern bzw. Reihenfolge ändern benennt nichts um
    list_routes.patch_entry(list_entry_id=org.tk.public_id, payload=ListEntryUpdate(sort_index=99), db=db, user=org.users["verwalter"])
    assert name in _set_circles(db, org)
    events = make_list_definition(db, org.tenant.id, "Anlässe", first_title="Anlass", first_type="event", second_title="P", second_type="participants")
    with pytest.raises(HTTPException) as exc:
        routes.create_circle_set(payload=CircleSetCreate(list_id=events.public_id, label_column="k1", person_column="k2"),
                                 db=db, user=org.users["verwalter"])
    assert _code(exc) == "circle_source_column_type"


def test_cleanup_of_lists_releases_bindings(db, org):
    from app.services.tenant_cleanup_service import TenantCleanupService

    _bind(db, org)
    TenantCleanupService().cleanup(db, org.tenant.id, ["lists_full"])
    db.expire_all()
    circle = db.get(Circle, org.circle.id)
    assert circle.source_id is None
    assert _members(db, circle.id, derived=False) == {org.people["anna"].id, org.ohne_login.id}
