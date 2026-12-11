"""MAIN-SEC-006: Ein Bridge-Link meldet nicht mehr direkt an. Das Token gilt nur auf der
Ziel-Domain und wird erst nach Bestätigung (POST) eingelöst - so kann niemand einem anderen
per Link die eigene Sitzung unterschieben, ohne dass Name und Mandant angezeigt werden."""
import pytest
from fastapi import HTTPException, Response
from starlette.requests import Request

from app.api.routes import auth as auth_routes
from app.core.config import settings
from app.schemas.user import BridgeRedeemRequest
from app.services import domain_bridge_service
from tests.factories import make_app_user, make_tenant

TARGET = "kunde.example.org"


def _request(host: str, origin: str | None = None) -> Request:
    headers = [(b"host", host.encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
    return Request({"type": "http", "headers": headers, "method": "POST", "path": "/api/auth/bridge", "scheme": "https", "server": (host, 443)})


def _parent(db, user):
    """Ausgangs-Session im Register: ohne sie erzeugt die Bridge keine Session (Security-Review H1)."""
    from app.auth_security import sessions

    return sessions.create(db, user_id=user.id, tenant_id=user.tenant_id, mfa=False, amr=["pwd"])


def _token(db):
    tenant = make_tenant(db, "Kunde")
    user = make_app_user(db, email="bridge@example.com", tenant_id=tenant.id, role_code="writer")
    return domain_bridge_service.create_bridge_token(user.id, TARGET, parent_sid=str(_parent(db, user).id)), user


def test_legacy_get_link_with_token_in_query_is_gone():
    """F-192: der Altweg GET /api/auth/bridge?token= ist entfernt (Token gehört ins Fragment, SEC-019)."""
    from fastapi.testclient import TestClient

    from app.main import app

    # POST (Einlösen nach Bestätigung) bleibt, GET mit Token in der Query gibt es nicht mehr
    response = TestClient(app).get("/api/auth/bridge?token=abc", follow_redirects=False)
    assert response.status_code == 405


def test_preview_shows_whose_session_it_would_be(db):
    token, user = _token(db)

    preview = auth_routes.bridge_preview(BridgeRedeemRequest(token=token), _request(TARGET), db=db)

    assert (preview.email, preview.tenant_name) == (user.email, "Kunde")


def test_confirmation_sets_the_session_cookie_once(db):
    token, _ = _token(db)
    response = Response()

    assert auth_routes.redeem_bridge(BridgeRedeemRequest(token=token), _request(TARGET, f"https://{TARGET}"), response, db=db) == {"status": "ok"}
    assert any(name == b"set-cookie" and settings.auth_session_cookie.encode() in value for name, value in response.raw_headers)

    with pytest.raises(HTTPException) as exc:
        auth_routes.redeem_bridge(BridgeRedeemRequest(token=token), _request(TARGET), Response(), db=db)
    assert exc.value.status_code == 404


def test_token_is_rejected_on_another_host(db):
    token, _ = _token(db)

    with pytest.raises(HTTPException) as exc:
        auth_routes.bridge_preview(BridgeRedeemRequest(token=token), _request("andere.example.org"), db=db)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        auth_routes.redeem_bridge(BridgeRedeemRequest(token=token), _request("andere.example.org"), Response(), db=db)
    assert exc.value.status_code == 404


def test_cross_site_origin_is_rejected(db):
    token, _ = _token(db)

    with pytest.raises(HTTPException) as exc:
        auth_routes.redeem_bridge(BridgeRedeemRequest(token=token), _request(TARGET, "https://angreifer.example"), Response(), db=db)
    assert exc.value.status_code == 403
    assert domain_bridge_service.peek_bridge_token(token, TARGET) is not None


def test_new_links_carry_the_token_only_in_the_fragment(db, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    tenant = make_tenant(db, "Kunde")
    user = make_app_user(db, email="bridge-url@example.com", tenant_id=tenant.id, role_code="writer")
    monkeypatch.setattr(settings, "traefik_domain", "haupt.example.org")

    url = domain_bridge_service.resolve_bridge_redirect(db, "anderer.example.org", user.id, tenant.id, parent_sid=str(_parent(db, user).id))

    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path, parts.query) == ("https", "haupt.example.org", "/auth/bridge", "")
    token = parse_qs(parts.fragment)["token"][0]
    assert domain_bridge_service.peek_bridge_token(token, "haupt.example.org") is not None


@pytest.mark.parametrize("change", ["login_disabled", "sessions_revoked", "left"])
def test_token_is_rejected_when_the_account_changed_after_issuing(db, change):
    from datetime import UTC, datetime

    token, user = _token(db)
    if change == "login_disabled":
        user.login_enabled = False
    elif change == "left":
        # F-349: ausgetreten (Austrittsdatum vor heute) - schon beim Einlösen abgewiesen
        from datetime import timedelta

        from app.services.todo_fine_service import today

        user.left_at = today() - timedelta(days=1)
    else:
        user.session_revoke_at = datetime.now(UTC)
    db.flush()

    with pytest.raises(HTTPException) as exc:
        auth_routes.bridge_preview(BridgeRedeemRequest(token=token), _request(TARGET), db=db)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        auth_routes.redeem_bridge(BridgeRedeemRequest(token=token), _request(TARGET, f"https://{TARGET}"), Response(), db=db)
    assert exc.value.status_code == 404
