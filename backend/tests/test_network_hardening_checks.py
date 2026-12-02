"""Netzplan 1.9.1 (Security-Audit 2026-11-28, M2/M16/E-06): Prüfungen parser_network und
traefik_files in /admin/system sowie die enge Proxy-Erkennung (TRUSTED_PROXY_HOSTS)."""

from __future__ import annotations

import ipaddress
import socket

from sqlalchemy import text

from app.core import client_ip
from app.core.config import settings
from app.services import system_alert_service, system_health_service


def _set_active_provider(db, provider: str) -> None:
    db.execute(
        text("UPDATE storage_profile SET provider = :provider WHERE id = (SELECT active_profile_id FROM storage_state WHERE id = 1)"),
        {"provider": provider},
    )


def test_parser_network_warns_when_external_s3_has_no_route(db, monkeypatch):
    monkeypatch.setattr(settings, "parser_network_internal", True)
    _set_active_provider(db, "garage_local")
    check = system_health_service._check_parser_network(db)
    assert (check.status, check.params["state"]) == ("ok", "isolated")

    _set_active_provider(db, "hetzner")
    check = system_health_service._check_parser_network(db)
    assert (check.status, check.params["state"]) == ("warning", "blocked")
    assert "PARSER_NETWORK_INTERNAL=false" in system_alert_service._check_message(check)

    monkeypatch.setattr(settings, "parser_network_internal", False)
    assert system_health_service._check_parser_network(db).params["state"] == "open"
    _set_active_provider(db, "garage_local")
    check = system_health_service._check_parser_network(db)
    assert (check.status, check.params["state"]) == ("ok", "open_unneeded")


def test_traefik_files_flags_unknown_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "traefik_dynamic_config_dir", str(tmp_path / "missing"))
    assert system_health_service._check_traefik_files().params["state"] == "not_configured"

    monkeypatch.setattr(settings, "traefik_dynamic_config_dir", str(tmp_path))
    monkeypatch.setattr(settings, "traefik_host_dynamic_files", "test-ziti-tls.yml")
    for name in ("security.yml", "maintenance.yml", "admin-isolation.yml", "tenant-domains.yml", "admin-gate.yml", "test-ziti-tls.yml"):
        (tmp_path / name).write_text("{}")
    # Zwischendatei des Backends beim atomaren Ersetzen (traefik_config_service) ist keine Konfiguration
    (tmp_path / "tenant-domains.yml.12.abcd.tmp").write_text("{}")
    assert system_health_service._check_traefik_files().status == "ok"

    (tmp_path / "evil.yml").write_text("http: {}")
    (tmp_path / "sub").mkdir()
    check = system_health_service._check_traefik_files()
    assert check.status == "critical"
    assert check.params["unexpected"] == 2 and check.params["names"] == "evil.yml, sub"
    assert "evil.yml" in system_alert_service._check_message(check)


def test_new_network_checks_have_german_alert_titles():
    for key in ("parser_network", "traefik_files", "traefik_routing"):
        assert key in system_alert_service._CHECK_TITLES_DE
        assert key in system_alert_service._CHECK_PROBLEM_TITLES_DE


class _Conn:
    def __init__(self, peer: str, forwarded: str | None):
        self.client = type("Client", (), {"host": peer})()
        self.headers = {"x-forwarded-for": forwarded} if forwarded else {}


def _resolver(mapping: dict[str, list[str]]):
    def fake(name, *_args, **_kwargs):
        if name not in mapping:
            raise socket.gaierror(socket.EAI_NONAME, "unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)) for address in mapping[name]]

    return fake


def test_trusted_proxy_hosts_trust_only_traefik(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_hosts", "traefik")
    monkeypatch.setattr(client_ip, "_hosts_cache", {})
    monkeypatch.setattr(client_ip.socket, "getaddrinfo", _resolver({"traefik": ["172.20.0.2"]}))
    # Über Traefik: X-Forwarded-For zählt
    assert client_ip.client_ip(_Conn("172.20.0.2", "203.0.113.7")) == "203.0.113.7"
    # Anderer Container im selben Netz (z. B. docs, Frontend) mit gefälschtem Header: eigene Adresse
    assert client_ip.client_ip(_Conn("172.20.0.9", "203.0.113.7")) == "172.20.0.9"


def test_trusted_proxy_hosts_keep_last_known_addresses_on_dns_failure(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_hosts", "traefik")
    monkeypatch.setattr(client_ip, "_hosts_cache", {})
    monkeypatch.setattr(client_ip.socket, "getaddrinfo", _resolver({"traefik": ["172.20.0.2"]}))
    assert client_ip._is_trusted("172.20.0.2")
    # Abgelaufen und Auflösung scheitert: letzter bekannter Stand bleibt
    monkeypatch.setattr(client_ip, "HOSTS_TTL_SECONDS", 0.0)
    monkeypatch.setattr(client_ip.socket, "getaddrinfo", _resolver({}))
    assert client_ip._is_trusted("172.20.0.2")
    # Nie aufgelöst: niemand gilt als Proxy (Peer-Adresse statt Header)
    monkeypatch.setattr(client_ip, "_hosts_cache", {})
    assert not client_ip._is_trusted("172.20.0.2")


def test_without_trusted_proxy_hosts_private_ranges_stay_trusted(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_hosts", "")
    assert client_ip._is_trusted("172.20.0.9")
    assert not client_ip._is_trusted(str(ipaddress.ip_address("203.0.113.7")))


def test_traefik_routing_is_critical_when_file_is_foreign_or_write_failed(tmp_path, monkeypatch):
    """1.10.2: tenant-domains.yml eines fremden Besitzers (z. B. Dev-Compose) oder ein gescheitertes
    Schreiben = Routing-Datei veraltet, kritisch bis behoben."""
    import os

    from app.services import traefik_config_service

    monkeypatch.setattr(settings, "traefik_dynamic_config_dir", str(tmp_path / "missing"))
    assert system_health_service._check_traefik_routing().params["state"] == "not_configured"

    monkeypatch.setattr(settings, "traefik_dynamic_config_dir", str(tmp_path))
    monkeypatch.setattr(traefik_config_service, "_last_write_error", None)
    (tmp_path / "tenant-domains.yml").write_text("{}")
    assert system_health_service._check_traefik_routing().status == "ok"

    monkeypatch.setattr(traefik_config_service.os, "geteuid", lambda: os.getuid() + 1)
    check = system_health_service._check_traefik_routing()
    assert (check.status, check.params["state"], check.params["owner"]) == ("critical", "foreign_owner", str(os.getuid()))
    assert "deploy.sh" in system_alert_service._check_message(check)
    monkeypatch.undo()

    monkeypatch.setattr(settings, "traefik_dynamic_config_dir", str(tmp_path))
    monkeypatch.setattr(traefik_config_service, "_last_write_error", "PermissionError: x")
    assert system_health_service._check_traefik_routing().params["state"] == "write_failed"
    # Gelingt das Schreiben wieder, ist der Status ok
    traefik_config_service._set_write_ok()
    assert system_health_service._check_traefik_routing().status == "ok"
