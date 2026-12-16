"""Erkennung nach der Anmeldung und Alarmkanal (hocX 1.9.1, Security-Audit D-01, D-02, D-05)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.auth_security import access_watch, incidents, threats
from app.core.auth_pseudonym import subject_hash
from app.core.config import settings
from app.core.db import get_db
from app.core.security import create_session_token, session_cookie_name
from app.models import AuthEvent, PlatformNotificationSettings, SystemHealthEvent
from app.services import system_alert_service, system_health_service
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import make_app_user, make_tenant

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _events(db, event_type: str) -> list[AuthEvent]:
    db.expire_all()
    return list(db.scalars(select(AuthEvent).where(AuthEvent.event_type == event_type).order_by(AuthEvent.id)))


def _insert(db, event_type: str, *, subject: str | None, count: int = 1, outcome: str = "failure", reasons: list[str] | None = None) -> None:
    for _ in range(count):
        db.execute(
            text(
                "INSERT INTO auth_event (event_type, outcome, actor_kind, subject_hash, risk_reasons) "
                "VALUES (:t, :o, 'user', :s, CAST(:r AS text[]))"
            ),
            {"t": event_type, "o": outcome, "s": subject, "r": reasons or []},
        )
    db.flush()


def _rules(db) -> dict[str, list[threats.Threat]]:
    found: dict[str, list[threats.Threat]] = {}
    for threat in threats.detect(db):
        found.setdefault(threat.rule, []).append(threat)
    return found


# ── D-05: Step-up-Fehlversuche ───────────────────────────────────────────────────────────


def test_repeated_step_up_failures_raise_one_problem_per_account(db):
    subject = subject_hash("stepup-opfer@example.com")
    _insert(db, "stepup.failure", subject=subject, count=settings.auth_alert_stepup_failures)
    _insert(db, "stepup.failure", subject=subject_hash("tippfehler@example.com"), count=1)
    found = _rules(db).get("stepup_failures", [])
    assert [threat.subject for threat in found] == [subject[:12]]
    assert found[0].key == f"auth:stepup_failures:{subject[:12]}"
    assert "stepup-opfer" not in found[0].message


def test_single_step_up_typo_raises_nothing(db):
    _insert(db, "stepup.failure", subject=subject_hash("einmal@example.com"), count=1)
    assert "stepup_failures" not in _rules(db)


def test_step_up_failure_event_carries_the_account_pseudonym(db):
    from fastapi import HTTPException

    from app.services.step_up_service import StepUpService
    from tests.factories import make_current_user

    tenant = make_tenant(db)
    user = make_app_user(db, email="stepup-event@example.com", tenant_id=tenant.id, role_code="writer")
    actor = make_current_user(tenant.id, role="writer", user_id=user.id)
    actor.email = user.email
    with pytest.raises(HTTPException):
        StepUpService()._verify_password(db, actor, "falsch")
    rows = _events(db, "stepup.failure")
    assert rows and rows[-1].subject_hash == subject_hash(user.email)


# ── D-01: abgelehnte Zugriffe je Konto ───────────────────────────────────────────────────


def test_denied_burst_writes_exactly_one_event_per_window(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_alert_authz_denials", 5)
    actor = access_watch.Actor(user_id=987654, tenant_id=1, email="sonde@example.com")
    for _ in range(12):
        access_watch.note_denied(actor, 404)
    rows = _events(db, "access.denied_burst")
    assert len(rows) == 1
    event = rows[0]
    assert event.subject_hash == subject_hash("sonde@example.com")
    assert event.details == {"count": 5, "minutes": 10}
    assert event.endpoint is None
    found = _rules(db).get("authz_probe", [])
    assert [threat.subject for threat in found] == [event.subject_hash[:12]]
    assert incidents.group_key_for("authz_probe", found[0].subject, found[0].key) == f"account:{found[0].subject}"


def test_normal_use_with_few_404_raises_nothing(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_alert_authz_denials", 5)
    actor = access_watch.Actor(user_id=987655, tenant_id=1, email="normal@example.com")
    for _ in range(4):
        access_watch.note_denied(actor, 404)
    assert _events(db, "access.denied_burst") == []
    assert "authz_probe" not in _rules(db)


def test_enumeration_of_distinct_ids_writes_one_event_and_warns(db, monkeypatch):
    """D-01 (1.17): viele *verschiedene* erfolglos angefragte Ziele eines Kontos ergeben genau ein
    Ereignis access.enumeration und die Regel enumeration - der Pfad landet nie im Ereignis."""
    monkeypatch.setattr(settings, "auth_alert_authz_denials", 1000)  # denied_burst isolieren
    monkeypatch.setattr(settings, "auth_alert_enum_distinct", 4)
    actor = access_watch.Actor(user_id=1122334, tenant_id=1, email="enum@example.com")
    for i in range(9):
        access_watch.note_denied(actor, 404, endpoint=f"/api/participants/{uuid.uuid4()}-{i}")
    rows = _events(db, "access.enumeration")
    assert len(rows) == 1
    event = rows[0]
    assert event.subject_hash == subject_hash("enum@example.com")
    assert event.details == {"distinct": 4, "minutes": 10}
    assert event.endpoint is None
    found = _rules(db).get("enumeration", [])
    assert [threat.subject for threat in found] == [event.subject_hash[:12]]
    assert "enum@example.com" not in found[0].message
    assert incidents.group_key_for("enumeration", found[0].subject, found[0].key) == f"account:{found[0].subject}"


def test_repeated_denials_on_the_same_target_are_not_enumeration(db, monkeypatch):
    """Viele Ablehnungen auf dieselbe Stelle sind kein Durchprobieren - kein enumeration-Ereignis."""
    monkeypatch.setattr(settings, "auth_alert_authz_denials", 1000)
    monkeypatch.setattr(settings, "auth_alert_enum_distinct", 4)
    actor = access_watch.Actor(user_id=1122335, tenant_id=1, email="treu@example.com")
    for _ in range(12):
        access_watch.note_denied(actor, 403, endpoint="/api/participants/fixed")
    assert _events(db, "access.enumeration") == []
    assert "enumeration" not in _rules(db)


def test_step_up_prompt_does_not_count_as_denial():
    assert access_watch.counts_as_denied(403, {"code": "permission_required"})
    assert access_watch.counts_as_denied(404, "Not found")
    assert not access_watch.counts_as_denied(403, {"code": "step_up_required"})
    assert not access_watch.counts_as_denied(401, "Authentication required")
    assert not access_watch.counts_as_denied(400, {"code": "x"})
    assert not access_watch.counts_as_denied(403, {"code": "feature_not_booked"})


def test_http_404_of_signed_in_account_is_counted_without_path(db, monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "auth_alert_authz_denials", 3)
    tenant = make_tenant(db)
    user = make_app_user(db, email="http-sonde@example.com", tenant_id=tenant.id, role_code="writer")
    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)
        client.cookies.set(session_cookie_name(), create_session_token(user.id))
        for _ in range(4):
            assert client.get(f"/api/participants/{uuid.uuid4()}").status_code == 404
        # ohne Anmeldung zählt nichts (kein Konto)
        anonymous = TestClient(app)
        for _ in range(4):
            anonymous.get(f"/api/participants/{uuid.uuid4()}")
    finally:
        app.dependency_overrides.pop(get_db, None)
    rows = _events(db, "access.denied_burst")
    assert len(rows) == 1
    assert rows[0].actor_user_id == user.id and rows[0].tenant_id == tenant.id
    assert rows[0].details == {"count": 3, "minutes": 10}
    assert rows[0].endpoint is None  # kein Pfad mit fremden IDs


# ── D-01: RLS-/Rechtefehler 42501 ────────────────────────────────────────────────────────


class _PgError(Exception):
    sqlstate = "42501"


def test_privilege_error_is_a_critical_problem(db, monkeypatch):
    monkeypatch.setattr(access_watch, "_rls_last", 0.0)
    wrapped = RuntimeError("new row violates row-level security policy")
    wrapped.__cause__ = _PgError("insufficient privilege")
    assert "42501" in access_watch.sqlstates_of(wrapped)
    assert access_watch.note_privilege_error(wrapped, tenant_id=None, user_id=None)
    found = _rules(db).get("rls_violation", [])
    assert len(found) == 1 and found[0].severity == "critical" and found[0].key == "auth:rls_violation"


def test_record_system_error_reports_a_real_rls_violation(db, monkeypatch):
    """Echter Postgres-Fehler 42501: Schreiben als Rolle ohne Recht."""
    from sqlalchemy.exc import DBAPIError

    from app.core.error_log import record_system_error

    monkeypatch.setattr(access_watch, "_rls_last", 0.0)
    db.execute(text("SAVEPOINT rls_probe"))
    try:
        db.execute(text("SET LOCAL ROLE hocx_app"))
    except DBAPIError:
        db.execute(text("ROLLBACK TO SAVEPOINT rls_probe"))
        pytest.skip("Testverbindung darf die Rolle hocx_app nicht annehmen")
    try:
        db.execute(text("SELECT 1 FROM pg_authid LIMIT 1"))
    except DBAPIError as exc:
        db.execute(text("ROLLBACK TO SAVEPOINT rls_probe"))
        assert "42501" in access_watch.sqlstates_of(exc)
        record_system_error(db, exc=exc)
    else:  # pragma: no cover - Rolle mit zu vielen Rechten
        db.execute(text("ROLLBACK TO SAVEPOINT rls_probe"))
        pytest.skip("hocx_app darf pg_authid lesen - kein echter 42501 möglich")
    assert len(_events(db, "access.rls_violation")) == 1


def test_other_database_errors_are_not_security_events():
    class _Unique(Exception):
        sqlstate = "23505"

    assert not access_watch.note_privilege_error(_Unique("dup"))


# ── privilegiertes Konto: neues Gerät + neues Land ───────────────────────────────────────


def test_privileged_login_from_new_country_and_device_warns(db):
    subject = subject_hash("praesidentin@example.com")
    _insert(db, "login.success", subject=subject, outcome="success", reasons=["new_device", "new_country", "privileged_account"])
    # nur neues Land (Reise mit eigenem Gerät) oder nicht privilegiert: nichts
    _insert(db, "login.success", subject=subject_hash("reise@example.com"), outcome="success", reasons=["new_country", "privileged_account"])
    _insert(db, "login.success", subject=subject_hash("mitglied@example.com"), outcome="success", reasons=["new_device", "new_country"])
    found = _rules(db).get("privileged_new_country", [])
    assert [threat.subject for threat in found] == [subject[:12]]


def test_new_rules_have_measurements_and_settings(db):
    measured = threats.measurements(db)
    for rule in ("stepup_failures", "authz_probe", "enumeration", "rls_violation", "privileged_new_country"):
        assert rule in measured and rule in threats.RULE_SETTINGS


def test_forgetting_an_account_anonymises_post_login_incidents(db):
    subject = subject_hash("vergessen@example.com")[:12]
    db.execute(
        text(
            "INSERT INTO security_incident (rule_key, group_key, rule, rules, subject, severity, first_seen_at, last_triggered_at, updated_at) "
            "VALUES (:k, :g, 'authz_probe', ARRAY['authz_probe'], :s, 'warning', now(), now(), now())"
        ),
        {"k": f"auth:authz_probe:{subject}", "g": f"account:{subject}", "s": subject},
    )
    assert incidents.forget_accounts(db, [subject]) == 1
    row = db.execute(text("SELECT subject, rule_key FROM security_incident WHERE rule = 'authz_probe' AND rule_key LIKE 'auth:authz_probe:erased-%'")).one()
    assert row.subject is None


# ── D-02: Alarmkanal ─────────────────────────────────────────────────────────────────────


def _channel(db, **values) -> PlatformNotificationSettings:
    row = NotificationSettingsService().get_row(db)
    defaults = {"ntfy_enabled": True, "ntfy_server_url": "https://ntfy.example.com", "ntfy_topic": "hocx", "last_send_error": None,
                "last_sent_at": NOW - timedelta(hours=1), "status_token_hash": None, "status_polled_at": None}
    for name, value in {**defaults, **values}.items():
        setattr(row, name, value)
    db.flush()
    return row


def test_production_without_ntfy_warns(db, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    _channel(db, ntfy_enabled=False)
    check = system_health_service._check_alert_channel(db, NOW)
    assert (check.status, check.params["state"]) == ("warning", "disabled")
    monkeypatch.setattr(settings, "environment", "development")
    assert system_health_service._check_alert_channel(db, NOW).status == "ok"


def test_undelivered_events_are_critical_and_status_endpoint_answers_503(db, monkeypatch):
    _channel(db, last_send_error="Verbindung abgelehnt")
    db.add(SystemHealthEvent(kind="problem", subject="check:redis", reason="critical", severity="critical", title="t", message="m",
                             created_at=NOW - timedelta(minutes=45), notified_at=None))
    db.flush()
    check = system_health_service._check_alert_channel(db, NOW)
    assert (check.status, check.params["state"], check.params["undelivered"]) == ("critical", "undelivered", 1)
    assert check.params["oldestMinutes"] == 45
    problems = system_alert_service.derive_problems(
        system_health_service.SystemHealthSnapshot(
            collected_at=NOW, docker_configured=False, docker_available=False, docker_error=None, compose_project=None,
            containers=[], checks=[check],
        ),
        system_alert_service.AdminJobStatusService().get_overview(db, now=NOW), now=NOW,
    )
    problem = next(problem for problem in problems if problem.key == "check:alert_channel")
    assert problem.severity == "critical" and "nicht zugestellt" in problem.message


def test_failed_send_warns_and_success_resolves(db):
    _channel(db, last_send_error="timeout")
    assert system_health_service._check_alert_channel(db, NOW).status == "warning"
    _channel(db, last_send_error=None)
    assert system_health_service._check_alert_channel(db, NOW).status == "ok"


def test_status_token_that_is_no_longer_polled_warns(db, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    _channel(db, status_token_hash="x" * 64, status_polled_at=None)
    assert system_health_service._check_alert_channel(db, NOW).params["monitor"] == "none"
    _channel(db, status_token_hash="x" * 64, status_polled_at=NOW - timedelta(minutes=5))
    assert system_health_service._check_alert_channel(db, NOW).status == "ok"
    _channel(db, status_token_hash="x" * 64, status_polled_at=NOW - timedelta(minutes=settings.alert_status_poll_max_minutes + 5))
    check = system_health_service._check_alert_channel(db, NOW)
    assert (check.status, check.params["monitor"]) == ("warning", "stale")


def test_status_poll_is_recorded_at_most_once_a_minute(db):
    service = NotificationSettingsService()
    _channel(db)
    service.note_status_poll(db, now=NOW)
    service.note_status_poll(db, now=NOW + timedelta(seconds=30))
    assert service.get_row(db).status_polled_at == NOW
    service.note_status_poll(db, now=NOW + timedelta(seconds=90))
    assert service.get_row(db).status_polled_at == NOW + timedelta(seconds=90)


def test_heartbeat_after_a_quiet_week(db, monkeypatch):
    sent: list = []
    monkeypatch.setattr(system_alert_service.ntfy_client, "send", lambda **kwargs: sent.append(kwargs["message"]))
    row = _channel(db, last_sent_at=NOW - timedelta(days=settings.alert_heartbeat_days, minutes=1), last_send_error_at=None)
    system_alert_service._maybe_send_heartbeat(db, NotificationSettingsService(), row, now=NOW)
    assert len(sent) == 1 and sent[0].priority == 2 and "Lebenszeichen" in sent[0].title
    # frisch gesendet: kein weiteres Lebenszeichen
    system_alert_service._maybe_send_heartbeat(db, NotificationSettingsService(), NotificationSettingsService().get_row(db), now=datetime.now(UTC))
    assert len(sent) == 1


def test_no_heartbeat_for_a_channel_that_never_delivered(db, monkeypatch):
    sent: list = []
    monkeypatch.setattr(system_alert_service.ntfy_client, "send", lambda **kwargs: sent.append(kwargs["message"]))
    row = _channel(db, last_sent_at=None)
    system_alert_service._maybe_send_heartbeat(db, NotificationSettingsService(), row, now=NOW)
    assert sent == []
