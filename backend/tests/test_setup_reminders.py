"""Einrichtung 1.11: «Team erinnern» - Wochensperre in der Datenbank, abgemeldete Kategorie,
ausgetretene Personen und Personen ohne Login, fremde IDs, Rate-Limit, offene Einladung (E3) und
der Mailtext."""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import participants as participant_routes
from app.api.routes import setup as setup_routes
from app.models import AccountToken, Notification, NotificationPreference, SetupPerson
from app.notifications import render
from app.notifications import setup as setup_notifications
from app.schemas.setup import SetupRemindRequest
from app.services.setup import service as setup_service
from tests.factories import make_app_user, make_current_user, make_participant, make_tenant


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    import app.core.rate_limit as rate_limit

    monkeypatch.setattr(rate_limit, "enforce_rate_limit", lambda *a, **k: None)


def _account(db, tenant, role="reader"):
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code=role)
    return account, make_current_user(tenant.id, role=role, user_id=account.id)


def _remind(db, admin, *people) -> dict:
    response = setup_routes.post_setup_team_remind(SetupRemindRequest(person_ids=[p.public_id for p in people]), db=db, user=admin)
    return {row.person_id: row.result for row in response.results}


def _reminders(db, user_id) -> int:
    return db.scalar(select(text("count(*)")).select_from(Notification).where(Notification.recipient_id == user_id, Notification.kind == "setup.reminder"))


def test_second_reminder_within_a_week_is_too_soon(db):
    tenant = make_tenant(db)
    _admin_row, admin = _account(db, tenant, "admin")
    member, _member = _account(db, tenant)

    assert _remind(db, admin, member) == {member.public_id: "sent"}
    assert _remind(db, admin, member) == {member.public_id: "too_soon"}
    assert _reminders(db, member.id) == 1
    row = db.get(SetupPerson, member.id)
    assert row.reminder_count == 1 and row.last_reminded_at is not None
    team = {r["person_id"]: r for r in setup_routes.get_setup_team(db=db, user=admin)["people"]}
    assert team[member.public_id]["can_remind_from"] is not None

    # Nach sieben Tagen wieder möglich (Sperre liegt in der DB)
    row.last_reminded_at = datetime.now(UTC) - timedelta(days=8)
    db.flush()
    assert _remind(db, admin, member) == {member.public_id: "sent"}
    assert db.get(SetupPerson, member.id).reminder_count == 2
    audit = db.scalar(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'setup.reminder_sent'"), {"t": tenant.id})
    assert audit == 2


def test_opted_out_former_inactive_without_login_self_and_foreign_are_not_eligible(db):
    tenant = make_tenant(db)
    other = make_tenant(db)
    admin_row, admin = _account(db, tenant, "admin")
    opted_out, _ = _account(db, tenant)
    db.add(NotificationPreference(tenant_id=tenant.id, user_id=opted_out.id, category="setup_reminders", enabled=False))
    former, _ = _account(db, tenant)
    former.left_at = date(2020, 1, 1)
    inactive, _ = _account(db, tenant)
    inactive.is_active = False
    no_login = make_participant(db, tenant.id, "Ohne Login")
    stranger, _ = _account(db, other)
    db.flush()

    result = _remind(db, admin, opted_out, former, inactive, no_login, stranger, admin_row)
    assert set(result.values()) == {"not_eligible"}
    assert db.scalar(select(text("count(*)")).select_from(Notification).where(Notification.kind == "setup.reminder", Notification.tenant_id.in_([tenant.id, other.id]))) == 0


def test_person_with_everything_done_is_not_reminded(db):
    tenant = make_tenant(db)
    _admin_row, admin = _account(db, tenant, "admin")
    member, member_user = _account(db, tenant)
    for key in ("security", "mobile", "mprofile", "notify"):
        setup_routes.put_setup_step(setup_routes.SetupStepUpdate(status="done"), key=key, db=db, user=member_user)
    assert _remind(db, admin, member) == {member.public_id: "not_eligible"}


def test_remind_needs_settings_and_access_manage(db):
    tenant = make_tenant(db)
    _writer_row, writer = _account(db, tenant, "writer")
    member, _ = _account(db, tenant)
    with pytest.raises(HTTPException) as error:
        _remind(db, writer, member)
    assert error.value.status_code == 403


def test_rate_limit_aborts(db, monkeypatch):
    import app.core.rate_limit as rate_limit

    def limited(key, **_):
        if key.startswith("setup-remind-actor"):
            raise HTTPException(status_code=429, detail="Too many requests")

    monkeypatch.setattr(rate_limit, "enforce_rate_limit", limited)
    tenant = make_tenant(db)
    _admin_row, admin = _account(db, tenant, "admin")
    member, _ = _account(db, tenant)
    with pytest.raises(HTTPException) as error:
        _remind(db, admin, member)
    assert error.value.status_code == 429
    assert db.get(SetupPerson, member.id) is None or db.get(SetupPerson, member.id).last_reminded_at is None


def test_pending_invite_is_sent_again_with_the_same_weekly_lock(db, monkeypatch):
    tenant = make_tenant(db)
    _admin_row, admin = _account(db, tenant, "admin")
    invited = make_participant(db, tenant.id, "Eingeladen")
    invited.email = f"{uuid.uuid4().hex[:8]}@example.com"
    db.add(AccountToken(tenant_id=tenant.id, user_id=invited.id, purpose="invite"))
    db.flush()
    sent: list[int] = []
    monkeypatch.setattr(participant_routes, "_ensure_invitable", lambda db_, user_, person: None)
    monkeypatch.setattr(participant_routes, "_invite_preflight", lambda db_, user_, person: None)
    monkeypatch.setattr(participant_routes, "_invite_one", lambda db_, user_, person, **_: sent.append(person.id))

    assert _remind(db, admin, invited) == {invited.public_id: "sent"}
    assert _remind(db, admin, invited) == {invited.public_id: "too_soon"}
    assert sent == [invited.id]


def test_reminder_mail_is_obsolete_once_steps_are_done_and_renders_in_all_languages(db):
    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"
    member, member_user = _account(db, tenant)
    db.add(Notification(tenant_id=tenant.id, recipient_id=member.id, kind="setup.reminder", group_key="setup.reminder", payload={}, status="pending"))
    db.flush()
    rows = db.scalars(select(Notification).where(Notification.recipient_id == member.id)).all()
    items = setup_notifications.items_for(db, rows, member.id)
    assert list(items.values()) == [{"open": 4}]
    for key in ("security", "mobile", "mprofile", "notify"):
        setup_routes.put_setup_step(setup_routes.SetupStepUpdate(status="done"), key=key, db=db, user=member_user)
    assert setup_notifications.items_for(db, rows, member.id) == {}

    from app.core.locale_config_generated import SUPPORTED_LOCALES

    for lang in SUPPORTED_LOCALES:
        mail = render.render(group="setup.reminder", lang=lang, items=[{"open": 3}], recipient_name="Anna", tenant_name="Pfadi <Test>",
                             base_url="https://app.example.org", can_login=True)
        assert "email." not in mail.subject and "email." not in mail.text
        assert "https://app.example.org/setup" in mail.text and "Pfadi &lt;Test&gt;" in mail.html
        assert "/profile/notifications" in mail.text  # Abmelden über die Einstellungen


def test_claim_is_atomic_per_person(db):
    tenant = make_tenant(db)
    member, _ = _account(db, tenant)
    assert setup_service.claim_reminder_slot(db, tenant.id, member.id) is True
    assert setup_service.claim_reminder_slot(db, tenant.id, member.id) is False


def test_pending_invite_needs_participants_manage(db, monkeypatch):
    tenant = make_tenant(db)
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code="admin")
    limited = make_current_user(tenant.id, user_id=account.id, permissions=frozenset({"settings.manage", "access.manage"}))
    invited = make_participant(db, tenant.id, "Eingeladen")
    invited.email = f"{uuid.uuid4().hex[:8]}@example.com"
    db.add(AccountToken(tenant_id=tenant.id, user_id=invited.id, purpose="invite"))
    db.flush()
    monkeypatch.setattr(participant_routes, "_ensure_invitable", lambda db_, user_, person: None)
    assert _remind(db, limited, invited) == {invited.public_id: "not_eligible"}


def test_failed_step_up_does_not_use_up_the_week(db, monkeypatch):
    tenant = make_tenant(db)
    _admin_row, admin = _account(db, tenant, "admin")
    invited = make_participant(db, tenant.id, "Eingeladen")
    invited.email = f"{uuid.uuid4().hex[:8]}@example.com"
    db.add(AccountToken(tenant_id=tenant.id, user_id=invited.id, purpose="invite"))
    db.flush()
    monkeypatch.setattr(participant_routes, "_ensure_invitable", lambda db_, user_, person: None)

    def step_up(*_a, **_k):
        raise HTTPException(status_code=403, detail={"code": "step_up_required", "message": "x"})

    monkeypatch.setattr(participant_routes, "_invite_preflight", step_up)
    with pytest.raises(HTTPException):
        _remind(db, admin, invited)
    row = db.get(SetupPerson, invited.id)
    assert row is None or row.last_reminded_at is None
