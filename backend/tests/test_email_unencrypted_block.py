"""Datenschutz-Audit 2026-11-28, INV-04/LEG-009: in Produktion kein Mailversand ohne
Transportverschlüsselung - ausser an ein lokales Relay (Loopback, Docker-Dienstname). Gesperrt wird
beim Speichern der Einstellung und, für eine bereits gespeicherte, beim Versand selbst."""
from __future__ import annotations

import pytest

from app.notifications import email_transport
from app.schemas.admin import EmailSettingsWrite
from app.services.notification_settings_service import NotificationSettingsService


def _environment(monkeypatch, value: str) -> None:
    monkeypatch.setattr(email_transport.settings, "environment", value)


def _config(host: str, security: str) -> email_transport.EmailConfig:
    return email_transport.EmailConfig(host, 25, security, "user", "geheim", "noreply@example.com", "hocX", None)


def _mail() -> email_transport.OutgoingEmail:
    return email_transport.OutgoingEmail(to="a@example.com", subject="s", text="t", html="h")


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST.", "127.0.0.1", "127.8.9.10", "::1", "[::1]", "mailpit", "postfix-relay"])
def test_local_relays(host):
    assert email_transport.is_local_relay(host)


@pytest.mark.parametrize("host", ["smtp.example.com", "mail.intern.example", "10.0.0.5", "192.168.1.20", "fd00::25", "203.0.113.7", "", None])
def test_everything_else_is_not_a_local_relay(host):
    assert not email_transport.is_local_relay(host)


@pytest.mark.parametrize("environment", ["production", "prod", "PRODUCTION"])
def test_production_blocks_unencrypted_transport_to_remote_hosts(monkeypatch, environment):
    _environment(monkeypatch, environment)
    assert email_transport.unencrypted_transport_blocked("smtp.example.com", "none")
    assert not email_transport.unencrypted_transport_blocked("smtp.example.com", "starttls")
    assert not email_transport.unencrypted_transport_blocked("smtp.example.com", "ssl")
    assert not email_transport.unencrypted_transport_blocked("mailpit", "none")


@pytest.mark.parametrize("environment", ["development", "test", "dev", "local"])
def test_dev_e2e_and_test_stacks_are_untouched(monkeypatch, environment):
    """Mailpit o. ä. ohne TLS im Dev-/E2E-/Test-Stack: keine Sperre ausserhalb der Produktion."""
    _environment(monkeypatch, environment)
    assert not email_transport.unencrypted_transport_blocked("smtp.example.com", "none")


def _forbid_smtp(monkeypatch) -> None:
    def refuse(*_args, **_kwargs):
        raise AssertionError("es darf keine SMTP-Verbindung geöffnet werden")

    monkeypatch.setattr(email_transport.smtplib, "SMTP", refuse)
    monkeypatch.setattr(email_transport.smtplib, "SMTP_SSL", refuse)


def test_stored_setting_is_not_used_for_sending_or_probing_in_production(monkeypatch):
    """Fail closed auch für eine vor dem Update gespeicherte Einstellung: keine Verbindung, keine
    Anmeldung im Klartext; Fehlerklasse «tls» (Dienststörung im Systemstatus, nicht nachrichtenbezogen)."""
    _environment(monkeypatch, "production")
    _forbid_smtp(monkeypatch)
    config = _config("smtp.example.com", "none")
    for call in (lambda: email_transport._smtp_send(config, _mail()), lambda: email_transport._smtp_probe(config)):
        with pytest.raises(email_transport.EmailError) as error:
            call()
        assert error.value.reason == "tls"
        assert error.value.reason not in email_transport.MESSAGE_REASONS
        assert "geheim" not in str(error.value) and "example.com" not in str(error.value)


class _Recorder:
    sent: list = []

    def __init__(self, *_args, **_kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def login(self, *_args):
        pass

    def send_message(self, message):
        _Recorder.sent.append(message)


def test_local_relay_still_sends_without_tls_in_production(monkeypatch):
    _environment(monkeypatch, "production")
    _Recorder.sent = []
    monkeypatch.setattr(email_transport.smtplib, "SMTP", _Recorder)
    email_transport._smtp_send(_config("mailpit", "none"), _mail())
    assert len(_Recorder.sent) == 1


def test_remote_host_without_tls_still_sends_outside_production(monkeypatch):
    _environment(monkeypatch, "development")
    _Recorder.sent = []
    monkeypatch.setattr(email_transport.smtplib, "SMTP", _Recorder)
    email_transport._smtp_send(_config("smtp.example.com", "none"), _mail())
    assert len(_Recorder.sent) == 1


def _payload(**overrides) -> EmailSettingsWrite:
    values = dict(email_enabled=True, smtp_host="smtp.example.com", smtp_port=25, smtp_security="none",
                  email_from_address="noreply@example.com", email_from_name="hocX")
    values.update(overrides)
    return EmailSettingsWrite(**values)


@pytest.mark.parametrize("enabled", [True, False])
def test_settings_reject_unencrypted_remote_host_in_production(monkeypatch, enabled):
    """Abgelehnt, bevor etwas gespeichert wird (die Route antwortet mit 400) - auch bei
    ausgeschaltetem Versand, weil die Test-Mail die gespeicherte Einstellung nutzt."""
    _environment(monkeypatch, "production")
    with pytest.raises(ValueError, match="Unverschlüsselter Versand"):
        NotificationSettingsService().update_email(None, _payload(email_enabled=enabled))  # type: ignore[arg-type]


def test_settings_accept_tls_and_local_relay_in_production(db, monkeypatch):
    _environment(monkeypatch, "production")
    service = NotificationSettingsService()
    assert service.update_email(db, _payload(smtp_security="starttls", smtp_port=587)).smtp_security == "starttls"
    assert service.update_email(db, _payload(smtp_host="mailpit")).smtp_security == "none"


def test_settings_accept_unencrypted_remote_host_outside_production(db, monkeypatch):
    _environment(monkeypatch, "development")
    assert NotificationSettingsService().update_email(db, _payload()).smtp_security == "none"
