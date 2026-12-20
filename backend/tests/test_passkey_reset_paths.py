"""Notweg der Passkey-Pflicht (1.15, P3), app/services/passkey_reset_service.py.

- Zweiter Admin setzt zurück: Einrichtungslink an die Person, Hinweis an die anderen Admins; der
  neue Passkey entsteht nur mit Link UND Passwort, danach 48 h Sperre heikler Aktionen.
- Kein Rücksetzen während einer laufenden Änderung der Login-Adresse.
- hocX-Support: nur ohne weitere Person mit Rechteverwaltung, Grund und Prüfvermerk Pflicht,
  Ausführung erst nach der Wartefrist (Job), Abbruch durch die Organisation.
- Plattform-Admin setzt ein Pflicht-Konto nie sofort zurück.
"""
from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core import rate_limit
from app.core.redis_client import get_redis_sync
from app.core.security import build_current_user
from app.models import AccountToken, Notification, PlatformAdmin, UserMfaFactor
from app.notifications import account
from app.services import passkey_reset_service
from app.services.mfa_service import MfaService
from tests.factories import make_mfa_enrolled_user, make_tenant
from tests.soft_passkey import SoftPasskey

HOST = "localhost"
ORIGIN = "http://localhost"


@pytest.fixture(autouse=True)
def _clean():
    client = get_redis_sync()
    for pattern in ("ratelimit:*", "authsec:*", "authblock:*", "mfa:flow:*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    rate_limit.local_window.clear()
    yield


def _passkey(db, user_id: int) -> UserMfaFactor:
    factor = UserMfaFactor(
        user_id=user_id, factor_type="webauthn", webauthn_credential_id="c" + uuid.uuid4().hex,
        webauthn_public_key_pem="pem", webauthn_rp_id=HOST, webauthn_sign_count=0,
    )
    db.add(factor)
    db.flush()
    return factor


def _admin(db, tenant, email: str):
    user, _secret = make_mfa_enrolled_user(db, email=email, tenant_id=tenant.id, role_code="admin")
    # Nur Passkey (wie unter der Regel 1.15)
    db.execute(UserMfaFactor.__table__.delete().where(UserMfaFactor.user_id == user.id))
    factor = _passkey(db, user.id)
    user.first_login_at = datetime.now(UTC) - timedelta(days=30)
    db.flush()
    return user, factor


def _notices(db, recipient_id: int) -> list[Notification]:
    return list(db.scalars(select(Notification).where(
        Notification.recipient_id == recipient_id, Notification.kind == passkey_reset_service.NOTICE_KIND,
    )))


def _link_token(db, user) -> str:
    notification = db.scalar(select(Notification).where(
        Notification.recipient_id == user.id, Notification.kind == "account.passkey_reset",
    ).order_by(Notification.id.desc()))
    assert notification is not None
    items = account.link_items_for(db, [notification], user.id, base_url="https://app.example.test")
    link = items[notification.id]["link"]
    match = re.search(r"/login#passkey-reset=([A-Za-z0-9_\-]+)$", link)
    assert match, link
    return match.group(1)


def test_admin_reset_mails_a_link_and_the_new_passkey_needs_it(db):
    tenant = make_tenant(db, "Notweg Admin")
    actor_row, _ = _admin(db, tenant, "reset-actor@example.com")
    target, target_factor = _admin(db, tenant, "reset-target@example.com")
    third, _ = _admin(db, tenant, "reset-third@example.com")
    actor = build_current_user(db, actor_row, mfa_verified=True)
    service = MfaService()

    service.delete_managed_user_factor(db, actor, target.id, target_factor.id)
    assert passkey_reset_service.open_link(db, target.id) is not None
    # Hinweis an die anderen Admins, nicht an die handelnde und nicht an die betroffene Person
    assert _notices(db, third.id) and not _notices(db, actor_row.id) and not _notices(db, target.id)
    token = _link_token(db, target)

    pending = service.prepare_login(db, user=target, current_user=build_current_user(db, target), request_host=HOST)
    assert pending.status == "setup_required" and pending.passkey_required
    for bad, code in ((None, "passkey_reset_link_required"), ("falsch-" + token[:8], "passkey_reset_link_invalid")):
        with pytest.raises(HTTPException) as exc:
            service.start_login_passkey_registration(db, pending.ticket, request_host=HOST, request_origin=ORIGIN, reset_token=bad)
        assert exc.value.detail["code"] == code
    start = service.start_login_passkey_registration(db, pending.ticket, request_host=HOST, request_origin=ORIGIN, reset_token=token)
    key = SoftPasskey()
    context = service.complete_login_passkey_registration(
        db, flow_token=start.flow_token, label=None, credential=key.create(start.public_key, origin=ORIGIN),
    )
    assert context.user.id == target.id
    db.refresh(target)
    assert passkey_reset_service.open_link(db, target.id) is None
    assert target.sensitive_locked_until is not None and target.sensitive_locked_until > datetime.now(UTC) + timedelta(hours=47)
    assert target.mfa_reset_pending_since is None


def test_reset_is_refused_while_a_login_address_change_is_pending(db, monkeypatch):
    tenant = make_tenant(db, "Notweg Adresse")
    actor_row, _ = _admin(db, tenant, "addr-actor@example.com")
    target, factor = _admin(db, tenant, "addr-target@example.com")
    monkeypatch.setattr(account, "pending_email_change", lambda db, user_id: object() if user_id == target.id else None)
    with pytest.raises(HTTPException) as exc:
        MfaService().delete_managed_user_factor(db, build_current_user(db, actor_row, mfa_verified=True), target.id, factor.id)
    assert exc.value.detail["code"] == "mfa_reset_email_change_pending"


def _platform_admin(db) -> PlatformAdmin:
    admin = PlatformAdmin(email=f"support-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name="Support", role="owner")
    db.add(admin)
    db.flush()
    return admin


REASON = "Gerät verloren, Anfrage per Mail"
NOTE = "Rückruf auf die hinterlegte Nummer der Organisation"


def test_support_reset_waits_and_any_admin_can_cancel(db):
    tenant = make_tenant(db, "Notweg Support")
    single, _ = _admin(db, tenant, "support-single@example.com")
    support = _platform_admin(db)
    # Direkt geht es für ein Pflicht-Konto nie
    factor_id = db.scalar(select(UserMfaFactor.id).where(UserMfaFactor.user_id == single.id))
    with pytest.raises(HTTPException) as exc:
        MfaService().delete_platform_admin_user_factor(db, single.id, factor_id)
    assert exc.value.detail["code"] == "support_reset_required"
    with pytest.raises(HTTPException) as exc:
        passkey_reset_service.schedule_support_reset(db, single, admin_id=support.id, admin_name="Support", reason="kurz", note=NOTE)
    assert exc.value.status_code == 422

    due = passkey_reset_service.schedule_support_reset(db, single, admin_id=support.id, admin_name="Support", reason=REASON, note=NOTE)
    db.commit()
    assert due > datetime.now(UTC) + timedelta(hours=23)
    assert _notices(db, single.id)
    # Vor Ablauf der Frist geschieht nichts
    assert passkey_reset_service.run_due_support_resets(db)["done"] == 0
    assert db.scalar(select(UserMfaFactor.id).where(UserMfaFactor.user_id == single.id)) is not None
    # Abbruch durch die Organisation (hier die Person selbst, einzige Admin)
    assert passkey_reset_service.cancel_support_reset(db, single, actor_name=single.display_name)
    db.commit()
    assert single.mfa_support_reset_due_at is None

    # Neu geplant und fällig: der Job setzt zurück und stellt den Einrichtungslink aus
    passkey_reset_service.schedule_support_reset(db, single, admin_id=support.id, admin_name="Support", reason=REASON, note=NOTE)
    single.mfa_support_reset_due_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    assert passkey_reset_service.run_due_support_resets(db)["done"] == 1
    db.refresh(single)
    assert single.mfa_support_reset_due_at is None and single.mfa_reset_pending_since is not None
    assert db.scalar(select(UserMfaFactor.id).where(UserMfaFactor.user_id == single.id)) is None
    assert db.scalar(select(AccountToken.id).where(AccountToken.user_id == single.id, AccountToken.purpose == "passkey_reset")) is not None


def test_support_reset_is_refused_when_a_second_admin_exists(db):
    tenant = make_tenant(db, "Notweg Zwei")
    first, _ = _admin(db, tenant, "two-first@example.com")
    _admin(db, tenant, "two-second@example.com")
    with pytest.raises(HTTPException) as exc:
        passkey_reset_service.schedule_support_reset(db, first, admin_id=_platform_admin(db).id, admin_name="Support", reason=REASON, note=NOTE)
    assert exc.value.detail["code"] == "mfa_reset_second_admin_available"


def test_revoked_link_never_falls_back_to_password_only(db):
    """Security-Review P3 (H1): wird der Link widerrufen (z. B. neues Passwort durch die Verwaltung),
    genügt danach nicht das Passwort allein - erst ein neu gesendeter Link."""
    tenant = make_tenant(db, "Notweg Widerruf")
    actor_row, _ = _admin(db, tenant, "revoke-actor@example.com")
    target, target_factor = _admin(db, tenant, "revoke-target@example.com")
    actor = build_current_user(db, actor_row, mfa_verified=True)
    service = MfaService()
    service.delete_managed_user_factor(db, actor, target.id, target_factor.id)
    old_token = _link_token(db, target)
    # Zugriff › Sicherheit listet die laufende Rücksetzung
    entries = service.get_tenant_policy(db, actor).passkey_resets
    assert [(entry.user_id, entry.link_pending) for entry in entries] == [(target.public_id, True)]
    account.revoke_all_links(db, target.id)
    db.flush()
    pending = service.prepare_login(db, user=target, current_user=build_current_user(db, target), request_host=HOST)
    for token in (None, old_token):
        with pytest.raises(HTTPException) as exc:
            service.start_login_passkey_registration(db, pending.ticket, request_host=HOST, request_origin=ORIGIN, reset_token=token)
        assert exc.value.detail["code"] in ("passkey_reset_link_required", "passkey_reset_link_invalid")
    passkey_reset_service.resend_link(db, actor, target)
    db.flush()
    start = service.start_login_passkey_registration(db, pending.ticket, request_host=HOST, request_origin=ORIGIN, reset_token=_link_token(db, target))
    assert start.flow_token


def test_mails_are_rendered_in_every_locale_without_raw_keys():
    from app.core.locale_config_generated import SUPPORTED_LOCALES
    from app.notifications import render

    for lang in SUPPORTED_LOCALES:
        link = render.render_account(
            lang=lang, group="account.passkey_reset", items=[{"link": "https://app.example.test/login#passkey-reset=x", "valid_hours": 24}],
            recipient_name="Anna", tenant_name="Musterverein", base_url="https://app.example.test", can_login=True,
        )
        notice = render.render_account(
            lang=lang, group="account.security",
            items=[{"kind": passkey_reset_service.NOTICE_KIND, "at": datetime.now(UTC), "by_admin": False, "source": variant,
                    "person": "Ben", "actor": "Anna"} for variant in ("reset", "support_scheduled", "support_cancelled", "support_done")],
            recipient_name="Carla", tenant_name="Musterverein", base_url="https://app.example.test", can_login=True,
        )
        for mail in (link, notice):
            assert "email." not in mail.subject + mail.text, (lang, mail.subject)
        assert "Ben" in notice.text and "passkey-reset=x" in link.text


def test_left_admin_does_not_count_as_second_admin_for_support_reset(db):
    """Ein ausgetretener Admin (Austrittsdatum vor heute) kann sich nie anmelden und ist keine «weitere
    Person mit Rechteverwaltung»: sonst bliebe der Support-Notweg einer Organisation mit nur einer
    aktiven Person versperrt und der Hinweis ginge an die Ausgetretenen (wie ``count_capable_admins``)."""
    from app.services.todo_fine_service import today

    tenant = make_tenant(db, "Notweg Ausgetreten")
    single, _ = _admin(db, tenant, "left-single@example.com")
    former, _ = _admin(db, tenant, "left-former@example.com")
    former.left_at = today() - timedelta(days=1)
    db.flush()
    assert passkey_reset_service.capable_admin_ids(db, tenant.id) == {single.id}
    due = passkey_reset_service.schedule_support_reset(
        db, single, admin_id=_platform_admin(db).id, admin_name="Support", reason=REASON, note=NOTE,
    )
    assert due > datetime.now(UTC)
    assert _notices(db, former.id) == []
