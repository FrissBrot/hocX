"""Mitglieder aus hitobito (Jubla-Schwerpunkt) gegen die nachgebaute Instanz (services/connections/hitobito/fake.py).

Schwerpunkte (Plan 2026-11-29, Abschnitte 10 und 13.7 f): Rollenkategorien (Austritt-Rolle und
Ehemaligenverein zählen nie), Token nur im Header und nie in Antworten/Logs/Audit, Zuordnung
(Geschwister mit Eltern-E-Mail nie «sicher»), Einrichten mit Entscheidungen, Feldhoheit und
Konflikte, Austritt über end_on (nicht erst nach zwei Läufen), Austritt bei Login nur mit
Bestätigung, Wiedereintritt/Rollenwechsel, Eintritt nur nach vorne, Tombstone, unvollständiger
Abruf ohne Austritte, gelöschte Person → ignoriert, Token abgelehnt → pausiert, fremder Host in
links.next, Datenminimierung, Host-Allowlist, Mandantentrennung, Rechte, Datenauskunft, Trennen.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import func, select, text

from app.api.routes import external_sources as routes
from app.api.routes import hitobito_sources as hitobito_routes
from app.core.config import settings
from app.core.permissions import P
from app.models.connection_entities import IntegrationConflict, IntegrationConnection, IntegrationPersonLink
from app.models.entities import AppUser
from app.schemas.connections import SyncRequest
from app.schemas.hitobito import (
    HitobitoConnectionCreate, HitobitoConnectionUpdate, HitobitoDecisionIn, HitobitoOptionsRequest, HitobitoPreviewRequest,
    HitobitoResolveRequest, HitobitoSelectionIn,
)
from app.services.cloud_import.fake_http import FakeTransport
from app.services.cloud_import.http import HostPolicy, SafeHttpClient
from app.services.connections import sync as base_sync
from app.services.connections.hitobito import api as hitobito_api
from app.services.connections.hitobito import fake as hitobito_fake
from app.services.connections.hitobito import instances
from app.services.connections.hitobito import people as hitobito
from app.services.data_export import personal
from app.schemas.participant import ParticipantUpdate
from app.services.participant_service import ParticipantService
from tests.factories import make_app_user, make_current_user, make_tenant

TODAY = date(2026, 6, 1)
TOKEN = hitobito_fake.FAKE_TOKEN
LEADERS = [
    "Group::ChildGroup::GroupAdmin", "Group::ChildGroup::Leader", "Group::Flock::CampLeader", "Group::Flock::GroupAdmin",
    "Group::Flock::Guide", "Group::Flock::Leader", "Group::Flock::President", "Group::Flock::Treasurer",
]
GROUPS = ["100", "101", "102"]


@pytest.fixture
def server(monkeypatch):
    fake = hitobito_fake.jubla_schar(today=TODAY)
    monkeypatch.setattr(settings, "hitobito_enabled", True)
    monkeypatch.setattr(settings, "hitobito_extra_hosts", "")
    monkeypatch.setattr(settings, "connections_secret_key", "test-connections-secret-key-0123456789abcdef")
    monkeypatch.setattr(settings, "connections_secret_key_previous", "")

    def client_for(host):
        if not instances.is_allowed(host):
            raise hitobito_api.InvalidSourceData("instance_not_allowed")
        return SafeHttpClient(HostPolicy(api_hosts=frozenset({host})), transport=FakeTransport(fake.handle))

    monkeypatch.setattr(hitobito_api, "client_for", client_for)
    monkeypatch.setattr(hitobito_api, "today", lambda: fake.today)
    for module in (routes, hitobito_routes):
        monkeypatch.setattr(module, "enforce_rate_limit", lambda *a, **k: None)
    hitobito_api.clear_cache()
    return fake


def _admin(db, tenant):
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=account.id)


def _selection(types=None, groups=None) -> HitobitoSelectionIn:
    return HitobitoSelectionIn(layer_group_id="100", group_ids=groups or GROUPS, role_types=types or LEADERS)


def _create(db, user, *, types=None, decisions=None, consent=True):
    return hitobito_routes.create_hitobito_connection(
        HitobitoConnectionCreate(
            host="db.jubla.ch", token=SecretStr(TOKEN), selection=_selection(types), consent=consent, decisions=decisions or [],
        ),
        db=db, user=user,
    )


def _sync(db, user, connection_id):
    return routes.sync_connection(connection_id, SyncRequest(), db=db, user=user)


def _person(db, tenant_id, first, last) -> AppUser | None:
    db.expire_all()
    return db.scalar(select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.first_name == first, AppUser.last_name == last))


def _code(error) -> str:
    return error.value.detail["code"]


# --- Rollen einordnen ------------------------------------------------------------------------------


def test_jubla_profile_never_counts_alumni_and_dispatch_roles():
    profile = instances.JUBLA

    def category(name, kind="member"):
        return instances.classify(profile, instances.RoleType(name, name, kind, instances.group_type_of(name)))

    assert category("Group::Flock::Leader") == "leaders"
    assert category("Group::ChildGroup::Leader") == "leaders"
    assert category("Group::ChildGroup::Child") == "children"
    # Ehemaligenverein: kind=member, trotzdem nie aktiv (Plan 13.2)
    assert category("Group::FlockAlumnusGroup::Member") == "alumni"
    assert category("Group::Flock::Alumnus", "alumnus") == "alumni"
    assert category("Group::Flock::DispatchAddress") == "address"
    assert category("Group::Flock::Coach", None) == "escort"
    assert category("Group::Flock::External", "external") == "external"
    assert category("Group::SimpleGroup::Member") == "other"
    for name in ("Group::FlockAlumnusGroup::Member", "Group::Flock::Alumnus", "Group::Flock::DispatchAddress"):
        role = instances.RoleType(name, name, "member", instances.group_type_of(name))
        assert not instances.selectable(profile, category(name), role)
    assert instances.default_on(profile, "leaders") and not instances.default_on(profile, "children")


def test_generic_profiles_pbs_cevi_and_fallback():
    def category(profile, name, kind="member", label=""):
        return instances.classify(profile, instances.RoleType(name, label or name, kind, instances.group_type_of(name)))

    assert category(instances.PBS, "Group::Abteilung::Passivmitglied", "passive") == "passive"
    assert category(instances.PBS, "Group::Pfadi::Einheitsleitung") == "leaders"
    assert category(instances.PBS, "Group::Pfadi::Pfadi") == "children"
    assert category(instances.PBS, "Group::Ehemalige::Mitglied") == "alumni"
    # Cevi: alle kind=member, Externe nur über den Gruppentyp
    assert category(instances.CEVI, "Group::JungscharExterne::Externer") == "external"
    assert category(instances.CEVI, "Group::Stufe::Stufenleiter") == "leaders"
    # Rückfall ohne Profil: nur kind=member wählbar, nichts vorgewählt
    role = instances.RoleType("Group::X::Y", "Y", "passive", "Group::X")
    assert not instances.selectable(instances.GENERIC, instances.classify(instances.GENERIC, role), role)
    assert not instances.default_on(instances.GENERIC, "members")


# --- Auswahl und Vorschau -------------------------------------------------------------------------


def test_options_lists_groups_and_role_types_without_personal_data(db, server, caplog):
    tenant = make_tenant(db, "Jungwacht")
    user = _admin(db, tenant)
    caplog.set_level(logging.DEBUG)
    result = hitobito_routes.hitobito_options(HitobitoOptionsRequest(host="db.jubla.ch", token=SecretStr(TOKEN)), user=user)
    assert result.layer_group_id == "100" and result.instance == "jubla" and result.warnings == []
    groups = {group.id: group for group in result.groups}
    assert groups["104"].kind == "alumni" and not groups["104"].selectable
    assert groups["101"].default_on and not groups["103"].default_on
    rows = {row.type: row for row in result.role_types}
    assert rows["Group::Flock::Leader"].default_on
    assert rows["Group::ChildGroup::Child"].selectable and not rows["Group::ChildGroup::Child"].default_on
    assert not rows["Group::FlockAlumnusGroup::Member"].selectable
    # Token nur im Header, nie in der URL, nie in Antwort oder Log
    token_requests = [request for request in server.requests if request.path != "/api/role_types"]
    assert token_requests and all(request.headers.get("X-Token") == TOKEN for request in token_requests)
    assert all(TOKEN not in request.target for request in server.requests)
    assert TOKEN not in result.model_dump_json() and TOKEN not in caplog.text
    # Rollen-Index ohne Personen (nur Gruppe/Typ)
    assert all("include=person" not in request.target for request in server.requests)


def test_options_warns_when_token_sees_several_flocks(db, server):
    server2 = hitobito_fake.jubla_schar(today=TODAY, second_flock=True)
    server.groups, server.people, server.roles = server2.groups, server2.people, server2.roles
    user = _admin(db, make_tenant(db, "Zwei"))
    result = hitobito_routes.hitobito_options(HitobitoOptionsRequest(host="db.jubla.ch", token=SecretStr(TOKEN)), user=user)
    assert "several_layers" in result.warnings and result.layer_group_id is None
    assert {layer.id for layer in result.layers} == {"100", "200"}


def test_preview_marks_siblings_as_suggestion_not_sure_and_writes_nothing(db, server):
    tenant = make_tenant(db, "Vorschau")
    user = _admin(db, tenant)
    anna = make_app_user(db, "familie.zwilling@example.org", first_name="Anna", last_name="Zwilling", tenant_id=tenant.id)
    anna.login_enabled = False
    make_app_user(db, "lena.andere@example.org", first_name="Lena", last_name="Sommer", tenant_id=tenant.id)
    preview = hitobito_routes.hitobito_preview(
        HitobitoPreviewRequest(host="db.jubla.ch", token=SecretStr(TOKEN), selection=_selection([*LEADERS, "Group::ChildGroup::Child"])),
        db=db, user=user,
    )
    rows = {(row.first_name, row.last_name): row for row in preview.people}
    assert rows[("Anna", "Zwilling")].level == "sure" and rows[("Anna", "Zwilling")].shared_email
    # Bruder mit derselben Eltern-E-Mail: nur Vorschlag (Plan 13.7 b)
    assert rows[("Ben", "Zwilling")].level == "suggestion" and rows[("Ben", "Zwilling")].shared_email
    assert rows[("Lena", "Sommer")].level == "suggestion"
    assert rows[("Tim", "Berger")].level == "new"
    # Ehemalige, Austritt-Rolle, Versandadresse, Coach, Extern fehlen
    names = {row.last_name for row in preview.people}
    assert not names & {"Ehemalig", "Ausgetreten", "Post", "Coachmann", "Extern", "Material"}
    assert db.scalar(select(func.count()).select_from(IntegrationPersonLink)) == 0


def test_preview_hides_email_without_contacts_permission(db, server):
    tenant = make_tenant(db, "Ohne Kontakt")
    account = make_app_user(db, "verwaltung@example.com", tenant_id=tenant.id, role_code="admin")
    permissions = frozenset({str(P.INTEGRATIONS_MANAGE), str(P.PARTICIPANTS_MANAGE), str(P.PARTICIPANTS_READ)})
    user = make_current_user(tenant.id, user_id=account.id, permissions=permissions)
    preview = hitobito_routes.hitobito_preview(
        HitobitoPreviewRequest(host="db.jubla.ch", token=SecretStr(TOKEN), selection=_selection()), db=db, user=user,
    )
    assert preview.people and all(row.email is None for row in preview.people)


# --- Einrichten -----------------------------------------------------------------------------------


def test_create_links_creates_and_stores_token_encrypted(db, server, caplog):
    tenant = make_tenant(db, "Einrichten")
    user = _admin(db, tenant)
    lena = make_app_user(db, "lena.alt@example.org", first_name="Lena", last_name="Sommer", tenant_id=tenant.id)
    caplog.set_level(logging.DEBUG)
    result = _create(db, user, decisions=[HitobitoDecisionIn(external_id="1", action="link", participant_id=lena.public_id)])
    connection = db.get(IntegrationConnection, result.connection.id)
    assert connection.auth_mode == "token" and connection.instance_host == "db.jubla.ch" and connection.status == "active"
    assert connection.secret_encrypted and TOKEN not in connection.secret_encrypted
    assert connection.consent_at is not None and connection.next_sync_at is not None
    assert result.created == 5 and result.linked == 1
    tim = _person(db, tenant.id, "Tim", "Berger")
    assert tim.display_name == "Tim Berger" and not tim.login_enabled and tim.email == "tim.berger@example.org"
    assert tim.joined_at == date(2023, 8, 15)
    # verknüpfte Person: Werte aus hitobito übernommen (Login-E-Mail bleibt bei hocX)
    lena = _person(db, tenant.id, "Lena", "Sommer")
    assert lena.email == "lena.alt@example.org"
    conflicts = db.scalars(select(IntegrationConflict).where(IntegrationConflict.connection_id == connection.id)).all()
    assert [(item.kind, item.field) for item in conflicts] == [("email_login", "email")]
    dumped = result.model_dump_json()
    assert TOKEN not in dumped and result.connection.has_stored_password and result.connection.people.linked == 6
    audit = db.execute(text("SELECT action, details_json::text FROM audit_log WHERE tenant_id = :t"), {"t": tenant.id}).all()
    assert {"integration.connection_created", "integration.token_saved", "integration.people_sync"} <= {row[0] for row in audit}
    assert all(TOKEN not in (row[1] or "") for row in audit)
    assert TOKEN not in caplog.text


def test_create_requires_consent_and_participants_manage(db, server):
    tenant = make_tenant(db, "Rechte")
    user = _admin(db, tenant)
    with pytest.raises(HTTPException) as error:
        _create(db, user, consent=False)
    assert _code(error) == "consent_required"
    account = make_app_user(db, "nur-quellen@example.com", tenant_id=tenant.id)
    limited = make_current_user(tenant.id, user_id=account.id, permissions=frozenset({str(P.INTEGRATIONS_MANAGE)}))
    with pytest.raises(HTTPException) as error:
        hitobito_routes.hitobito_options(HitobitoOptionsRequest(host="db.jubla.ch", token=SecretStr(TOKEN)), user=limited)
    assert error.value.status_code == 403


def test_alumni_group_and_types_are_rejected_by_server(db, server):
    user = _admin(db, make_tenant(db, "Ehemalige"))
    with pytest.raises(HTTPException) as error:
        _create(db, user, types=[*LEADERS, "Group::FlockAlumnusGroup::Member"])
    assert _code(error) == "invalid_role_types"
    with pytest.raises(HTTPException) as error:
        hitobito_routes.create_hitobito_connection(HitobitoConnectionCreate(
            host="db.jubla.ch", token=SecretStr(TOKEN), consent=True,
            selection=HitobitoSelectionIn(layer_group_id="100", group_ids=["100", "104"], role_types=LEADERS),
        ), db=db, user=user)
    assert _code(error) == "invalid_groups"


def test_host_allowlist_and_extra_hosts(db, server, monkeypatch):
    user = _admin(db, make_tenant(db, "Hosts"))
    with pytest.raises(HTTPException) as error:
        hitobito_routes.hitobito_options(HitobitoOptionsRequest(host="evil.example.org", token=SecretStr(TOKEN)), user=user)
    assert _code(error) == "instance_not_allowed"
    monkeypatch.setattr(settings, "hitobito_extra_hosts", "test.hitobito.example.org")
    server.host = "test.hitobito.example.org"
    result = hitobito_routes.hitobito_options(HitobitoOptionsRequest(host="test.hitobito.example.org", token=SecretStr(TOKEN)), user=user)
    assert result.instance == "other" and result.profile == "generic"
    # ohne Profil: nichts vorgewählt
    assert not any(row.default_on for row in result.role_types)


# --- Laufender Abgleich -------------------------------------------------------------------------


def _setup(db, server, *, types=None, decisions=None):
    tenant = make_tenant(db, f"Schar {uuid.uuid4().hex[:6]}")
    user = _admin(db, tenant)
    result = _create(db, user, types=types, decisions=decisions)
    return tenant, user, result.connection.id


def test_field_authority_silent_update_keep_and_conflict(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.people[2].last_name = "Berger-Neu"
    _sync(db, user, connection_id)
    tim = _person(db, tenant.id, "Tim", "Berger-Neu")
    assert tim is not None and tim.display_name == "Tim Berger-Neu"
    # in hocX geändert, hitobito unverändert: bleibt
    ParticipantService().update_participant(db, tim.id, ParticipantUpdate(first_name="Timo"), tenant_id=tenant.id)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Timo", "Berger-Neu") is not None
    # beide geändert: Konflikt
    server.people[2].first_name = "Timotheus"
    _sync(db, user, connection_id)
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.connection_id == connection_id, IntegrationConflict.field == "first_name"))
    assert conflict.kind == "field" and conflict.hocx_value == "Timo" and conflict.external_value == "Timotheus"
    resolved = hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[conflict.id], action="take"), db=db, user=user)
    assert resolved.resolved == 1 and _person(db, tenant.id, "Timotheus", "Berger-Neu") is not None


def test_keep_sets_permanent_override(db, server):
    tenant, user, connection_id = _setup(db, server)
    kai = _person(db, tenant.id, "Kai", "Frei")
    ParticipantService().update_participant(db, kai.id, ParticipantUpdate(last_name="Frey"), tenant_id=tenant.id)
    server.people[4].last_name = "Freier"
    _sync(db, user, connection_id)
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.connection_id == connection_id, IntegrationConflict.field == "last_name"))
    hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[conflict.id], action="keep"), db=db, user=user)
    server.people[4].last_name = "Freiest"
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Kai", "Frey") is not None
    assert db.scalar(select(func.count()).select_from(IntegrationConflict).where(IntegrationConflict.field == "last_name")) == 0


def test_exit_uses_end_on_despite_alumnus_role_and_alumni_membership(db, server):
    tenant, user, connection_id = _setup(db, server)
    # Rolle endet zwei Tage nach dem letzten Abgleich; hocX gleicht erst danach wieder ab
    server.end_roles(2, TODAY + timedelta(days=2))
    server.advance(5)
    # Austritt-Rolle und Ehemaligenverein sind aktiv - trotzdem Austritt im selben Lauf
    assert any(role.person_id == 2 and role.type.endswith("::Alumnus") for role in server.roles)
    result = _sync(db, user, connection_id)
    tim = _person(db, tenant.id, "Tim", "Berger")
    assert tim.left_at == TODAY + timedelta(days=2) and tim.is_active
    assert result.deleted == 1


def test_exit_of_person_with_login_needs_confirmation(db, server):
    tenant = make_tenant(db, "Login")
    user = _admin(db, tenant)
    pia = make_app_user(db, "pia.keller@example.org", first_name="Pia", last_name="Keller", tenant_id=tenant.id)
    result = _create(db, user, decisions=[HitobitoDecisionIn(external_id="3", action="link", participant_id=pia.public_id)])
    connection_id = result.connection.id
    assert db.scalar(select(IntegrationPersonLink.state).where(IntegrationPersonLink.app_user_id == pia.id)) == "linked"
    server.end_roles(3, TODAY + timedelta(days=1))
    server.advance(3)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Pia", "Keller").left_at is None
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.connection_id == connection_id, IntegrationConflict.kind == "exit"))
    assert conflict is not None
    # ohne access.manage nicht bestätigbar
    limited = make_current_user(tenant.id, user_id=user.user_id, permissions=frozenset({
        str(P.INTEGRATIONS_MANAGE), str(P.PARTICIPANTS_MANAGE),
    }))
    denied = hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[conflict.id], action="take"), db=db, user=limited)
    assert denied.failed == 1 and "access_manage_required" in denied.codes
    hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[conflict.id], action="take"), db=db, user=user)
    pia = _person(db, tenant.id, "Pia", "Keller")
    assert pia.left_at == TODAY + timedelta(days=1) and pia.session_revoke_at is not None


def test_role_change_within_grace_keeps_joined_and_returns(db, server):
    tenant, user, connection_id = _setup(db, server, types=[*LEADERS, "Group::ChildGroup::Child"])
    lia = _person(db, tenant.id, "Lia", "Meier")
    joined = lia.joined_at
    server.end_roles(7, TODAY + timedelta(days=1))
    server.advance(2)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Lia", "Meier").left_at == TODAY + timedelta(days=1)
    # neues Schuljahr: Kind → Leiterin (neue Rolle mit späterem Beginn)
    server.advance(10)
    server.add_role(7, 100, "Group::Flock::Guide", start_on=server.today)
    _sync(db, user, connection_id)
    lia = _person(db, tenant.id, "Lia", "Meier")
    assert lia.left_at is None and lia.joined_at == joined


def test_joined_at_only_moves_earlier(db, server):
    tenant, user, connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    assert tim.joined_at == date(2023, 8, 15)
    role = next(role for role in server.roles if role.person_id == 2)
    role.start_on = date(2025, 8, 1)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Tim", "Berger").joined_at == date(2023, 8, 15)
    role.start_on = date(2020, 1, 1)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Tim", "Berger").joined_at == date(2020, 1, 1)


def test_tombstone_after_two_runs_without_end_on(db, server):
    tenant, user, connection_id = _setup(db, server)
    # Rolle hart gelöscht (z. B. nie begonnen): Nachfrage findet nichts
    server.roles = [role for role in server.roles if role.person_id != 4]
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Kai", "Frei").left_at is None
    server.advance(1)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Kai", "Frei").left_at == TODAY


def test_incomplete_fetch_changes_nothing(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.page_size_cap = 2
    server.fail_page = (2, 500)
    server.end_roles(2, TODAY - timedelta(days=3))
    with pytest.raises(HTTPException) as error:
        _sync(db, user, connection_id)
    assert _code(error) == "server_error"
    # 424 statt 502 (Traefik), Ursache in der Kette → Fehlerprotokoll
    assert error.value.status_code == 424 and error.value.__cause__ is not None
    assert _person(db, tenant.id, "Tim", "Berger").left_at is None
    db.expire_all()
    connection = db.get(IntegrationConnection, connection_id)
    assert connection.failure_count == 1 and connection.status == "active"


def test_foreign_next_link_is_never_followed(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.page_size_cap = 2
    server.foreign_next = True
    with pytest.raises(HTTPException):
        _sync(db, user, connection_id)
    assert all(request.host == "db.jubla.ch" for request in server.requests)


def test_deleted_person_becomes_ignored_and_is_not_recreated(db, server):
    tenant, user, connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    ParticipantService().delete_participant(db, tim.id, tenant_id=tenant.id)
    db.expire_all()
    link = db.scalar(select(IntegrationPersonLink).where(IntegrationPersonLink.connection_id == connection_id, IntegrationPersonLink.external_id == "2"))
    assert link.state == "ignored" and link.app_user_id is None and link.applied_values == {} and link.roles_json == []
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Tim", "Berger") is None
    hitobito_routes.reset_hitobito_ignored(connection_id, db=db, user=user)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Tim", "Berger") is not None


def test_new_person_with_unsure_match_waits_for_decision(db, server):
    tenant, user, connection_id = _setup(db, server)
    other = make_app_user(db, "noch.jemand@example.org", first_name="Nina", last_name="Neu", tenant_id=tenant.id)
    server.people[40] = hitobito_fake.FakePerson(40, "Nina", "Neu", "nina.neu@example.org")
    server.add_role(40, 100, "Group::Flock::Guide", start_on=TODAY)
    _sync(db, user, connection_id)
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.connection_id == connection_id, IntegrationConflict.kind == "match"))
    assert conflict is not None and conflict.candidate_user_id == other.id
    page = hitobito_routes.list_hitobito_conflicts(connection_id, offset=0, limit=50, db=db, user=user)
    match = next(item for item in page.items if item.kind == "match")
    assert match.external_name == "Nina Neu" and match.candidate.id == other.public_id
    hitobito_routes.resolve_hitobito_conflicts(
        connection_id, HitobitoResolveRequest(ids=[conflict.id], action="link", participant_id=other.public_id), db=db, user=user,
    )
    db.expire_all()
    assert db.scalar(select(IntegrationPersonLink.state).where(IntegrationPersonLink.app_user_id == other.id)) == "linked"


def test_rejected_token_pauses_and_deletes_token(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.token = "x" * 50
    with pytest.raises(HTTPException) as error:
        _sync(db, user, connection_id)
    assert _code(error) == "token_rejected_paused"
    db.expire_all()
    connection = db.get(IntegrationConnection, connection_id)
    assert connection.status == "needs_reauth" and connection.secret_encrypted is None
    # neuer Token setzt fort
    server.token = TOKEN
    hitobito_routes.update_hitobito_connection(
        connection_id, HitobitoConnectionUpdate(token=SecretStr(TOKEN), consent=True), db=db, user=user,
    )
    db.expire_all()
    assert db.get(IntegrationConnection, connection_id).status == "active"


def test_extra_attributes_are_discarded(db, server):
    server.ignore_fieldsets = True
    tenant, _user, connection_id = _setup(db, server)
    links = db.scalars(select(IntegrationPersonLink).where(IntegrationPersonLink.connection_id == connection_id)).all()
    stored = json.dumps([[link.applied_values, link.roles_json, link.pending_values] for link in links], default=str)
    assert "2012-04-01" not in stored and "123456" not in stored and "Musterweg" not in stored


def test_too_many_people_is_rejected(db, server, monkeypatch):
    monkeypatch.setattr(hitobito_api, "MAX_PEOPLE", 3)
    user = _admin(db, make_tenant(db, "Gross"))
    with pytest.raises(HTTPException) as error:
        _create(db, user)
    assert _code(error) == "too_many_people"
    assert db.scalar(select(func.count()).select_from(IntegrationConnection).where(IntegrationConnection.provider == "hitobito")) == 0


def test_instance_removed_from_allowlist_stops_sync(db, server, monkeypatch):
    monkeypatch.setattr(settings, "hitobito_extra_hosts", "test.hitobito.example.org")
    server.host = "test.hitobito.example.org"
    tenant = make_tenant(db, "Extra")
    user = _admin(db, tenant)
    result = hitobito_routes.create_hitobito_connection(HitobitoConnectionCreate(
        host="test.hitobito.example.org", token=SecretStr(TOKEN), consent=True,
        selection=HitobitoSelectionIn(layer_group_id="100", group_ids=GROUPS, role_types=["Group::Flock::Leader"]),
    ), db=db, user=user)
    monkeypatch.setattr(settings, "hitobito_extra_hosts", "")
    with pytest.raises(HTTPException) as error:
        _sync(db, user, result.connection.id)
    assert _code(error) == "instance_changed"


# --- Mandantentrennung, Datenauskunft, Trennen ----------------------------------------------------


def test_other_tenant_gets_404(db, server):
    _tenant, _user, connection_id = _setup(db, server)
    stranger = _admin(db, make_tenant(db, "Fremd"))
    with pytest.raises(HTTPException) as error:
        hitobito_routes.list_hitobito_conflicts(connection_id, offset=0, limit=50, db=db, user=stranger)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        _sync(db, stranger, connection_id)
    assert error.value.status_code == 404


def test_foreign_participant_cannot_be_linked(db, server):
    tenant = make_tenant(db, "Eigen")
    user = _admin(db, tenant)
    foreign = make_app_user(db, "fremd@example.org", tenant_id=make_tenant(db, "Anderer").id)
    with pytest.raises(HTTPException) as error:
        _create(db, user, decisions=[HitobitoDecisionIn(external_id="1", action="link", participant_id=foreign.public_id)])
    assert error.value.status_code == 404


def test_personal_export_lists_external_link_without_token(db, server):
    tenant, _user, _connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    data = personal.collect(db, tim)
    assert len(data["external_links"]) == 1
    entry = data["external_links"][0]
    assert entry["instance"] == "db.jubla.ch" and entry["external_id"] == "2" and "last_name" in entry["managed_fields"]
    assert TOKEN not in json.dumps(data, default=str)


def test_disconnect_keeps_people_and_removes_links(db, server):
    tenant, user, connection_id = _setup(db, server)
    routes.delete_connection(connection_id, keep_markers=False, keep_events=True, db=db, user=user)
    db.expire_all()
    assert db.get(IntegrationConnection, connection_id) is None
    assert _person(db, tenant.id, "Tim", "Berger") is not None
    assert db.scalar(select(func.count()).select_from(IntegrationPersonLink).where(IntegrationPersonLink.tenant_id == tenant.id)) == 0


def test_creator_removed_clears_token_and_pauses(db, server):
    tenant, user, connection_id = _setup(db, server)
    other_admin = make_app_user(db, "zweite@example.com", tenant_id=tenant.id, role_code="admin")
    assert other_admin
    db.delete(db.get(AppUser, user.user_id))
    db.flush()
    db.expire_all()
    connection = db.get(IntegrationConnection, connection_id)
    assert connection.secret_encrypted is None and connection.status == "needs_reauth" and connection.last_error_code == "creator_removed"


def test_job_pauses_when_creator_lost_participants_manage(db, server, monkeypatch):
    _tenant, _user, connection_id = _setup(db, server)
    monkeypatch.setattr(hitobito, "creator_may_manage", lambda db_, connection: False)
    connection = db.get(IntegrationConnection, connection_id)
    connection.next_sync_at = hitobito._now() - timedelta(minutes=1)
    db.flush()
    monkeypatch.setattr(db, "commit", db.flush)
    stats = hitobito.process_due(db)
    assert stats["paused"] == 1
    db.expire_all()
    connection = db.get(IntegrationConnection, connection_id)
    assert connection.status == "needs_reauth" and connection.secret_encrypted is None


def test_sync_rejects_non_token_permissions(db, server):
    tenant, _user, connection_id = _setup(db, server)
    account = make_app_user(db, "quellen@example.com", tenant_id=tenant.id)
    limited = make_current_user(tenant.id, user_id=account.id, permissions=frozenset({str(P.INTEGRATIONS_MANAGE)}))
    with pytest.raises(HTTPException) as error:
        _sync(db, limited, connection_id)
    assert error.value.status_code == 403
    assert isinstance(base_sync.SyncFailure("x"), Exception)


def test_sync_never_auto_links_login_accounts(db, server):
    tenant, user, connection_id = _setup(db, server)
    admin = make_app_user(db, "nora.neu@example.org", first_name="Nora", last_name="Neu", tenant_id=tenant.id, role_code="admin")
    server.people[41] = hitobito_fake.FakePerson(41, "Nora", "Neu", "nora.neu@example.org")
    server.add_role(41, 100, "Group::Flock::Guide", start_on=TODAY)
    _sync(db, user, connection_id)
    db.expire_all()
    link = db.scalar(select(IntegrationPersonLink).where(IntegrationPersonLink.connection_id == connection_id, IntegrationPersonLink.external_id == "41"))
    assert link.state == "pending" and link.app_user_id is None
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.link_id == link.id))
    assert conflict.kind == "match" and conflict.candidate_user_id == admin.id


def test_email_conflict_of_login_account_cannot_be_taken(db, server):
    tenant, user, connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    ParticipantService().update_participant(db, tim.id, ParticipantUpdate(email="tim.privat@example.org"), tenant_id=tenant.id)
    server.people[2].email = "angreifer@example.org"
    _sync(db, user, connection_id)
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.connection_id == connection_id, IntegrationConflict.field == "email"))
    assert conflict.kind == "field"
    # Login wird erst danach vergeben: «übernehmen» darf die Login-Adresse nie ändern
    tim = _person(db, tenant.id, "Tim", "Berger")
    tim.login_enabled = True
    tim.password_hash = "x"
    db.flush()
    result = hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[conflict.id], action="take"), db=db, user=user)
    assert result.failed == 1 and "email_login_manual" in result.codes
    assert _person(db, tenant.id, "Tim", "Berger").email == "tim.privat@example.org"


def test_deleting_person_removes_its_open_decisions(db, server):
    tenant, user, connection_id = _setup(db, server)
    kai = _person(db, tenant.id, "Kai", "Frei")
    ParticipantService().update_participant(db, kai.id, ParticipantUpdate(last_name="Frey"), tenant_id=tenant.id)
    server.people[4].last_name = "Freier"
    _sync(db, user, connection_id)
    assert db.scalar(select(func.count()).select_from(IntegrationConflict).where(IntegrationConflict.connection_id == connection_id)) == 1
    ParticipantService().delete_participant(db, kai.id, tenant_id=tenant.id)
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(IntegrationConflict).where(IntegrationConflict.connection_id == connection_id)) == 0


def test_change_selection_with_stored_token(db, server):
    tenant, user, connection_id = _setup(db, server)
    options = hitobito_routes.hitobito_connection_options(connection_id, db=db, user=user)
    assert options.layer_group_id == "100" and {group.id for group in options.groups} >= {"100", "101", "104"}
    # Token kommt aus dem Speicher, nie aus der Antwort
    assert TOKEN not in options.model_dump_json()
    read = hitobito_routes.update_hitobito_connection(
        connection_id, HitobitoConnectionUpdate(selection=_selection([*LEADERS, "Group::ChildGroup::Child"])), db=db, user=user,
    )
    assert "Group::ChildGroup::Child" in read.people.role_types
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Lia", "Meier") is not None
    # Ehemalige bleiben gesperrt
    with pytest.raises(HTTPException) as error:
        hitobito_routes.update_hitobito_connection(
            connection_id, HitobitoConnectionUpdate(selection=_selection(groups=["100", "104"])), db=db, user=user,
        )
    assert _code(error) == "invalid_groups"
    stranger = _admin(db, make_tenant(db, "Fremd Auswahl"))
    with pytest.raises(HTTPException) as error:
        hitobito_routes.hitobito_connection_options(connection_id, db=db, user=stranger)
    assert error.value.status_code == 404


# --- AVV-Sperre der Einrichtung (Integration 1.11) ----------------------------------------------


def _block_dpa(db, tenant):
    """Verein im Assistenten-Modus, neue AVV-Version veröffentlicht, nicht angenommen."""
    from app.services import dpa_service

    tenant.setup_mode = "wizard"
    row = dpa_service.create_version(
        db, version=f"hb-{uuid.uuid4().hex[:6]}", valid_from=date(2026, 1, 1), title="AVV", body_markdown="# AVV",
        source_ref=None, admin_id=None,
    )
    dpa_service.publish(db, row, admin_id=None)
    db.flush()


def test_dpa_block_stops_preview_create_and_person_routes(db, server):
    """Einrichtung 1.11: Vorschau, Übernehmen, Entscheidungen und Fortsetzen holen bzw. zeigen
    Personendaten - im Modus wizard erst nach angenommenem AVV (409 dpa_required)."""
    tenant, user, connection_id = _setup(db, server)
    _block_dpa(db, tenant)
    with pytest.raises(HTTPException) as error:
        hitobito_routes.hitobito_preview(
            HitobitoPreviewRequest(host="db.jubla.ch", token=SecretStr(TOKEN), selection=_selection()), db=db, user=user,
        )
    assert error.value.status_code == 409 and _code(error) == "dpa_required"
    with pytest.raises(HTTPException) as error:
        _create(db, user)
    assert _code(error) == "dpa_required"
    with pytest.raises(HTTPException) as error:
        hitobito_routes.list_hitobito_conflicts(connection_id, offset=0, limit=50, db=db, user=user)
    assert _code(error) == "dpa_required"
    with pytest.raises(HTTPException) as error:
        hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[uuid.uuid4()], action="keep"), db=db, user=user)
    assert _code(error) == "dpa_required"
    with pytest.raises(HTTPException) as error:
        hitobito_routes.update_hitobito_connection(connection_id, HitobitoConnectionUpdate(paused=False), db=db, user=user)
    assert _code(error) == "dpa_required"
    with pytest.raises(HTTPException) as error:
        _sync(db, user, connection_id)  # «Jetzt abgleichen» über die gemeinsame Route
    assert _code(error) == "dpa_required"
    # Umbenennen und Pausieren bleiben möglich
    renamed = hitobito_routes.update_hitobito_connection(connection_id, HitobitoConnectionUpdate(display_name="Schar", paused=True), db=db, user=user)
    assert renamed.display_name == "Schar"
    # Bestandsverein (Karte statt Assistent): keine Sperre
    tenant.setup_mode = "card"
    db.flush()
    assert hitobito_routes.list_hitobito_conflicts(connection_id, offset=0, limit=50, db=db, user=user).total >= 0


def test_job_skips_tenant_with_dpa_block(db, server, monkeypatch):
    tenant, _user, connection_id = _setup(db, server)
    _block_dpa(db, tenant)
    connection = db.get(IntegrationConnection, connection_id)
    connection.next_sync_at = hitobito._now() - timedelta(minutes=1)
    db.flush()
    monkeypatch.setattr(db, "commit", db.flush)
    monkeypatch.setattr(hitobito, "run", lambda *a, **k: pytest.fail("kein Abgleich ohne AVV"))
    stats = hitobito.process_due(db)
    assert stats["skipped_dpa"] == 1 and stats["synced"] == 0
    db.expire_all()
    connection = db.get(IntegrationConnection, connection_id)
    assert connection.status == "active" and connection.next_sync_at > hitobito._now() + timedelta(minutes=50)


def test_manual_link_of_login_account_needs_access_manage(db, server):
    """Security-Review 1.11 (L1): eine Person mit Login nur mit access.manage von Hand verknüpfen."""
    tenant = make_tenant(db, f"Verknuepfen {uuid.uuid4().hex[:6]}")
    admin_account = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="admin")
    admin_account.login_enabled = True
    plain = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id)
    plain.login_enabled = False
    db.flush()
    account = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id)
    limited = make_current_user(
        tenant.id, user_id=account.id, permissions=frozenset({str(P.INTEGRATIONS_MANAGE), str(P.PARTICIPANTS_MANAGE)}),
    )
    with pytest.raises(HTTPException) as error:
        hitobito_routes._ensure_may_link(db, limited, admin_account)
    assert error.value.status_code == 403
    hitobito_routes._ensure_may_link(db, limited, plain)  # ohne Login: frei
    hitobito_routes._ensure_may_link(db, _admin(db, tenant), plain)


# --- «Gruppen laden»: Paginierung und Fehlercodes (1.12.0, Prod-Fund host_not_allowed: scheme) ------


def _options(user, token=TOKEN):
    return hitobito_routes.hitobito_options(HitobitoOptionsRequest(host="db.jubla.ch", token=SecretStr(token)), user=user)


@pytest.mark.parametrize("style", ["relative", "schemeless", "http", "absolute"])
def test_options_follow_next_links_in_every_form_hitobito_sends(db, server, style):
    """hitobito (Graphiti ohne base_url) liefert links.next relativ; vorher brach jeder Abruf mit
    mehr als einer Seite mit host_not_allowed: scheme ab. Gesendet wird immer https an den Host."""
    user = _admin(db, make_tenant(db, f"Seiten {style}"))
    server.page_size_cap = 2
    server.next_link = style
    result = _options(user)
    assert result.layer_group_id == "100" and len(result.groups) >= 4
    pages = [request for request in server.requests if request.path == "/api/roles"]
    assert len(pages) > 2 and any("page%5Bnumber%5D=2" in request.target or "page[number]=2" in request.target for request in pages)
    assert all(request.host == "db.jubla.ch" for request in server.requests)


@pytest.mark.parametrize("following", [
    "https://evil.example.org/api/roles?page[number]=2", "//evil.example.org/api/roles?page[number]=2",
    "evil.example.org/api/roles?page[number]=2", "https://db.jubla.ch:8443/api/roles?page[number]=2",
    "https://user:pw@db.jubla.ch/api/roles?page[number]=2", "https://db.jubla.ch/api/people?page[number]=2",
    "/api/people?page[number]=2", "/api/roles/../people?page[number]=2", "javascript:alert(1)", "ftp://db.jubla.ch/api/roles?page[number]=2",
    "/api/roles?page[number]=2\nX-Token: 1", "/api/roles?page[number]=2&x=\u00e4", 42, "", "/api/roles", "/api/roles?page[number]=1",
    "/api/roles?page[number]=x", "/api/roles?page[number]=2&page[number]=3",
])
def test_next_link_never_leaves_host_or_path(following):
    with pytest.raises(hitobito_api.ProviderError) as error:
        hitobito_api._next_page("db.jubla.ch", "/api/roles", following, 1)
    assert error.value.code == "bad_response"


def test_next_link_only_yields_the_page_number():
    """Nur page[number] wird übernommen: hitobito kann Filter/Felder/include nicht verändern."""
    query = "fields%5Broles%5D=id&filter%5Bgroup_id%5D%5Beq%5D=999&include=person&page%5Bnumber%5D=2&page%5Bsize%5D=200"
    for following in (f"/api/roles?{query}", f"db.jubla.ch/api/roles?{query}", f"http://DB.jubla.ch/api/roles?{query}",
                      f"https://db.jubla.ch/api/roles?{query}", f"//db.jubla.ch/api/roles?{query}"):
        assert hitobito_api._next_page("db.jubla.ch", "/api/roles", following, 1) == 2


def test_foreign_next_on_options_is_curated_and_logged(db, server):
    user = _admin(db, make_tenant(db, "Fremd"))
    server.page_size_cap = 2
    server.foreign_next = True
    with pytest.raises(HTTPException) as error:
        _options(user)
    assert _code(error) == "bad_response" and error.value.status_code == hitobito_api.UPSTREAM_STATUS
    # Ursache in der Kette → system_error_log (CLAUDE.md, Zentrale Fehlererfassung)
    assert isinstance(error.value.__cause__, hitobito_api.ProviderError)
    assert all(request.host == "db.jubla.ch" for request in server.requests)


def test_options_never_answer_502_which_traefik_would_replace(db, server):
    """Traefik (maintenance-errors-api) ersetzt jede 502 durch die Wartungs-JSON ohne Code."""
    user = _admin(db, make_tenant(db, "Ausfall"))
    server.fail_status = 500
    with pytest.raises(HTTPException) as error:
        _options(user)
    assert error.value.status_code == 424 and _code(error) == "server_error"
    assert error.value.__cause__ is not None and TOKEN not in str(error.value.__cause__)


def test_options_explain_rejected_key_and_missing_scopes(db, server):
    user = _admin(db, make_tenant(db, "Bereiche"))
    with pytest.raises(HTTPException) as error:
        _options(user, token="x" * 40)
    assert _code(error) == "token_rejected" and error.value.status_code == 400 and error.value.__cause__ is None
    server.scopes = frozenset({"groups"})
    with pytest.raises(HTTPException) as error:
        _options(user)
    assert _code(error) == "scope_missing" and error.value.status_code == 400
    assert hitobito_api.TokenRejected(403, "/api/groups").reason == "scope_missing_groups"
    assert hitobito_api.TokenRejected(401, "/api/groups").reason == "token_rejected"


def test_options_without_visible_roles_and_old_hitobito(db, server):
    user = _admin(db, make_tenant(db, "Leer"))
    roles = server.roles
    server.roles = []
    with pytest.raises(HTTPException) as error:
        _options(user)
    assert _code(error) == "no_layers"
    server.roles = roles
    server.role_types_endpoint = False
    hitobito_api.clear_cache()
    with pytest.raises(HTTPException) as error:
        _options(user)
    assert _code(error) == "instance_outdated"
