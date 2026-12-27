from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import threading
import time
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from redis.exceptions import RedisError
from starlette.requests import HTTPConnection
from starlette.websockets import WebSocketState

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import access_epoch
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.error_log import record_system_error
from app.core import runtime_metrics
from app.core.redis_client import get_redis
from app.core.permissions import P
from app.core.security import (
    CurrentUser,
    _passkey_session_missing,
    _requires_mfa,
    mfa_grace_until,
    build_current_user,
    session_token_from_cookies,
    validate_session_token,
)
from app.core.tenant_scope import bind_system_scope, bind_tenant_scope
from app.models import AppUser, ListDefinition, Protocol, TenantDomain
from app.services import list_snapshot_service, public_id_service
from app.services.access_service import AccessService
from app.services.collaboration_fanout import Subscription, SubscriptionClosed, get_collaboration_fanout
from app.services import collab_events
from app.services.collaboration_service import CollaborationService
from app.services.protocol_service import ProtocolService
from app.services.responsible_label_service import responsible_list_definition_ids


router = APIRouter()
logger = logging.getLogger(__name__)
access_service = AccessService()
protocol_service = ProtocolService()

# How often each connection re-checks whether a list it references changed, as a
# reliable fallback/primary mechanism for the "Daten aktualisieren" live hint (see
# poll_list_versions below for why this exists instead of relying on a Redis push).
LIST_VERSION_POLL_INTERVAL_SECONDS = 15
# Wie oft eine offene Verbindung Session und Protokollrecht neu prüft (SEC-007).
SESSION_REVALIDATE_INTERVAL_SECONDS = 30
# Feldschlüssel kommen vom Client und werden zu Redis-Schlüsseln (Security-Review Paket 6): nur die
# Formen des Editors (block-<id>, block-<id>-cell-<zeile>-<spalte>) sperren, nur kurze, einfache
# Namen broadcasten, und höchstens MAX_LOCKS_PER_CONNECTION Sperren je Verbindung.
_LOCK_FIELD_KEY = re.compile(r"^block-[0-9A-Za-z-]{1,40}(-cell-[0-9A-Za-z_-]{1,80})?$")
_BROADCAST_FIELD_KEY = re.compile(r"^[A-Za-z0-9_-]{1,160}$")
MAX_LOCKS_PER_CONNECTION = 50
# Frist für das Senden an einen Socket: wer nicht liest, hält sonst seine Weiterleitung und den
# Puffer im geteilten Abo unbegrenzt fest (Security-Review 1.6.1).
SEND_TIMEOUT_SECONDS = 10.0
# «Wo ist wer» (Editor 1a): höchstens eine Fokus-Weitergabe je Intervall und Verbindung
FOCUS_MIN_INTERVAL_SECONDS = 0.5
_FOCUS_MODES = frozenset({"viewing", "editing"})


# ── Prozess-Lebenszyklus (Collaboration-Audit F-12) ───────────────────────────────────────────
# Eine ID je Prozess. Sperren und Präsenz tragen sie; fehlt der Lebenszeichen-Schlüssel, gelten sie
# als frei bzw. abwesend (collaboration_service). Beim Herunterfahren werden die lokalen Sockets mit
# 1012 geschlossen und das Lebenszeichen gelöscht; Freigaben, die an einem Redis-Ausfall scheiterten,
# holt der Lebenszeichen-Task nach.
PROCESS_ID = uuid.uuid4().hex[:16]
# Härtung (P2-1): Sockets je Konto und Prozess, Nachrichten je Verbindung (Token-Bucket)
MAX_SOCKETS_PER_USER = 10
MESSAGE_RATE_PER_SECOND = 20.0
MESSAGE_BURST = 60
_CONNECTION_OWNER_TTL_SECONDS = 120

_local_sockets: dict[WebSocket, tuple[int, str]] = {}
_sockets_per_user: dict[int, int] = {}
_pending_releases: list[tuple[int, str]] = []
_heartbeat_task: asyncio.Task | None = None


def _release_user_slot(user_id: int) -> None:
    remaining = _sockets_per_user.get(user_id, 1) - 1
    if remaining > 0:
        _sockets_per_user[user_id] = remaining
    else:
        _sockets_per_user.pop(user_id, None)


def connection_owner_key(connection_id: str) -> str:
    """Wem gehört eine WS-Verbindung (öffentliche Nutzer-ID) - collab_events prüft damit den
    Absender-Header X-Collab-Connection, damit niemand eine fremde Verbindung angibt."""
    return f"hocx:collab:conn:{connection_id}"


def _ensure_process_heartbeat() -> None:
    global _heartbeat_task
    if _heartbeat_task is not None and not _heartbeat_task.done() and _heartbeat_task.get_loop() is asyncio.get_running_loop():
        return
    _heartbeat_task = asyncio.create_task(_process_heartbeat())


async def _process_heartbeat() -> None:
    from app.services.collaboration_service import PROCESS_HEARTBEAT_SECONDS, PROCESS_TTL_SECONDS, process_key

    redis = get_redis()
    collab = CollaborationService(redis, process_id=PROCESS_ID)
    while True:
        try:
            await redis.set(process_key(PROCESS_ID), "1", ex=PROCESS_TTL_SECONDS)
            runtime_metrics.observe_max("collab_ws_open_max", len(_local_sockets))
            while _pending_releases:
                protocol_id, connection_id = _pending_releases[0]
                released = await collab.release_all_for_connection(protocol_id, connection_id)
                await collab.leave(protocol_id, connection_id)
                for field_key in released:
                    await collab.publish(protocol_id, {"type": "lock_released", "field_key": field_key})
                _pending_releases.pop(0)
        except asyncio.CancelledError:
            raise
        except RedisError:
            # Redis weg: nächster Versuch im nächsten Takt (Sperren tragen ohnehin ein TTL)
            pass
        except Exception as exc:
            await asyncio.to_thread(_record_ws_error_anonymous, exc)
        await asyncio.sleep(PROCESS_HEARTBEAT_SECONDS)


def _record_ws_error_anonymous(exc: Exception) -> None:
    db = SessionLocal()
    bind_system_scope(db, "collab:error_log")
    try:
        record_system_error(db, exc=exc)
    finally:
        db.close()


async def shutdown_collaboration() -> None:
    """Lifespan-Ende: lokale Sockets mit 1012 schliessen (ihr finally gibt die Sperren frei),
    Lebenszeichen löschen - verbliebene Sperren dieses Prozesses gelten damit sofort als frei."""
    global _heartbeat_task
    from app.services.collaboration_service import process_key

    for websocket in list(_local_sockets):
        try:
            await asyncio.wait_for(websocket.close(code=1012), 2.0)
        except Exception:
            pass
    if _heartbeat_task is not None:
        _heartbeat_task.cancel()
        try:
            await _heartbeat_task
        except (asyncio.CancelledError, Exception):
            pass
        _heartbeat_task = None
    try:
        await get_redis().delete(process_key(PROCESS_ID))
    except RedisError:
        pass


class TokenBucket:
    """Nachrichten je Verbindung (Collaboration-Audit F-13/P2-1): ``rate`` je Sekunde, bis ``burst``."""

    def __init__(self, rate: float = MESSAGE_RATE_PER_SECOND, burst: int = MESSAGE_BURST, clock=time.monotonic) -> None:
        self._rate = rate
        self._burst = float(burst)
        self._tokens = float(burst)
        self._clock = clock
        self._last = clock()

    def take(self) -> bool:
        now = self._clock()
        self._tokens = min(self._burst, self._tokens + (now - self._last) * self._rate)
        self._last = now
        if self._tokens < 1.0:
            return False
        self._tokens -= 1.0
        return True


def _public_lock(entry: dict, public_user_id: str) -> dict:
    """Sperre für den Client: öffentliche Nutzer-ID, ohne Prozess-ID."""
    return {key: value for key, value in {**entry, "user_id": public_user_id}.items() if key != "proc"}


def parse_focus(payload: dict, *, can_edit: bool) -> tuple[str | None, str | None, str] | None:
    """Fokus-Meldung des Clients prüfen: element_id/block_id None oder UUID, mode viewing/editing
    («editing» nur mit Bearbeitungsrecht, sonst viewing). Ungültig -> None (verwerfen)."""
    ids: list[str | None] = []
    for key in ("element_id", "block_id"):
        value = payload.get(key)
        if value is None:
            ids.append(None)
            continue
        if not isinstance(value, str) or len(value) > 36:
            return None
        try:
            ids.append(str(uuid.UUID(value)))
        except ValueError:
            return None
    mode = payload.get("mode")
    if mode not in _FOCUS_MODES:
        return None
    if mode == "editing" and not can_edit:
        mode = "viewing"
    return ids[0], ids[1], mode


class FocusThrottle:
    """Drosselt Fokus-Meldungen einer Verbindung: die erste geht sofort weiter, danach höchstens
    eine je ``interval``; was dazwischen kommt, ersetzt sich (die letzte gewinnt) und geht am Ende
    des Intervalls weiter. Unveränderte Meldungen werden nicht erneut gesendet."""

    def __init__(self, send, *, interval: float = FOCUS_MIN_INTERVAL_SECONDS, on_error=None, clock=time.monotonic) -> None:
        self._send = send
        self._interval = interval
        self._on_error = on_error
        self._clock = clock
        self._last_sent_at: float | None = None
        self._last_value = None
        self._pending = None
        self._task: asyncio.Task | None = None
        self.sent_any = False

    async def submit(self, value) -> None:
        if self._task is not None:
            self._pending = value
            return
        if value == self._last_value:
            return
        now = self._clock()
        if self._last_sent_at is None or now - self._last_sent_at >= self._interval:
            await self._emit(value)
            return
        self._pending = value
        self._task = asyncio.create_task(self._flush_later(self._interval - (now - self._last_sent_at)))

    async def _emit(self, value) -> None:
        self._last_sent_at = self._clock()
        self._last_value = value
        self.sent_any = True
        await self._send(value)

    async def _flush_later(self, delay: float) -> None:
        try:
            await asyncio.sleep(delay)
            value, self._pending = self._pending, None
            self._task = None
            if value is not None and value != self._last_value:
                await self._emit(value)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            # Läuft ausserhalb des Empfangs-Loops: selbst melden (CLAUDE.md, Fehlererfassung)
            if self._on_error is not None:
                self._on_error(exc)

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None


def _record_ws_error(exc: Exception, user: CurrentUser) -> None:
    """These background tasks (forward_from_redis/poll_list_versions) run for the life of a
    WebSocket connection, entirely outside any HTTP request - the global exception handlers
    in main.py only see request/response exceptions, so an error here would otherwise vanish
    with nothing in system_error_log to show for it."""
    db = SessionLocal()
    bind_system_scope(db, "collab:error_log")
    try:
        record_system_error(db, exc=exc, tenant_id=user.current_tenant_id, actor_user_id=user.user_id)
    finally:
        db.close()


def _authenticate(token: str | None, connection: HTTPConnection | None = None) -> CurrentUser | None:
    db = SessionLocal()
    # Sitzungsprüfung vor der Mandantenbindung (wie die Anmeldung): Systemkontext (M8)
    bind_system_scope(db, "collab:authenticate")
    try:
        return _authenticate_in(db, token, connection=connection)
    finally:
        db.close()


def _authenticate_in(db: Session, token: str | None, *, connection: HTTPConnection | None = None) -> CurrentUser | None:
    """``connection``: Handshake des WebSockets - nur beim Aufbau wird zusätzlich die
    Gerätebindung (DBSC) mit den Cookies des Handshakes geprüft; die Revalidierung alle 30 s hat
    nur das lange Session-Cookie (das Kurzzeit-Cookie läuft während der Verbindung ab)."""
    # Dieselbe Kontoprüfung wie REST (SEC-AUTH-014: früher eine eigene Kopie ohne has_left):
    # aktiv, Login erlaubt, nicht ausgetreten, Widerruf, Session-Register.
    # touch=False: Handshake (automatisches Neuverbinden) und Revalidierung alle 30 s sind keine
    # Benutzeraktivität - ein offener, auch versteckter Protokoll-Tab hielt die Session sonst über
    # die Inaktivitätsgrenze hinaus bis zur absoluten Dauer am Leben. Aktivität vermerken die
    # REST-Aufrufe des Editors (Speichern, Laden).
    validated = validate_session_token(db, token, touch=False)
    if validated is None:
        return None
    if connection is not None:
        from app.auth_security import dbsc

        # Gerätegebundene Sitzung (DBSC, 1.14): wie REST, aber ohne Widerruf (dbsc.py, Abschnitt WebSocket)
        if not dbsc.request_allowed(db, connection, validated.record, revoke=False):
            return None
    user = validated.user
    current_user = build_current_user(db, user, mfa_verified=validated.mfa_verified, tenant_features=validated.tenant_features)
    # Mirrors get_optional_current_user's MFA enforcement (audit finding, 2026-08-25) -
    # without this, a user who becomes MFA-required (promoted to admin) or whose only
    # factor is administratively deleted keeps full read/write WebSocket access with
    # their existing cookie even though the REST path now correctly locks them out.
    has_mfa_factor = validated.has_mfa_factor
    if has_mfa_factor and not current_user.mfa_verified:
        return None
    # Sitzungsüberwachung (1.12.1): Sitzung aus anderem Land/Netz - auch der Live-Editor wartet auf
    # die Bestätigung (REST-Dialog); beim Aufbau und bei jeder Revalidierung geprüft.
    if validated.record is not None:
        from app.auth_security import session_location
        from app.core.audit_context import current_client_ip

        if session_location.check(
            db, validated.record, user_id=current_user.user_id, tenant_id=current_user.current_tenant_id,
            email=current_user.email, ip=current_client_ip(),
        ):
            return None
    # Passkey-Pflicht (1.13): Sitzung ohne Passkey eines Pflicht-Kontos gilt auch hier nicht
    current_user.session_amr = tuple(validated.record.amr or ()) if validated.record is not None else ()
    if _passkey_session_missing(db, None, validated.record, current_user):
        return None
    if _requires_mfa(db, current_user) and (not has_mfa_factor or not current_user.mfa_verified):
        # Gleiche Frist wie der REST-Pfad (get_optional_current_user): bestehende Konten ohne
        # Administrationsrechte dürfen 3 Tage ohne Faktor weiterarbeiten
        if has_mfa_factor or mfa_grace_until(db, current_user.user_id, permissions=current_user.permissions, tenant_id=current_user.current_tenant_id) is None:
            return None
    return current_user


def _load_and_authorize(protocol_public_id: uuid.UUID, user: CurrentUser) -> int | None:
    """Resolves the client-supplied public protocol id to its internal id and checks
    read access, in one DB session - returns the internal id on success, None if the
    protocol doesn't exist, isn't in the caller's tenant, or isn't readable by them (all
    three collapse to the same 4403 close code, matching this handler's existing
    behavior before the public_id migration)."""
    db = SessionLocal()  # rls-ok: _load_and_authorize_in bindet als Erstes den Mandanten des Kontos
    try:
        return _load_and_authorize_in(db, protocol_public_id, user)
    finally:
        db.close()


def _load_and_authorize_in(db: Session, protocol_public_id: uuid.UUID, user: CurrentUser) -> int | None:
    bind_tenant_scope(db, user.current_tenant_id)
    protocol_id = public_id_service.resolve_internal_id(db, Protocol, protocol_public_id, tenant_id=user.current_tenant_id)
    if protocol_id is None:
        return None
    if not access_service.can_read_protocol(db, user, protocol_id):
        return None
    return protocol_id


# Revalidierung (SEC-007) je Verbindung alle 30 s kostete zwei DB-Sessions mit mehreren Abfragen;
# mehrere Tabs desselben Nutzers prüften dasselbe. Jetzt eine Session je Prüfung und ein kurzer
# Prozess-Cache je (Token, Protokoll): ein entzogenes Recht wirkt spätestens nach
# SESSION_REVALIDATE_INTERVAL_SECONDS + REVALIDATE_CACHE_SECONDS.
REVALIDATE_CACHE_SECONDS = 10.0
_REVALIDATE_CACHE_MAX = 5000
_revalidate_cache: dict[tuple[str, uuid.UUID], tuple[float, CurrentUser | None, int | None]] = {}
_revalidate_cache_lock = threading.Lock()


def _revalidate(
    token: str | None, protocol_public_id: uuid.UUID, *, not_before: float | None = None
) -> tuple[CurrentUser | None, int | None]:
    """(aktueller Nutzer oder None, interne Protokoll-ID oder None) - eine DB-Session.

    ``not_before`` (time.monotonic): nur ein Cache-Eintrag, dessen Prüfung danach begonnen hat, gilt.
    Für die Sofortprüfung nach einem Statuswechsel: ein Ergebnis von vor dem Wechsel darf nicht
    wiederverwendet werden, mehrere Tabs desselben Kontos teilen sich aber weiterhin eine Prüfung."""
    key = (hashlib.sha256((token or "").encode()).hexdigest(), protocol_public_id)
    now = time.monotonic()
    with _revalidate_cache_lock:
        cached = _revalidate_cache.get(key)
        if cached is not None and now - cached[0] < REVALIDATE_CACHE_SECONDS and (not_before is None or cached[0] >= not_before):
            return cached[1], cached[2]
    db = SessionLocal()
    bind_system_scope(db, "collab:authenticate")  # _load_and_authorize_in bindet danach den Mandanten
    try:
        current = _authenticate_in(db, token)
        protocol_id = _load_and_authorize_in(db, protocol_public_id, current) if current is not None else None
    finally:
        db.close()
    with _revalidate_cache_lock:
        if len(_revalidate_cache) >= _REVALIDATE_CACHE_MAX:
            _revalidate_cache.clear()
        _revalidate_cache[key] = (now, current, protocol_id)
    return current, protocol_id


def _is_status_change(data: str) -> bool:
    """Live-Ereignis «Status geändert»? Billige Vorprüfung, damit nicht jede Nachricht geparst wird.
    Nur der Server veröffentlicht diesen Typ (Client-Nachrichten dieses Typs werden nicht
    weitergereicht)."""
    if "status_changed" not in data:
        return False
    try:
        message = json.loads(data)
    except ValueError:
        return False
    return isinstance(message, dict) and message.get("type") == "status_changed"


class AccessGuard:
    """Sofortiger Entzug (K3-O1, 1.17): vor jedem Frame den Zugriffsstand der Organisation
    (``app/core/access_epoch.py``) mit dem beim letzten Prüfen vergleichen. Unverändert: ein
    Redis-Aufruf, keine Datenbank. Geändert (Rolle, Lesekreis, Zuordnung, Protokoll, Konto,
    Sitzung): sofort und ohne Cache neu prüfen, bevor der Frame weitergeht. Redis nicht lesbar:
    ebenso, aber höchstens einmal je ``UNREADABLE_RECHECK_SECONDS`` (sonst öffnete jeder Frame eine
    Datenbank-Session)."""

    UNREADABLE_RECHECK_SECONDS = 1.0

    def __init__(self, redis, tenant_id: int | None, epoch: tuple | None, clock=time.monotonic) -> None:
        self._redis = redis
        self._tenant_id = tenant_id
        self.epoch = epoch
        self._clock = clock
        self._checked_at: float | None = None
        self._redis_failed = False
        # Ergebnis der letzten Neuprüfung (für das Bearbeitungsrecht im Empfangs-Loop)
        self.latest: CurrentUser | None = None

    @classmethod
    async def start(cls, redis, tenant_id: int | None) -> "AccessGuard":
        """VOR der ersten Rechteprüfung aufrufen: eine Änderung danach fällt beim ersten Frame auf."""
        return cls(redis, tenant_id, await cls._read(redis, tenant_id))

    @staticmethod
    async def _read(redis, tenant_id: int | None) -> tuple | None:
        try:
            return await access_epoch.current(redis, tenant_id)
        except RedisError:
            runtime_metrics.count("collab_access_epoch_unreadable")
            return None

    async def close_code(self, *, token: str | None, protocol_public_id: uuid.UUID, protocol_id: int, user_id: int) -> int | None:
        """None: darf weiter; sonst der Close-Code (4401 Sitzung, 4403 Protokoll)."""
        now = await self._read(self._redis, self._tenant_id)
        if now is not None and now == self.epoch:
            self._redis_failed = False
            return None
        arrived = time.monotonic()  # Cache-Grenze der Revalidierung (gleiche Uhr wie _revalidate)
        checked = self._clock()
        if now is None:
            if not self._redis_failed:
                self._redis_failed = True
                logger.warning("Zugriffsstand für Live-Verbindungen nicht lesbar - Neuprüfung je Sekunde")
            if self._checked_at is not None and checked - self._checked_at < self.UNREADABLE_RECHECK_SECONDS:
                return None
        current, current_protocol_id = await asyncio.to_thread(_revalidate, token, protocol_public_id, not_before=arrived)
        if current is None or current.user_id != user_id:
            return 4401
        if current_protocol_id != protocol_id:
            return 4403
        self.latest = current
        self._checked_at = checked
        if now is not None:
            self.epoch = now
        return None


async def _close(websocket: WebSocket, code: int) -> None:
    runtime_metrics.count("collab_ws_closed_after_access_change")
    try:
        await websocket.close(code=code)
    except RuntimeError:
        pass


async def _forward_event(
    websocket: WebSocket, data: str, *, token: str | None, protocol_public_id: uuid.UUID, protocol_id: int, user_id: int,
    guard: AccessGuard | None = None,
) -> bool:
    """Ein Ereignis des Protokoll-Kanals an diesen Socket weiterreichen. False: Socket geschlossen.

    Security-Review 1.7 (N2): Ein Statuswechsel kann die Sichtbarkeit einschränken - ein
    abgeschlossenes Protokoll wird zurückgestuft und ist für Leser ohne meetings.read_drafts wieder
    ein Entwurf (REST: 404). Die periodische Prüfung (30 s + Cache) liess einen offenen Socket bis
    dahin weiter Notizen, Texte, Pendenzen und Blockkonfiguration empfangen, die der Server seit
    1.7 selbst verteilt. Darum hier sofort neu prüfen, ohne ein Ergebnis von vor dem Wechsel aus
    dem Cache, und Unberechtigte schliessen, BEVOR dieses oder ein späteres Ereignis gesendet wird.
    Die Weiterleitung je Socket ist sequentiell, und das Ereignis erreicht über Redis jeden
    Worker - die Prüfung läuft also in jedem Prozess für seine eigenen Sockets."""
    if _is_status_change(data):
        arrived = time.monotonic()
        current, current_protocol_id = await asyncio.to_thread(_revalidate, token, protocol_public_id, not_before=arrived)
        code = 4401 if current is None or current.user_id != user_id else 4403 if current_protocol_id != protocol_id else None
        if code is not None:
            runtime_metrics.count("collab_ws_closed_after_status_change")
            try:
                await websocket.close(code=code)
            except RuntimeError:
                pass
            return False
    if guard is not None:
        code = await guard.close_code(token=token, protocol_public_id=protocol_public_id, protocol_id=protocol_id, user_id=user_id)
        if code is not None:
            await _close(websocket, code)
            return False
    await asyncio.wait_for(websocket.send_text(data), SEND_TIMEOUT_SECONDS)
    return True


def _tenant_session(tenant_id: int | None) -> Session:
    """Hilfssession des Sockets, an den Mandanten des Kontos gebunden (RLS wie im REST-Pfad,
    get_optional_current_user): auch eine fremde interne ID liefert so keine fremden Zeilen."""
    db = SessionLocal()
    bind_tenant_scope(db, tenant_id)
    return db


def _public_user_id_map(user_ids: set[int], tenant_id: int | None) -> dict[int, uuid.UUID]:
    db = _tenant_session(tenant_id)
    try:
        return public_id_service.resolve_public_ids(db, AppUser, list(user_ids))
    finally:
        db.close()


def _public_list_id_map(list_ids: set[int], tenant_id: int | None) -> dict[int, uuid.UUID]:
    db = _tenant_session(tenant_id)
    try:
        return public_id_service.resolve_public_ids(db, ListDefinition, list(list_ids))
    finally:
        db.close()


def _current_revision(protocol_id: int, tenant_id: int | None) -> int:
    """Revision des Protokolls (protocol_revision, RLS über die Hilfssession des Mandanten)."""
    db = _tenant_session(tenant_id)
    try:
        return collab_events.current_revision(db, protocol_id)
    finally:
        db.close()


# Client-Hinweise ohne Inhalt, die der Server noch weiterreicht (1.7): Termine sind Mandantendaten
# ausserhalb des Protokolls - der Empfänger lädt den Termin selbst per REST (mit seinen Rechten).
_EVENT_HINT_KEYS = {"event-created": "created", "event-updated": "updated", "event-deleted": "deleted"}


def parse_event_hint(field_key: str, patch) -> dict | None:
    """``event-*`` vom Client -> ``{"id": <uuid>, "action": ...}`` oder None. Nur die ID wird
    weitergegeben, nie der mitgeschickte Inhalt (Collaboration-Audit F-13)."""
    action = _EVENT_HINT_KEYS.get(field_key)
    if action is None or not isinstance(patch, dict):
        return None
    value = patch.get("id")
    if not isinstance(value, str) or len(value) > 36:
        return None
    try:
        return {"id": str(uuid.UUID(value)), "action": action}
    except ValueError:
        return None


def _can_edit(user: CurrentUser) -> bool:
    return user.can(P.MEETINGS_EDIT)


def _referenced_list_ids(protocol_id: int, tenant_id: int | None) -> set[int]:
    db = _tenant_session(tenant_id)
    try:
        # Verknüpfte Tabellenblöcke und die Tabellen hinter den Verantwortlichen der Traktanden
        return list_snapshot_service.referenced_list_definition_ids(db, protocol_id) | responsible_list_definition_ids(db, protocol_id)
    finally:
        db.close()


def _list_content_versions(list_ids: set[int], tenant_id: int | None) -> dict[int, int]:
    if not list_ids:
        return {}
    db = _tenant_session(tenant_id)
    try:
        rows = db.execute(
            select(ListDefinition.id, ListDefinition.content_version).where(ListDefinition.id.in_(list_ids))
        ).all()
        return {row.id: row.content_version for row in rows}
    finally:
        db.close()


def _static_allowed_origins() -> set[str]:
    return {o for o in (
        *settings.local_dev_origins,
        f"https://{settings.traefik_domain}" if settings.traefik_domain else None,
    ) if o} | settings.extra_cors_origin_set


def _active_app_domain_origins(db: Session | None = None, *, tenant_id: int | None = None) -> set[str]:
    """Every tenant's own verified custom app domain (tenant_service.py's "custom_domain"
    feature, tenant_domain.purpose='app'/status='active'), as an allowed WS Origin.
    Without this, `_static_allowed_origins` only ever covers the shared main domain, so a
    tenant browsing via their own registered domain had this WebSocket rejected with 4403
    on every single connect - not a cross-origin request at all (frontend/backend share
    the tenant's domain via the same reverse proxy, same as domain_bridge_service.py
    assumes), but a WS handshake always carries an Origin header regardless of same-origin
    status, and this check took that at face value against a 3-entry static list (bug
    found 2026-09-27: this made live collaboration permanently unavailable - "Offline"
    from the first connect attempt - for every tenant on a custom domain).

    Takes an optional `db` (used by tests, against the same transaction a fixture already
    set up) - the real call site always omits it and gets its own short-lived session, same
    as every other DB access in this module.

    `tenant_id` (WS-01): nur die Domains dieses Mandanten. Ohne Angabe alle Mandanten - das
    dient nur noch der Vorprüfung vor der Anmeldung (`_origin_allowed`); entschieden wird nach
    der Anmeldung mit dem Mandanten der Verbindung (`_origin_allowed_for_tenant`).
    """
    owns_session = db is None
    session = db if db is not None else SessionLocal()
    if owns_session:
        # Aktive App-Domains aller Mandanten (Origin-Prüfung vor der Anmeldung): Systemkontext (M8)
        bind_system_scope(session, "collab:origin_check")
    try:
        from app.services.traefik_config_service import domain_feature_booked

        # Nur Domains, deren Feature gebucht ist (wie Routing und Domain-Bridge, FEAT-01/WS-01)
        query = select(TenantDomain.domain).where(TenantDomain.purpose == "app", TenantDomain.status == "active", domain_feature_booked())
        if tenant_id is not None:
            query = query.where(TenantDomain.tenant_id == tenant_id)
        domains = session.execute(query).scalars().all()
        return {f"https://{domain}" for domain in domains}
    finally:
        if owns_session:
            session.close()


# F-139 (1.15): die Vorprüfung vor der Anmeldung fragte bei jedem Handshake mit fremdem Origin die
# Datenbank ab. Sie läuft jetzt gegen einen kurzlebigen Zwischenspeicher je Prozess. Unbedenklich,
# weil entschieden wird erst nach der Anmeldung, ungecacht und je Mandant (_origin_allowed_for_tenant):
# eine eben entfernte Domain passiert hier höchstens noch die Vorprüfung, nie die Verbindung.
_APP_DOMAIN_CACHE_SECONDS = 60.0
_app_domain_cache: tuple[float, frozenset[str]] | None = None
_app_domain_cache_lock = threading.Lock()


def _cached_app_domain_origins(clock=time.monotonic) -> frozenset[str]:
    global _app_domain_cache
    with _app_domain_cache_lock:
        cached = _app_domain_cache
        if cached is not None and clock() - cached[0] < _APP_DOMAIN_CACHE_SECONDS:
            return cached[1]
        origins = frozenset(_active_app_domain_origins())
        _app_domain_cache = (clock(), origins)
        return origins


async def _origin_allowed(websocket: WebSocket) -> bool:
    # Mirrors main.py's CORSMiddleware allowlist - the WS handshake otherwise relied only
    # on the SameSite=Lax session cookie with no Origin check of its own (audit finding,
    # 2026-08-25). Defensive: this is a same-site collaboration channel with no state-
    # changing side effect a bare cross-origin page load could trigger, but it does allow
    # writing field locks/patches once connected, so it's worth closing regardless.
    origin = websocket.headers.get("origin")
    if not origin:
        return False
    if origin in _static_allowed_origins():
        return True
    return origin in await asyncio.to_thread(_cached_app_domain_origins)


def _origin_allowed_for_tenant(origin: str | None, tenant_id: int | None, db: Session | None = None) -> bool:
    """WS-01: nach der Anmeldung zählt nur noch die Haupt-App-Domain (bzw. konfigurierte
    Entwicklungs-/Zusatz-Origins) und die aktiven App-Domains des Mandanten der Verbindung - nie
    die Domain eines anderen Mandanten. Exakter Vergleich, ohne Origin oder Mandant abgelehnt
    (fail-closed)."""
    if not origin:
        return False
    if origin in _static_allowed_origins():
        return True
    if tenant_id is None:
        return False
    return origin in _active_app_domain_origins(db, tenant_id=tenant_id)


@router.websocket("/api/ws/protocols/{protocol_id}")
async def protocol_collaboration(websocket: WebSocket, protocol_id: uuid.UUID) -> None:
    if not await _origin_allowed(websocket):
        await websocket.close(code=4403)
        return
    token = session_token_from_cookies(websocket.cookies)
    user = await asyncio.to_thread(_authenticate, token, websocket)
    if user is None:
        await websocket.close(code=4401)
        return
    # K3-O1: Zugriffsstand vor der Rechteprüfung festhalten (Änderung danach -> Neuprüfung beim ersten Frame)
    guard = await AccessGuard.start(get_redis(), user.current_tenant_id)

    protocol_public_id = protocol_id
    internal_protocol_id = await asyncio.to_thread(_load_and_authorize, protocol_id, user)
    if internal_protocol_id is None:
        await websocket.close(code=4403)
        return
    protocol_id = internal_protocol_id
    # WS-01: Origin gegen die Domains des eigenen Mandanten (die Vorprüfung oben kennt ihn noch nicht)
    if not await asyncio.to_thread(_origin_allowed_for_tenant, websocket.headers.get("origin"), user.current_tenant_id):
        await websocket.close(code=4403)
        return

    can_edit = _can_edit(user)

    if _sockets_per_user.get(user.user_id, 0) >= MAX_SOCKETS_PER_USER:
        # Härtung (P2-1): ein Konto hält nicht beliebig viele Sockets offen (Close vor dem Accept)
        runtime_metrics.count("collab_ws_rejected_cap")
        await websocket.close(code=1013)
        return

    # Platz vor dem ersten await belegen: sonst sehen parallele Handshakes alle den alten Stand und
    # umgehen die Obergrenze (Nachtlauf 2026-12-19)
    _sockets_per_user[user.user_id] = _sockets_per_user.get(user.user_id, 0) + 1
    try:
        await websocket.accept()
    except BaseException:
        _release_user_slot(user.user_id)
        raise
    runtime_metrics.count("collab_ws_connects")
    _ensure_process_heartbeat()
    redis = get_redis()
    collab = CollaborationService(redis, process_id=PROCESS_ID)
    connection_id = uuid.uuid4().hex
    _local_sockets[websocket] = (user.user_id, connection_id)
    channel = collab.channel(protocol_id)

    # Collaboration-Audit F-02: kein eigenes Pub/Sub-Abo (= eigene Redis-Verbindung) mehr je
    # Socket, sondern ein geteiltes je Prozess, das an die lokalen Sockets dieses Protokolls
    # verteilt (collaboration_fanout.py). Vorher war bei rund 100 Sockets je Prozess Schluss.
    fanout = get_collaboration_fanout()
    try:
        subscription: Subscription = await fanout.subscribe(channel)
    except Exception as exc:
        # Vorher lag das Abo vor dem try: der Fehler erreichte system_error_log nie und der
        # Socket brach ohne Close-Frame ab. Jetzt melden und mit 1013 («später erneut») schliessen.
        _local_sockets.pop(websocket, None)
        _release_user_slot(user.user_id)
        await asyncio.to_thread(_record_ws_error, exc, user)
        try:
            await websocket.close(code=1013)
        except RuntimeError:
            pass
        return

    async def forward_from_redis() -> None:
        try:
            while True:
                data = await subscription.get()
                if websocket.application_state != WebSocketState.CONNECTED:
                    break
                if not await _forward_event(
                    websocket, data, token=token, protocol_public_id=protocol_public_id, protocol_id=protocol_id, user_id=user.user_id,
                    guard=guard,
                ):
                    break
        except asyncio.CancelledError:
            pass
        except asyncio.TimeoutError:
            # Client liest nicht: schliessen, er verbindet neu (wie ein Überlauf)
            if websocket.application_state == WebSocketState.CONNECTED:
                try:
                    await websocket.close(code=1013)
                except RuntimeError:
                    pass
        except SubscriptionClosed as closed:
            # Listener ausgefallen (bereits gemeldet) oder Socket kam nicht nach: schliessen,
            # der Client verbindet sich neu und lädt den aktuellen Stand.
            if websocket.application_state == WebSocketState.CONNECTED:
                try:
                    # 1012 «Service Restart»: Pub/Sub neu verbunden oder Prozess fährt herunter
                    code = {"overflow": 1013, "resubscribed": 1012, "shutdown": 1012}.get(closed.reason, 1011)
                    await websocket.close(code=code)
                except RuntimeError:
                    pass
        except Exception as exc:
            _record_ws_error(exc, user)
            # Ohne Weiterleitung bekäme der Client still keine Änderungen der anderen mehr
            # (z. B. Redis trennt einen langsamen Abonnenten). Schliessen -> der Client verbindet
            # sich neu und lädt den aktuellen Stand (Concurrency-Audit CONC-012).
            if websocket.application_state == WebSocketState.CONNECTED:
                try:
                    await websocket.close(code=1011)
                except RuntimeError:
                    pass

    forward_task = asyncio.create_task(forward_from_redis())

    # "A structured list this protocol references changed" notification, so a second
    # open protocol referencing the same list lights up its "Daten aktualisieren" hint
    # without needing a reload. This is a periodic DB poll rather than a Redis pub/sub
    # push: an earlier version pushed via a per-list Redis channel, but testing found
    # Redis pub/sub delivery to 2+ concurrent subscribers unreliable in this environment
    # (a message would silently fail to reach one of two subscribed connections in
    # roughly half of repeated trials, reproduced even across fully separate OS processes
    # and independent of connection-pool sharing - never root-caused further). A poll
    # every 15s is simple, has no such reliability question, and is a perfectly adequate
    # latency for a background "the data changed elsewhere" indicator.
    try:
        list_ids = await asyncio.to_thread(_referenced_list_ids, protocol_id, user.current_tenant_id)
        known_list_versions = await asyncio.to_thread(_list_content_versions, list_ids, user.current_tenant_id)
        public_list_ids = await asyncio.to_thread(_public_list_id_map, list_ids, user.current_tenant_id) if list_ids else {}
    except BaseException as exc:
        # Ohne Aufräumen blieben Weiterleitung und Anmeldung im geteilten Abo zurück (auch bei
        # Abbruch, z. B. beim Herunterfahren).
        forward_task.cancel()
        try:
            await forward_task
        except asyncio.CancelledError:
            pass
        await fanout.unsubscribe(subscription)
        if not isinstance(exc, Exception):
            raise
        await asyncio.to_thread(_record_ws_error, exc, user)
        try:
            await websocket.close(code=1011)
        except RuntimeError:
            pass
        return

    async def poll_list_versions() -> None:
        try:
            while True:
                await asyncio.sleep(LIST_VERSION_POLL_INTERVAL_SECONDS)
                if websocket.application_state != WebSocketState.CONNECTED:
                    break
                current = await asyncio.to_thread(_list_content_versions, list_ids, user.current_tenant_id)
                for list_id, version in current.items():
                    if version > known_list_versions.get(list_id, 0):
                        known_list_versions[list_id] = version
                        # K3-O1: auch dieser Hinweis erst nach der Prüfung des Zugriffsstands
                        code = await guard.close_code(
                            token=token, protocol_public_id=protocol_public_id, protocol_id=protocol_id, user_id=user.user_id,
                        )
                        if code is not None:
                            await _close(websocket, code)
                            return
                        await websocket.send_json({
                            "type": "list_changed",
                            "list_definition_id": str(public_list_ids[list_id]),
                            "content_version": version,
                        })
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            _record_ws_error(exc, user)

    poll_task = asyncio.create_task(poll_list_versions()) if list_ids else None

    async def apply_edit_right(allowed: bool) -> None:
        """Bearbeitungsrecht nach einer Neuprüfung übernehmen (periodisch bzw. Zugriffsstand, K3-O1).
        Collaboration-Audit F-11: Entzug wirkt sofort auf die Sperren dieser Verbindung, und der
        Client erfährt das neue Recht (vorher nur im Snapshot)."""
        nonlocal can_edit
        if allowed == can_edit:
            return
        can_edit = allowed
        if not can_edit:
            for field_key in await collab.release_all_for_connection(protocol_id, connection_id):
                await collab.publish(protocol_id, {"type": "lock_released", "field_key": field_key})
        await websocket.send_json({"type": "permissions", "can_edit": can_edit})

    async def revalidate_session() -> None:
        """Security-Audit SEC-007: Session und Protokollrecht nicht nur beim Handshake prüfen.
        Logout, Deaktivierung, Passwortwechsel (session_revoke_at), Rollenwechsel oder entzogene
        Protokollfreigabe beenden eine offene Verbindung spätestens nach einem Intervall - wie
        der REST-Pfad, der jeden Request neu prüft."""
        try:
            # Zufälliger erster Abstand: nach einem Deploy verbinden sich alle Clients fast
            # gleichzeitig neu - ohne Versatz prüften sie danach alle im selben Takt.
            delay = SESSION_REVALIDATE_INTERVAL_SECONDS * random.uniform(0.5, 1.0)
            while True:
                await asyncio.sleep(delay)
                delay = SESSION_REVALIDATE_INTERVAL_SECONDS
                if websocket.application_state != WebSocketState.CONNECTED:
                    break
                current, current_protocol_id = await asyncio.to_thread(_revalidate, token, protocol_public_id)
                if current is None or current.user_id != user.user_id:
                    await websocket.close(code=4401)
                    break
                if current_protocol_id != protocol_id:
                    await websocket.close(code=4403)
                    break
                await apply_edit_right(_can_edit(current))
                try:
                    await collab.touch(protocol_id, connection_id, user.user_id, user.display_name)
                    await redis.set(connection_owner_key(connection_id), str(user.user_public_id), ex=_CONNECTION_OWNER_TTL_SECONDS)
                except RedisError:
                    # Präsenz ist Komfort; die Revalidierung (SEC-007) muss weiterlaufen.
                    pass
                # Collaboration 1.7 (F-03): aktuelle Revision melden. Ging ein Ereignis verloren
                # (Redis kurz weg, Schreibweg ohne Ereignis), bemerkt der Client die Lücke spätestens
                # hier und lädt nach. Immer senden: dient dem Client zugleich als Lebenszeichen
                # (halboffene Verbindung erkennen, Audit R-06).
                revision = await asyncio.to_thread(_current_revision, protocol_id, user.current_tenant_id)
                await websocket.send_json({"type": "revision", "revision": revision})
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            _record_ws_error(exc, user)
            # Ohne Revalidierung bliebe die Verbindung trotz Logout/Rechteentzug offen: fail-closed.
            if websocket.application_state == WebSocketState.CONNECTED:
                try:
                    await websocket.close(code=1011)
                except RuntimeError:
                    pass

    revalidate_task = asyncio.create_task(revalidate_session())

    async def send_focus(focus: tuple[str | None, str | None, str]) -> None:
        element_id, block_id, mode = focus
        if mode == "editing" and not can_edit:
            # Recht inzwischen entzogen (Revalidierung), während die Meldung gedrosselt wartete
            mode = "viewing"
        await collab.set_focus(protocol_id, connection_id, {
            "user_id": user.user_id,
            "display_name": user.display_name,
            "element_id": element_id,
            "block_id": block_id,
            "mode": mode,
        })
        await collab.publish(protocol_id, {
            "type": "presence_focus",
            "user_id": str(user.user_public_id),
            "display_name": user.display_name,
            "connection_id": connection_id,
            "element_id": element_id,
            "block_id": block_id,
            "mode": mode,
        })

    focus_throttle = FocusThrottle(send_focus, on_error=lambda exc: _record_ws_error(exc, user))

    try:
        await collab.join(protocol_id, connection_id, user.user_id, user.display_name)
        await redis.set(connection_owner_key(connection_id), str(user.user_public_id), ex=_CONNECTION_OWNER_TTL_SECONDS)
        presence = await collab.presence_snapshot(protocol_id)
        locks = await collab.locks_snapshot(protocol_id)
        # presence/locks entries carry OTHER users' internal ids too (not just `user`),
        # so translating them needs a batch DB lookup - the Redis-side presence/lock
        # storage itself stays internal-int throughout (see collaboration_service.py,
        # unchanged), only this outbound copy is rewritten to public ids.
        outbound_user_ids = {entry["user_id"] for entry in presence} | {entry["user_id"] for entry in locks.values()}
        focus_entries = await collab.focus_snapshot(protocol_id)
        outbound_user_ids |= {entry["user_id"] for entry in focus_entries}
        public_user_ids = await asyncio.to_thread(_public_user_id_map, outbound_user_ids, user.current_tenant_id) if outbound_user_ids else {}
        # Nach dem Abo gelesen: was danach bestätigt wird, kommt als Ereignis mit Revision.
        snapshot_revision = await asyncio.to_thread(_current_revision, protocol_id, user.current_tenant_id)
        # Einträge eines inzwischen gelöschten Kontos (Redis überlebt es bis zum Ablauf) fehlen in der
        # Übersetzung: auslassen statt KeyError (wie beim Fokus unten).
        public_presence = [
            {**entry, "user_id": str(public_user_ids[entry["user_id"]])}
            for entry in presence
            if entry["user_id"] in public_user_ids
        ]
        public_locks = {
            key: _public_lock(entry, str(public_user_ids[entry["user_id"]]))
            for key, entry in locks.items()
            if entry["user_id"] in public_user_ids
        }
        public_focus = [
            {
                "user_id": str(public_user_ids[entry["user_id"]]),
                "display_name": entry.get("display_name"),
                "connection_id": entry["connection_id"],
                "element_id": entry.get("element_id"),
                "block_id": entry.get("block_id"),
                "mode": entry.get("mode"),
            }
            for entry in focus_entries
            if entry["user_id"] in public_user_ids
        ]
        await websocket.send_json({
            "type": "snapshot",
            "presence": public_presence,
            "locks": public_locks,
            "focus": public_focus,
            "self": {"user_id": str(user.user_public_id), "connection_id": connection_id, "can_edit": can_edit},
            "revision": snapshot_revision,
        })
        await collab.publish(protocol_id, {
            "type": "presence_join",
            "user_id": str(user.user_public_id),
            "display_name": user.display_name,
        })

        bucket = TokenBucket()
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            runtime_metrics.count("collab_ws_messages_in")
            # K3-O1: entzogenes Recht wirkt beim nächsten Frame, nicht erst bei der periodischen Prüfung
            code = await guard.close_code(token=token, protocol_public_id=protocol_public_id, protocol_id=protocol_id, user_id=user.user_id)
            if code is not None:
                await _close(websocket, code)
                break
            if guard.latest is not None:
                latest, guard.latest = guard.latest, None
                await apply_edit_right(_can_edit(latest))
            # Binär-Frames kennt das Protokoll nicht: receive_text() würde KeyError('text') werfen und als
            # Serverfehler im Fehlerprotokoll landen. Sie zählen für das Limit, werden sonst ignoriert.
            raw = message.get("text")
            if not bucket.take():
                # Härtung (P2-1): Schleife/Skript statt Bedienung - Verbindung schliessen (1008)
                runtime_metrics.count("collab_ws_rate_limited")
                await websocket.close(code=1008)
                break
            try:
                payload = json.loads(raw)  # raw None (Binär-Frame) -> TypeError
            except (TypeError, ValueError, RecursionError):
                # RecursionError: tief verschachtelte Frames ("[[[[…") sind ungültige Eingabe, kein Programmfehler
                continue
            msg_type = payload.get("type") if isinstance(payload, dict) else None
            field_key = payload.get("field_key") if isinstance(payload, dict) else None
            if field_key is not None and (not isinstance(field_key, str) or not _BROADCAST_FIELD_KEY.match(field_key)):
                continue
            if msg_type in ("lock_request", "unlock", "heartbeat") and field_key and not _LOCK_FIELD_KEY.match(field_key):
                continue

            if msg_type == "lock_request" and can_edit and field_key:
                if await collab.connection_lock_count(protocol_id, connection_id) >= MAX_LOCKS_PER_CONNECTION:
                    await websocket.send_json({"type": "lock_denied", "field_key": field_key, "holder": None})
                    continue
                # «Hier übernehmen» (F-06): nur eine eigene Sperre aus einem anderen Tab/Gerät
                takeover = payload.get("takeover") is True
                holder = await collab.try_acquire_lock(
                    protocol_id, field_key, connection_id, user.user_id, user.display_name, takeover=takeover
                )
                if holder is None:
                    await collab.publish(protocol_id, {
                        "type": "lock_acquired",
                        "field_key": field_key,
                        "user_id": str(user.user_public_id),
                        "display_name": user.display_name,
                        "connection_id": connection_id,
                    })
                else:
                    runtime_metrics.count("collab_lock_denied")
                    holder_public_id = await asyncio.to_thread(_public_user_id_map, {holder["user_id"]}, user.current_tenant_id)
                    public_holder = _public_lock(holder, str(holder_public_id[holder["user_id"]]))
                    await websocket.send_json({"type": "lock_denied", "field_key": field_key, "holder": public_holder})

            elif msg_type == "unlock" and field_key:
                released = await collab.release_lock(protocol_id, field_key, user.user_id, connection_id)
                if released:
                    await collab.publish(protocol_id, {"type": "lock_released", "field_key": field_key})

            elif msg_type == "heartbeat" and can_edit and field_key:
                # F-11: ohne Bearbeitungsrecht keine Verlängerung (Sperre läuft ab bzw. ist frei)
                await collab.refresh_lock(protocol_id, field_key, user.user_id, connection_id)

            elif msg_type == "field_update" and can_edit and field_key:
                # Collaboration 1.7: bestätigte Inhalte verteilt der Server selbst nach dem Commit
                # (collab_events, mit Revision). Inhalte vom Client werden nicht mehr weitergereicht
                # (F-13: vorher ungeprüft an alle). Nur Termin-Hinweise mit ID bleiben, weil Termine
                # über die allgemeine Terminverwaltung laufen; ältere Clients senden weiter, das
                # schadet nicht.
                hint = parse_event_hint(field_key, payload.get("patch"))
                if hint is None:
                    runtime_metrics.count("collab_client_update_ignored")
                    continue
                await collab.publish(protocol_id, {
                    "type": "field_update",
                    "field_key": "event-changed",
                    "patch": hint,
                    "user_id": str(user.user_public_id),
                    "display_name": user.display_name,
                    "origin_connection_id": connection_id,
                })

            elif msg_type == "focus":
                # Lesende dürfen zeigen, wo sie sind (viewing); kanalweit nur dieses Protokoll
                focus = parse_focus(payload, can_edit=can_edit)
                if focus is not None:
                    await focus_throttle.submit(focus)

            # «status_changed» vom Client: seit 1.7 sendet der Server den Status nach dem Speichern
            # (P2-6); die Meldung älterer Clients wird ignoriert.

    except WebSocketDisconnect:
        pass
    except Exception as exc:
        # Same reasoning as _record_ws_error's docstring: this loop runs for the life of the
        # WebSocket connection, outside the HTTP request/response cycle the global handlers
        # watch, so an unexpected bug here would otherwise never reach system_error_log.
        _record_ws_error(exc, user)
    finally:
        forward_task.cancel()
        try:
            await forward_task
        except asyncio.CancelledError:
            pass
        for task in (poll_task, revalidate_task):
            if task is None:
                continue
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await focus_throttle.close()
        await fanout.unsubscribe(subscription)

        _local_sockets.pop(websocket, None)
        _release_user_slot(user.user_id)
        try:
            released_fields = await collab.release_all_for_connection(protocol_id, connection_id)
            await collab.leave(protocol_id, connection_id)
            await redis.delete(connection_owner_key(connection_id))
            remaining_presence = await collab.presence_snapshot(protocol_id)
        except RedisError:
            # Redis gerade weg (Neustart): Freigabe nachholen, sobald es wieder da ist (F-12) -
            # vorher blieb die Sperre bis zum TTL stehen.
            _pending_releases.append((protocol_id, connection_id))
        else:
            await _announce_departure(collab, protocol_id, user, connection_id, released_fields, remaining_presence, focus_throttle.sent_any)


async def _announce_departure(
    collab: CollaborationService,
    protocol_id: int,
    user: CurrentUser,
    connection_id: str,
    released_fields: list[str],
    remaining_presence: list[dict],
    sent_focus: bool,
) -> None:
    still_present = any(int(entry.get("user_id", -1)) == user.user_id for entry in remaining_presence)
    try:
        for field_key in released_fields:
            await collab.publish(protocol_id, {"type": "lock_released", "field_key": field_key})
        if sent_focus:
            await collab.publish(protocol_id, {
                "type": "presence_focus",
                "user_id": str(user.user_public_id),
                "display_name": user.display_name,
                "connection_id": connection_id,
                "element_id": None,
                "block_id": None,
                "mode": None,
            })
        if not still_present:
            await collab.publish(protocol_id, {
                "type": "presence_leave",
                "user_id": str(user.user_public_id),
                "display_name": user.display_name,
            })
    except RedisError:
        # Hinweise an die anderen sind Komfort: ihr nächster Snapshot/Abgleich stimmt wieder
        pass
