"""Mengenlimits je Verbindung (Plan 5): Aufrufe je Minute und Tag, Bilder, Originale, Textmenge.

Feste Fenster in Redis (Schlüssel ``ratelimit:claude:<art>:<HMAC(verbindung)>:<fenster>``), atomar
per Lua: erst prüfen, dann zählen - eine abgelehnte Anfrage verbraucht nichts. Redis weg: die
Anfrage wird abgelehnt (fail-closed), nie unbegrenzt durchgelassen.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import redis as redis_sync

from app.core.config import settings
from app.core.rate_limit import LimiterUnavailable, note_backend_error, redis_key

# KEYS: Zähler, ARGV: je Zähler (Grenze, Menge, TTL). Rückgabe {0, index} = Grenze bei Zähler
# index überschritten (nichts gezählt), {1, 0} = gezählt.
_CONSUME_LUA = """
for i, key in ipairs(KEYS) do
  local limit = tonumber(ARGV[3 * i - 2])
  local amount = tonumber(ARGV[3 * i - 1])
  local current = tonumber(redis.call('GET', key) or '0')
  if current + amount > limit then return {0, i} end
end
for i, key in ipairs(KEYS) do
  local amount = tonumber(ARGV[3 * i - 1])
  local ttl = tonumber(ARGV[3 * i])
  redis.call('INCRBY', key, amount)
  if redis.call('TTL', key) < 0 then redis.call('EXPIRE', key, ttl) end
end
return {1, 0}
"""

_script = None


@dataclass(frozen=True)
class Limits:
    calls_per_minute: int
    calls_per_day: int
    images_per_day: int
    originals_per_day: int
    text_chars_per_day: int


def current_limits() -> Limits:
    return Limits(
        calls_per_minute=settings.claude_limit_calls_per_minute, calls_per_day=settings.claude_limit_calls_per_day,
        images_per_day=settings.claude_limit_images_per_day, originals_per_day=settings.claude_limit_originals_per_day,
        text_chars_per_day=settings.claude_limit_text_chars_per_day,
    )


class LimitExceeded(Exception):
    def __init__(self, kind: str, retry_after: int) -> None:
        super().__init__(kind)
        self.kind = kind
        self.retry_after = retry_after


def _window(seconds: int, now: float) -> tuple[int, int]:
    index = int(now // seconds)
    return index, max(1, int((index + 1) * seconds - now))


def consume(connection_id: int, *, calls: int = 0, images: int = 0, originals: int = 0, text_chars: int = 0,
            now: float | None = None) -> None:
    """Zählt die angegebenen Mengen oder wirft LimitExceeded (nichts gezählt) bzw.
    LimiterUnavailable (Redis weg)."""
    global _script
    from app.core.redis_client import get_ratelimit_redis_sync

    now = time.time() if now is None else now
    limits = current_limits()
    subject = str(connection_id)
    counters: list[tuple[str, int, int, int, int]] = []  # (key, limit, amount, ttl, retry)
    if calls:
        minute, retry_minute = _window(60, now)
        day, retry_day = _window(86_400, now)
        counters.append((f"{redis_key('claude_calls_min', subject)}:{minute}", limits.calls_per_minute, calls, 120, retry_minute))
        counters.append((f"{redis_key('claude_calls_day', subject)}:{day}", limits.calls_per_day, calls, 2 * 86_400, retry_day))
    day, retry_day = _window(86_400, now)
    for scope, amount, limit in (("claude_images_day", images, limits.images_per_day), ("claude_originals_day", originals, limits.originals_per_day),
                                 ("claude_text_day", text_chars, limits.text_chars_per_day)):
        if amount:
            counters.append((f"{redis_key(scope, subject)}:{day}", limit, amount, 2 * 86_400, retry_day))
    if not counters:
        return
    kinds = {"claude_calls_min": "calls_per_minute", "claude_calls_day": "calls_per_day", "claude_images_day": "images_per_day",
             "claude_originals_day": "originals_per_day", "claude_text_day": "text_chars_per_day"}
    args: list[int] = []
    for _key, limit, amount, ttl, _retry in counters:
        args += [limit, amount, ttl]
    try:
        client = get_ratelimit_redis_sync()
        if _script is None:
            _script = client.register_script(_CONSUME_LUA)
        allowed, index = _script(keys=[counter[0] for counter in counters], args=args, client=client)
    except (redis_sync.ConnectionError, redis_sync.TimeoutError, redis_sync.ResponseError) as exc:
        note_backend_error(exc)
        raise LimiterUnavailable(str(exc)) from exc
    if not int(allowed):
        key = counters[int(index) - 1][0]
        scope = key[len("ratelimit:"):].split(":", 1)[0]
        raise LimitExceeded(kinds.get(scope, "limit"), counters[int(index) - 1][4])


# Zurückbuchen: nur einen Zähler des Tages, an dem gezählt wurde, und nie unter null
_REFUND_LUA = """
for i, key in ipairs(KEYS) do
  local amount = tonumber(ARGV[i])
  local current = tonumber(redis.call('GET', key) or '0')
  if current > 0 then
    redis.call('DECRBY', key, math.min(current, amount))
  end
end
return 1
"""

_refund_script = None


def refund(connection_id: int, *, at: float, images: int = 0, originals: int = 0) -> None:
    """Bucht Bilder/Originale auf den Tageszähler von ``at`` zurück (1.11: nicht eingelöster,
    abgelaufener Download-Link). Ist der Tag vorbei, gibt es nichts zurückzubuchen (der Zähler
    läuft ohnehin ab). Redis weg: LimiterUnavailable (der Aufrufer versucht es später nochmals)."""
    global _refund_script
    from app.core.redis_client import get_ratelimit_redis_sync

    day, _retry = _window(86_400, at)
    current_day, _ = _window(86_400, time.time())
    if day != current_day:
        return
    subject = str(connection_id)
    keys: list[str] = []
    args: list[int] = []
    for scope, amount in (("claude_images_day", images), ("claude_originals_day", originals)):
        if amount:
            keys.append(f"{redis_key(scope, subject)}:{day}")
            args.append(amount)
    if not keys:
        return
    try:
        client = get_ratelimit_redis_sync()
        if _refund_script is None:
            _refund_script = client.register_script(_REFUND_LUA)
        _refund_script(keys=keys, args=args, client=client)
    except (redis_sync.ConnectionError, redis_sync.TimeoutError, redis_sync.ResponseError) as exc:
        note_backend_error(exc)
        raise LimiterUnavailable(str(exc)) from exc

