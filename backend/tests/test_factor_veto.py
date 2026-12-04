"""Neuer zweiter Faktor (1.13, Bedrohungsmodell TM-14, Nutzer-Entscheid):

- Hinweis «Neuer Faktor hinzugefügt» mit «Das war ich nicht»: entfernt genau diesen Faktor, beendet
  alle Sitzungen/Geräte, Ereignis + Audit; einmalig, 7 Tage, nur Hash gespeichert.
- 24 h Abkühlung, wenn der Faktor aus einer neuen Sitzung bzw. von einem neuen Gerät kommt und das
  Konto schon einen Faktor hatte: keine anderen Faktoren entfernen, keine Login-Adresse ändern.
  Gilt auch für die Passkey-Einrichtung nach Ablauf der Passkey-Frist (Login-Flow).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select, text
from starlette.requests import Request

from app.api.routes import users as users_route
from app.auth_security import action_confirm, sessions
from app.core.redis_client import get_redis_sync
from app.core.security import build_current_user
from app.core.totp import current_totp_code
from app.models import AppUser, AuthKnownDevice, AuthSession, UserMfaFactor
from app.notifications import account
from app.schemas.user import EmailChangeRequest
from app.services.mfa_service import MfaService
from tests.factories import confirmed, make_mfa_enrolled_user, make_tenant
from tests.test_account_email_confirm import _client, _deliver, _token, club, sent  # noqa: F401 (Fixtures)


@pytest.fixture(autouse=True)
def _clean():
    client = get_redis_sync()
    for pattern in ("ratelimit:*", "authsec:*", "mfa:flow:*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    yield


def _actor(db, user: AppUser, *, age: timedelta = timedelta(0)):
    record = sessions.create(db, user_id=user.id, tenant_id=user.tenant_id, mfa=True, amr=["pwd", "totp"])
    record.created_at = datetime.now(UTC) - age
    if age:
        device = AuthKnownDevice(user_id=user.id, tenant_id=user.tenant_id, device_hash=f"d-{user.id}-{age.days}", created_at=datetime.now(UTC) - age)
        db.add(device)
        db.flush()
        record.device_id = device.id
    db.flush()
    current = build_current_user(db, user, mfa_verified=True)
    current.session_id = record.id
    current.auth_time = datetime.now(UTC)
    return current


def _add_totp(db, actor) -> UserMfaFactor:
    service = MfaService()
    start = service.start_self_totp_enrollment(db, actor)
    return service.complete_self_totp_enrollment(db, actor, flow_token=start.flow_token, code=current_totp_code(start.secret), label="Zweit")


def _req() -> Request:
    return Request({"type": "http", "method": "DELETE", "path": "/api/users/me/mfa/factors/x", "query_string": b"", "headers": []})


def test_factor_from_a_new_session_cools_down_and_blocks_removal_and_email_change(db, club, sent):
    user, _ = make_mfa_enrolled_user(db, email="fv-new@example.com", tenant_id=club["tenant"].id, role_code="writer")
    old = db.scalar(select(UserMfaFactor).where(UserMfaFactor.user_id == user.id))
    actor = _actor(db, user)
    new = _add_totp(db, actor)
    assert new.cooldown_until is not None and new.cooldown_until > datetime.now(UTC) + timedelta(hours=23)
    # Den bisherigen Faktor entfernen: gesperrt
    with pytest.raises(HTTPException) as exc:
        users_route.delete_my_mfa_factor(old.public_id, _req(), Response(), db=db, user=actor, confirmation=confirmed("mfa.remove"))
    assert exc.value.detail["code"] == "factor_cooldown" and exc.value.detail["until"]
    assert db.get(UserMfaFactor, old.id) is not None
    # Login-Adresse ändern: gesperrt
    with pytest.raises(HTTPException) as exc:
        users_route.request_my_email_change(EmailChangeRequest(email="anders@example.com"), db=db, user=actor, confirmation=confirmed("user.email_change"))
    assert exc.value.detail["code"] == "factor_cooldown"
    assert account.pending_email_changes(db, [user.id]) == {}
    # Den neuen Faktor selbst entfernen geht (versehentlich hinzugefügt)
    users_route.delete_my_mfa_factor(new.public_id, _req(), Response(), db=db, user=actor, confirmation=confirmed("mfa.remove"))
    assert db.get(UserMfaFactor, new.id) is None
    # Profil zeigt die Frist
    overview = MfaService().get_self_overview(db, actor, None)
    assert all(item.cooldown_until is None for item in overview.factors)


def test_every_additional_factor_cools_down_but_not_the_first(db):
    """Auch aus einer alten Sitzung auf bekanntem Gerät (Security-Review: abgefangene Sitzung länger
    halten) - die Abkühlung gilt für jeden weiteren Faktor; der erste Faktor bekommt keine."""
    tenant = make_tenant(db, "Immer Abkühlung")
    user, _ = make_mfa_enrolled_user(db, email="fv-old@example.com", tenant_id=tenant.id, role_code="writer")
    assert _add_totp(db, _actor(db, user, age=timedelta(days=3))).cooldown_until is not None
    from tests.factories import make_app_user

    plain = make_app_user(db, "fv-plain@example.com", tenant_id=tenant.id)
    assert MfaService()._new_factor_cooldown(db, plain.id, session_id=None) is None


def test_cooled_factor_cannot_confirm_while_an_older_one_exists(db):
    """Der neue Faktor taugt in der Abkühlzeit nicht als Bestätigung (Export, Claude, Passwort …)."""
    from app.schemas.step_up import StepUpRequest
    from app.services.step_up_service import StepUpService

    tenant = make_tenant(db, "Bestätigung Abkühlung")
    user, old_secret = make_mfa_enrolled_user(db, email="fv-confirm@example.com", tenant_id=tenant.id, role_code="writer")
    actor = _actor(db, user)
    service = MfaService()
    start = service.start_self_totp_enrollment(db, actor)
    service.complete_self_totp_enrollment(db, actor, flow_token=start.flow_token, code=current_totp_code(start.secret), label="Neu")
    with pytest.raises(HTTPException) as exc:
        StepUpService().verify(db, Response(), actor, StepUpRequest(method="totp", code=current_totp_code(start.secret)), request_host=None)
    assert exc.value.detail["code"] == "totp_invalid"
    # Mit dem bisherigen Faktor geht es
    StepUpService().verify(db, Response(), actor, StepUpRequest(method="totp", code=current_totp_code(old_secret)), request_host=None)


def test_own_factor_cannot_be_removed_via_the_admin_path(db):
    tenant = make_tenant(db, "Eigener Faktor")
    admin, _ = make_mfa_enrolled_user(db, email="fv-admin@example.com", tenant_id=tenant.id, role_code="admin")
    actor = _actor(db, admin)
    factor = db.scalar(select(UserMfaFactor).where(UserMfaFactor.user_id == admin.id))
    with pytest.raises(HTTPException) as exc:
        users_route.delete_user_mfa_factor(admin.public_id, factor.public_id, db=db, user=actor)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "own_factor_via_profile"
    assert db.get(UserMfaFactor, factor.id) is not None


def test_passkey_setup_after_the_grace_period_cools_down(db):
    """Login-Flow (Passkey-Pflicht nach der Frist): keine Sitzung, Konto hatte schon TOTP."""
    tenant = make_tenant(db, "Passkey Abkühlung")
    user, _ = make_mfa_enrolled_user(db, email="fv-passkey@example.com", tenant_id=tenant.id, role_code="writer")
    until = MfaService()._new_factor_cooldown(db, user.id, session_id=None)
    assert until is not None and until > datetime.now(UTC) + timedelta(hours=23)


def test_mail_carries_a_veto_link_that_removes_the_factor_and_ends_sessions(db, club, sent):
    user, _ = make_mfa_enrolled_user(db, email="fv-veto@example.com", tenant_id=club["tenant"].id, role_code="writer")
    actor = _actor(db, user)
    other_session = sessions.create(db, user_id=user.id, tenant_id=user.tenant_id, mfa=True, amr=["pwd", "totp"])
    new = _add_totp(db, actor)
    _deliver(db)
    mail = next(item for item in sent if item.to == "fv-veto@example.com" and "/auth/factor-veto" in item.text)
    token = _token(mail, "/auth/factor-veto")
    stored = db.get(UserMfaFactor, new.id)
    assert stored.veto_token_hash == account.hash_token(token) and token not in stored.veto_token_hash
    public = _client(db, None)
    response = public.post("/api/auth/factor-veto", json={"token": token})
    assert response.status_code == 200, response.text
    assert response.json() == {"result": "removed"}
    db.expire_all()
    assert db.get(UserMfaFactor, new.id) is None
    assert db.scalar(select(UserMfaFactor.id).where(UserMfaFactor.user_id == user.id)) is not None  # der bisherige bleibt
    assert db.get(AppUser, user.id).session_revoke_at is not None
    assert db.get(AuthSession, other_session.id).revoked_at is not None
    assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action = 'user.mfa_factor_vetoed' AND entity_id = :f"), {"f": new.id}) == 1
    assert db.scalar(text("SELECT count(*) FROM auth_event WHERE actor_user_id = :u AND event_type = 'mfa.remove' AND outcome = 'blocked'"), {"u": user.id}) == 1
    # Einmalig; Umgehungsversuch mit falschem Token
    assert public.post("/api/auth/factor-veto", json={"token": token}).status_code == 400
    assert public.post("/api/auth/factor-veto", json={"token": "falsch-" + token[:10]}).status_code == 400


def test_expired_veto_is_rejected(db, club, sent):
    user, _ = make_mfa_enrolled_user(db, email="fv-expired@example.com", tenant_id=club["tenant"].id, role_code="writer")
    actor = _actor(db, user)
    new = _add_totp(db, actor)
    _deliver(db)
    token = _token(next(item for item in sent if item.to == "fv-expired@example.com" and "/auth/factor-veto" in item.text), "/auth/factor-veto")
    db.execute(text("UPDATE user_mfa_factor SET veto_expires_at = now() - interval '1 minute' WHERE id = :f"), {"f": new.id})
    assert _client(db, None).post("/api/auth/factor-veto", json={"token": token}).status_code == 400
    assert db.get(UserMfaFactor, new.id) is not None


def test_first_factor_mail_has_no_veto_and_veto_never_removes_the_last_factor(db, club, sent):
    """Security-Review: ein gekapertes Postfach darf den einzigen Faktor nicht entfernen."""
    from tests.factories import make_app_user

    person = make_app_user(db, "fv-first-mail@example.com", tenant_id=club["tenant"].id, role_code="writer")
    actor = _actor(db, person)
    first = _add_totp(db, actor)
    assert first.cooldown_until is None
    _deliver(db)
    assert not any("/auth/factor-veto" in item.text for item in sent if item.to == "fv-first-mail@example.com")
    # Weiterer Faktor, danach den ersten selbst entfernt: der Link darf den letzten nicht entfernen
    second = _add_totp(db, actor)
    db.delete(db.get(UserMfaFactor, first.id))
    db.flush()
    _deliver(db)
    token = _token(next(item for item in sent if item.to == "fv-first-mail@example.com" and "/auth/factor-veto" in item.text), "/auth/factor-veto")
    response = _client(db, None).post("/api/auth/factor-veto", json={"token": token})
    assert response.status_code == 200 and response.json() == {"result": "sessions_ended"}
    db.expire_all()
    assert db.get(UserMfaFactor, second.id) is not None
    person = db.get(AppUser, person.id)
    assert person.session_revoke_at is not None and person.sensitive_locked_until is not None

