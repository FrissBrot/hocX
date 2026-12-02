"""Auth-Audit SEC-AUTH-001: /api/admin nur über Traefiks Admin-Entrypoint (Gate-Header) und die
Admin-Domain - sonst 404, auch wenn ein Router die Pfade doch einmal durchlässt (app/core/admin_gate.py)."""
from __future__ import annotations

import secrets

import pytest
from fastapi.testclient import TestClient

from app.core import admin_gate
from app.main import app

pytestmark = pytest.mark.admin_gate

ADMIN_DOMAIN = "admin.hocx.example"
_REAL_GETADDRINFO = __import__("socket").getaddrinfo
PUBLIC_CONFIG = "/api/admin/auth/health"


@pytest.fixture
def gate_secret(monkeypatch) -> str:
    value = secrets.token_hex(32)
    monkeypatch.setattr(admin_gate.settings, "admin_gate_secret", value)
    monkeypatch.setattr(admin_gate.settings, "traefik_admin_domain", ADMIN_DOMAIN)
    return value


def _client(host: str = ADMIN_DOMAIN, client: tuple[str, int] = ("172.18.0.5", 50000)) -> TestClient:
    # Ohne `with`: kein Lifespan, das Gate sitzt ohnehin vor jeder Route.
    return TestClient(app, base_url=f"https://{host}", client=client)


def test_correct_gate_header_on_admin_domain_passes(gate_secret):
    response = _client().get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret})
    assert response.status_code == 200


def test_admin_domain_with_port_passes(gate_secret):
    # traefik_checks.sh prüft den Admin-Entrypoint direkt über 127.0.0.1:8443 (Host mit Port)
    response = _client(host=f"{ADMIN_DOMAIN}:8443").get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret})
    assert response.status_code == 200


@pytest.mark.parametrize("header", [None, "", "falsch", "x" * 64])
def test_missing_or_wrong_gate_header_is_404(gate_secret, header):
    headers = {} if header is None else {"X-Hocx-Admin-Gate": header}
    response = _client().get(PUBLIC_CONFIG, headers=headers)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_rejection_looks_like_an_unknown_path(gate_secret):
    unknown = _client().get("/api/gibt-es-nicht")
    blocked = _client().post("/api/admin/auth/login", json={"email": "a@b.example", "password": "x"})
    assert blocked.status_code == unknown.status_code == 404
    assert blocked.json() == unknown.json()


@pytest.mark.parametrize("host", ["app.hocx.example", "verein.example.org", "evil.admin.hocx.example", "backend"])
def test_wrong_host_is_404_even_with_correct_header(gate_secret, host):
    response = _client(host=host).get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret})
    assert response.status_code == 404


def test_frontend_server_call_with_forwarded_host_passes(gate_secret):
    """Next.js ruft über http://backend:8000 auf und reicht Gate-Header und Host weiter."""
    response = _client(host="backend:8000").get(
        PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret, "X-Forwarded-Host": ADMIN_DOMAIN}
    )
    assert response.status_code == 200


def test_forwarded_host_from_untrusted_peer_is_ignored(gate_secret):
    response = _client(host="backend:8000", client=("203.0.113.9", 40000)).get(
        PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret, "X-Forwarded-Host": ADMIN_DOMAIN}
    )
    assert response.status_code == 404


# --- 1.10.2: Release-Netz (TRUSTED_PROXY_HOSTS=traefik, ADMIN_FRONTEND_HOSTS=admin-frontend) ---------
RELEASE_ADDRESSES = {"traefik": "172.20.0.2", "admin-frontend": "172.20.0.3", "frontend": "172.20.0.4", "docs": "172.20.0.9"}


@pytest.fixture
def release_network(gate_secret, monkeypatch) -> str:
    """Namen wie im Release-Stack, Auflösung im Netz edge nachgebildet."""
    import socket

    from app.core import client_ip

    def fake_getaddrinfo(name, *_args, **_kwargs):
        if name not in RELEASE_ADDRESSES:
            raise socket.gaierror(socket.EAI_NONAME, "unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (RELEASE_ADDRESSES[name], 0))]

    monkeypatch.setattr(client_ip, "_hosts_cache", {})
    monkeypatch.setattr(client_ip, "_strict_cache", {})
    monkeypatch.setattr(client_ip.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(admin_gate.settings, "trusted_proxy_hosts", "traefik")
    monkeypatch.setattr(admin_gate.settings, "admin_frontend_hosts", "admin-frontend")
    return gate_secret


def _forwarded_call(secret: str, peer: str) -> int:
    return _client(host="backend:8000", client=(peer, 40000)).get(
        PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": secret, "X-Forwarded-Host": ADMIN_DOMAIN}
    ).status_code


@pytest.mark.parametrize(
    ("peer", "expected"),
    [
        (RELEASE_ADDRESSES["traefik"], 200),
        # Prod-Fehler 1.10.0: Sitzungsprüfung des Admin-Frontends wurde abgelehnt (Fehlerseite)
        (RELEASE_ADDRESSES["admin-frontend"], 200),
        (f"::ffff:{RELEASE_ADDRESSES['admin-frontend']}", 200),
        # Öffentliches Frontend, docs oder ein anderer Container: X-Forwarded-Host zählt nicht
        (RELEASE_ADDRESSES["frontend"], 404),
        (RELEASE_ADDRESSES["docs"], 404),
        ("172.20.0.77", 404),
    ],
)
def test_forwarded_host_sources_in_release_network(release_network, peer, expected):
    assert _forwarded_call(release_network, peer) == expected


def test_admin_frontend_still_needs_the_gate_secret(release_network):
    response = _client(host="backend:8000", client=(RELEASE_ADDRESSES["admin-frontend"], 40000)).get(
        PUBLIC_CONFIG, headers={"X-Forwarded-Host": ADMIN_DOMAIN}
    )
    assert response.status_code == 404
    assert _forwarded_call("x" * 64, RELEASE_ADDRESSES["admin-frontend"]) == 404


def test_admin_frontend_forwarded_host_must_be_the_admin_domain(release_network):
    response = _client(host="backend:8000", client=(RELEASE_ADDRESSES["admin-frontend"], 40000)).get(
        PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": release_network, "X-Forwarded-Host": "app.hocx.example"}
    )
    assert response.status_code == 404


def test_without_admin_frontend_hosts_only_proxies_count(release_network, monkeypatch):
    """Stand 1.9.1 bis 1.10.1 ohne Workaround: nur Traefik - so entstand der Prod-Fehler."""
    monkeypatch.setattr(admin_gate.settings, "admin_frontend_hosts", "")
    assert _forwarded_call(release_network, RELEASE_ADDRESSES["admin-frontend"]) == 404
    assert _forwarded_call(release_network, RELEASE_ADDRESSES["traefik"]) == 200


def test_old_env_workaround_keeps_working(release_network, monkeypatch):
    """Workaround auf Prod (TRUSTED_PROXY_HOSTS=traefik,admin-frontend) bleibt harmlos gültig."""
    monkeypatch.setattr(admin_gate.settings, "trusted_proxy_hosts", "traefik,admin-frontend")
    assert _forwarded_call(release_network, RELEASE_ADDRESSES["admin-frontend"]) == 200


def test_admin_frontend_hosts_fail_closed_when_dns_fails(release_network, monkeypatch):
    """Security-Review 1.10.2: eine veraltete Adresse des Admin-Frontends gilt nach gescheiterter
    Auflösung höchstens STRICT_STALE_SECONDS, danach niemand (die IP kann neu vergeben sein)."""
    import socket

    from app.core import client_ip

    import types

    clock = [1000.0]
    # Nur die Uhr von client_ip, nicht das globale time-Modul (Connection-Pool)
    monkeypatch.setattr(client_ip, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))
    assert _forwarded_call(release_network, RELEASE_ADDRESSES["admin-frontend"]) == 200

    real_getaddrinfo = _REAL_GETADDRINFO

    def dns_down(name, *args, **kwargs):
        # Nur die Compose-Namen fallen aus; die Test-Datenbank bleibt erreichbar
        if name in RELEASE_ADDRESSES:
            raise socket.gaierror(socket.EAI_AGAIN, "down")
        return real_getaddrinfo(name, *args, **kwargs)

    monkeypatch.setattr(client_ip.socket, "getaddrinfo", dns_down)
    # Innerhalb der Frist: letzter Stand
    clock[0] += client_ip.HOSTS_TTL_SECONDS + 1
    assert _forwarded_call(release_network, RELEASE_ADDRESSES["admin-frontend"]) == 200
    # Nach der Frist: fail closed
    clock[0] += client_ip.STRICT_STALE_SECONDS
    assert _forwarded_call(release_network, RELEASE_ADDRESSES["admin-frontend"]) == 404
    # Traefik (Client-IP-Regel) behält den letzten Stand weiterhin
    assert client_ip._is_trusted(RELEASE_ADDRESSES["traefik"])


def test_admin_frontend_hosts_never_resolved_trust_nobody(release_network, monkeypatch):
    from app.core import client_ip

    monkeypatch.setattr(admin_gate.settings, "admin_frontend_hosts", "gibt-es-nicht")
    assert not client_ip.address_in_hosts(RELEASE_ADDRESSES["admin-frontend"], "gibt-es-nicht")
    assert _forwarded_call(release_network, RELEASE_ADDRESSES["admin-frontend"]) == 404


def test_admin_frontend_is_not_trusted_for_client_ip(release_network):
    """ADMIN_FRONTEND_HOSTS gilt nur für die Admin-Domain-Prüfung, nie für X-Forwarded-For."""
    from app.core import client_ip

    class _Conn:
        def __init__(self, peer: str):
            self.client = type("Client", (), {"host": peer})()
            self.headers = {"x-forwarded-for": "203.0.113.7"}

    assert client_ip.client_ip(_Conn(RELEASE_ADDRESSES["admin-frontend"])) == RELEASE_ADDRESSES["admin-frontend"]
    assert not client_ip._is_trusted(RELEASE_ADDRESSES["admin-frontend"])
    assert client_ip.client_ip(_Conn(RELEASE_ADDRESSES["traefik"])) == "203.0.113.7"


def test_without_admin_domain_only_the_header_counts(gate_secret, monkeypatch):
    monkeypatch.setattr(admin_gate.settings, "traefik_admin_domain", None)
    ok = _client(host="irgendwo.example").get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret})
    blocked = _client(host="irgendwo.example").get(PUBLIC_CONFIG)
    assert (ok.status_code, blocked.status_code) == (200, 404)


def test_non_admin_paths_are_not_affected(gate_secret):
    assert _client(host="app.hocx.example").get("/api/health").status_code == 200
    # Nur das ganze Pfadsegment: /api/administration wäre keine Admin-API
    assert admin_gate.is_admin_api_path("/api/admin")
    assert admin_gate.is_admin_api_path("/api/admin/x")
    assert not admin_gate.is_admin_api_path("/api/administration")


@pytest.mark.parametrize("environment", ["development", "dev", "local", "DEVELOPMENT"])
def test_development_without_secret_is_open(monkeypatch, environment):
    monkeypatch.setattr(admin_gate.settings, "admin_gate_secret", None)
    monkeypatch.setattr(admin_gate.settings, "environment", environment)
    monkeypatch.setattr(admin_gate.settings, "traefik_admin_domain", ADMIN_DOMAIN)
    assert admin_gate.gate_mode() == admin_gate.MODE_OPEN
    assert _client(host="localhost").get(PUBLIC_CONFIG).status_code == 200


@pytest.mark.parametrize("environment", ["production", "prod", "test", ""])
def test_release_environment_without_secret_fails_closed(monkeypatch, environment):
    monkeypatch.setattr(admin_gate.settings, "admin_gate_secret", None)
    monkeypatch.setattr(admin_gate.settings, "environment", environment)
    monkeypatch.setattr(admin_gate.settings, "traefik_admin_domain", ADMIN_DOMAIN)
    assert admin_gate.gate_mode() == admin_gate.MODE_CLOSED
    # Auch ein beliebiger Header öffnet nichts
    response = _client().get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": ""})
    assert response.status_code == 404


def test_closed_gate_is_recorded_in_error_log(monkeypatch):
    monkeypatch.setattr(admin_gate.settings, "admin_gate_secret", None)
    monkeypatch.setattr(admin_gate.settings, "environment", "production")
    recorded: list[Exception] = []
    import app.core.error_log as error_log

    monkeypatch.setattr(error_log, "record_system_error", lambda db, *, exc, **_kw: recorded.append(exc))
    admin_gate.log_gate_configuration()
    assert len(recorded) == 1
    assert "ADMIN_GATE_SECRET" in str(recorded[0])


def test_websocket_under_admin_api_is_rejected(gate_secret):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with _client().websocket_connect("/api/admin/ws-test"):
            pass


@pytest.mark.parametrize(
    ("environment", "domain", "secret", "ok"),
    [
        ("development", None, None, True),
        ("production", "admin.example.ch", "x" * 32, True),
        ("production", None, "x" * 32, False),
        ("production", "admin.example.ch", "x" * 31, False),
        ("test", "admin.example.ch", None, False),
    ],
)
def test_startup_requires_admin_domain_and_secret_outside_development(monkeypatch, environment, domain, secret, ok):
    """Review L3: ohne Admin-Domain/Gate-Secret startet die API ausserhalb der Entwicklung nicht."""
    monkeypatch.setattr(admin_gate.settings, "environment", environment)
    monkeypatch.setattr(admin_gate.settings, "traefik_admin_domain", domain)
    monkeypatch.setattr(admin_gate.settings, "admin_gate_secret", secret)
    if ok:
        admin_gate.validate_startup()
    else:
        with pytest.raises(RuntimeError):
            admin_gate.validate_startup()


# --- Security-Audit 2026-11-28, B-01: fremder Origin auf der Admin-API ------------------------

MAIN_ORIGIN = "https://hocx.example"
ADMIN_ORIGIN = f"https://{ADMIN_DOMAIN}"


@pytest.fixture
def main_origin_in_cors(gate_secret):
    """Die globale CORS-Allowlist enthält den Origin der Hauptdomain (main.py, _CORS_ORIGINS) -
    genau deshalb muss das Gate ihn für /api/admin vorher abweisen."""
    from starlette.middleware.cors import CORSMiddleware

    stack = app.middleware_stack or app.build_middleware_stack()
    layer = stack
    while layer is not None and not isinstance(layer, CORSMiddleware):
        layer = getattr(layer, "app", None)
    assert layer is not None, "CORSMiddleware nicht im Stack"
    original = layer.allow_origins
    layer.allow_origins = [*original, MAIN_ORIGIN]
    app.middleware_stack = stack
    try:
        yield gate_secret
    finally:
        layer.allow_origins = original


def _cors_headers(response) -> list[str]:
    return [name for name in response.headers if name.lower().startswith("access-control-")]


@pytest.mark.parametrize("method", ["GET", "POST", "OPTIONS"])
def test_main_domain_origin_is_rejected_without_cors_headers(main_origin_in_cors, method):
    headers = {"X-Hocx-Admin-Gate": main_origin_in_cors, "Origin": MAIN_ORIGIN}
    if method == "OPTIONS":
        headers |= {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "content-type"}
    response = _client().request(method, PUBLIC_CONFIG, headers=headers)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
    assert _cors_headers(response) == []


def test_main_domain_origin_would_get_cors_headers_on_other_paths(main_origin_in_cors):
    """Gegenprobe: derselbe Origin ist für die Mandanten-API weiterhin ein erlaubter CORS-Aufrufer."""
    response = _client(host="hocx.example").get("/api/health", headers={"Origin": MAIN_ORIGIN})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == MAIN_ORIGIN


@pytest.mark.parametrize("method", ["GET", "POST", "OPTIONS"])
@pytest.mark.parametrize(
    "origin",
    [
        "null",
        "",
        "http://[",
        f"http://{ADMIN_DOMAIN}",
        f"https://{ADMIN_DOMAIN}:8443",
        f"https://evil.{ADMIN_DOMAIN}",
        f"https://{ADMIN_DOMAIN}.evil.example",
        "https://verein.example.org",
        "http://localhost:3000",
    ],
)
def test_foreign_origins_are_rejected_for_every_method(gate_secret, method, origin):
    response = _client().request(method, PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret, "Origin": origin})
    assert response.status_code == 404
    assert _cors_headers(response) == []


def test_admin_origin_and_requests_without_origin_pass(gate_secret):
    same_origin = _client().get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret, "Origin": ADMIN_ORIGIN})
    upper = _client().get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret, "Origin": ADMIN_ORIGIN.upper().replace("HTTPS", "https")})
    without = _client().get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret})
    assert (same_origin.status_code, upper.status_code, without.status_code) == (200, 200, 200)
    # Serverseitiger Aufruf des Next.js-Servers: kein Origin, Host über X-Forwarded-Host
    server_side = _client(host="backend:8000").get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret, "X-Forwarded-Host": ADMIN_DOMAIN})
    assert server_side.status_code == 200


def test_same_origin_post_from_the_panel_reaches_the_route(gate_secret):
    """Ein POST des Panels (Browser sendet Origin) kommt bei der Route an: 4xx der Route, nicht die
    404 des Gates."""
    response = _client().post(
        "/api/admin/auth/login", json={}, headers={"X-Hocx-Admin-Gate": gate_secret, "Origin": ADMIN_ORIGIN}
    )
    assert response.status_code == 422


def test_forwarded_host_does_not_make_a_foreign_origin_same_origin(gate_secret):
    """Mit Admin-Domain zählt nur die Admin-Origin - auch wenn Host/X-Forwarded-Host zum Origin passen."""
    response = _client().get(
        PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret, "Origin": MAIN_ORIGIN, "X-Forwarded-Host": "hocx.example"}
    )
    assert response.status_code == 404


def test_websocket_with_foreign_origin_is_rejected(gate_secret):
    assert not admin_gate.admin_origin_allowed({"origin": MAIN_ORIGIN, "host": ADMIN_DOMAIN})
    assert admin_gate.admin_origin_allowed({"origin": ADMIN_ORIGIN, "host": ADMIN_DOMAIN})


def _dev(monkeypatch, *, admin_domain: str | None = None, extra: str = "") -> None:
    monkeypatch.setattr(admin_gate.settings, "admin_gate_secret", None)
    monkeypatch.setattr(admin_gate.settings, "environment", "development")
    monkeypatch.setattr(admin_gate.settings, "traefik_admin_domain", admin_domain)
    monkeypatch.setattr(admin_gate.settings, "extra_cors_origins", extra)


def test_development_and_e2e_same_origin_calls_pass(monkeypatch):
    """Dev/E2E ohne Admin-Domain: Browser -> Next.js (127.0.0.1:13000) -> Backend, der Origin steht
    in X-Forwarded-Host bzw. in EXTRA_CORS_ORIGINS; Playwright setzt denselben Origin."""
    _dev(monkeypatch, extra="http://127.0.0.1:13000")
    allowed = admin_gate.admin_origin_allowed
    assert allowed({"origin": "http://127.0.0.1:13000", "host": "backend:8000", "x-forwarded-host": "127.0.0.1:13000"})
    assert allowed({"origin": "http://127.0.0.1:13000", "host": "backend:8000"})  # EXTRA_CORS_ORIGINS
    assert allowed({"origin": "http://localhost:3000", "host": "backend:8000"})  # lokaler Next-Dev-Server
    assert allowed({"origin": "http://localhost:8000", "host": "localhost:8000"})
    assert not allowed({"origin": "https://evil.example", "host": "backend:8000", "x-forwarded-host": "127.0.0.1:13000"})
    assert _client(host="localhost").post("/api/admin/auth/login", json={}, headers={"Origin": "http://localhost"}).status_code == 422
    assert _client(host="localhost").get(PUBLIC_CONFIG, headers={"Origin": "https://evil.example"}).status_code == 404


def test_development_with_admin_domain_accepts_admin_origin_and_local_origins(monkeypatch):
    _dev(monkeypatch, admin_domain=ADMIN_DOMAIN)
    assert admin_gate.admin_origin_allowed({"origin": ADMIN_ORIGIN, "host": ADMIN_DOMAIN})
    assert admin_gate.admin_origin_allowed({"origin": "http://localhost:3000", "host": "backend:8000"})
    assert not admin_gate.admin_origin_allowed({"origin": "https://evil.example", "host": ADMIN_DOMAIN})


def test_local_dev_origins_do_not_count_outside_development(gate_secret, monkeypatch):
    monkeypatch.setattr(admin_gate.settings, "environment", "test")
    monkeypatch.setattr(admin_gate.settings, "extra_cors_origins", "https://staging.example")
    for origin in ("http://localhost:3000", "https://staging.example"):
        response = _client().get(PUBLIC_CONFIG, headers={"X-Hocx-Admin-Gate": gate_secret, "Origin": origin})
        assert response.status_code == 404


def test_without_admin_domain_same_origin_passes_and_foreign_origin_fails(gate_secret, monkeypatch):
    monkeypatch.setattr(admin_gate.settings, "traefik_admin_domain", None)
    headers = {"X-Hocx-Admin-Gate": gate_secret}
    same = _client(host="irgendwo.example").get(PUBLIC_CONFIG, headers=headers | {"Origin": "https://irgendwo.example"})
    foreign = _client(host="irgendwo.example").get(PUBLIC_CONFIG, headers=headers | {"Origin": MAIN_ORIGIN})
    assert (same.status_code, foreign.status_code) == (200, 404)
