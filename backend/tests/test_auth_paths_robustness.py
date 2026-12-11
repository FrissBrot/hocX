"""Robustheit der Anmeldepfade: Konto-Zähler für den E-Mail-Code, Ratelimit der Domain-Bridge,
nicht lesbarer Host-Header, PKCE-Werte ausserhalb des Alphabets."""
from __future__ import annotations

import asyncio
import json
import secrets
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.routes import auth as auth_routes
from app.auth_security import email_challenge
from app.claude_access import consent
from app.core import rate_limit
from app.core.audit_context import AuditContextMiddleware
from app.core.config import settings
from app.core.redis_client import get_redis_sync
from app.schemas.user import BridgeRedeemRequest
from tests.factories import make_app_user, make_tenant


def _flush() -> None:
    client = get_redis_sync()
    for pattern in ("ratelimit:*", "authsec:*", "mfa:flow:*", "domain_bridge_*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    rate_limit.local_window.clear()


@pytest.fixture(autouse=True)
def _clean():
    _flush()
    yield
    _flush()


def _ticket(user_id: int, code: str) -> str:
    ticket = secrets.token_urlsafe(32)
    data = {
        "kind": email_challenge.KIND, "user_id": user_id, "request_host": None,
        "issued_at_ms": int(datetime.now(UTC).timestamp() * 1000) + 5,
        "code_hash": email_challenge._code_hash(ticket, code), "attempts": 0, "sends": 1, "context": {},
    }
    get_redis_sync().set(f"{email_challenge.FLOW_PREFIX}{ticket}", json.dumps(data), ex=600)
    return ticket


def test_email_code_attempts_share_the_account_counter(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_totp_account_limit", 3)
    user = make_app_user(db, email="code-zaehler@example.com", tenant_id=make_tenant(db, "Zähler").id, role_code="writer")
    statuses: list[int] = []
    for _ in range(4):
        ticket = _ticket(user.id, "123456")
        for _ in range(2):
            try:
                email_challenge.verify(db, ticket=ticket, code="654321")
            except HTTPException as exc:
                statuses.append(exc.status_code)
    # Grenze + höchstens ein «Drip»-Versuch, danach 429 über alle Tickets hinweg
    assert statuses.count(401) <= settings.auth_totp_account_limit + 1
    assert 429 in statuses


def test_email_code_success_does_not_count(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_totp_account_limit", 2)
    user = make_app_user(db, email="code-erfolg@example.com", tenant_id=make_tenant(db, "Erfolg").id, role_code="writer")
    for _ in range(4):
        verified, _data = email_challenge.verify(db, ticket=_ticket(user.id, "123456"), code="123456")
        assert verified.id == user.id


def _bridge_request(host: str = "kunde.example.org") -> Request:
    return Request({"type": "http", "headers": [(b"host", host.encode())], "method": "POST", "path": "/api/auth/bridge/preview",
                    "scheme": "https", "server": (host, 443), "client": ("198.51.100.7", 1234)})


def test_bridge_routes_are_rate_limited(db):
    """E15 b (1.15): je Token eng, je Quell-IP grosszügig (viele Personen hinter einem NAT)."""
    payload = BridgeRedeemRequest(token=secrets.token_urlsafe(32))
    statuses: list[int] = []
    for _ in range(auth_routes._BRIDGE_TOKEN_LIMIT + 2):
        try:
            auth_routes.bridge_preview(payload, _bridge_request(), db=db)
        except HTTPException as exc:
            statuses.append(exc.status_code)
    assert statuses[0] == 404
    assert statuses[-1] == 429


def test_bridge_ip_limit_allows_many_people_behind_one_address(db):
    statuses: list[int] = []
    for _ in range(auth_routes._BRIDGE_IP_LIMIT + 1):
        try:
            auth_routes.bridge_preview(BridgeRedeemRequest(token=secrets.token_urlsafe(32)), _bridge_request(), db=db)
        except HTTPException as exc:
            statuses.append(exc.status_code)
    # 120 je IP galt bis 1.14; jetzt deutlich mehr verschiedene Links je Adresse, dann 429
    assert statuses[:150].count(429) == 0
    assert statuses[-1] == 429


def test_unreadable_host_header_does_not_break_the_request_context():
    """Ein nicht lesbarer Host-Header (z. B. «[») ergibt keinen Fehler: Starlette (ab 1.x) prüft den
    Host selbst und liefert dann eine relative URL ohne hostname."""
    seen: list[str | None] = []

    async def app(scope, receive, send):
        from app.core.audit_context import current_request_meta

        seen.append(current_request_meta().get("host"))

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        pass

    scope = {"type": "http", "method": "GET", "path": "/api/health", "query_string": b"", "headers": [(b"host", b"[")],
             "scheme": "http", "server": None, "client": ("127.0.0.1", 1)}
    asyncio.run(AuditContextMiddleware(app)(scope, receive, send))
    assert seen == [None]
    assert Request(scope).url.hostname is None


def test_pkce_values_outside_the_alphabet_are_rejected_without_error():
    verifier = secrets.token_urlsafe(48)[:64]
    assert consent.pkce_ok(verifier, "ä" * 43) is False
    assert consent.pkce_ok(verifier, "") is False
    assert not consent.pkce_value_ok("ä" * 43)
    assert not consent.pkce_value_ok("a" * 42)
    assert consent.pkce_value_ok("a" * 43)
