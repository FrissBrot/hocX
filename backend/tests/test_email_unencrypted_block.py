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


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST.", "127.0.0.1", "127.8.9.10", "::1", "[::1]", "mailpit", "mailrelay", "postfix-relay", "smtp2"])
def test_local_relays(host):
    assert email_transport.is_local_relay(host)


@pytest.mark.parametrize(
    "host",
    [
        "smtp.example.com", "mail.example.org", "mail.intern.example", "10.0.0.5", "192.168.1.20", "fd00::25", "203.0.113.7", "", None,
        # Security-Review N2: Zahlenschreibweisen einer externen IPv4-Adresse (8.8.8.8) ohne Punkt
        "134744072", "0x08080808", "0X08080808", "010002004010", "8", "0", "1-relay", "-relay", "mail_relay", "mail relay",
    ],
)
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

    hosts: list = []

    def __init__(self, host=None, *_args, **_kwargs):
        _Recorder.hosts.append(host)

    def starttls(self, **_kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def login(self, *_args):
        pass

    def send_message(self, message):
        _Recorder.sent.append(message)


def _resolve_to(monkeypatch, *addresses: str) -> list[tuple]:
    calls: list[tuple] = []

    def fake_getaddrinfo(host, port, *args, **kwargs):
        calls.append((host, port))
        if not addresses:
            raise email_transport.socket.gaierror(-2, "Name or service not known")
        return [(None, None, None, "", (address, port)) for address in addresses]

    monkeypatch.setattr(email_transport.socket, "getaddrinfo", fake_getaddrinfo)
    return calls


def test_local_relay_still_sends_without_tls_in_production(monkeypatch):
    _environment(monkeypatch, "production")
    _Recorder.sent, _Recorder.hosts = [], []
    monkeypatch.setattr(email_transport.smtplib, "SMTP", _Recorder)
    calls = _resolve_to(monkeypatch, "172.18.0.7")
    email_transport._smtp_send(_config("mailpit", "none"), _mail())
    assert len(_Recorder.sent) == 1
    assert calls == [("mailpit", 25)]
    assert _Recorder.hosts == ["172.18.0.7"]  # verbunden wird mit der geprüften Adresse, nicht erneut mit dem Namen


@pytest.mark.parametrize("address", ["127.0.0.1", "::1", "10.1.2.3", "192.168.5.5", "172.18.0.7", "169.254.10.10", "fe80::1%eth0", "fd00::25", "::ffff:10.0.0.1"])
def test_local_addresses(address):
    assert email_transport._is_local_address(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "203.0.113.7", "2001:4860:4860::8888", "::ffff:8.8.8.8", "0.0.0.0", "::", "224.0.0.1"])
def test_external_addresses(address):
    assert not email_transport._is_local_address(address)


@pytest.mark.parametrize("addresses", [("8.8.8.8",), ("172.18.0.7", "8.8.8.8"), ("2001:4860:4860::8888", "10.0.0.1")])
def test_service_name_that_resolves_externally_is_blocked_at_send_time(monkeypatch, addresses):
    """Ein Name ohne Punkt, den Such-Suffix oder DNS nach aussen auflösen: jede aufgelöste Adresse
    muss lokal sein - sonst keine Verbindung."""
    _environment(monkeypatch, "production")
    _forbid_smtp(monkeypatch)
    _resolve_to(monkeypatch, *addresses)
    with pytest.raises(email_transport.EmailError) as error:
        email_transport._smtp_send(_config("mailrelay", "none"), _mail())
    assert error.value.reason == "tls"


def test_unresolvable_local_relay_is_a_connection_error(monkeypatch):
    _environment(monkeypatch, "production")
    _forbid_smtp(monkeypatch)
    _resolve_to(monkeypatch)
    with pytest.raises(email_transport.EmailError) as error:
        email_transport._smtp_send(_config("mailrelay", "none"), _mail())
    assert error.value.reason == "connection"


@pytest.mark.parametrize("host", ["134744072", "0x08080808", "mail.example.org"])
def test_numeric_and_external_hosts_never_connect_without_tls_in_production(monkeypatch, host):
    _environment(monkeypatch, "production")
    _forbid_smtp(monkeypatch)
    monkeypatch.setattr(email_transport.socket, "getaddrinfo", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("keine Namensauflösung")))
    assert email_transport.unencrypted_transport_blocked(host, "none")
    with pytest.raises(email_transport.EmailError) as error:
        email_transport._smtp_send(_config(host, "none"), _mail())
    assert error.value.reason == "tls"
    with pytest.raises(ValueError, match="Unverschlüsselter Versand"):
        NotificationSettingsService().update_email(None, _payload(smtp_host=host))  # type: ignore[arg-type]


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_loopback_hosts_send_without_tls_in_production(monkeypatch, host):
    """Ohne Ersatz für getaddrinfo: Loopback löst ohne Netz auf."""
    _environment(monkeypatch, "production")
    _Recorder.sent, _Recorder.hosts = [], []
    monkeypatch.setattr(email_transport.smtplib, "SMTP", _Recorder)
    email_transport._smtp_send(_config(host, "none"), _mail())
    assert len(_Recorder.sent) == 1 and email_transport._is_local_address(_Recorder.hosts[0])


def test_tls_transports_are_not_resolved_or_rewritten(monkeypatch):
    """STARTTLS/SSL: unverändert mit dem Hostnamen verbinden (Zertifikatsprüfung braucht ihn)."""
    _environment(monkeypatch, "production")
    _Recorder.sent, _Recorder.hosts = [], []
    monkeypatch.setattr(email_transport.smtplib, "SMTP", _Recorder)
    monkeypatch.setattr(email_transport.socket, "getaddrinfo", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("keine Namensauflösung")))
    email_transport._smtp_send(_config("smtp.example.com", "starttls"), _mail())
    assert _Recorder.hosts == ["smtp.example.com"]


def test_remote_host_without_tls_still_sends_outside_production(monkeypatch):
    _environment(monkeypatch, "development")
    _Recorder.sent, _Recorder.hosts = [], []
    monkeypatch.setattr(email_transport.smtplib, "SMTP", _Recorder)
    email_transport._smtp_send(_config("smtp.example.com", "none"), _mail())
    assert len(_Recorder.sent) == 1 and _Recorder.hosts == ["smtp.example.com"]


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
