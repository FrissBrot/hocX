"""Anmeldung nach richtigem Passwort am zweiten Faktor nicht abgeschlossen (1.10,
app/auth_security/mfa_incomplete.py): Ereignis je Grund, kein Alarm, ruhige Mail nur im klaren Fall
(Schwelle, Wochensperre, abschaltbar), Abbruch ohne Mail, Profilanzeige nur eigene Daten."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text, update

from app.auth_security import events, mfa_incomplete, situation, threats
from app.core.redis_client import get_redis_sync
from app.core.security import build_current_user
from app.models import AuthEvent, Notification, NotificationPreference
from app.notifications import dispatch, email_transport
from app.services.mfa_service import MfaService
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import make_mfa_enrolled_user, make_tenant

KIND = "security.mfa_not_completed"


def _flush_redis() -> None:
    client = get_redis_sync()
    for pattern in ("auth:mfa-pending*", "auth:mfa-notice:*", "mfa:flow:*", "ratelimit:*", "authsec:*"):
        for key in client.scan_iter(pattern):
            client.delete(key)


@pytest.fixture(autouse=True)
def _clean_redis():
    _flush_redis()
    yield
    _flush_redis()


@pytest.fixture(autouse=True)
def _notify_in_test_session(db, monkeypatch):
    """Die Hinweis-Mail läuft im Betrieb in einer eigenen Session; im Test in der Testtransaktion,
    damit das (nicht committete) Konto sichtbar ist und nichts übrig bleibt."""
    monkeypatch.setattr(mfa_incomplete, "_maybe_notify", lambda user_id: mfa_incomplete.notify_if_due(db, user_id))


def _user(db, email: str, tenant_name: str = "MFA Verein"):
    tenant = make_tenant(db, tenant_name)
    user, secret = make_mfa_enrolled_user(db, email=email, tenant_id=tenant.id)
    return user, secret


def _ticket(db, user, *, known_device: bool = False) -> str:
    current_user = build_current_user(db, user)
    pending = MfaService().prepare_login(
        db, user=user, current_user=current_user, request_host="app.example.com", risk_context={"known_device": known_device},
    )
    assert pending is not None and pending.status == "verification_required"
    return pending.ticket


def _wrong_code(db, ticket: str) -> None:
    with pytest.raises(HTTPException) as caught:
        MfaService().verify_login_totp(db, ticket=ticket, code="000000")
    assert caught.value.status_code == 401


def _incomplete(db, user) -> list[AuthEvent]:
    db.expire_all()
    return list(db.scalars(
        select(AuthEvent).where(AuthEvent.event_type == "login.mfa.incomplete", AuthEvent.actor_user_id == user.id).order_by(AuthEvent.id)
    ))


def _notices(db, user) -> list[Notification]:
    return list(db.scalars(select(Notification).where(Notification.recipient_id == user.id, Notification.kind == KIND)))


def _expire_all_pending() -> None:
    client = get_redis_sync()
    for member in client.zrange("auth:mfa-pending", 0, -1):
        client.zadd("auth:mfa-pending", {member: 1})


# ── Ereignis je Grund ────────────────────────────────────────────────────


def test_wrong_code_after_correct_password_is_a_neutral_event(db):
    user, _secret = _user(db, "wrong-code@example.com")
    ticket = _ticket(db, user)
    _wrong_code(db, ticket)
    [event] = _incomplete(db, user)
    assert event.outcome == "info"
    assert event.tenant_id == user.tenant_id
    assert event.details == {"reason": "wrong_code", "factor": "totp", "known_device": False}
    # Keine Personendaten im Klartext (wie alle auth_events)
    assert user.email not in str(event.details) and event.subject_hash is None
    # Das bestehende Fehlerereignis bleibt (Sperren, account_attack unverändert)
    db.expire_all()
    assert db.scalar(select(AuthEvent).where(AuthEvent.event_type == "login.mfa.totp", AuthEvent.outcome == "failure",
                                             AuthEvent.actor_user_id == user.id)) is not None


def test_passkey_failure_after_correct_password_is_recorded(db):
    user, _secret = _user(db, "passkey-fail@example.com")
    ticket = _ticket(db, user, known_device=True)
    service = MfaService()
    flow = service._create_flow("login_passkey_assertion", {
        "ticket": ticket, "user_id": user.id, "challenge": "abc", "rp_id": "app.example.com", "origin": "https://app.example.com",
    })
    with pytest.raises(HTTPException):
        service.verify_login_passkey(db, flow_token=flow, credential={"id": "unbekannt", "rawId": "unbekannt"})
    [event] = _incomplete(db, user)
    assert event.details["reason"] == "passkey_failed"
    assert event.details["factor"] == "passkey"
    assert event.details["known_device"] is True


def test_expired_ticket_without_second_factor_is_abandoned_once(db):
    user, _secret = _user(db, "abandon@example.com")
    ticket = _ticket(db, user)
    _wrong_code(db, ticket)
    # Noch nicht abgelaufen: der Job meldet nichts
    assert mfa_incomplete.sweep(db) == {"abandoned": 0}
    _expire_all_pending()
    assert mfa_incomplete.sweep(db) == {"abandoned": 1}
    assert mfa_incomplete.sweep(db) == {"abandoned": 0}
    reasons = [(event.details["reason"], event.details.get("count")) for event in _incomplete(db, user)]
    assert reasons == [("wrong_code", None), ("abandoned", 1)]
    # Das Ticket selbst steht nie in Redis-Merkliste oder Ereignis
    assert ticket not in str(get_redis_sync().zrange("auth:mfa-pending", 0, -1))


def test_completed_second_factor_is_not_abandoned(db):
    from app.core.totp import current_totp_code

    user, secret = _user(db, "complete@example.com")
    ticket = _ticket(db, user)
    MfaService().verify_login_totp(db, ticket=ticket, code=current_totp_code(secret))
    _expire_all_pending()
    assert mfa_incomplete.sweep(db) == {"abandoned": 0}
    assert _incomplete(db, user) == []


# ── Kein Alarm, kein Vorfall, keine Warnfarbe ────────────────────────────


def test_incomplete_events_never_raise_an_alarm_or_incident(db):
    situation.clear_cache()
    incidents_before = db.scalar(text("SELECT count(*) FROM security_incident"))
    before = situation.situation(db, "24h")
    situation.clear_cache()
    user, _secret = _user(db, "noalarm@example.com")
    for _ in range(40):
        events.record(event_type="login.mfa.incomplete", outcome="info", user_id=user.id, tenant_id=user.tenant_id,
                      details={"reason": "wrong_code", "factor": "totp", "known_device": False})
    measured: dict = {}
    assert threats.detect(db, measured) == []
    assert all(measurement.value == 0 for measurement in measured.values())
    after = situation.situation(db, "24h")
    situation.clear_cache()
    # Neutrale Zahl, sonst unverändert: keine Fehlversuche, keine andere Lage-Stufe, kein Vorfall
    assert after["totals"]["mfa_incomplete"] == before["totals"]["mfa_incomplete"] + 40
    assert after["totals"]["failures"] == before["totals"]["failures"]
    assert after["posture"] == before["posture"]
    assert db.scalar(text("SELECT count(*) FROM security_incident")) == incidents_before


# ── Mail: Schwelle, Wochensperre, abgemeldet, Abbruch ───────────────────


def test_mail_only_from_the_third_wrong_code_on_an_unknown_device_once_a_week(db):
    user, _secret = _user(db, "threshold@example.com")
    ticket = _ticket(db, user)
    _wrong_code(db, ticket)
    _wrong_code(db, ticket)
    assert _notices(db, user) == []
    _wrong_code(db, ticket)
    [notice] = _notices(db, user)
    assert notice.payload["count"] == 3
    # Weitere Fehlversuche (auch auf einem neuen Ticket) innerhalb der Woche: keine zweite Mail
    _wrong_code(db, _ticket(db, user))
    _wrong_code(db, ticket)
    assert len(_notices(db, user)) == 1
    # Auch ohne Redis-Eintrag hält der Dedupe-Schlüssel der Kalenderwoche
    get_redis_sync().delete(f"auth:mfa-notice:{user.id}")
    _wrong_code(db, ticket)
    assert len(_notices(db, user)) == 1


def test_known_device_never_gets_a_mail(db):
    user, _secret = _user(db, "known@example.com")
    ticket = _ticket(db, user, known_device=True)
    for _ in range(4):
        _wrong_code(db, ticket)
    assert len(_incomplete(db, user)) == 4
    assert _notices(db, user) == []


def test_abandoning_alone_never_sends_a_mail(db):
    user, _secret = _user(db, "abandon-only@example.com")
    for _ in range(5):
        _ticket(db, user)
    _expire_all_pending()
    assert mfa_incomplete.sweep(db) == {"abandoned": 5}
    assert _notices(db, user) == []


@pytest.fixture
def sent(db):
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.email_link_base_url = "https://app.example.com"
    db.flush()
    mails: list = []
    email_transport.override_transport(lambda config, email: mails.append(email))
    yield mails
    email_transport.override_transport(None)


def _deliver(db) -> None:
    db.execute(update(Notification).where(Notification.status == "pending").values(deliver_after=datetime.now(UTC) - timedelta(hours=1)))
    db.flush()
    dispatch.run(db)


def test_mail_is_calm_links_to_security_and_respects_the_opt_out(db, sent):
    user, _secret = _user(db, "calm@example.com")
    ticket = _ticket(db, user)
    for _ in range(3):
        _wrong_code(db, ticket)
    _deliver(db)
    [mail] = sent
    assert mail.to == "calm@example.com"
    assert "https://app.example.com/profile/security" in mail.text
    assert "https://app.example.com/profile/notifications" in mail.text  # abschaltbar
    lowered = (mail.subject + mail.text).lower()
    for word in ("warnung", "angriff", "verdächtig", "sofort", "gefahr", "alarm"):
        assert word not in lowered

    other, _secret = _user(db, "optout@example.com", "Anderer Verein")
    db.add(NotificationPreference(user_id=other.id, tenant_id=other.tenant_id, category="security_logins", enabled=False))
    db.flush()
    ticket = _ticket(db, other)
    for _ in range(3):
        _wrong_code(db, ticket)
    sent.clear()
    _deliver(db)
    assert sent == []
    [notice] = _notices(db, other)
    assert notice.status == "skipped"


def test_mfa_notice_renders_in_all_languages():
    from app.core.locale_config_generated import SUPPORTED_LOCALES
    from app.notifications.render import render

    for lang in SUPPORTED_LOCALES:
        rendered = render(
            lang=lang, group="account.mfa_notice", recipient_name="Anna", tenant_name="Verein", base_url="https://app.example.com", can_login=True,
            items=[{"kind": KIND, "at": datetime.now(UTC), "device": "Firefox · Linux", "reasons": [], "count": 3, "country": None}],
        )
        assert "email." not in rendered.subject and "email." not in rendered.text and "{" not in rendered.text
        assert "Firefox · Linux" in rendered.text and "3" in rendered.text
        assert "https://app.example.com/profile/security" in rendered.text


# ── Profil: nur eigene Daten, Fremd-Mandant ─────────────────────────────


def test_profile_activity_shows_own_entries_only(db):
    from app.api.routes.users import list_my_security_activity

    anna, _secret = _user(db, "anna-profile@example.com", "Verein A")
    bert, _secret = _user(db, "bert-profile@example.com", "Verein B")
    _wrong_code(db, _ticket(db, anna))
    events.record(event_type="login.success", outcome="success", user_id=anna.id, tenant_id=anna.tenant_id)
    # Ereignisse, die nicht ins Profil gehören (Pseudonyme, Fehlversuche, fremder Mandant)
    events.record(event_type="login.password", outcome="failure", user_id=anna.id, tenant_id=anna.tenant_id)
    events.record(event_type="login.success", outcome="success", user_id=anna.id, tenant_id=bert.tenant_id)

    own = list_my_security_activity(db=db, user=build_current_user(db, anna))
    assert [item["kind"] for item in own] == ["login.success", "login.mfa.incomplete"]
    assert own[1]["reason"] == "wrong_code"
    assert set(own[0]) == {"at", "kind", "reason", "device", "country"}
    assert list_my_security_activity(db=db, user=build_current_user(db, bert)) == []


def test_failure_after_completion_leaves_no_key_without_expiry(db):
    """Security-Review: ein paralleler Fehlversuch nach dem Abschluss legt keinen Redis-Eintrag
    ohne Ablauf an."""
    user, _secret = _user(db, "race@example.com")
    mfa_incomplete.failed(ticket="nie-ausgestellt", user_id=user.id, tenant_id=user.tenant_id, reason="wrong_code", factor="totp",
                          risk_context={"known_device": True})
    assert list(get_redis_sync().scan_iter("auth:mfa-pending:*")) == []
    [event] = _incomplete(db, user)
    assert event.details["reason"] == "wrong_code"
