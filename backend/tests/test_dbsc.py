"""Gerätegebundene Sitzungen (DBSC, 1.14, Bedrohungsmodell TM-17, app/auth_security/dbsc.py).

Mit selbst erzeugten ES256-/RS256-Schlüsseln und signierten Beweisen (JWT ``dbsc+jwt``): Registrierung,
Erneuerung, wiederverwendete Challenge, falscher Schlüssel, «none»/HS256, Kurzzeit-Cookie in monitor
und enforce, gestohlenes langes Cookie ohne Kurzzeit-Cookie, ungebundene Sitzungen (Browser ohne
DBSC), Abmelden/Widerruf. Echtes Redis (Challenges, Messung), echte Sitzungsprüfung."""
from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from redis import RedisError

from app.api.routes import auth
from app.auth_security import dbsc, sessions
from app.core.config import settings
from app.core.db import get_db
from app.core.redis_client import get_redis_sync
from app.core.tenant_scope import bind_system_scope, bind_tenant_scope
from app.core.security import (
    clear_session_cookies,
    create_session_token,
    get_current_user,
    get_optional_current_user,
    session_cookie_name,
)
from app.models import AuthSession
from tests.factories import make_app_user, make_tenant


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    client = get_redis_sync()
    for pattern in ("dbsc:*", "ratelimit:*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    monkeypatch.setattr(settings, "auth_dbsc", "monitor")
    monkeypatch.setattr(settings, "auth_session_location_check", "off")
    yield


# ── Hilfen ───────────────────────────────────────────────────────────────────────────────────


class Device:
    """Browser mit DBSC: privater Schlüssel bleibt hier, signiert Challenges."""

    def __init__(self, alg: str = "ES256"):
        self.alg = alg
        if alg == "ES256":
            self.key = ec.generate_private_key(ec.SECP256R1())
            self.jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self.key.public_key()))
        else:
            self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            self.jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))

    def proof(self, challenge: str, *, with_jwk: bool = True, aud: str | None = None, **claims) -> str:
        headers = {"typ": "dbsc+jwt"}
        if with_jwk:
            headers["jwk"] = self.jwk
        payload = {"jti": challenge, "iat": int(datetime.now(UTC).timestamp()), **claims}
        if aud:
            payload["aud"] = aud
        return jwt.encode(payload, self.key, algorithm=self.alg, headers=headers)


def _setup(db, email: str):
    tenant = make_tenant(db)
    user = make_app_user(db, email=email, tenant_id=tenant.id, role_code="writer")
    record = sessions.create(db, user_id=user.id, tenant_id=tenant.id, mfa=False, amr=["pwd"])
    db.flush()
    return user, record, create_session_token(user.id, sid=str(record.id))


def _system(db) -> None:
    """Zurück in den Systemkontext des Tests (jede Anfrage bindet den Mandanten ihres Kontos)."""
    bind_tenant_scope(db, None)
    bind_system_scope(db, "test:setup")


def _sf(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _request(token: str | None, *, headers: dict | None = None, cookies: dict | None = None, path: str = "/api/protocols"):
    jar = dict(cookies or {})
    if token:
        jar[session_cookie_name()] = token
    return SimpleNamespace(cookies=jar, headers={k.lower(): v for k, v in (headers or {}).items()},
                           url=SimpleNamespace(path=path), state=SimpleNamespace())


def _registration_challenge(record) -> str:
    response = Response()
    dbsc.offer_registration(response, record)
    header = response.headers.get(dbsc.REGISTRATION_HEADER)
    assert header is not None
    assert header.startswith('(ES256 RS256);path="/api/auth/dbsc/register";challenge="')
    return header.split('challenge="', 1)[1].rstrip('"')


def _cookie_from(response) -> str | None:
    for raw in response.headers.getlist("set-cookie"):
        name, _, rest = raw.partition("=")
        if name == dbsc.bound_cookie_name():
            value = rest.split(";", 1)[0]
            return value or None
    return None


def _register(db, record, token: str, device: Device, **proof_kwargs):
    challenge = _registration_challenge(record)
    request = _request(token, headers={"Secure-Session-Response": _sf(device.proof(challenge, **proof_kwargs))})
    return dbsc.register(db, request)


def _bind(db, record, token: str, device: Device) -> str:
    response = _register(db, record, token, device)
    assert response.status_code == 200, response.body
    cookie = _cookie_from(response)
    assert cookie
    return cookie


def _refresh(db, record, token: str, *, proof: str | None = None, session_id: str | None = None):
    headers = {"Sec-Secure-Session-Id": _sf(session_id if session_id is not None else record.dbsc_session_id or "")}
    if proof is not None:
        headers["Secure-Session-Response"] = _sf(proof)
    return dbsc.refresh(db, _request(token, headers=headers))


def _challenge_from_403(response) -> str:
    assert response.status_code == 403
    header = response.headers[dbsc.CHALLENGE_HEADER]
    challenge, _, params = header.partition(";")
    assert params.startswith("id=")
    return json.loads(challenge)


def _current(db, token: str, cookies: dict | None = None):
    request = _request(token, cookies=cookies)
    return request, get_optional_current_user(request=request, db=db, session_cookie=None)


def _unsigned(header: dict, payload: dict) -> str:
    enc = lambda data: base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc(header)}.{enc(payload)}."


# ── Registrierung ───────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("alg", ["ES256", "RS256"])
def test_registration_binds_session_and_sets_short_cookie(db, alg):
    _user, record, token = _setup(db, f"dbsc-reg-{alg.lower()}@example.com")
    response = _register(db, record, token, Device(alg))
    assert response.status_code == 200
    body = json.loads(response.body)
    db.refresh(record)
    assert record.dbsc_bound_at is not None and record.dbsc_alg == alg
    assert body["session_identifier"] == record.dbsc_session_id
    assert body["refresh_url"] == dbsc.REFRESH_PATH
    assert body["scope"] == {"include_site": False}
    assert body["credentials"][0]["type"] == "cookie"
    assert body["credentials"][0]["name"] == dbsc.bound_cookie_name()
    # Nur öffentliche Schlüsselteile gespeichert
    assert "d" not in record.dbsc_public_jwk
    assert dbsc.cookie_matches(_cookie_from(response), record)


def test_registration_is_not_offered_when_off(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "off")
    _user, record, token = _setup(db, "dbsc-off@example.com")
    response = Response()
    dbsc.offer_registration(response, record)
    assert dbsc.REGISTRATION_HEADER not in response.headers
    refresh = dbsc.refresh(db, _request(token, headers={}))
    assert json.loads(refresh.body) == {"continue": False}


def test_replayed_registration_challenge_is_rejected(db):
    _user, record, token = _setup(db, "dbsc-replay-reg@example.com")
    device = Device()
    challenge = _registration_challenge(record)
    proof = _sf(device.proof(challenge))
    assert dbsc.register(db, _request(token, headers={"Secure-Session-Response": proof})).status_code == 200
    # Dieselbe Challenge ein zweites Mal: verbraucht
    assert dbsc.register(db, _request(token, headers={"Secure-Session-Response": proof})).status_code == 400


def test_bound_session_is_never_rebound(db):
    _user, record, token = _setup(db, "dbsc-rebind@example.com")
    _bind(db, record, token, Device())
    first_key = dict(record.dbsc_public_jwk)
    # Ein Angreifer mit dem langen Cookie und einer frischen Challenge bindet nicht um
    assert _register(db, record, token, Device()).status_code == 409
    db.refresh(record)
    assert record.dbsc_public_jwk == first_key


def test_challenge_of_another_session_is_rejected(db):
    _user, record, token = _setup(db, "dbsc-foreign-a@example.com")
    _user_b, record_b, token_b = _setup(db, "dbsc-foreign-b@example.com")
    challenge = _registration_challenge(record)
    proof = _sf(Device().proof(challenge))
    assert dbsc.register(db, _request(token_b, headers={"Secure-Session-Response": proof})).status_code == 400
    db.refresh(record_b)
    assert record_b.dbsc_bound_at is None


@pytest.mark.parametrize("variant", ["none", "hs256", "wrong_typ", "private_jwk", "small_rsa", "wrong_aud", "old_iat"])
def test_invalid_registration_proofs_are_rejected(db, variant):
    _user, record, token = _setup(db, f"dbsc-bad-{variant}@example.com")
    device = Device()
    challenge = _registration_challenge(record)
    if variant == "none":
        proof = _unsigned({"alg": "none", "typ": "dbsc+jwt", "jwk": device.jwk}, {"jti": challenge})
    elif variant == "hs256":
        # Schlüsselverwechslung: HMAC mit dem öffentlichen Schlüssel als Geheimnis
        proof = jwt.encode({"jti": challenge}, "x" * 32, algorithm="HS256", headers={"typ": "dbsc+jwt", "jwk": device.jwk})
    elif variant == "wrong_typ":
        proof = jwt.encode({"jti": challenge}, device.key, algorithm="ES256", headers={"typ": "JWT", "jwk": device.jwk})
    elif variant == "private_jwk":
        private = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(device.key))
        proof = jwt.encode({"jti": challenge}, device.key, algorithm="ES256", headers={"typ": "dbsc+jwt", "jwk": private})
    elif variant == "small_rsa":
        weak = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(weak.public_key()))
        proof = jwt.encode({"jti": challenge}, weak, algorithm="RS256", headers={"typ": "dbsc+jwt", "jwk": jwk})
    elif variant == "wrong_aud":
        proof = device.proof(challenge, aud="https://example.com/api/other")
    else:
        proof = device.proof(challenge, iat=int(datetime.now(UTC).timestamp()) - 3600)
    response = dbsc.register(db, _request(token, headers={"Secure-Session-Response": _sf(proof)}))
    assert response.status_code == 400
    db.refresh(record)
    assert record.dbsc_bound_at is None


def test_proof_signed_with_other_key_than_presented_is_rejected(db):
    _user, record, token = _setup(db, "dbsc-mismatch@example.com")
    device, other = Device(), Device()
    challenge = _registration_challenge(record)
    proof = jwt.encode({"jti": challenge}, other.key, algorithm="ES256", headers={"typ": "dbsc+jwt", "jwk": device.jwk})
    assert dbsc.register(db, _request(token, headers={"Secure-Session-Response": _sf(proof)})).status_code == 400


def test_registration_without_valid_session_is_rejected(db):
    _user, record, _token = _setup(db, "dbsc-nosession@example.com")
    challenge = _registration_challenge(record)
    response = dbsc.register(db, _request(None, headers={"Secure-Session-Response": _sf(Device().proof(challenge))}))
    assert response.status_code == 401


# ── Erneuerung ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("alg", ["ES256", "RS256"])
def test_refresh_challenge_and_new_cookie(db, alg):
    _user, record, token = _setup(db, f"dbsc-refresh-{alg.lower()}@example.com")
    device = Device(alg)
    _bind(db, record, token, device)
    challenge = _challenge_from_403(_refresh(db, record, token))
    # Beim Refresh kein jwk im Header (Entwurf); geprüft wird gegen den gespeicherten Schlüssel
    response = _refresh(db, record, token, proof=device.proof(challenge, with_jwk=False, aud="https://hocx.example/api/auth/dbsc/refresh"))
    assert response.status_code == 200, response.body
    assert json.loads(response.body)["session_identifier"] == record.dbsc_session_id
    assert dbsc.cookie_matches(_cookie_from(response), record)


def test_replayed_refresh_proof_gets_new_challenge_not_cookie(db):
    _user, record, token = _setup(db, "dbsc-replay-refresh@example.com")
    device = Device()
    _bind(db, record, token, device)
    challenge = _challenge_from_403(_refresh(db, record, token))
    proof = device.proof(challenge, with_jwk=False)
    assert _refresh(db, record, token, proof=proof).status_code == 200
    replay = _refresh(db, record, token, proof=proof)
    assert replay.status_code == 403
    assert _cookie_from(replay) is None


def test_refresh_ignores_key_in_proof_header(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-headerkey@example.com")
    _bind(db, record, token, Device())
    attacker = Device()
    challenge = _challenge_from_403(_refresh(db, record, token))
    # Angreifer mit dem langen Cookie bringt seinen eigenen Schlüssel im Header mit
    response = _refresh(db, record, token, proof=attacker.proof(challenge, with_jwk=True))
    assert response.status_code == 401
    assert json.loads(response.body) == {"continue": False}
    db.refresh(record)
    assert record.revoked_at is not None and record.revoked_reason == "dbsc_failed"


def test_wrong_key_in_monitor_only_unbinds(db):
    _user, record, token = _setup(db, "dbsc-wrongkey-monitor@example.com")
    _bind(db, record, token, Device())
    challenge = _challenge_from_403(_refresh(db, record, token))
    response = _refresh(db, record, token, proof=Device().proof(challenge, with_jwk=False))
    assert response.status_code == 200
    assert json.loads(response.body) == {"continue": False}
    db.refresh(record)
    assert record.revoked_at is None
    assert record.dbsc_bound_at is None and record.dbsc_public_jwk is None
    assert dbsc.metric_totals()["refresh_failed"] == 1
    _request_, current = _current(db, token)
    assert current is not None


def test_refresh_with_alg_none_fails(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-refresh-none@example.com")
    _bind(db, record, token, Device())
    challenge = _challenge_from_403(_refresh(db, record, token))
    response = _refresh(db, record, token, proof=_unsigned({"alg": "none", "typ": "dbsc+jwt"}, {"jti": challenge}))
    assert response.status_code == 401
    db.refresh(record)
    assert record.revoked_at is not None


def test_stale_browser_session_id_terminates_only_that_browser_session(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-stale@example.com")
    _bind(db, record, token, Device())
    response = _refresh(db, record, token, session_id="old-session-from-before")
    assert response.status_code == 200
    assert json.loads(response.body) == {"continue": False}
    db.refresh(record)
    assert record.revoked_at is None and record.dbsc_bound_at is not None


def test_revoked_session_cannot_refresh(db):
    _user, record, token = _setup(db, "dbsc-revoked@example.com")
    _bind(db, record, token, Device())
    sessions.revoke(db, [record.id], reason="logout")
    db.commit()
    response = _refresh(db, record, token)
    assert response.status_code == 401
    assert json.loads(response.body) == {"continue": False}


# ── Jede angemeldete Anfrage ─────────────────────────────────────────────────────────────────


def _age_binding(db, record) -> None:
    """Über die Schonfrist nach der Bindung hinaus."""
    record.dbsc_bound_at = datetime.now(UTC) - timedelta(minutes=5)
    db.commit()


def test_unbound_session_is_unaffected_in_enforce(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, _record, token = _setup(db, "dbsc-unbound@example.com")
    _request_, current = _current(db, token)
    assert current is not None


def test_bound_session_with_valid_cookie_in_enforce(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-valid@example.com")
    cookie = _bind(db, record, token, Device())
    _age_binding(db, record)
    _request_, current = _current(db, token, {dbsc.bound_cookie_name(): cookie})
    assert current is not None


def test_stolen_long_cookie_without_bound_cookie_is_rejected_in_enforce(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-stolen@example.com")
    _bind(db, record, token, Device())
    _age_binding(db, record)
    request, current = _current(db, token)
    assert current is None
    assert request.state.auth_block_reason == dbsc.BLOCK_REASON
    db.refresh(record)
    assert record.revoked_at is not None and record.revoked_reason == "dbsc_missing"
    with pytest.raises(HTTPException) as exc:
        get_current_user(request, None)
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "device_binding_required"
    assert dbsc.metric_totals()["rejected"] == 1


def test_missing_cookie_is_only_measured_in_monitor(db):
    _user, record, token = _setup(db, "dbsc-monitor@example.com")
    _bind(db, record, token, Device())
    _age_binding(db, record)
    for _ in range(3):
        _request_, current = _current(db, token)
        assert current is not None
    db.refresh(record)
    assert record.revoked_at is None
    # Höchstens einmal je Sitzung und Cookie-Lebensdauer gezählt
    assert dbsc.metric_totals()["would_reject"] == 1


def _expired_cookie(record) -> str:
    payload = json.dumps({"sid": str(record.id), "dsid": record.dbsc_session_id, "exp": int(datetime.now(UTC).timestamp()) - 5}).encode()
    import hashlib
    import hmac

    signature = hmac.new(dbsc._cookie_keys()[0], payload, hashlib.sha256).digest()
    return f"{dbsc._b64(payload)}.{dbsc._b64(signature)}"


def test_expired_short_cookie_monitor_vs_enforce(db, monkeypatch):
    _user, record, token = _setup(db, "dbsc-expired@example.com")
    _bind(db, record, token, Device())
    _age_binding(db, record)
    cookies = {dbsc.bound_cookie_name(): _expired_cookie(record)}
    _request_, current = _current(db, token, cookies)
    assert current is not None  # monitor: weiter angemeldet
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    request, current = _current(db, token, cookies)
    assert current is None and request.state.auth_block_reason == dbsc.BLOCK_REASON


def test_cookie_of_another_session_does_not_count(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-swap-a@example.com")
    _user_b, record_b, token_b = _setup(db, "dbsc-swap-b@example.com")
    _bind(db, record, token, Device())
    # Jede Anfrage bindet den Mandanten ihres Kontos; im Test zurück in den Systemkontext
    _system(db)
    cookie_b = _bind(db, record_b, token_b, Device())
    _system(db)
    _age_binding(db, record)
    _request_, current = _current(db, token, {dbsc.bound_cookie_name(): cookie_b})
    assert current is None


def test_grace_right_after_binding(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-grace@example.com")
    _bind(db, record, token, Device())
    # Anfragen, die vor dem ersten Kurzzeit-Cookie losgingen
    _request_, current = _current(db, token)
    assert current is not None


def test_off_ignores_existing_bindings(db, monkeypatch):
    _user, record, token = _setup(db, "dbsc-rollback@example.com")
    _bind(db, record, token, Device())
    _age_binding(db, record)
    monkeypatch.setattr(settings, "auth_dbsc", "off")
    _request_, current = _current(db, token)
    assert current is not None


def test_logout_clears_bound_cookie():
    response = Response()
    clear_session_cookies(response)
    names = [raw.split("=", 1)[0] for raw in response.headers.getlist("set-cookie")]
    assert dbsc.bound_cookie_name() in names


def test_session_check_reports_ended_reason(db, monkeypatch):
    """SSR-Prüfung (frontend/proxy.ts): /api/auth/session nennt den Grund, die Anmeldeseite zeigt ihn."""
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-session-route@example.com")
    _bind(db, record, token, Device())
    _age_binding(db, record)
    app = FastAPI()
    app.include_router(auth.router, prefix="/api/auth")
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.cookies.set(session_cookie_name(), token)
    response = client.get("/api/auth/session")
    assert response.status_code == 200
    assert response.json()["authenticated"] is False
    assert response.json()["ended_reason"] == "device_binding_required"


def test_routes_are_wired(db):
    app = FastAPI()
    app.include_router(auth.router, prefix="/api/auth")
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    assert client.post("/api/auth/dbsc/refresh").json() == {"continue": False}
    assert client.post("/api/auth/dbsc/register").status_code == 401


def test_bound_session_count(db):
    _user, record, token = _setup(db, "dbsc-count@example.com")
    before = dbsc.bound_session_count(db)
    _bind(db, record, token, Device())
    assert dbsc.bound_session_count(db) == before + 1
    db.get(AuthSession, record.id).revoked_at = datetime.now(UTC)
    db.commit()
    assert dbsc.bound_session_count(db) == before


def test_unbound_bridge_child_of_bound_parent_must_bind(db, monkeypatch):
    """Security-Review 1.14: über die Domain-Bridge entstünde aus einem mitgestohlenen Kurzzeit-Cookie
    sonst eine dauerhaft ungebundene Kind-Sitzung."""
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    user, parent, token = _setup(db, "dbsc-bridge@example.com")
    _bind(db, parent, token, Device())
    _system(db)
    child = sessions.create(db, user_id=user.id, tenant_id=user.tenant_id, mfa=False, amr=["bridge", "pwd"], parent_id=parent.id,
                            expires_at=parent.expires_at)
    db.flush()
    child_token = create_session_token(user.id, sid=str(child.id))
    _request_, current = _current(db, child_token)
    assert current is not None  # Schonfrist: der Browser registriert auf der eigenen Domain
    _system(db)
    child.created_at = datetime.now(UTC) - timedelta(minutes=5)
    db.commit()
    request, current = _current(db, child_token)
    assert current is None and request.state.auth_block_reason == dbsc.BLOCK_REASON
    _system(db)
    db.refresh(child)
    assert child.revoked_reason == "dbsc_missing"


def test_child_binding_itself_is_fine(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    user, parent, token = _setup(db, "dbsc-bridge-ok@example.com")
    _bind(db, parent, token, Device())
    _system(db)
    child = sessions.create(db, user_id=user.id, tenant_id=user.tenant_id, mfa=False, amr=["bridge"], parent_id=parent.id,
                            expires_at=parent.expires_at)
    db.flush()
    child_token = create_session_token(user.id, sid=str(child.id))
    cookie = _bind(db, child, child_token, Device())
    _system(db)
    child.created_at = child.dbsc_bound_at = datetime.now(UTC) - timedelta(minutes=5)
    db.commit()
    _request_, current = _current(db, child_token, {dbsc.bound_cookie_name(): cookie})
    assert current is not None


def test_skipped_refresh_rejects_without_revoking(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-skipped@example.com")
    _bind(db, record, token, Device())
    _age_binding(db, record)
    request = _request(token, headers={"Secure-Session-Skipped": f'server_error;session_identifier="{record.dbsc_session_id}"'})
    assert get_optional_current_user(request=request, db=db, session_cookie=None) is None
    _system(db)
    db.refresh(record)
    assert record.revoked_at is None


def test_redis_outage_on_refresh_is_503_not_failure(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-redis@example.com")
    device = Device()
    _bind(db, record, token, device)
    challenge = _challenge_from_403(_refresh(db, record, token))

    class Broken:
        def getdel(self, _key):
            raise RedisError("down")

    monkeypatch.setattr(dbsc, "_redis", lambda: Broken())
    with pytest.raises(HTTPException) as exc:
        _refresh(db, record, token, proof=device.proof(challenge, with_jwk=False))
    assert exc.value.status_code == 503
    _system(db)
    db.refresh(record)
    assert record.revoked_at is None and record.dbsc_bound_at is not None


# ── WebSocket-Aufbau (Querreview 1.14, Fund 6a) ──────────────────────────────────────────────


def _ws_user(db, token: str, cookies: dict | None = None):
    from app.api.routes.collaboration_ws import _authenticate_in

    return _authenticate_in(db, token, connection=_request(token, cookies=cookies, path="/api/ws/protocols/x"))


def test_websocket_handshake_without_bound_cookie_is_refused_in_enforce_without_revoking(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-ws-stolen@example.com")
    cookie = _bind(db, record, token, Device())
    _age_binding(db, record)
    _system(db)
    assert _ws_user(db, token) is None
    db.refresh(record)
    # Abgewiesen, aber nicht widerrufen (Handshake kann nicht erneuert werden)
    assert record.revoked_at is None
    # Neuverbinden des Editors: Zähler und Ereignis nur einmal je Sitzung und Cookie-Lebensdauer
    _system(db)
    assert _ws_user(db, token) is None
    assert dbsc.metric_totals()["rejected"] == 1
    _system(db)
    assert _ws_user(db, token, {dbsc.bound_cookie_name(): cookie}) is not None
    # Revalidierung offener Verbindungen (ohne Handshake) prüft nur die Sitzung
    _system(db)
    from app.api.routes.collaboration_ws import _authenticate_in

    assert _authenticate_in(db, token) is not None


def test_websocket_handshake_is_counted_in_monitor(db):
    _user, record, token = _setup(db, "dbsc-ws-monitor@example.com")
    _bind(db, record, token, Device())
    _age_binding(db, record)
    _system(db)
    assert _ws_user(db, token) is not None
    assert dbsc.metric_totals()["would_reject"] == 1


def test_websocket_handshake_of_unbound_session_is_unaffected_in_enforce(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, _record, token = _setup(db, "dbsc-ws-unbound@example.com")
    _system(db)
    assert _ws_user(db, token) is not None


def test_dbsc_refresh_is_exempt_from_maintenance():
    from app.core.maintenance_middleware import blocked_reason
    from app.services.maintenance_service import EffectiveState

    state = EffectiveState(full_active=True)
    assert blocked_reason(state, method="POST", path=dbsc.REFRESH_PATH, content_type="") is None
    assert blocked_reason(state, method="POST", path=dbsc.REGISTER_PATH, content_type="") == "maintenance"


def test_non_ascii_browser_session_id_terminates_instead_of_crashing(db, monkeypatch):
    """Ein Nicht-ASCII-Wert im Header ``Sec-Secure-Session-Id`` darf nicht als TypeError (500 +
    Fehlerprotokoll) enden: hmac.compare_digest verlangt für str reines ASCII."""
    monkeypatch.setattr(settings, "auth_dbsc", "enforce")
    _user, record, token = _setup(db, "dbsc-non-ascii@example.com")
    _bind(db, record, token, Device())
    response = _refresh(db, record, token, session_id="alt-sitzung-é-ü")
    assert response.status_code == 200
    assert json.loads(response.body) == {"continue": False}
    db.refresh(record)
    assert record.revoked_at is None and record.dbsc_bound_at is not None
