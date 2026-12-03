"""Datenhoheit hitobito (hocX 1.12, services/connections/hitobito/ownership.py).

Verknüpfte Personen: Vorname, Nachname, Anzeigename, E-Mail, Eintritt, Austritt sind in hocX
gesperrt (409 ``hitobito_managed`` auf jedem Weg inkl. Self-Service), der Plattform-Admin ist die
protokollierte Ausnahme. Der Abgleich übernimmt den hitobito-Wert immer (Altbestand an
Übersteuerungen/Feldkonflikten wird aufgelöst). Login-Adresse = hitobito-Adresse nur über die
Bestätigung per Link an die neue Adresse (Hinweis an die alte, kein Orakel für vergebene
Adressen, Konten mit Verwaltungsrecht erst nach Entscheid der Verwaltung). Trennen bzw.
«Verknüpfung aufheben» gibt die Felder frei; «wieder verknüpfen» sperrt sie erneut.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text, update

from app.api.routes import external_sources as routes
from app.api.routes import hitobito_sources as hitobito_routes
from app.api.routes import participants as participant_routes
from app.api.routes import users as user_routes
from app.core.permissions import P
from app.models import AccountToken, Notification
from app.models.connection_entities import IntegrationConflict, IntegrationConnection, IntegrationPersonLink
from app.models.entities import AppUser
from app.notifications import account, dispatch, email_transport
from app.schemas.hitobito import HitobitoDecisionIn, HitobitoRelinkRequest, HitobitoResolveRequest
from app.schemas.participant import ParticipantUpdate
from app.schemas.user import EmailChangeRequest, UserUpdate
from app.services.notification_settings_service import NotificationSettingsService
from app.services.participant_service import ParticipantService
from app.services.user_service import UserService
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_connections_hitobito import TODAY, _admin, _create, _person, _setup, _sync, server  # noqa: F401 - Fixture

MANAGED = ("first_name", "last_name", "display_name", "email", "joined_at", "left_at")


@pytest.fixture
def sent():
    mails: list = []
    email_transport.override_transport(lambda config, email: mails.append(email))
    yield mails
    email_transport.override_transport(None)


@pytest.fixture
def mail(db, monkeypatch):
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.email_link_base_url = "https://app.example.com"
    for module in (participant_routes, user_routes):
        monkeypatch.setattr(module, "enforce_rate_limit", lambda *args, **kwargs: None)
    db.flush()
    return row


def _deliver(db) -> None:
    db.execute(update(Notification).where(Notification.status == "pending").values(deliver_after=datetime.now(timezone.utc) - timedelta(hours=1)))
    db.flush()
    dispatch.run(db)


def _audits(db, tenant_id, action) -> list[dict]:
    rows = db.execute(
        text("SELECT details_json::text FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"), {"t": tenant_id, "a": action},
    ).all()
    return [json.loads(row[0]) if row[0] else {} for row in rows]


def _code(error) -> str:
    return error.value.detail["code"]


def _link(db, person_id) -> IntegrationPersonLink | None:
    db.expire_all()
    return db.scalar(select(IntegrationPersonLink).where(IntegrationPersonLink.app_user_id == person_id))


def _with_login_pia(db, *, role_code="reader"):
    tenant = make_tenant(db, f"Login {uuid.uuid4().hex[:6]}")
    user = _admin(db, tenant)
    pia = make_app_user(db, "pia.keller@example.org", first_name="Pia", last_name="Keller", tenant_id=tenant.id, role_code=role_code)
    result = _create(db, user, decisions=[HitobitoDecisionIn(external_id="3", action="link", participant_id=pia.public_id)])
    return tenant, user, result.connection.id, pia


# --- Sperre je Feld und Weg -------------------------------------------------------------------------


@pytest.mark.parametrize("field, value", [
    ("first_name", "Timo"), ("last_name", "Bergmann"), ("display_name", "Timo B."), ("email", "tim.neu@example.org"),
    ("joined_at", date(2020, 1, 1)), ("left_at", date(2026, 12, 31)),
])
def test_each_managed_field_is_locked_in_the_participant_service(db, server, field, value):
    tenant, _user, _connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    with pytest.raises(HTTPException) as error:
        ParticipantService().update_participant(db, tim.id, ParticipantUpdate(**{field: value}), tenant_id=tenant.id)
    assert error.value.status_code == 409 and _code(error) == "hitobito_managed" and error.value.detail["fields"] == [field]
    assert error.value.detail["instance"] == "jubla"


def test_unchanged_managed_values_and_other_fields_stay_editable(db, server):
    tenant, _user, _connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    # Formulare schicken alle Felder: unveränderte Werte (auch anders geschrieben) gehen durch
    ParticipantService().update_participant(
        db, tim.id, ParticipantUpdate(first_name=" Tim ", last_name="Berger", email="TIM.BERGER@example.org", joined_at=tim.joined_at,
                                      notify_without_login=True),
        tenant_id=tenant.id,
    )
    assert _person(db, tenant.id, "Tim", "Berger").notify_without_login is True


def test_patch_route_and_user_update_reject_managed_fields(db, server):
    tenant, user, _connection_id, pia = _with_login_pia(db)
    with pytest.raises(HTTPException) as error:
        participant_routes.patch_participant(pia.public_id, ParticipantUpdate(last_name="Andere"), db=db, user=user)
    assert _code(error) == "hitobito_managed"
    with pytest.raises(HTTPException) as error:
        UserService().update_user(db, pia.id, UserUpdate(email="pia.neu@example.org"), user)
    assert _code(error) == "hitobito_managed"
    # Rollen/Login bleiben über denselben Weg änderbar (unveränderte Namen im selben Formular)
    UserService().update_user(db, pia.id, UserUpdate(first_name="Pia", is_active=True), user)


def test_self_service_cannot_change_own_managed_login_email(db, server, mail):
    tenant, _user, _connection_id, pia = _with_login_pia(db)
    me = make_current_user(tenant.id, role="reader", user_id=pia.id)
    with pytest.raises(HTTPException) as error:
        user_routes.request_my_email_change(EmailChangeRequest(email="pia.selbst@example.org"), db=db, user=me)
    assert error.value.status_code == 409 and _code(error) == "hitobito_managed"
    assert account.pending_email_change(db, pia.id) is None
    # Mein Konto zeigt die Kennzeichnung
    read = UserService().get_self(db, me)
    assert read.external_source == "jubla" and set(read.external_managed_fields) == set(MANAGED)
    assert read.external_url == "https://db.jubla.ch/people/3"


def test_platform_admin_is_the_audited_exception(db, server):
    tenant, _user, _connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    UserService().admin_update_user(db, tim.id, UserUpdate(last_name="Korrigiert"))
    assert _person(db, tenant.id, "Tim", "Korrigiert") is not None
    entries = _audits(db, tenant.id, "user.hitobito_managed_override")
    assert entries == [{"fields": ["last_name"]}]


def test_overview_marks_managed_people_with_link_to_hitobito(db, server):
    tenant, user, _connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    read = participant_routes.get_participant(tim.public_id, db=db, user=user)
    assert read.external_source == "jubla" and read.external_url == "https://db.jubla.ch/people/2"
    assert set(read.external_managed_fields) == set(MANAGED) and read.external_pending_email is False
    admin = db.get(AppUser, user.user_id)
    assert participant_routes.get_participant(admin.public_id, db=db, user=user).external_managed_fields == []


def test_foreign_tenant_person_is_not_reported_as_managed_and_cannot_be_unlinked(db, server):
    tenant, _user, _connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    other = make_tenant(db, "Fremd")
    stranger = _admin(db, other)
    with pytest.raises(HTTPException) as error:
        participant_routes.get_participant(tim.public_id, db=db, user=stranger)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        hitobito_routes.unlink_hitobito_person(tim.public_id, db=db, user=stranger)
    assert error.value.status_code == 404
    assert _link(db, tim.id).state == "linked"


# --- Abgleich: hitobito gewinnt -------------------------------------------------------------------


def test_hitobito_value_always_wins_and_legacy_overrides_resolve(db, server):
    tenant, user, connection_id = _setup(db, server)
    kai = _person(db, tenant.id, "Kai", "Frei")
    link = _link(db, kai.id)
    # Altbestand vor 1.12: «hocX behalten» und ein offener Feldkonflikt
    db.execute(update(AppUser).where(AppUser.id == kai.id).values(last_name="Frey", display_name="Kai Frey"))
    link.overrides = ["last_name"]
    db.add(IntegrationConflict(tenant_id=tenant.id, connection_id=connection_id, link_id=link.id, field="first_name", kind="field",
                               hocx_value="Kay", external_value="Kai"))
    db.flush()
    server.people[4].last_name = "Freier"
    _sync(db, user, connection_id)
    kai = _person(db, tenant.id, "Kai", "Freier")
    assert kai is not None and kai.display_name == "Kai Freier"
    link = _link(db, kai.id)
    assert link.overrides == []
    assert db.scalar(select(func.count()).select_from(IntegrationConflict).where(IntegrationConflict.link_id == link.id)) == 0
    audit = _audits(db, tenant.id, "integration.people_sync")[-1]
    assert audit["ownership_resolved"] == 2 and "Freier" not in json.dumps(audit)


def test_keep_is_no_longer_possible(db, server):
    tenant, user, connection_id = _setup(db, server)
    with pytest.raises(HTTPException) as error:
        hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[uuid.uuid4()], action="keep"), db=db, user=user)
    assert _code(error) == "invalid_action"


def test_empty_hitobito_value_keeps_the_hocx_value_and_the_lock(db, server):
    tenant, user, connection_id = _setup(db, server)
    server.people[2].email = None
    _sync(db, user, connection_id)
    tim = _person(db, tenant.id, "Tim", "Berger")
    assert tim.email == "tim.berger@example.org"
    with pytest.raises(HTTPException) as error:
        ParticipantService().update_participant(db, tim.id, ParticipantUpdate(email="x@example.org"), tenant_id=tenant.id)
    assert _code(error) == "hitobito_managed"


def test_email_of_person_without_login_is_taken_directly(db, server, mail):
    tenant, user, connection_id = _setup(db, server)
    server.people[2].email = "tim.neu@example.org"
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Tim", "Berger").email == "tim.neu@example.org"


def test_exit_of_login_person_without_access_manage_is_automatic(db, server):
    tenant, user, connection_id, pia = _with_login_pia(db)
    server.end_roles(3, TODAY + timedelta(days=1))
    server.advance(3)
    _sync(db, user, connection_id)
    pia = _person(db, tenant.id, "Pia", "Keller")
    assert pia.left_at == TODAY + timedelta(days=1) and pia.session_revoke_at is not None
    assert db.scalar(select(func.count()).select_from(IntegrationConflict).where(IntegrationConflict.kind == "exit",
                                                                                IntegrationConflict.connection_id == connection_id)) == 0


def test_exit_of_admin_still_needs_confirmation(db, server):
    tenant, user, connection_id, pia = _with_login_pia(db, role_code="admin")
    server.end_roles(3, TODAY + timedelta(days=1))
    server.advance(3)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Pia", "Keller").left_at is None
    assert db.scalar(select(IntegrationConflict).where(IntegrationConflict.kind == "exit", IntegrationConflict.connection_id == connection_id))


# --- Login-Adresse aus hitobito ---------------------------------------------------------------------


def _open_changes(db, person_id) -> list[AccountToken]:
    return list(db.scalars(select(AccountToken).where(
        AccountToken.user_id == person_id, AccountToken.purpose == "email_change", AccountToken.used_at.is_(None),
        AccountToken.revoked_at.is_(None),
    )))


def test_login_email_from_hitobito_needs_confirmation_by_the_new_address(db, server, mail, sent):
    tenant, user, connection_id, pia = _with_login_pia(db)
    server.people[3].email = "pia.neu@example.org"
    _sync(db, user, connection_id)
    pia = _person(db, tenant.id, "Pia", "Keller")
    # alte Login-Adresse gilt bis zur Bestätigung
    assert pia.email == "pia.keller@example.org"
    assert [row.new_email for row in _open_changes(db, pia.id)] == ["pia.neu@example.org"]
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.link_id == _link(db, pia.id).id))
    assert conflict.kind == "email_login" and conflict.external_value == "pia.neu@example.org"
    read = participant_routes.get_participant(pia.public_id, db=db, user=user)
    assert read.pending_email == "pia.neu@example.org" and read.external_pending_email is True
    # Zweiter Lauf fragt nicht erneut an
    _sync(db, user, connection_id)
    assert len(_open_changes(db, pia.id)) == 1
    _deliver(db)
    notice = next(item for item in sent if item.to == "pia.keller@example.org")
    assert "In hitobito wurde eine neue E-Mail eingetragen" in notice.text and "pia.neu@example.org" not in notice.text
    assert "#token=" not in notice.text
    confirm_mail = next(item for item in sent if item.to == "pia.neu@example.org")
    token = confirm_mail.text.split("/auth/confirm-email#token=")[1].split()[0]
    account.confirm(db, token)
    pia = _person(db, tenant.id, "Pia", "Keller")
    assert pia.email == "pia.neu@example.org" and pia.session_revoke_at is not None
    _sync(db, user, connection_id)
    assert db.scalar(select(func.count()).select_from(IntegrationConflict).where(IntegrationConflict.link_id == _link(db, pia.id).id)) == 0



def test_sync_never_revokes_an_email_change_started_by_the_person(db, server, mail, sent):
    """Security-Review 1.12: Ein offener Adresswechsel, den die Person (oder die Verwaltung) selbst
    angestossen hat, hat Vorrang vor dem automatischen Abgleich - kein Widerruf, kein neuer Link."""
    tenant, user, connection_id, pia = _with_login_pia(db)
    own = account.request_email_change(db, pia, "pia.privat@example.org", actor_user_id=pia.id)
    db.flush()
    server.people[3].email = "pia.neu@example.org"
    _sync(db, user, connection_id)
    assert [row.new_email for row in _open_changes(db, pia.id)] == ["pia.privat@example.org"]
    assert _open_changes(db, pia.id)[0].id == own.id
    assert (_link(db, pia.id).applied_values or {}).get("email_requested") is None


def test_sync_link_mails_are_limited_per_organisation(monkeypatch):
    from app.notifications import account as account_module

    keys = []
    monkeypatch.setattr("app.core.rate_limit.enforce_rate_limit", lambda key, **kwargs: keys.append((key, kwargs["limit"])))
    account_module.limit_link_mails(None, source="hitobito", tenant_id=7)
    account_module.limit_link_mails(None)
    account_module.limit_link_mails(5)
    assert keys == [("login-email-link:hitobito:7", account_module.HITOBITO_LINKS_PER_HOUR), ("login-email-link:5", 60)]


def test_taken_address_gives_the_same_answer_as_a_free_one(db, server, mail, sent):
    other = make_tenant(db, "Anderer Verein")
    make_app_user(db, "vergeben@example.org", tenant_id=other.id)
    states = []
    for index, address in enumerate(("frei@example.org", "vergeben@example.org")):
        tenant = make_tenant(db, f"Orakel {index}")
        user = _admin(db, tenant)
        start = f"pia{index}@example.org"
        server.people[3].email = start
        pia = make_app_user(db, start, first_name="Pia", last_name="Keller", tenant_id=tenant.id)
        connection_id = _create(db, user, decisions=[HitobitoDecisionIn(external_id="3", action="link", participant_id=pia.public_id)]).connection.id
        server.people[3].email = address
        result = _sync(db, user, connection_id)
        conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.link_id == _link(db, pia.id).id))
        read = participant_routes.get_participant(pia.public_id, db=db, user=user)
        counts = {key: getattr(result, key) for key in ("created", "updated", "deleted", "unchanged", "kept")}
        states.append((counts, conflict.kind, read.pending_email == address, read.external_pending_email, len(_open_changes(db, pia.id))))
    assert states[0] == states[1]
    assert states[0][1] == "email_login" and states[0][2] is True and states[0][4] == 1


def test_without_mail_the_login_email_is_never_taken(db, server):
    tenant, user, connection_id, pia = _with_login_pia(db)
    server.people[3].email = "pia.neu@example.org"
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Pia", "Keller").email == "pia.keller@example.org"
    assert _open_changes(db, pia.id) == []
    assert db.scalar(select(IntegrationConflict.kind).where(IntegrationConflict.link_id == _link(db, pia.id).id)) == "email_login"


def test_first_link_of_login_account_with_other_address_uses_confirmation(db, server, mail):
    tenant = make_tenant(db, "Erstverknüpfung")
    user = _admin(db, tenant)
    pia = make_app_user(db, "pia.privat@example.org", first_name="Pia", last_name="Keller", tenant_id=tenant.id)
    _create(db, user, decisions=[HitobitoDecisionIn(external_id="3", action="link", participant_id=pia.public_id)])
    assert _person(db, tenant.id, "Pia", "Keller").email == "pia.privat@example.org"
    assert [row.new_email for row in _open_changes(db, pia.id)] == ["pia.keller@example.org"]


def test_admin_account_login_email_waits_for_the_administration(db, server, mail):
    tenant, user, connection_id, pia = _with_login_pia(db, role_code="admin")
    server.people[3].email = "pia.chefin@example.org"
    _sync(db, user, connection_id)
    assert _open_changes(db, pia.id) == []
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.link_id == _link(db, pia.id).id))
    assert conflict.kind == "email_login"
    # ohne access.manage nicht anforderbar
    account_row = make_app_user(db, f"{uuid.uuid4().hex[:8]}@example.org", tenant_id=tenant.id)
    limited = make_current_user(tenant.id, user_id=account_row.id, permissions=frozenset({str(P.INTEGRATIONS_MANAGE), str(P.PARTICIPANTS_MANAGE)}))
    denied = hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[conflict.id], action="take"), db=db, user=limited)
    assert denied.failed == 1 and _open_changes(db, pia.id) == []
    # frische Anmeldung nötig
    stale = make_current_user(tenant.id, role="admin", user_id=user.user_id)
    stale.auth_time = datetime.now(timezone.utc) - timedelta(days=2)
    with pytest.raises(HTTPException) as error:
        hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[conflict.id], action="take"), db=db, user=stale)
    assert _code(error) == "step_up_required"
    done = hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[conflict.id], action="take"), db=db, user=user)
    assert done.resolved == 1 and "requested" in done.codes
    assert [row.new_email for row in _open_changes(db, pia.id)] == ["pia.chefin@example.org"]


# --- Trennen, aufheben, wieder verknüpfen -----------------------------------------------------------


def test_disconnect_lifts_the_lock_and_cancels_a_pending_hitobito_address(db, server, mail):
    tenant, user, connection_id, pia = _with_login_pia(db)
    server.people[3].email = "pia.neu@example.org"
    _sync(db, user, connection_id)
    assert len(_open_changes(db, pia.id)) == 1
    routes.delete_connection(connection_id, keep_markers=False, keep_events=True, db=db, user=user)
    assert _open_changes(db, pia.id) == []
    ParticipantService().update_participant(db, pia.id, ParticipantUpdate(last_name="Keller-Frei"), tenant_id=tenant.id)
    assert _person(db, tenant.id, "Pia", "Keller-Frei") is not None


def test_paused_connection_lifts_the_lock(db, server):
    tenant, _user, connection_id = _setup(db, server)
    db.get(IntegrationConnection, connection_id).status = "paused"
    db.flush()
    tim = _person(db, tenant.id, "Tim", "Berger")
    ParticipantService().update_participant(db, tim.id, ParticipantUpdate(first_name="Timo"), tenant_id=tenant.id)


def test_unlink_person_frees_fields_and_sync_neither_relinks_nor_creates(db, server, mail):
    tenant, user, connection_id, pia = _with_login_pia(db)
    server.people[3].email = "pia.neu@example.org"
    _sync(db, user, connection_id)
    count_before = db.scalar(select(func.count()).select_from(AppUser).where(AppUser.tenant_id == tenant.id))
    hitobito_routes.unlink_hitobito_person(pia.public_id, db=db, user=user)
    # offene Login-Adresse aus hitobito verfällt
    assert _open_changes(db, pia.id) == []
    link = db.scalar(select(IntegrationPersonLink).where(IntegrationPersonLink.connection_id == connection_id, IntegrationPersonLink.external_id == "3"))
    assert link.state == "ignored" and link.app_user_id is None and link.unlinked_user_id == pia.id and link.applied_values == {}
    ParticipantService().update_participant(db, pia.id, ParticipantUpdate(first_name="Pia-Maria"), tenant_id=tenant.id)
    server.people[3].first_name = "Pia-Lena"
    _sync(db, user, connection_id)
    pia = db.get(AppUser, pia.id)
    assert pia.first_name == "Pia-Maria"
    assert db.scalar(select(func.count()).select_from(AppUser).where(AppUser.tenant_id == tenant.id)) == count_before
    audit = _audits(db, tenant.id, "integration.person_unlinked")
    assert len(audit) == 1 and "Pia" not in json.dumps(audit)
    page = hitobito_routes.list_hitobito_people(connection_id, state="ignored", offset=0, limit=50, db=db, user=user)
    row = next(item for item in page.items if item.external_id == "3")
    assert row.person is not None and row.person.id == pia.public_id and row.url == "https://db.jubla.ch/people/3"


def test_relink_locks_again_and_reevaluate_creates_on_next_sync(db, server):
    tenant, user, connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    link_id = _link(db, tim.id).id
    hitobito_routes.unlink_hitobito_link(connection_id, link_id, db=db, user=user)
    ParticipantService().update_participant(db, tim.id, ParticipantUpdate(first_name="Timo"), tenant_id=tenant.id)
    hitobito_routes.relink_hitobito_link(connection_id, link_id, HitobitoRelinkRequest(action="link", participant_id=tim.public_id), db=db, user=user)
    with pytest.raises(HTTPException) as error:
        ParticipantService().update_participant(db, tim.id, ParticipantUpdate(first_name="Timotheus"), tenant_id=tenant.id)
    assert _code(error) == "hitobito_managed"
    _sync(db, user, connection_id)
    assert db.get(AppUser, tim.id).first_name == "Tim"
    # neu zuordnen: Link verschwindet, der Abgleich ordnet Tim (ohne Login) sicher wieder zu
    hitobito_routes.unlink_hitobito_link(connection_id, link_id, db=db, user=user)
    hitobito_routes.relink_hitobito_link(connection_id, link_id, HitobitoRelinkRequest(action="reevaluate"), db=db, user=user)
    _sync(db, user, connection_id)
    assert _link(db, tim.id) is not None and _link(db, tim.id).state == "linked"


def test_unlink_and_relink_need_integration_rights_and_stay_in_the_tenant(db, server):
    tenant, user, connection_id = _setup(db, server)
    tim = _person(db, tenant.id, "Tim", "Berger")
    account_row = make_app_user(db, f"{uuid.uuid4().hex[:8]}@example.org", tenant_id=tenant.id)
    limited = make_current_user(tenant.id, user_id=account_row.id, permissions=frozenset({str(P.PARTICIPANTS_MANAGE)}))
    with pytest.raises(HTTPException) as error:
        hitobito_routes.unlink_hitobito_person(tim.public_id, db=db, user=limited)
    assert error.value.status_code == 403
    link_id = _link(db, tim.id).id
    other = make_tenant(db, "Fremd 2")
    stranger = _admin(db, other)
    with pytest.raises(HTTPException) as error:
        hitobito_routes.unlink_hitobito_link(connection_id, link_id, db=db, user=stranger)
    assert error.value.status_code == 404
    hitobito_routes.unlink_hitobito_link(connection_id, link_id, db=db, user=user)
    # mit einer Person eines fremden Mandanten nicht verknüpfbar
    foreign = make_app_user(db, f"{uuid.uuid4().hex[:8]}@example.org", tenant_id=other.id)
    with pytest.raises(HTTPException) as error:
        hitobito_routes.relink_hitobito_link(connection_id, link_id, HitobitoRelinkRequest(action="link", participant_id=foreign.public_id),
                                             db=db, user=user)
    assert error.value.status_code == 404


# --- Security-Review 1.12 -----------------------------------------------------------------------------


def test_revert_in_hitobito_cancels_the_pending_login_address(db, server, mail):
    tenant, user, connection_id, pia = _with_login_pia(db)
    server.people[3].email = "angreifer@example.org"
    _sync(db, user, connection_id)
    assert len(_open_changes(db, pia.id)) == 1
    server.people[3].email = "pia.keller@example.org"
    _sync(db, user, connection_id)
    assert _open_changes(db, pia.id) == []
    assert db.scalar(select(func.count()).select_from(IntegrationConflict).where(IntegrationConflict.link_id == _link(db, pia.id).id)) == 0


def test_second_change_in_hitobito_replaces_the_pending_request(db, server, mail):
    tenant, user, connection_id, pia = _with_login_pia(db)
    server.people[3].email = "eins@example.org"
    _sync(db, user, connection_id)
    server.people[3].email = "zwei@example.org"
    _sync(db, user, connection_id)
    assert [row.new_email for row in _open_changes(db, pia.id)] == ["zwei@example.org"]


def test_accounts_with_finance_rights_wait_for_the_administration(db, server, mail):
    tenant, user, connection_id, pia = _with_login_pia(db, role_code="kassier")
    server.people[3].email = "pia.kasse@example.org"
    _sync(db, user, connection_id)
    assert _open_changes(db, pia.id) == []
    assert db.scalar(select(IntegrationConflict.kind).where(IntegrationConflict.link_id == _link(db, pia.id).id)) == "email_login"


def test_return_of_a_login_account_needs_confirmation(db, server):
    tenant, user, connection_id, pia = _with_login_pia(db)
    server.end_roles(3, TODAY + timedelta(days=1))
    server.advance(3)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Pia", "Keller").left_at is not None
    server.advance(1)
    server.add_role(3, 100, "Group::Flock::Guide", start_on=server.today)
    _sync(db, user, connection_id)
    assert _person(db, tenant.id, "Pia", "Keller").left_at is not None
    assert db.scalar(select(IntegrationConflict.kind).where(IntegrationConflict.link_id == _link(db, pia.id).id)) == "return"


def test_legacy_email_field_conflict_of_login_account_is_never_taken_directly(db, server):
    tenant, user, connection_id, pia = _with_login_pia(db)
    link = _link(db, pia.id)
    db.add(IntegrationConflict(tenant_id=tenant.id, connection_id=connection_id, link_id=link.id, field="email", kind="field",
                               hocx_value="pia.keller@example.org", external_value="angreifer@example.org"))
    db.flush()
    conflict = db.scalar(select(IntegrationConflict).where(IntegrationConflict.link_id == link.id, IntegrationConflict.field == "email"))
    # ohne Mailversand: nie direkt übernehmen
    result = hitobito_routes.resolve_hitobito_conflicts(connection_id, HitobitoResolveRequest(ids=[conflict.id], action="take"), db=db, user=user)
    assert result.failed == 1 and "email_not_configured" in result.codes
    assert _person(db, tenant.id, "Pia", "Keller").email == "pia.keller@example.org"

