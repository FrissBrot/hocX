"""Temporäre Sperren von Quellen (Audit Abschnitt 8.2/8.3, Stufe 4/5).

Stufen: 1 Monitoring (nur Ereignis) → 2 reduzierte Grenzen (L1/L2 weich) → 3 zusätzliche Prüfung
für unbekannte Geräte (L1/L2 hart oder hohes Risiko) → **4 temporäre Sperre** der Quelle für die
Anmelde-Endpunkte (nicht die ganze App), wenn Stufe 3 in 24 h ``auth_block_strikes``-mal erreicht
wurde. Dauer exponentiell je Wiederholung in 7 Tagen (``auth_block_minutes``, Standard
60 → 360 → 1440 Minuten, nie länger als 24 h automatisch). Stufe 5 (manuell) setzt ein
Plattform-Admin mit Begründung und Ablauf.

Gesperrt wird ein Pseudonym (HMAC der Quelle /32 bzw. /64, oder des Netzes /24), nie eine Adresse
im Klartext. Bekannte Geräte sind ausgenommen (Abschnitt 6.3). Plattform-Admins (Ziti) sind von
App-IP-Sperren ausgenommen: der Admin-Login ruft ``is_blocked`` bewusst nicht auf (Notfallzugang).
Jedes Setzen/Aufheben erzeugt ein Ereignis ``block.set``/``block.clear`` mit gekürztem Subjekt,
Admin und (ab 1.6) Vorfall, damit der Verlauf der Sperren-Seite daraus entsteht.

1.6 - Netz-Fingerprint-Sperre (Bereich ``net_fp``): Anmeldeereignisse tragen als Netz-Pseudonym
``ip_fingerprint`` (/24 bzw. /48, identisch mit ``audit_log.ip_hash``), die Sperren dagegen eigene
Zähler-Pseudonyme. Eine Sperre aus einem Ereignis («Quelle sperren») sperrt deshalb direkt den
Fingerprint; ``is_blocked`` prüft ihn zusätzlich. Die Pseudonyme unterscheiden sich in der Länge
(Fingerprint 16, Zähler 24 Zeichen) und kollidieren so nie im selben Schlüsselraum.

1.19 - Sperren überleben einen Neustart: Redis läuft im Release-Stack flüchtig (tmpfs, ohne
Snapshot). Aktive Sperren (``auth_source_block``) und der Wiederholungszähler
(``auth_block_history``) liegen deshalb zusätzlich in der Datenbank (Migration 2160, nur
Systemkontext). Schreiben: Datenbank zuerst, dann Redis. Lesen: Redis wie bisher; fehlt dort der
Abgleich-Merker ``_SYNCED`` (Kaltstart, Redis-Neustart, spätestens alle ``SYNC_SECONDS``), lädt
``_ensure_synced`` die aktiven Sperren aus der Datenbank nach - so fragt nicht jeder Login die
Datenbank. Der Abgleich füllt nur fehlende Schlüssel (SET NX, überschreibt nie eine neuere
Verlängerung) und überspringt Subjekte mit frischem Aufhebe-Grabstein (``_CLEARED``), damit eine
gleichzeitig aufgehobene Sperre nicht zurückkehrt. Redis weg: unverändert (keine Sperrprüfung, die
Notgrenzen in guard.py weisen unbekannte Geräte mit 503 ab - fail-closed). Abgelaufene Zeilen
räumt der Job ``auth_security_maintenance`` (``purge``).
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, fields

import redis as redis_sync
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth_security import events
from app.auth_security import context as request_context
from app.core.auth_pseudonym import counter_subject, net_hash, source_address
from app.core.config import settings
from app.core.db import system_session
from app.core.rate_limit import LimiterUnavailable, SlidingCounter, note_backend_error, sliding_consume
from app.core.redis_client import get_redis_sync

_PREFIX = "authblock:src:"
_HISTORY = "authblock:history:"
# Abgewiesene Anmeldeversuche je Sperre (Zähler der Sperren-Seite, läuft mit der Sperre ab)
_HITS = "authblock:hits:"
# 1.19: Grabstein einer eben aufgehobenen Sperre (der Abgleich aus der DB lässt sie dann aus)
_CLEARED = "authblock:cleared:"
CLEARED_SECONDS = 120
# 1.19: Merker «Redis ist mit der DB abgeglichen». Bewusst ausserhalb von «authblock:*»: Tests leeren
# diese Schlüssel (und die Tabellen) zwischen Fällen; ein Neustart von Redis löscht ihn ohnehin.
_SYNCED = "authsync:blocks"
SYNC_SECONDS = 300
# Datenbank nicht erreichbar: kurz nicht erneut versuchen (nicht bei jedem Login)
SYNC_RETRY_SECONDS = 30
HISTORY_SECONDS = 7 * 24 * 3600
# Setzt den Schlüssel nur, wenn er fehlt und kein Grabstein liegt (atomar)
_FILL_LUA = (
    "if redis.call('EXISTS', KEYS[2]) == 1 then return 0 end "
    "if redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2], 'NX') then return 1 end return 0"
)
# Automatische Sperre: 0 = eben aufgehoben (Grabstein), 2 = es gibt schon eine Sperre (z. B. eine
# gleichzeitig gesetzte manuelle - nie überschreiben), 1 = gesetzt
_SET_UNLESS_CLEARED_LUA = (
    "if redis.call('EXISTS', KEYS[2]) == 1 then return 0 end "
    "if redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2], 'NX') then return 1 end return 2"
)
# Nur ein Prozess lädt nach einem Neustart aus der DB (Security-Review: kein Ansturm je Login)
_SYNC_LOCK = "authsync:blocks:lock"
SYNC_LOCK_SECONDS = 30
# Fehlerprotokoll bei DB-Ausfall höchstens einmal je Minute (nicht je Login)
_DB_ERROR_NOTED = "authsync:blocks:db-error"
# Obergrenze des Nachladens; wird sie erreicht, steht es im Fehlerprotokoll
SYNC_MAX_ROWS = 50_000
_logger = logging.getLogger(__name__)
MAX_AUTOMATIC_MINUTES = 24 * 60
MAX_MANUAL_MINUTES = 30 * 24 * 60
SCOPES = ("source", "net", "net_fp")
# Länge der gekürzten Pseudonyme in Ereignissen und Oberfläche (wie read_service._short)
SHORT = 12


@dataclass(frozen=True)
class Block:
    subject: str          # Pseudonym der Quelle
    scope: str            # "source" (/32, /64), "net" (/24, /48) oder "net_fp" (Netz-Fingerprint aus Ereignissen)
    until: int            # Unix-Zeit
    reason: str
    manual: bool
    stage: int
    # 1.6 (ältere Redis-Einträge haben sie nicht - Standardwerte)
    created: int = 0      # Unix-Zeit des Setzens bzw. der letzten Verlängerung
    minutes: int = 0      # gesetzte Dauer
    admin_id: int | None = None      # Plattform-Admin bei Stufe 5
    incident_id: int | None = None   # Vorfall (1.6: Sperre aus einem Vorfall heraus)
    repeat: int = 0       # automatisch: wievielte Sperre dieser Quelle in 7 Tagen

    @classmethod
    def from_json(cls, raw: str | bytes) -> Block:
        data = json.loads(raw)
        known = {field.name for field in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in known})

    @property
    def short(self) -> str:
        return self.subject[:SHORT]


def _subjects(ip: str | None) -> list[tuple[str, str]]:
    address = source_address(ip)
    subjects = [("source", counter_subject("block-source", address.exact))]
    if address.version is not None:
        # IPv4 /24, IPv6 /48 (Security-Review M5)
        subjects.append(("net", counter_subject("block-net", address.net)))
    return subjects


def subject_for(ip: str, scope: str = "source") -> str:
    address = source_address(ip)
    return counter_subject("block-net", address.net) if scope == "net" else counter_subject("block-source", address.exact)


def _durations() -> list[int]:
    values = [int(part) for part in settings.auth_block_minutes.split(",") if part.strip().isdigit()]
    return [min(value, MAX_AUTOMATIC_MINUTES) for value in values] or [60]


def automatic_durations() -> list[int]:
    return _durations()


def _checked_subjects(ip: str | None) -> list[str]:
    subjects = [subject for _scope, subject in _subjects(ip)]
    fingerprint = net_hash(ip)
    if fingerprint:
        subjects.append(fingerprint)
    return subjects


# ── Datenbank (1.19) ───────────────────────────────────────────────────


_BLOCK_COLUMNS = (
    "subject, scope, stage, manual, reason, minutes, repeat_count, admin_id, incident_id, "
    "CAST(extract(epoch FROM created_at) AS bigint) AS created, CAST(extract(epoch FROM until) AS bigint) AS until"
)


def _row_block(row) -> Block:
    return Block(
        subject=row.subject, scope=row.scope, until=int(row.until), reason=row.reason, manual=bool(row.manual), stage=int(row.stage),
        created=int(row.created), minutes=int(row.minutes), admin_id=row.admin_id, incident_id=row.incident_id, repeat=int(row.repeat_count),
    )


def _db_save(block: Block, *, replace_active: bool = True) -> bool:
    """Zeile schreiben. ``replace_active`` False (automatische Sperre): eine noch aktive Sperre
    derselben Quelle (z. B. gleichzeitig manuell gesetzt) bleibt unverändert - dann False."""
    with system_session("auth:blocks") as db:
        result = db.execute(
            text(
                "INSERT INTO auth_source_block (subject, scope, stage, manual, reason, minutes, repeat_count, admin_id, incident_id, "
                "created_at, until, updated_at) VALUES (:subject, :scope, :stage, :manual, :reason, :minutes, :repeat, :admin_id, "
                ":incident_id, to_timestamp(:created), to_timestamp(:until), now()) "
                "ON CONFLICT (subject) DO UPDATE SET scope = EXCLUDED.scope, stage = EXCLUDED.stage, manual = EXCLUDED.manual, "
                "reason = EXCLUDED.reason, minutes = EXCLUDED.minutes, repeat_count = EXCLUDED.repeat_count, "
                "admin_id = EXCLUDED.admin_id, incident_id = EXCLUDED.incident_id, created_at = EXCLUDED.created_at, "
                "until = EXCLUDED.until, updated_at = now()"
                + ("" if replace_active else " WHERE auth_source_block.until <= now()")
            ),
            {
                "subject": block.subject, "scope": block.scope, "stage": block.stage, "manual": block.manual, "reason": block.reason,
                "minutes": block.minutes, "repeat": block.repeat, "admin_id": block.admin_id, "incident_id": block.incident_id,
                "created": block.created or int(time.time()), "until": block.until,
            },
        )
        db.commit()
    return bool(result.rowcount)


def _db_delete(subject: str) -> Block | None:
    with system_session("auth:blocks") as db:
        row = db.execute(
            text(f"DELETE FROM auth_source_block WHERE subject = :subject RETURNING {_BLOCK_COLUMNS}"),  # sql-ok: feste Spaltenliste
            {"subject": subject},
        ).first()
        db.commit()
    return _row_block(row) if row else None


def _db_active() -> list[Block]:
    with system_session("auth:blocks") as db:
        rows = db.execute(
            text(f"SELECT {_BLOCK_COLUMNS} FROM auth_source_block WHERE until > now() ORDER BY until DESC LIMIT :limit"),  # sql-ok: feste Spaltenliste
            {"limit": SYNC_MAX_ROWS},
        ).all()
    if len(rows) >= SYNC_MAX_ROWS:
        _record_db_error(RuntimeError(f"Login-Sperren: mehr als {SYNC_MAX_ROWS} aktive Sperren, kürzeste nicht nachgeladen"))
    return [_row_block(row) for row in rows]


def _db_repeat(subject: str, floor: int) -> int:
    """Wiederholung in 7 Tagen hochzählen (gleitend ab der letzten Sperre wie der Redis-Schlüssel).
    ``floor``: Stand aus Redis - der grössere Wert gilt (beide Seiten laufen so wieder zusammen)."""
    with system_session("auth:blocks") as db:
        value = db.execute(
            text(
                "INSERT INTO auth_block_history AS h (subject, repeat_count, expires_at) "
                "VALUES (:subject, GREATEST(:floor, 1), now() + make_interval(secs => :ttl)) "
                "ON CONFLICT (subject) DO UPDATE SET repeat_count = GREATEST("
                "CASE WHEN h.expires_at > now() THEN h.repeat_count + 1 ELSE 1 END, :floor), "
                "expires_at = now() + make_interval(secs => :ttl) RETURNING repeat_count"
            ),
            {"subject": subject, "floor": int(floor), "ttl": HISTORY_SECONDS},
        ).scalar_one()
        db.commit()
    return int(value)


def purge(db: Session) -> dict[str, int]:
    """Abgelaufene Sperren und Wiederholungszähler löschen (Job ``auth_security_maintenance``)."""
    expired = db.execute(text("DELETE FROM auth_source_block WHERE until < now()")).rowcount or 0
    history = db.execute(text("DELETE FROM auth_block_history WHERE expires_at < now()")).rowcount or 0
    return {"blocks": expired, "history": history}


def _record_db_error(exc: Exception) -> None:
    """Fehler des DB-Wegs ins Fehlerprotokoll (ausserhalb der Anfrage-Session). Best effort."""
    _logger.warning("Login-Sperren: Datenbank-Weg gescheitert (%s)", type(exc).__name__)
    try:
        if not get_redis_sync().set(_DB_ERROR_NOTED, "1", nx=True, ex=60):
            return
    except redis_sync.RedisError:
        pass
    try:
        from app.core.error_log import record_system_error

        with system_session("auth:blocks") as db:
            record_system_error(db, exc=exc)
    except Exception:  # noqa: BLE001 - Fehlerprotokoll selbst nicht erreichbar (DB weg): nur Log oben
        _logger.exception("Login-Sperren: Fehlerprotokoll nicht erreichbar")


def _ensure_synced(client: redis_sync.Redis) -> None:
    """Fehlt der Abgleich-Merker (Redis neu gestartet bzw. ``SYNC_SECONDS`` um), aktive Sperren aus
    der Datenbank nach Redis laden. Redis-Fehler gehen an den Aufrufer (wie bisher)."""
    if client.exists(_SYNCED):
        return
    # Nur der Gewinner fragt die DB; alle anderen arbeiten mit dem Redis-Stand weiter (nach einem
    # Neustart höchstens die Dauer einer Abfrage lang ohne die nachgeladenen Sperren).
    if not client.set(_SYNC_LOCK, "1", nx=True, ex=SYNC_LOCK_SECONDS):
        return
    try:
        active = _db_active()
    except Exception as exc:  # noqa: BLE001 - DB weg: Redis-Stand gilt weiter, kurz später erneut versuchen
        client.set(_SYNCED, "retry", ex=SYNC_RETRY_SECONDS)
        client.delete(_SYNC_LOCK)
        _record_db_error(exc)
        return
    now = int(time.time())
    pipe = client.pipeline(transaction=False)
    for block in active:
        ttl = block.until - now
        if ttl > 0:
            pipe.eval(_FILL_LUA, 2, f"{_PREFIX}{block.subject}", f"{_CLEARED}{block.subject}", json.dumps(block.__dict__), ttl)
    pipe.set(_SYNCED, "1", ex=SYNC_SECONDS)
    pipe.delete(_SYNC_LOCK)
    pipe.execute()


def resync() -> None:
    """Abgleich sofort erzwingen (Start, CLI, Tests: simulierter Redis-Neustart)."""
    client = get_redis_sync()
    client.delete(_SYNCED, _SYNC_LOCK)
    _ensure_synced(client)


def is_blocked(ip: str | None) -> Block | None:
    """Aktive Sperre dieser Quelle, ihres Netzes (/24, /48) oder ihres Netz-Fingerprints. Redis weg:
    keine Sperre (die Notgrenzen der Anmeldung greifen dann, siehe guard.py)."""
    try:
        client = get_redis_sync()
        _ensure_synced(client)
        values = client.mget([f"{_PREFIX}{subject}" for subject in _checked_subjects(ip)])
    except redis_sync.RedisError as exc:
        note_backend_error(exc)
        return None
    for raw in values:
        if raw:
            block = Block.from_json(raw)
            if block.until > time.time():
                return block
    return None


def count_rejection(block: Block) -> None:
    """Abgewiesener Anmeldeversuch durch diese Sperre (Zähler «Abgewiesen»). Best effort."""
    try:
        client = get_redis_sync()
        key = f"{_HITS}{block.subject}"
        client.incr(key)
        client.expire(key, max(60, block.until - int(time.time()) + 3600))
    except redis_sync.RedisError as exc:
        note_backend_error(exc)


def rejections(subjects: list[str]) -> dict[str, int]:
    if not subjects:
        return {}
    try:
        values = get_redis_sync().mget([f"{_HITS}{subject}" for subject in subjects])
    except redis_sync.RedisError as exc:
        note_backend_error(exc)
        return {}
    return {subject: int(value or 0) for subject, value in zip(subjects, values, strict=True)}


def get(subject: str) -> Block | None:
    client = get_redis_sync()
    _ensure_synced(client)
    raw = client.get(f"{_PREFIX}{subject}")
    if not raw:
        return None
    block = Block.from_json(raw)
    return block if block.until > time.time() else None


def _store(block: Block, *, event_reason: str, admin_id: int | None, tenant_id: int | None = None) -> None:
    """Manuelle Sperre: Datenbank zuerst (überlebt den Neustart), dann das Ereignis ``block.set`` -
    die Sperre wirkt ab hier spätestens mit dem nächsten Abgleich, auch wenn Redis gleich scheitert
    (Security-Review: keine wirksame Sperre ohne Spur) -, dann Redis (schneller Lesepfad)."""
    _db_save(block)
    _event("block.set", block, reason=event_reason, admin_id=admin_id, tenant_id=tenant_id)
    _store_redis(block)


def _store_redis(block: Block) -> None:
    client = get_redis_sync()
    ttl = max(1, block.until - int(time.time()))
    pipe = client.pipeline(transaction=True)
    pipe.delete(f"{_CLEARED}{block.subject}")
    pipe.set(f"{_PREFIX}{block.subject}", json.dumps(block.__dict__), ex=ttl)
    pipe.execute()


def _event(event_type: str, block: Block, *, reason: str, admin_id: int | None, tenant_id: int | None = None) -> None:
    """``block.set``/``block.clear`` mit gekürztem Subjekt, Admin und Vorfall. Setzt ein Admin die
    Sperre, gehört das Netz des Ereignisses nicht ihm, sondern der gesperrten Quelle: bei einer
    Fingerprint-Sperre ist das der Fingerprint selbst, sonst bleibt es leer (Adresse unbekannt)."""
    ctx = None
    if admin_id is not None:
        current = request_context.current()
        ctx = request_context.RequestContext(
            ip=None, net_hash=block.subject if block.scope == "net_fp" else None, ip_hash=None, private=False,
            request_id=current.request_id, user_agent_family=None, host=current.host, host_kind=current.host_kind,
            endpoint=current.endpoint, country=None,
        )
    events.record(
        ctx=ctx, event_type=event_type, outcome="info", platform_admin_id=admin_id, tenant_id=tenant_id,
        details={
            "reason": reason, "minutes": block.minutes, "stage": block.stage, "scope": block.scope, "subject": block.short,
            "admin_id": admin_id, "incident_id": block.incident_id, "kind": "manual" if block.manual else "automatic",
            "repeat": block.repeat or None,
        },
    )


def strike(ip: str | None, *, reason: str, tenant_id: int | None = None) -> Block | None:
    """Stufe 3 erreicht: zählt einen «Strike» (24 h). Ab ``auth_block_strikes`` wird die Quelle
    gesperrt. Liefert die neue Sperre oder None."""
    if not ip:
        return None
    address = source_address(ip)
    try:
        (count,) = sliding_consume([SlidingCounter("block-strike", address.exact, 24 * 3600)])
        if count < settings.auth_block_strikes:
            return None
        client = get_redis_sync()
        _ensure_synced(client)
        # IPv6: das /48 sperren, sonst wechselt ein Angreifer einfach das /64
        scope = "net" if address.version == 6 else "source"
        subject = subject_for(ip, scope)
        if client.exists(f"{_PREFIX}{subject}"):
            return None
        history_key = f"{_HISTORY}{subject}"
        repeat = int(client.incr(history_key))
        client.expire(history_key, HISTORY_SECONDS)
    except (LimiterUnavailable, redis_sync.RedisError):
        return None
    # 1.19: Wiederholung auch in der DB - nach einem Redis-Neustart zählt die Eskalation weiter
    try:
        persisted = _db_repeat(subject, repeat)
    except Exception as exc:  # noqa: BLE001 - DB weg: Redis-Zähler gilt, Sperre trotzdem setzen
        _record_db_error(exc)
    else:
        if persisted != repeat:
            repeat = persisted
            try:
                client.set(history_key, repeat, ex=HISTORY_SECONDS)
            except redis_sync.RedisError as exc:
                note_backend_error(exc)
    durations = _durations()
    minutes = durations[min(repeat - 1, len(durations) - 1)]
    now = int(time.time())
    block = Block(subject=subject, scope=scope, until=now + minutes * 60, reason=reason, manual=False, stage=4, created=now, minutes=minutes, repeat=repeat)
    # DB zuerst; scheitert sie, gilt die Sperre trotzdem in Redis (Login-Schutz vor Dauerhaftigkeit)
    try:
        persisted_block = _db_save(block, replace_active=False)
    except Exception as exc:  # noqa: BLE001 - DB weg: Sperre nur in Redis, Fehlerprotokoll
        _record_db_error(exc)
        persisted_block = False
    else:
        if not persisted_block:
            return None   # aktive Sperre derselben Quelle besteht schon (DB)
    try:
        outcome = int(get_redis_sync().eval(
            _SET_UNLESS_CLEARED_LUA, 2, f"{_PREFIX}{subject}", f"{_CLEARED}{subject}", json.dumps(block.__dict__), max(1, minutes * 60),
        ))
    except redis_sync.RedisError as exc:
        note_backend_error(exc)
        outcome = 1 if persisted_block else 2   # mit DB-Zeile wirkt sie nach dem nächsten Abgleich
    if outcome == 2:
        return None
    if outcome == 0:
        # Eben aufgehoben (Grabstein): nicht gleich wieder sperren und die DB-Zeile zurücknehmen,
        # sonst käme die Sperre nach Ablauf des Grabsteins über den Abgleich zurück.
        if persisted_block:
            try:
                _db_delete(subject)
            except Exception as exc:  # noqa: BLE001 - Fehlerprotokoll; Zeile läuft mit der Sperre ab
                _record_db_error(exc)
        return None
    _event("block.set", block, reason=reason, admin_id=None, tenant_id=tenant_id)
    return block


def _check_subject(subject: str, scope: str) -> None:
    """Subjekte kommen nur aus eigenen Pseudonymen: Fingerprint 16 Hex-Zeichen, Zähler 24."""
    expected = 16 if scope == "net_fp" else 24
    if len(subject) != expected or any(ch not in "0123456789abcdef" for ch in subject):
        raise ValueError("ungültige Quelle")


def set_manual(
    *, ip: str | None = None, subject: str | None = None, scope: str = "source", minutes: int, reason: str, admin_id: int | None = None,
    incident_id: int | None = None,
) -> Block:
    """Stufe 5: manuelle Sperre durch einen Plattform-Admin (Begründung und Ablauf Pflicht).
    ``scope="net_fp"`` sperrt einen Netz-Fingerprint aus einem Ereignis (``subject`` Pflicht) oder
    das Netz einer eingegebenen Adresse."""
    if not reason.strip():
        raise ValueError("Begründung fehlt")
    if scope not in SCOPES:
        raise ValueError("unbekannter Bereich")
    if subject:
        _check_subject(subject, scope)
    elif ip:
        subject = net_hash(ip) if scope == "net_fp" else subject_for(ip, scope)
    if not subject:
        raise ValueError("Quelle fehlt")
    minutes = max(1, min(int(minutes), MAX_MANUAL_MINUTES))
    now = int(time.time())
    block = Block(
        subject=subject, scope=scope, until=now + minutes * 60, reason=reason.strip()[:200], manual=True, stage=5,
        created=now, minutes=minutes, admin_id=admin_id, incident_id=incident_id,
    )
    _store(block, event_reason="manual", admin_id=admin_id)
    return block


def extend(subject: str, *, minutes: int, reason: str, admin_id: int) -> Block | None:
    """Sperre verlängern = ab jetzt eine manuelle Sperre (Stufe 5) derselben Quelle, Ablauf um
    ``minutes`` später (höchstens 30 Tage ab jetzt). Auch eine automatische Sperre wird so manuell
    (User-Entscheid 2026-11-23); None, wenn es die Sperre nicht (mehr) gibt."""
    if not reason.strip():
        raise ValueError("Begründung fehlt")
    current = get(subject)
    if current is None:
        return None
    minutes = max(1, min(int(minutes), MAX_MANUAL_MINUTES))
    now = int(time.time())
    until = min(max(current.until, now) + minutes * 60, now + MAX_MANUAL_MINUTES * 60)
    block = Block(
        subject=current.subject, scope=current.scope, until=until, reason=reason.strip()[:200], manual=True, stage=5,
        created=now, minutes=max(1, (until - now) // 60), admin_id=admin_id, incident_id=current.incident_id,
    )
    _store(block, event_reason="extend", admin_id=admin_id)
    return block


def clear(subject: str, *, admin_id: int | None = None) -> bool:
    """Sperre aufheben. Reihenfolge gegen Wettläufe (Security-Review): Grabstein zuerst (ein
    gleichzeitiger Abgleich bzw. eine gleichzeitige automatische Sperre schreibt dann nicht mehr nach
    Redis und nimmt ihre DB-Zeile zurück), dann die Datenbank (sonst käme die Sperre beim nächsten
    Abgleich zurück), dann Redis. Scheitert Redis nach der DB, entsteht das Ereignis trotzdem."""
    client = get_redis_sync()
    client.set(f"{_CLEARED}{subject}", "1", ex=CLEARED_SECONDS)
    stored = _db_delete(subject)
    reason = "manual" if admin_id else "cli"
    try:
        pipe = client.pipeline(transaction=True)
        pipe.getdel(f"{_PREFIX}{subject}")
        pipe.delete(f"{_HITS}{subject}")
        raw, _hits = pipe.execute()
    except redis_sync.RedisError:
        if stored is not None and stored.until > time.time():
            _event("block.clear", stored, reason=reason, admin_id=admin_id)
        raise
    removed = bool(raw) or (stored is not None and stored.until > time.time())
    if removed:
        block = Block.from_json(raw) if raw else stored
        _event("block.clear", block, reason=reason, admin_id=admin_id)
    return removed


def active_blocks(limit: int = 500) -> list[Block]:
    client = get_redis_sync()
    _ensure_synced(client)
    blocks: list[Block] = []
    for key in client.scan_iter(f"{_PREFIX}*", count=200):
        raw = client.get(key)
        if raw:
            blocks.append(Block.from_json(raw))
        if len(blocks) >= limit:
            break
    return sorted(blocks, key=lambda block: block.until, reverse=True)
