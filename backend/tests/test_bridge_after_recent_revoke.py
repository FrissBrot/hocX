"""Domain-Bridge nach «Überall abmelden»/Passwortwechsel: ein Token, das NACH dem Beenden der
Sitzungen ausgestellt wurde (neue Anmeldung), darf nicht wegen des frischen ``session_revoke_at``
abgewiesen werden. Nur Tokens, die vor dem Beenden entstanden sind, gelten nicht mehr."""
from datetime import UTC, datetime, timedelta

from fastapi import Response
from starlette.requests import Request

from app.api.routes import auth as auth_routes
from app.schemas.user import BridgeRedeemRequest
from app.services import domain_bridge_service
from tests.factories import make_app_user, make_tenant

TARGET = "kunde.example.org"


def _request(host: str, origin: str | None = None) -> Request:
    headers = [(b"host", host.encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
    return Request({"type": "http", "headers": headers, "method": "POST", "path": "/api/auth/bridge", "scheme": "https", "server": (host, 443)})


def test_token_issued_after_a_recent_revoke_is_redeemable(db):
    from app.auth_security import sessions

    user = make_app_user(db, email="bridge-after-revoke@example.com", tenant_id=make_tenant(db, "Kunde").id, role_code="writer")
    # Sitzungen wurden vor 30 s beendet (z. B. Passwort geändert), danach neu angemeldet
    user.session_revoke_at = datetime.now(UTC) - timedelta(seconds=30)
    db.flush()
    parent = sessions.create(db, user_id=user.id, tenant_id=user.tenant_id, mfa=False, amr=["pwd"])
    token = domain_bridge_service.create_bridge_token(user.id, TARGET, parent_sid=str(parent.id))

    preview = auth_routes.bridge_preview(BridgeRedeemRequest(token=token), _request(TARGET), db=db)
    assert preview.email == user.email
    result = auth_routes.redeem_bridge(BridgeRedeemRequest(token=token), _request(TARGET, f"https://{TARGET}"), Response(), db=db)
    assert result == {"status": "ok"}


def test_revoke_right_after_issuing_always_invalidates_the_token(db):
    """Die Ausstellung ist aus der Redis-Restlaufzeit nur geschätzt; ohne Reserve lag sie bei einem
    Beenden wenige Millisekunden nach dem Ausstellen manchmal danach (Token blieb einlösbar)."""
    user = make_app_user(db, email="bridge-race@example.com", tenant_id=make_tenant(db, "Kunde").id, role_code="writer")
    for attempt in range(25):
        token = domain_bridge_service.create_bridge_token(user.id, f"r{attempt}.{TARGET}", parent_sid=f"sid-{attempt}")
        revoked_at = datetime.now(UTC)
        bridge = domain_bridge_service.peek_bridge_token(token, f"r{attempt}.{TARGET}")
        assert bridge is not None and bridge.issued_at is not None
        assert domain_bridge_service.token_predates_session_revoke(revoked_at, bridge.issued_at)
