"""Anmeldung nach richtigem Passwort am zweiten Faktor nicht abgeschlossen (1.10).

Ereignis ``login.mfa.incomplete`` (Ergebnis ``info``) mit ``details.reason``:

- ``wrong_code``: falscher TOTP-Code nach richtigem Passwort,
- ``passkey_failed``: Passkey-Prüfung gescheitert,
- ``abandoned``: Login-Ticket ohne erfolgreichen zweiten Faktor abgelaufen (Abbruch),

dazu ``known_device`` (Gerät dem Konto bekannt) und ``factor``. Bewusst **neutral** (Entscheid
2026-12-01): Abbrechen beim zweiten Faktor passiert allen ab und zu. Darum Ergebnis ``info`` statt
``failure`` - das Ereignis zählt in keiner Alarmregel (``threats.py``), keinem Vorfall, keiner
Warnfarbe und keinem Fehlversuch-Zähler. Die bestehenden Ereignisse ``login.mfa.totp``/``passkey``
mit ``failure`` (Regel account_attack, Sperren) bleiben unverändert daneben bestehen.

Abbruch-Erkennung: Beim Ausstellen eines Login-Tickets mit Faktor merkt sich Redis einen Eintrag
unter dem Hash des Tickets (nie das Ticket selbst) mit Ablaufzeit und den Pseudonymen des Requests.
Ein erfolgreicher Abschluss entfernt ihn; was nach Ablauf übrig ist, meldet der Job
``auth_mfa_abandoned`` als ``abandoned``. Fällt Redis aus, fehlt höchstens das Ereignis - die
Anmeldung selbst ist nie betroffen.

Mail (``security.mfa_not_completed``, Kategorie ``security_logins``, abschaltbar) nur im klaren
Fall: mindestens ``NOTICE_THRESHOLD`` falsche Codes/Passkey-Fehler nach richtigem Passwort von
einem unbekannten Gerät innerhalb von 24 h, höchstens einmal je Konto und Woche. Ein Abbruch allein
löst nie eine Mail aus. Keine Sperre und kein Passwort-Reset über das Bestehende hinaus.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import asdict

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth_security import context as request_context
from app.auth_security import events

_logger = logging.getLogger(__name__)

EVENT_TYPE = "login.mfa.incomplete"
REASONS = ("wrong_code", "passkey_failed", "abandoned")
FAILURE_REASONS = ("wrong_code", "passkey_failed")

NOTICE_THRESHOLD = 3
NOTICE_WINDOW_HOURS = 24
NOTICE_COOLDOWN_SECONDS = 7 * 24 * 3600

_PENDING_INDEX = "auth:mfa-pending"
_PENDING_PREFIX = "auth:mfa-pending:"
_NOTICE_PREFIX = "auth:mfa-notice:"
# Nach Ablauf des Tickets so lange warten, bis ein Abschluss in letzter Sekunde sicher durch ist
_GRACE_SECONDS = 30
# Der Eintrag selbst lebt länger als das Ticket, damit der Job ihn nach Ausfällen noch findet
_RECORD_EXTRA_SECONDS = 24 * 3600
_SWEEP_BATCH = 500
# Einträge, die so lange überfällig sind, verwirft track() ohne Ereignis (Obergrenze der Merkliste,
# falls der Job länger steht; die Daten-Hashes sind dann ohnehin abgelaufen)
_STALE_SECONDS = 2 * 24 * 3600
_INCR_IF_EXISTS = "if redis.call('EXISTS', KEYS[1]) == 1 then return redis.call('HINCRBY', KEYS[1], 'failures', 1) end return 0"
# Gespeicherte Request-Merkmale (nur Pseudonyme/grobe Angaben, keine IP)
_CTX_FIELDS = ("net_hash", "ip_hash", "private", "user_agent_family", "host", "host_kind", "endpoint", "country")


def _redis():
    from app.core.redis_client import get_redis_sync

    return get_redis_sync()


def _digest(ticket: str) -> str:
    return hashlib.sha256(f"hocx mfa pending v1:{ticket}".encode()).hexdigest()[:32]


def _known(risk_context: dict | None) -> bool:
    """Gerät bekannt laut Passwortphase. Fehlt die Angabe, gilt das Gerät als unbekannt."""
    return bool((risk_context or {}).get("known_device"))


def track(ticket: str, *, user_id: int, tenant_id: int, factor: str | None, risk_context: dict | None, ttl_seconds: int) -> None:
    """Login-Ticket mit Faktor ausgestellt: für die Abbruch-Erkennung vormerken."""
    try:
        ctx = request_context.current()
        expires = int(time.time()) + int(ttl_seconds) + _GRACE_SECONDS
        record = {
            "user_id": int(user_id), "tenant_id": int(tenant_id), "factor": factor, "known_device": _known(risk_context),
            "ctx": {key: value for key, value in asdict(ctx).items() if key in _CTX_FIELDS},
        }
        digest = _digest(ticket)
        pipe = _redis().pipeline()
        pipe.hset(f"{_PENDING_PREFIX}{digest}", mapping={"data": json.dumps(record), "failures": 0})
        pipe.expire(f"{_PENDING_PREFIX}{digest}", int(ttl_seconds) + _RECORD_EXTRA_SECONDS)
        pipe.zadd(_PENDING_INDEX, {digest: expires})
        pipe.zremrangebyscore(_PENDING_INDEX, "-inf", int(time.time()) - _STALE_SECONDS)
        pipe.execute()
    except Exception:  # noqa: BLE001 - Redis-Ausfall darf die Anmeldung nie verhindern
        _logger.warning("mfa_incomplete.track fehlgeschlagen", exc_info=True)


def completed(ticket: str) -> None:
    """Zweiter Faktor bestanden (Ticket verbraucht): kein Abbruch."""
    try:
        digest = _digest(ticket)
        pipe = _redis().pipeline()
        pipe.zrem(_PENDING_INDEX, digest)
        pipe.delete(f"{_PENDING_PREFIX}{digest}")
        pipe.execute()
    except Exception:  # noqa: BLE001
        _logger.warning("mfa_incomplete.completed fehlgeschlagen", exc_info=True)


def failed(*, ticket: str, user_id: int, tenant_id: int, reason: str, factor: str, risk_context: dict | None) -> None:
    """Falscher Code bzw. Passkey-Fehler nach richtigem Passwort: Ereignis, ggf. ruhiger Hinweis."""
    if reason not in FAILURE_REASONS:
        raise ValueError(f"unbekannter Grund: {reason}")
    known = _known(risk_context)
    try:
        # Nur einen bestehenden Eintrag erhöhen (Security-Review): sonst entstünde nach einem
        # Abschluss in einer parallelen Anfrage ein Schlüssel ohne Ablauf und ohne Merkliste
        _redis().eval(_INCR_IF_EXISTS, 1, f"{_PENDING_PREFIX}{_digest(ticket)}")
    except Exception:  # noqa: BLE001
        _logger.warning("mfa_incomplete.failed: Zähler nicht erhöht", exc_info=True)
    events.record(
        event_type=EVENT_TYPE, outcome="info", user_id=user_id, tenant_id=tenant_id,
        details={"reason": reason, "factor": factor, "known_device": known},
    )
    if not known:
        _maybe_notify(user_id)


def _count_unknown_failures(db: Session, user_id: int, tenant_id: int) -> int:
    return int(db.scalar(
        text(
            "SELECT count(*) FROM auth_event WHERE actor_user_id = :user_id AND tenant_id = :tenant_id AND event_type = :event_type "
            "AND ts > now() - make_interval(hours => :hours) AND details->>'reason' = ANY(:reasons) "
            "AND coalesce((details->>'known_device')::boolean, false) = false"
        ),
        {"user_id": user_id, "tenant_id": tenant_id, "event_type": EVENT_TYPE, "hours": NOTICE_WINDOW_HOURS, "reasons": list(FAILURE_REASONS)},
    ) or 0)


def notify_if_due(session: Session, user_id: int) -> bool:
    """Hinweis-Mail anlegen, wenn die Schwelle erreicht ist und das Konto diese Woche noch keine
    bekam (ohne Commit). Liefert, ob eine Benachrichtigung angelegt wurde."""
    from app.auth_security import notify
    from app.models import AppUser

    user = session.get(AppUser, user_id)
    if user is None:
        return False
    count = _count_unknown_failures(session, user.id, user.tenant_id)
    if count < NOTICE_THRESHOLD:
        return False
    # Höchstens eine Mail je Konto und Woche (rollierend); der Dedupe-Schlüssel je Kalenderwoche
    # in notify hält zusätzlich, falls der Redis-Eintrag fehlt
    if not _redis().set(f"{_NOTICE_PREFIX}{user.id}", "1", nx=True, ex=NOTICE_COOLDOWN_SECONDS):
        return False
    ctx = request_context.current()
    notify.mfa_not_completed(session, user, count=count, device=ctx.user_agent_family, country=ctx.country)
    return True


def _maybe_notify(user_id: int) -> None:
    """Eigene Session (der Request endet mit 401 und Rollback). Unerwartete Fehler landen im
    Fehlerprotokoll, brechen den Ablauf aber nie ab."""
    from app.core.db import system_session
    from app.core.error_log import record_system_error

    with system_session("auth:mfa_incomplete_notice") as session:
        try:
            if notify_if_due(session, user_id):
                session.commit()
        except Exception as exc:  # noqa: BLE001 - Hinweis-Mail darf den Ablauf nie stören
            session.rollback()
            record_system_error(session, exc=exc)


def sweep(db: Session | None = None) -> dict:
    """Abgelaufene Tickets ohne Abschluss als ``abandoned`` melden (Job ``auth_mfa_abandoned``).

    ZREM entscheidet, welcher Lauf einen Eintrag meldet - auch bei zwei Workern nie doppelt."""
    redis = _redis()
    now = int(time.time())
    reported = 0
    while True:
        digests = redis.zrangebyscore(_PENDING_INDEX, "-inf", now, start=0, num=_SWEEP_BATCH)
        if not digests:
            break
        for digest in digests:
            if not redis.zrem(_PENDING_INDEX, digest):
                continue
            key = f"{_PENDING_PREFIX}{digest}"
            stored = redis.hgetall(key)
            redis.delete(key)
            if not stored or "data" not in stored:
                continue
            try:
                record = json.loads(stored["data"])
                failures = int(stored.get("failures") or 0)
                ctx_values = record.get("ctx") or {}
                ctx = request_context.RequestContext(
                    ip=None, request_id=None,
                    net_hash=ctx_values.get("net_hash"), ip_hash=ctx_values.get("ip_hash"), private=bool(ctx_values.get("private")),
                    user_agent_family=ctx_values.get("user_agent_family"), host=ctx_values.get("host"),
                    host_kind=ctx_values.get("host_kind"), endpoint=ctx_values.get("endpoint"), country=ctx_values.get("country"),
                )
                events.record(
                    event_type=EVENT_TYPE, outcome="info", user_id=int(record["user_id"]), tenant_id=int(record["tenant_id"]),
                    details={"reason": "abandoned", "factor": record.get("factor"), "known_device": bool(record.get("known_device")), "count": failures},
                    ctx=ctx,
                )
                reported += 1
            except (KeyError, TypeError, ValueError):
                _logger.warning("mfa_incomplete.sweep: Eintrag unlesbar")
        if len(digests) < _SWEEP_BATCH:
            break
    return {"abandoned": reported}


# ── Mein Profil › Sicherheitsaktivität ───────────────────────────────

# Was die Person über ihr eigenes Konto sieht: Zeit, Art, Gerät (grob), Land - keine Pseudonyme,
# kein Risikowert.
PROFILE_EVENT_TYPES = (
    "login.success", EVENT_TYPE, "password.change", "reset.complete", "mfa.enroll", "mfa.remove",
)
PROFILE_DAYS = 30
PROFILE_LIMIT = 50


def profile_activity(db: Session, *, user_id: int, tenant_id: int) -> list[dict]:
    rows = db.execute(
        text(
            "SELECT ts, event_type, outcome, details->>'reason' AS reason, user_agent_family, src_country FROM auth_event "
            "WHERE actor_user_id = :user_id AND tenant_id = :tenant_id AND event_type = ANY(:types) "
            "AND ts > now() - make_interval(days => :days) "
            # Nur abgeschlossene Vorgänge (keine fehlgeschlagenen Passwortänderungen o. ä.)
            "AND (outcome = 'success' OR event_type = :incomplete) "
            "ORDER BY ts DESC LIMIT :limit"
        ),
        {"user_id": user_id, "tenant_id": tenant_id, "types": list(PROFILE_EVENT_TYPES), "days": PROFILE_DAYS,
         "incomplete": EVENT_TYPE, "limit": PROFILE_LIMIT},
    ).mappings()
    result = []
    for row in rows:
        reason = row["reason"] if row["event_type"] == EVENT_TYPE and row["reason"] in REASONS else None
        result.append({
            "at": row["ts"], "kind": row["event_type"], "reason": reason,
            "device": row["user_agent_family"], "country": row["src_country"],
        })
    return result
