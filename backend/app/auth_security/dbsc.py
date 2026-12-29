"""Gerätegebundene Sitzungen (Device Bound Session Credentials, DBSC; 1.14, Bedrohungsmodell TM-17).

Ein gestohlenes Session-Cookie (Infostealer, Malware im Browserprofil) genügte bisher, um eine
Sitzung auf einem fremden Gerät weiterzuführen; die Sitzungsüberwachung (session_location.py)
erkennt nur einen Orts-/Netzwechsel. Mit DBSC erzeugt der Browser je Sitzung ein Schlüsselpaar, dessen
privater Schlüssel das Gerät nicht verlässt (TPM bzw. sicherer Speicher), und beweist alle paar Minuten,
dass er ihn noch hat. Das lange Session-Cookie allein reicht dann nicht mehr (Schalter ``enforce``).

Protokoll (W3C WebAppSec, Editor's Draft «Device Bound Session Credentials», Stand Nov. 2026):

1. Anmeldung bzw. Domain-Bridge (neue Sitzung): Antwort-Header
   ``Secure-Session-Registration: (ES256 RS256);path="/api/auth/dbsc/register";challenge="…"``.
   Die Challenge ist einmalig, an die Sitzung (``sid``) gebunden und liegt nur als Hash in Redis.
2. Browser mit DBSC: ``POST /api/auth/dbsc/register`` mit dem Beweis im Header
   ``Secure-Session-Response`` - ein JWT (``typ: dbsc+jwt``, ``alg`` ES256/RS256, öffentlicher
   Schlüssel als ``jwk`` im JWT-Header, ``jti`` = Challenge). Wir prüfen Signatur, Algorithmus,
   Challenge (GETDEL) und Sitzung, speichern den öffentlichen Schlüssel an der Sitzung (``auth_session``,
   Spalten ``dbsc_*``) und antworten mit den Sitzungsanweisungen (JSON: ``session_identifier``,
   ``refresh_url``, ``scope`` = dieser Host, ``credentials`` = Kurzzeit-Cookie) und setzen das
   Kurzzeit-Cookie ``__Host-hocx_bound`` (Standard 10 min).
3. Fehlt das Kurzzeit-Cookie, hält der Browser Anfragen an diesen Host zurück und ruft
   ``POST /api/auth/dbsc/refresh`` mit ``Sec-Secure-Session-Id`` auf. Ohne (gültigen) Beweis
   antworten wir 403 mit ``Secure-Session-Challenge: "…";id="…"``; der Browser signiert die
   Challenge mit dem gespeicherten Schlüssel, wir prüfen gegen den GESPEICHERTEN Schlüssel (nie den
   aus dem Header) und setzen ein neues Kurzzeit-Cookie.

Schalter ``AUTH_DBSC`` (``settings.auth_dbsc``):

- ``off``: keine Registrierung, keine Prüfung; Refresh/Registrierung beenden die Browser-Sitzung
  (``continue: false``). Bindungen bleiben gespeichert, wirken aber nicht.
- ``monitor`` (Standard 1.14): registrieren, erneuern, messen - nie abmelden. Eine gebundene Sitzung
  ohne gültiges Kurzzeit-Cookie zählt als «wäre abgewiesen»; ein gescheiterter Beweis löst nur die
  Bindung (die Sitzung läuft ungebunden weiter).
- ``enforce``: eine gebundene Sitzung gilt nur mit gültigem Kurzzeit-Cookie derselben Sitzung; fehlt
  es oder scheitert der Beweis, endet die Sitzung (Widerruf, ``revoked_reason`` ``dbsc_missing`` bzw.
  ``dbsc_failed``) und die Person meldet sich neu an (403 ``device_binding_required``, Login-Hinweis).

Browser ohne DBSC registrieren nie; ihre Sitzungen bleiben ungebunden und laufen wie bisher
(Sitzungsüberwachung, Inaktivität). Kurz nach der Bindung (``_BIND_GRACE``) sind Anfragen ohne
Kurzzeit-Cookie noch erlaubt: der Browser registriert im Hintergrund, während die Seite schon lädt.

Messung (``/admin/system``, Prüfung ``session_binding``): Tageszähler in Redis (``dbsc:metric:*``,
15 Tage) und die Zahl aktiver gebundener Sitzungen.

WebSocket (Live-Editor, ``collaboration_ws.py``): geprüft wird beim Aufbau mit den Cookies des
Handshakes (``request_allowed(..., revoke=False)``). Im Modus ``enforce`` wird der Aufbau ohne
gültiges Kurzzeit-Cookie abgewiesen (Close 4401, der Client verbindet mit Backoff neu), die Sitzung
aber nicht widerrufen: ein Handshake kann nicht wie eine normale Anfrage vom Browser zurückgehalten
und erneuert werden, nach längerer Ruhe ist das Kurzzeit-Cookie regulär abgelaufen. Die nächste
REST-Anfrage erneuert es, danach gelingt der Aufbau. ``monitor`` zählt auch hier «wäre abgewiesen».

Grenzen: Plattform-Admin-Sitzungen (``hocx_admin_session``, ohne Register) sind nicht gebunden; eine
offene WebSocket-Verbindung prüft danach (alle 30 s) nur noch die Sitzung selbst, nicht erneut das
Kurzzeit-Cookie - eine wegen DBSC widerrufene Sitzung beendet sie damit spätestens nach dieser
Frist; eigene Domains registrieren je Kind-Sitzung der Domain-Bridge eigenständig.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import HTTPException, Request, Response
from starlette.requests import HTTPConnection
from fastapi.responses import JSONResponse
from redis import RedisError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings

logger = logging.getLogger(__name__)

OFF, MONITOR, ENFORCE = "off", "monitor", "enforce"
REGISTER_PATH = "/api/auth/dbsc/register"
REFRESH_PATH = "/api/auth/dbsc/refresh"
ALGORITHMS = ("ES256", "RS256")
PROOF_TYP = "dbsc+jwt"

# Header nach dem aktuellen Entwurf (Chrome ab DBSC-Start). Die frühen Namen aus dem Origin Trial
# (Sec-Session-*) werden bewusst nicht angeboten: Browser mit diesem Stand bleiben ungebunden.
REGISTRATION_HEADER = "Secure-Session-Registration"
CHALLENGE_HEADER = "Secure-Session-Challenge"
RESPONSE_HEADER = "secure-session-response"
SESSION_ID_HEADER = "sec-secure-session-id"

# Grund in request.state.auth_block_reason und Fehlercode für das Frontend (Login-Hinweis)
BLOCK_REASON = "device_binding_required"

_CHALLENGE_PREFIX = "dbsc:challenge:"
_METRIC_PREFIX = "dbsc:metric:"
_SEEN_PREFIX = "dbsc:seen:"
_REGISTER_CHALLENGE_TTL = 300
_REFRESH_CHALLENGE_TTL = 120
_METRIC_TTL_DAYS = 15
# Zeitstempel im Beweis (falls vorhanden): höchstens so weit von der Serverzeit entfernt
_IAT_SKEW_SECONDS = 600
# Kurzzeit-Cookie gilt serverseitig etwas länger als im Browser (laufende Anfragen beim Ablauf)
_COOKIE_GRACE_SECONDS = 60
# Nach der Bindung: Anfragen, die vor dem ersten Kurzzeit-Cookie losgingen
_BIND_GRACE = timedelta(seconds=60)
# Kind-Sitzung der Domain-Bridge einer gebundenen Sitzung: so lange darf sie ungebunden sein, bis der
# Browser auf der eigenen Domain registriert hat (Security-Review 1.14)
_CHILD_BIND_GRACE = timedelta(minutes=2)
SKIPPED_HEADER = "secure-session-skipped"
_MAX_PROOF_LENGTH = 16 * 1024
_PRIVATE_JWK_MEMBERS = frozenset({"d", "p", "q", "dp", "dq", "qi", "oth", "k"})

METRICS = ("registered", "registration_failed", "refreshed", "refresh_failed", "would_reject", "rejected")


class ProofError(ValueError):
    """Beweis ungültig (Signatur, Algorithmus, Schlüssel, Challenge, Zeit) - kuratiert, kein Bug."""


def mode() -> str:
    value = (settings.auth_dbsc or MONITOR).strip().lower()
    return value if value in (OFF, MONITOR, ENFORCE) else MONITOR


def bound_cookie_name() -> str:
    """Host-only mit ``__Host-``-Präfix, sobald Cookies ``Secure`` sind (wie das Session-Cookie)."""
    return "__Host-hocx_bound" if settings.auth_secure_cookies else "hocx_bound"


def _now() -> datetime:
    return datetime.now(UTC)


def _redis():
    from app.core.redis_client import get_redis_sync

    return get_redis_sync()


# ── Messung ───────────────────────────────────────────────────────────────────────────────


def count(metric: str, *, sid: object | None = None) -> None:
    """Tageszähler (best effort: ein Redis-Ausfall darf keine Anfrage scheitern lassen). Mit ``sid``
    zählt eine Sitzung höchstens einmal je Cookie-Lebensdauer (z. B. «wäre abgewiesen»)."""
    try:
        client = _redis()
        if sid is not None and not client.set(f"{_SEEN_PREFIX}{metric}:{sid}", "1", nx=True, ex=settings.auth_dbsc_cookie_seconds):
            return
        key = f"{_METRIC_PREFIX}{metric}:{_now().date().isoformat()}"
        pipe = client.pipeline()
        pipe.incr(key)
        pipe.expire(key, _METRIC_TTL_DAYS * 86400)
        pipe.execute()
    except RedisError:
        logger.warning("DBSC-Messung nicht gespeichert (%s)", metric)


def metric_totals(days: int = 7) -> dict[str, int]:
    today = _now().date()
    keys = [(metric, f"{_METRIC_PREFIX}{metric}:{(today - timedelta(days=offset)).isoformat()}") for metric in METRICS for offset in range(days)]
    values = _redis().mget([key for _metric, key in keys])
    totals = dict.fromkeys(METRICS, 0)
    for (metric, _key), value in zip(keys, values, strict=True):
        totals[metric] += int(value or 0)
    return totals


# Auswertung der Messphase (1.20, Register TM-17): Grundlage für den Betreiberentscheid «erzwingen».
# Zwei volle Wochen Messung, genug gebundene Sitzungen und nur Einzelfälle bei «wäre abgewiesen» bzw.
# gescheiterten Erneuerungen. Die Werte sind bewusst vorsichtig; umgeschaltet wird nie automatisch.
READINESS_DAYS = 14
READINESS_MIN_REGISTERED = 5
READINESS_MIN_REFRESHED = 50
READINESS_MAX_WOULD_REJECT_RATE = 0.01
READINESS_MAX_REFRESH_FAILED_RATE = 0.02
READINESS_ABSOLUTE_ALLOWANCE = 3


def daily_metrics(days: int = READINESS_DAYS) -> list[dict[str, int]]:
    """Tageszähler der letzten ``days`` Tage (heute zuerst)."""
    today = _now().date()
    keys = [f"{_METRIC_PREFIX}{metric}:{(today - timedelta(days=offset)).isoformat()}" for offset in range(days) for metric in METRICS]
    values = _redis().mget(keys)
    result: list[dict[str, int]] = []
    for offset in range(days):
        chunk = values[offset * len(METRICS):(offset + 1) * len(METRICS)]
        result.append({metric: int(value or 0) for metric, value in zip(METRICS, chunk, strict=True)})
    return result


def readiness(days: list[dict[str, int]] | None = None, *, current_mode: str | None = None) -> dict[str, int | str]:
    """Ist die Messphase so weit, dass der Betreiber ``AUTH_DBSC=enforce`` setzen kann?

    ``verdict``: ``enforced`` (läuft schon), ``off`` (keine Messung), ``collecting`` (noch nicht an
    jedem der 14 Tage Messwerte; die Zähler kann jeder Dienst mit Redis-Zugang verändern - darum nur eine
    Empfehlung), ``too_little_data`` (zu wenige gebundene Sitzungen),
    ``not_ready`` (zu viele «wäre abgewiesen» bzw. gescheiterte Erneuerungen - erst klären),
    ``ready`` (Umschalten empfohlen, RUNBOOK «Gerätegebundene Sitzungen»)."""
    current_mode = current_mode or mode()
    days = daily_metrics() if days is None else days
    totals = {metric: sum(day.get(metric, 0) for day in days) for metric in METRICS}
    # Tage mit Messwerten (nicht der Abstand zum ersten Tag: eine einzelne alte Messung genügt nicht)
    measured_days = sum(1 for day in days if day.get("registered", 0) or day.get("refreshed", 0))
    refreshed = totals["refreshed"]
    would_reject_limit = max(READINESS_ABSOLUTE_ALLOWANCE, int(refreshed * READINESS_MAX_WOULD_REJECT_RATE))
    failed_limit = max(READINESS_ABSOLUTE_ALLOWANCE, int(refreshed * READINESS_MAX_REFRESH_FAILED_RATE))
    if current_mode == ENFORCE:
        verdict = "enforced"
    elif current_mode == OFF:
        verdict = "off"
    elif measured_days < READINESS_DAYS:
        verdict = "collecting"
    elif totals["registered"] < READINESS_MIN_REGISTERED or refreshed < READINESS_MIN_REFRESHED:
        verdict = "too_little_data"
    elif totals["would_reject"] > would_reject_limit or totals["refresh_failed"] > failed_limit:
        verdict = "not_ready"
    else:
        verdict = "ready"
    return {
        "verdict": verdict, "measuredDays": measured_days, "requiredDays": READINESS_DAYS,
        "registered": totals["registered"], "refreshed": refreshed, "refreshFailed": totals["refresh_failed"],
        "wouldReject": totals["would_reject"],
    }


def bound_session_count(db: Session) -> int:
    """Aktive gebundene Sitzungen (Systemkontext des Systemstatus; liefert nur eine Anzahl)."""
    from app.models import AuthSession

    now = _now()
    return int(db.scalar(
        select(func.count()).select_from(AuthSession).where(
            AuthSession.dbsc_bound_at.is_not(None), AuthSession.revoked_at.is_(None), AuthSession.expires_at > now,
        )
    ) or 0)


# ── Challenges (einmalig, nur der Hash in Redis) ──────────────────────────────────────────────


def _challenge_key(challenge: str) -> str:
    return _CHALLENGE_PREFIX + hashlib.sha256(challenge.encode("utf-8")).hexdigest()


def _issue_challenge(purpose: str, sid: uuid.UUID, ttl: int) -> str:
    challenge = secrets.token_urlsafe(32)
    _redis().set(_challenge_key(challenge), json.dumps({"purpose": purpose, "sid": str(sid)}), ex=ttl)
    return challenge


def _consume_challenge(challenge: object, purpose: str, sid: uuid.UUID) -> bool:
    if not isinstance(challenge, str) or not challenge or len(challenge) > 256:
        return False
    try:
        raw = _redis().getdel(_challenge_key(challenge))
    except RedisError as exc:
        # Ausfall ist kein gescheiterter Beweis: 503, der Browser versucht es später erneut
        raise HTTPException(status_code=503, detail="Gerätebindung derzeit nicht prüfbar") from exc
    if not raw:
        return False
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return False
    return data.get("purpose") == purpose and data.get("sid") == str(sid)


# ── Registrierung anbieten ───────────────────────────────────────────────────────────────────


def offer_registration(response: Response | None, record) -> None:
    """Neue Sitzung (Anmeldung, Domain-Bridge): Browser mit DBSC zur Bindung einladen. Ohne Redis
    keine Einladung (die Sitzung bleibt ungebunden, wie in einem Browser ohne DBSC)."""
    if response is None or record is None or mode() == OFF:
        return
    try:
        challenge = _issue_challenge("register", record.id, _REGISTER_CHALLENGE_TTL)
    except RedisError:
        logger.warning("DBSC-Registrierung nicht angeboten (Redis nicht erreichbar)")
        return
    algorithms = " ".join(ALGORITHMS)
    response.headers.append(REGISTRATION_HEADER, f'({algorithms});path="{REGISTER_PATH}";challenge="{challenge}"')


# ── Kurzzeit-Cookie ──────────────────────────────────────────────────────────────────────────


def _cookie_keys() -> list[bytes]:
    # Eigener, abgeleiteter Schlüssel: ein Session-Token gilt nie als Kurzzeit-Cookie und umgekehrt
    return [hmac.new(secret.encode("utf-8"), b"hocx dbsc bound cookie v1", hashlib.sha256).digest()
            for secret in (settings.auth_secret, settings.auth_secret_previous) if secret]


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _make_cookie_value(record) -> str:
    exp = int((_now() + timedelta(seconds=settings.auth_dbsc_cookie_seconds + _COOKIE_GRACE_SECONDS)).timestamp())
    payload = json.dumps({"sid": str(record.id), "dsid": record.dbsc_session_id, "exp": exp}, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(_cookie_keys()[0], payload, hashlib.sha256).digest()
    return f"{_b64(payload)}.{_b64(signature)}"


def cookie_matches(value: str | None, record) -> bool:
    """Gültiges Kurzzeit-Cookie genau dieser gebundenen Sitzung (Signatur, Ablauf, sid, DBSC-ID)."""
    if not value or "." not in value or len(value) > 1024 or not record.dbsc_session_id:
        return False
    payload_b64, signature_b64 = value.strip('"').split(".", 1)
    try:
        payload, signature = _unb64(payload_b64), _unb64(signature_b64)
        if not any(hmac.compare_digest(hmac.new(key, payload, hashlib.sha256).digest(), signature) for key in _cookie_keys()):
            return False
        data = json.loads(payload.decode("utf-8"))
        return (
            isinstance(data, dict)
            and int(data.get("exp", 0)) >= int(_now().timestamp())
            and data.get("sid") == str(record.id)
            and hmac.compare_digest(str(data.get("dsid", "")), record.dbsc_session_id)
        )
    except (ValueError, TypeError, UnicodeDecodeError):
        return False


def _cookie_attributes() -> str:
    parts = ["Path=/", "HttpOnly", "SameSite=Lax"]
    if settings.auth_secure_cookies:
        parts.insert(1, "Secure")
    return "; ".join(parts)


def _set_bound_cookie(response: Response, record) -> None:
    response.set_cookie(
        key=bound_cookie_name(), value=_make_cookie_value(record), httponly=True, secure=settings.auth_secure_cookies,
        samesite="lax", max_age=settings.auth_dbsc_cookie_seconds, path="/",
    )


def clear_bound_cookie(response: Response) -> None:
    response.delete_cookie(bound_cookie_name(), path="/", secure=settings.auth_secure_cookies, httponly=True, samesite="lax")


def _instructions(record) -> dict:
    return {
        "session_identifier": record.dbsc_session_id,
        "refresh_url": REFRESH_PATH,
        # Nur dieser Host (Haupt- bzw. eigene Domain); Origin aus der Registrierungs-URL
        "scope": {"include_site": False},
        "credentials": [{"type": "cookie", "name": bound_cookie_name(), "attributes": _cookie_attributes()}],
    }


def _terminate(status_code: int = 200) -> JSONResponse:
    """Browser-Sitzung beenden (Anweisung ``continue: false``); unsere Sitzung bleibt unberührt."""
    return JSONResponse({"continue": False}, status_code=status_code)


# ── Beweis prüfen ─────────────────────────────────────────────────────────────────────────────


def _sf_string(value: str | None) -> str | None:
    """Wert eines Structured-Field-Strings (RFC 9651, ``"…"`` mit optionalen Parametern)."""
    if not value:
        return None
    value = value.strip()
    if not value.startswith('"'):
        return None
    out: list[str] = []
    index = 1
    while index < len(value):
        char = value[index]
        if char == "\\":
            if index + 1 >= len(value) or value[index + 1] not in '"\\':
                return None
            out.append(value[index + 1])
            index += 2
            continue
        if char == '"':
            return "".join(out)
        out.append(char)
        index += 1
    return None


def _public_key_from_jwk(jwk_data: object, alg: str):
    if not isinstance(jwk_data, dict) or _PRIVATE_JWK_MEMBERS & set(jwk_data):
        raise ProofError("jwk")
    try:
        if alg == "ES256":
            if jwk_data.get("kty") != "EC" or jwk_data.get("crv") != "P-256":
                raise ProofError("jwk")
            key = jwt.algorithms.ECAlgorithm.from_jwk(json.dumps(jwk_data))
            if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
                raise ProofError("jwk")
        else:
            if jwk_data.get("kty") != "RSA":
                raise ProofError("jwk")
            key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk_data))
            if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 2048:
                raise ProofError("jwk")
    except (jwt.InvalidKeyError, ValueError, TypeError, KeyError) as exc:
        raise ProofError("jwk") from exc
    return key


def _public_jwk(jwk_data: dict, alg: str) -> dict:
    members = ("kty", "crv", "x", "y") if alg == "ES256" else ("kty", "n", "e")
    return {name: jwk_data[name] for name in members}


def _proof_header(token: str) -> dict:
    if not token or len(token) > _MAX_PROOF_LENGTH:
        raise ProofError("format")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as exc:
        raise ProofError("format") from exc
    if header.get("alg") not in ALGORITHMS:
        # «none», HS256 & Co. nie (Schlüsselverwechslung)
        raise ProofError("alg")
    if header.get("typ") != PROOF_TYP:
        raise ProofError("typ")
    return header


def _verify(token: str, key, alg: str, expected_path: str) -> dict:
    try:
        claims = jwt.decode(
            token, key, algorithms=[alg],
            # iat/aud prüfen wir selbst: der Entwurf legt Format und Wert nicht fest
            options={"require": ["jti"], "verify_aud": False, "verify_iat": False, "verify_exp": True, "verify_nbf": True},
            leeway=_IAT_SKEW_SECONDS,
        )
    except jwt.InvalidTokenError as exc:
        raise ProofError("signature") from exc
    iat = claims.get("iat")
    if iat is not None:
        try:
            issued = int(iat)
        except (TypeError, ValueError) as exc:
            raise ProofError("iat") from exc
        if abs(int(_now().timestamp()) - issued) > _IAT_SKEW_SECONDS:
            raise ProofError("iat")
    aud = claims.get("aud")
    if aud is not None:
        if not isinstance(aud, str):
            raise ProofError("aud")
        try:
            path = urlsplit(aud).path
        except ValueError as exc:
            raise ProofError("aud") from exc
        if path.rstrip("/") != expected_path:
            raise ProofError("aud")
    return claims


def _peek_jti(token: str) -> object:
    """Nur die Challenge-Kennung zum Nachschlagen lesen. Vertraut wird ihr nicht: refresh() prüft
    danach die Signatur mit dem bei der Registrierung gespeicherten Schlüssel der Sitzung (_verify);
    scheitert das, wird die Bindung gelöst bzw. die Sitzung beendet."""
    try:
        return jwt.decode(token, options={"verify_signature": False}).get("jti")  # nosemgrep: python.jwt.security.unverified-jwt-decode.unverified-jwt-decode -- nur Nachschlagen der Challenge, Signatur prüft refresh() danach mit dem Sitzungsschlüssel
    except jwt.InvalidTokenError:
        return None


def _session_for_request(db: Session, request: Request):
    """Sitzung aus dem langen Cookie (gleiche Prüfungen wie jede Anfrage, ohne die DBSC-Prüfung
    selbst und ohne Aktivität zu vermerken). None: keine gültige Sitzung im Register."""
    from app.core.security import session_token_from_cookies, validate_session_token

    validated = validate_session_token(db, session_token_from_cookies(request.cookies), touch=False)
    if validated is None or validated.record is None:
        return None
    if validated.has_mfa_factor and not validated.mfa_verified:
        return None
    return validated.record


def _record_event(record, outcome: str, reason: str) -> None:
    from app.auth_security import events

    events.record(
        event_type="session.binding_failed", outcome=outcome, user_id=record.user_id, tenant_id=record.tenant_id,
        session_id=record.id, details={"reason": reason[:40], "mode": mode()},
    )


def _unbind(record) -> None:
    record.dbsc_session_id = None
    record.dbsc_public_jwk = None
    record.dbsc_alg = None
    record.dbsc_bound_at = None
    record.dbsc_refreshed_at = None


def _fail_bound_session(db: Session, record, reason: str) -> JSONResponse:
    """Beweis einer gebundenen Sitzung gescheitert: monitor löst nur die Bindung, enforce beendet
    die Sitzung (Nutzer-Entscheid 3). Beide Male beendet der Browser seine DBSC-Sitzung."""
    from app.auth_security import sessions

    count("refresh_failed")
    if mode() == ENFORCE:
        sessions.revoke(db, [record.id], reason="dbsc_failed")
        db.commit()
        _record_event(record, "blocked", reason)
        response = _terminate(401)
        from app.core.security import clear_session_cookies

        clear_session_cookies(response)
        return response
    _unbind(record)
    db.commit()
    _record_event(record, "info", reason)
    response = _terminate()
    clear_bound_cookie(response)
    return response


# ── Endpunkte ─────────────────────────────────────────────────────────────────────────────────


def register(db: Session, request: Request) -> Response:
    if mode() == OFF:
        return _terminate()
    record = _session_for_request(db, request)
    if record is None:
        return _terminate(401)
    token = _sf_string(request.headers.get(RESPONSE_HEADER))
    try:
        if token is None:
            raise ProofError("missing")
        header = _proof_header(token)
        alg = header["alg"]
        jwk_data = header.get("jwk")
        key = _public_key_from_jwk(jwk_data, alg)
        # Erst die Signatur, dann die Challenge verbrauchen: ein fremder Beweis verbraucht nichts
        claims = _verify(token, key, alg, REGISTER_PATH)
        if not _consume_challenge(claims.get("jti"), "register", record.id):
            raise ProofError("challenge")
    except ProofError as exc:
        count("registration_failed")
        logger.info("DBSC-Registrierung abgelehnt: %s", exc)
        return _terminate(400)
    if record.dbsc_bound_at is not None:
        # Eine Sitzung wird nie umgebunden (sonst übernähme ein gestohlenes Cookie die Bindung)
        count("registration_failed")
        return _terminate(409)
    now = _now()
    record.dbsc_session_id = secrets.token_urlsafe(24)
    record.dbsc_public_jwk = _public_jwk(jwk_data, alg)
    record.dbsc_alg = alg
    record.dbsc_bound_at = now
    record.dbsc_refreshed_at = now
    db.commit()
    count("registered")
    response = JSONResponse(_instructions(record))
    _set_bound_cookie(response, record)
    return response


def refresh(db: Session, request: Request) -> Response:
    if mode() == OFF:
        return _terminate()
    record = _session_for_request(db, request)
    if record is None:
        # Sitzung beendet/abgelaufen: der Browser beendet seine DBSC-Sitzung, die Anfrage läuft
        # ohne Kurzzeit-Cookie weiter und landet regulär bei der Anmeldung
        return _terminate(401)
    session_identifier = _sf_string(request.headers.get(SESSION_ID_HEADER))
    if (
        record.dbsc_bound_at is None
        or not record.dbsc_session_id
        or not session_identifier
        # Als Bytes vergleichen: der Header ist browserseitig frei, compare_digest wirft bei Nicht-ASCII-str TypeError
        or not hmac.compare_digest(session_identifier.encode("utf-8"), record.dbsc_session_id.encode("utf-8"))
    ):
        # Veraltete DBSC-Sitzung des Browsers (z. B. nach Abmelden und neuer Anmeldung): nur diese
        # beenden, nie die aktuelle Sitzung bestrafen
        return _terminate()
    token = _sf_string(request.headers.get(RESPONSE_HEADER))
    if token is None or not _consume_challenge(_peek_jti(token), "refresh", record.id):
        # Kein Beweis oder Challenge unbekannt/abgelaufen: neue Challenge, der Browser signiert erneut
        try:
            challenge = _issue_challenge("refresh", record.id, _REFRESH_CHALLENGE_TTL)
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Erneuerung der Gerätebindung derzeit nicht möglich") from exc
        response = JSONResponse({"detail": "challenge"}, status_code=403)
        response.headers[CHALLENGE_HEADER] = f'"{challenge}";id="{record.dbsc_session_id}"'
        return response
    try:
        header = _proof_header(token)
        alg = record.dbsc_alg
        if header["alg"] != alg:
            raise ProofError("alg")
        # Schlüssel nur aus der Sitzung, nie aus dem Beweis
        key = _public_key_from_jwk(record.dbsc_public_jwk, alg)
        _verify(token, key, alg, REFRESH_PATH)
    except ProofError as exc:
        logger.info("DBSC-Erneuerung abgelehnt: %s", exc)
        return _fail_bound_session(db, record, str(exc))
    record.dbsc_refreshed_at = _now()
    db.commit()
    count("refreshed")
    response = JSONResponse(_instructions(record))
    _set_bound_cookie(response, record)
    return response


# ── Prüfung jeder angemeldeten Anfrage ───────────────────────────────────────────────────────


def request_allowed(db: Session, request: HTTPConnection | None, record, *, revoke: bool = True) -> bool:
    """Gebundene Sitzung: gültiges Kurzzeit-Cookie derselben Sitzung? monitor misst nur, enforce
    beendet die Sitzung ohne. Ungebundene Sitzungen (Browser ohne DBSC) sind nie betroffen - ausser
    der Kind-Sitzung einer gebundenen Sitzung (Domain-Bridge): sie muss sich selbst binden, sonst
    machte ein kurz gültiges, mitgestohlenes Kurzzeit-Cookie über die Bridge eine dauerhaft
    ungebundene Sitzung (Security-Review 1.14).

    ``request`` ist eine HTTP-Anfrage oder der Handshake eines WebSockets. ``revoke=False``
    (WebSocket-Aufbau): in enforce nur abweisen, die Sitzung nicht widerrufen (Modul-Docstring)."""
    if request is None or record is None:
        return True
    current = mode()
    if current == OFF:
        return True
    if record.dbsc_bound_at is None:
        if not _unbound_child_of_bound_parent(db, record):
            return True
        reason = "child_unbound"
    else:
        if cookie_matches(request.cookies.get(bound_cookie_name()), record):
            return True
        if bound_cookie_name() not in request.cookies and _now() - record.dbsc_bound_at < _BIND_GRACE:
            return True
        reason = "cookie_missing"
    if current == MONITOR:
        count("would_reject", sid=record.id)
        return True
    if not revoke:
        # Der Live-Editor verbindet nach einer Abweisung mit Backoff neu: Zähler und Ereignis höchstens
        # einmal je Sitzung und Cookie-Lebensdauer (Security-Review: sonst bis zu ~240 Ereignisse je
        # Stunde und Tab im versiegelten auth_event)
        if _first_in_window(f"ws_blocked:{record.id}"):
            count("rejected")
            _record_event(record, "blocked", f"ws_{reason}")
        return False
    count("rejected")
    request.state.auth_block_reason = BLOCK_REASON
    if request.headers.get(SKIPPED_HEADER) and reason == "cookie_missing":
        # Browser meldet eine ausgefallene Erneuerung (Server-/Netzfehler): abweisen, aber die
        # Sitzung nicht widerrufen - ein Ausfall von Redis oder ein Deploy meldet niemanden ab
        _record_event(record, "blocked", "refresh_skipped")
        return False
    from app.auth_security import sessions

    sessions.revoke(db, [record.id], reason="dbsc_missing")
    db.commit()
    _record_event(record, "blocked", reason)
    return False


def _first_in_window(name: str) -> bool:
    """True beim ersten Mal je Cookie-Lebensdauer (Redis SET NX); bei einem Redis-Ausfall True."""
    try:
        return bool(_redis().set(f"{_SEEN_PREFIX}{name}", "1", nx=True, ex=settings.auth_dbsc_cookie_seconds))
    except RedisError:
        return True


def _unbound_child_of_bound_parent(db: Session, record) -> bool:
    if record.parent_id is None or _now() - record.created_at < _CHILD_BIND_GRACE:
        return False
    from app.models import AuthSession

    # Die Eltern-Session hat sessions.validate eben geladen (Identity-Map, keine weitere Abfrage)
    parent = db.get(AuthSession, record.parent_id)
    return parent is not None and parent.dbsc_bound_at is not None
