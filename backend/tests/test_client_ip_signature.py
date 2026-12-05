"""Signierte Client-Adresse aus dem SSR (1.13, RUNBOOK §38, Security-Review M1; app/core/client_ip.py).

Der Next.js-Server reicht bei serverseitigen Aufrufen die X-Forwarded-For-Kette seines Requests
HMAC-signiert weiter. Gilt nur mit Secret, vom signierenden Frontend, frisch und für genau diese
Methode und diesen Pfad - sonst bleibt alles wie bisher. Umgehungsversuche: Browser mit kopierter
Signatur, anderer Container, falsches Secret, abgelaufen, anderer Pfad/Methode, manipulierte Kette."""
from __future__ import annotations

import logging
import socket
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection, Request

from app.core import client_ip
from app.core.audit_context import AuditContextMiddleware, current_client_ip

# Offensichtlicher Dummy (kein Secret; gitleaks): 40 × «x», gemeinsamer Testvektor mit dem Frontend
SECRET = "x" * 40
CLIENT = "203.0.113.7"
ADDRESSES = {"traefik": "172.20.0.2", "frontend": "172.20.0.4", "admin-frontend": "172.20.0.3", "docs": "172.20.0.9"}


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(client_ip.settings, "client_ip_signing_secret", SECRET)
    monkeypatch.setattr(client_ip.settings, "client_ip_signer_hosts", "")
    monkeypatch.setattr(client_ip.settings, "trusted_proxy_hosts", "")
    monkeypatch.setattr(client_ip, "_last_warning", {})


@pytest.fixture
def release_network(monkeypatch):
    """Wie im Release-Stack: TRUSTED_PROXY_HOSTS=traefik, CLIENT_IP_SIGNER_HOSTS=frontend."""

    def fake_getaddrinfo(name, *_args, **_kwargs):
        if name not in ADDRESSES:
            raise socket.gaierror(socket.EAI_NONAME, "unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ADDRESSES[name], 0))]

    monkeypatch.setattr(client_ip, "_hosts_cache", {})
    monkeypatch.setattr(client_ip, "_strict_cache", {})
    monkeypatch.setattr(client_ip.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(client_ip.settings, "trusted_proxy_hosts", "traefik")
    monkeypatch.setattr(client_ip.settings, "client_ip_signer_hosts", "frontend")


def _request(peer: str, *, path: str = "/api/auth/session", method: str = "GET", headers: dict[str, str] | None = None,
             scope_type: str = "http") -> HTTPConnection:
    scope = {
        "type": scope_type, "method": method, "path": path, "raw_path": path.encode(), "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": (peer, 40000), "server": ("backend", 8000), "scheme": "http",
    }
    return Request(scope) if scope_type == "http" else HTTPConnection(scope)


def _signed(chain: str = CLIENT, *, path: str = "/api/auth/session", method: str = "GET", ts: int | None = None,
            secret: str = SECRET) -> dict[str, str]:
    stamp = int(time.time()) if ts is None else ts
    return {"X-Hocx-Client-IP": chain, "X-Hocx-Client-IP-Sig": client_ip.sign_client_ip(secret, stamp, method, path, chain)}


def test_shared_vector_matches_frontend():
    """Gleicher Testvektor wie frontend/lib/api/client-ip-signature.test.ts."""
    assert client_ip.sign_client_ip(SECRET, 1765000000, "get", "/api/auth/session", "203.0.113.7,10.0.0.2") == (
        "v1:1765000000:a6964eef657b7a5314954edaf3c6102a4c46011823f4e5af402bcffb3f9638e2"
    )


def test_valid_signature_from_private_peer_in_development():
    assert client_ip.client_ip(_request("172.18.0.5", headers=_signed())) == CLIENT


def test_without_signature_unchanged():
    assert client_ip.client_ip(_request("172.18.0.5")) == "172.18.0.5"
    assert client_ip.client_ip(_request("172.18.0.5", headers={"X-Forwarded-For": CLIENT})) == CLIENT


def test_wrong_secret_is_ignored():
    headers = _signed(secret=SECRET + "-falsch")
    assert client_ip.client_ip(_request("172.18.0.5", headers=headers)) == "172.18.0.5"


@pytest.mark.parametrize("secret", ["", "zu-kurz"])
def test_missing_or_short_secret_disables(monkeypatch, secret):
    monkeypatch.setattr(client_ip.settings, "client_ip_signing_secret", secret)
    # Auch eine mit genau diesem (kurzen) Secret korrekt signierte Anfrage zählt nicht
    headers = _signed(secret=secret)
    assert client_ip.client_ip(_request("172.18.0.5", headers=headers)) == "172.18.0.5"


@pytest.mark.parametrize("offset", [-(client_ip.SIGNATURE_MAX_AGE_SECONDS + 1), client_ip.SIGNATURE_MAX_AGE_SECONDS + 1])
def test_expired_or_future_signature_is_ignored(offset):
    headers = _signed(ts=int(time.time()) + offset)
    assert client_ip.client_ip(_request("172.18.0.5", headers=headers)) == "172.18.0.5"


def test_signature_within_window_is_accepted():
    headers = _signed(ts=int(time.time()) - client_ip.SIGNATURE_MAX_AGE_SECONDS + 5)
    assert client_ip.client_ip(_request("172.18.0.5", headers=headers)) == CLIENT


@pytest.mark.parametrize(("path", "method"), [("/api/admin/tenants", "GET"), ("/api/auth/session", "POST"), ("/api/auth/session/", "GET")])
def test_replay_on_other_path_or_method_is_ignored(path, method):
    headers = _signed(path="/api/auth/session", method="GET")
    assert client_ip.client_ip(_request("172.18.0.5", path=path, method=method, headers=headers)) == "172.18.0.5"


def test_tampered_chain_is_ignored():
    headers = _signed()
    headers["X-Hocx-Client-IP"] = "198.51.100.1"
    assert client_ip.client_ip(_request("172.18.0.5", headers=headers)) == "172.18.0.5"


@pytest.mark.parametrize("chain", ["nicht-eine-adresse", "203.0.113.7,", ",".join(["10.0.0.1"] * 17)])
def test_invalid_chain_is_ignored_even_if_signed(chain):
    assert client_ip.client_ip(_request("172.18.0.5", headers=_signed(chain))) == "172.18.0.5"


@pytest.mark.parametrize("signature", ["v2:1:" + "0" * 64, "v1:abc:" + "0" * 64, "v1:1", "v1:1:kurz", ""])
def test_malformed_signature_is_ignored(signature):
    headers = {"X-Hocx-Client-IP": CLIENT, "X-Hocx-Client-IP-Sig": signature}
    assert client_ip.client_ip(_request("172.18.0.5", headers=headers)) == "172.18.0.5"


def test_websocket_scope_ignores_signature():
    assert client_ip.client_ip(_request("172.18.0.5", headers=_signed(), scope_type="websocket")) == "172.18.0.5"


def test_chain_walks_like_x_forwarded_for(release_network):
    """Kette wie von Traefik: von rechts der erste Eintrag, der kein Proxy ist."""
    chain = f"198.51.100.20,{CLIENT},{ADDRESSES['traefik']}"
    assert client_ip.client_ip(_request(ADDRESSES["frontend"], headers=_signed(chain))) == CLIENT


def test_release_frontend_is_accepted(release_network):
    assert client_ip.client_ip(_request(ADDRESSES["frontend"], headers=_signed())) == CLIENT
    # Ohne Signatur bleibt das Frontend die Quelle (kein Proxy für X-Forwarded-For)
    plain = _request(ADDRESSES["frontend"], headers={"X-Forwarded-For": CLIENT})
    assert client_ip.client_ip(plain) == ADDRESSES["frontend"]


@pytest.mark.parametrize("peer", [ADDRESSES["admin-frontend"], ADDRESSES["docs"], "172.20.0.77", "198.51.100.9"])
def test_release_other_peers_cannot_use_a_valid_signature(release_network, peer):
    """Browser (öffentliche Adresse) oder anderer Container mit kopierter, gültiger Signatur."""
    assert client_ip.client_ip(_request(peer, headers=_signed())) == peer


def test_release_traefik_signature_does_not_count_but_forwarded_for_does(release_network):
    headers = {**_signed("198.51.100.1"), "X-Forwarded-For": CLIENT}
    assert client_ip.client_ip(_request(ADDRESSES["traefik"], headers=headers)) == CLIENT


def test_public_peer_in_development_cannot_use_signature():
    assert client_ip.client_ip(_request("198.51.100.9", headers=_signed())) == "198.51.100.9"


def test_signer_hosts_fail_closed_when_unresolvable(monkeypatch):
    def dns_down(*_args, **_kwargs):
        raise socket.gaierror(socket.EAI_AGAIN, "down")

    monkeypatch.setattr(client_ip, "_strict_cache", {})
    monkeypatch.setattr(client_ip.socket, "getaddrinfo", dns_down)
    monkeypatch.setattr(client_ip.settings, "client_ip_signer_hosts", "frontend")
    assert client_ip.client_ip(_request("172.20.0.4", headers=_signed())) == "172.20.0.4"


def test_rate_limit_source_uses_signed_address():
    assert client_ip.rate_limit_source(_request("172.18.0.5", headers=_signed())) == CLIENT


def test_result_is_cached_per_request(monkeypatch):
    request = _request("172.18.0.5", headers=_signed())
    assert client_ip.client_ip(request) == CLIENT
    calls = []
    monkeypatch.setattr(client_ip, "_verified_signed_chain", lambda *a: calls.append(a) or None)
    assert client_ip.client_ip(request) == CLIENT
    assert calls == []


def test_rejections_never_log_values(caplog):
    headers = _signed(secret=SECRET + "-falsch")
    with caplog.at_level(logging.WARNING, logger="app.core.client_ip"):
        client_ip.client_ip(_request("172.18.0.5", headers=headers))
        client_ip.client_ip(_request("172.18.0.5", headers=headers))
    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == 1  # gedrosselt
    assert CLIENT not in messages[0] and headers["X-Hocx-Client-IP-Sig"] not in messages[0] and SECRET not in messages[0]


def test_audit_context_and_route_see_signed_address():
    """Ganze Kette im Request: Middleware (Audit, Sitzungsort über current_client_ip) wie Route."""
    app = FastAPI()
    app.add_middleware(AuditContextMiddleware)

    @app.get("/api/probe")
    def probe(request: Request):
        return {"context": current_client_ip(), "route": client_ip.client_ip(request)}

    client = TestClient(app, client=("172.18.0.5", 40000))
    signed = client.get("/api/probe", headers=_signed(path="/api/probe"))
    assert signed.json() == {"context": CLIENT, "route": CLIENT}
    replay = client.post("/api/probe", headers=_signed(path="/api/probe"))
    assert replay.status_code == 405
    other = client.get("/api/probe", headers=_signed(path="/api/other"))
    assert other.json() == {"context": "172.18.0.5", "route": "172.18.0.5"}
