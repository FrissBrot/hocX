"""Erkennung nach der Anmeldung (1.9.1, Security-Audit D-01).

Die Prävention (RLS, Mandanten-Scoping, einheitliche 404) lehnt fremde Zugriffe ab - bisher erfuhr
davon niemand. Hier entstehen daraus Sicherheitsereignisse, die die Alarmregeln in ``threats.py``
auswerten (``authz_probe``, ``rls_violation``):

- **Abgelehnte Zugriffe je Konto:** Der globale ``HTTPException``-Handler (``main.py``) meldet jede
  403/404-Antwort an ein *angemeldetes* Mandantenkonto (``request.state.hocx_actor``, gesetzt in
  ``get_optional_current_user``). Gezählt wird in Redis je Konto (HMAC-Schlüssel wie
  ``core/rate_limit.py``, festes Fenster). Beim Erreichen der Schwelle
  ``auth_alert_authz_denials`` entsteht genau ein Ereignis ``access.denied_burst`` je Fenster.
  Gespeichert werden nur Zahlen und das Pseudonym - kein Pfad, keine IDs (Pfade können Tokens
  tragen). Normale Abläufe zählen nicht (``step_up_required`` ist eine Aufforderung, keine Ablehnung).
- **Datenbankfehler 42501** (Rechte- bzw. RLS-Verletzung ``new row violates row-level security
  policy``): ``record_system_error`` meldet ihn als ``access.rls_violation`` - immer kritisch,
  denn er bedeutet, dass ein Codepfad an der ersten Linie vorbei bis zur Datenbank kam.

Redis weg: kein Zählen (der Limiter-Ausfall meldet sich selbst als ``ratelimit.backend_error``).
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

_logger = logging.getLogger(__name__)

# Fenster für die Zählung abgelehnter Zugriffe (Regel authz_probe wertet die Ereignisse 15 min aus)
DENIED_WINDOW_SECONDS = 10 * 60
# Fehlercodes, die zum normalen Ablauf gehören und keine Ablehnung sind
# (Abo-Grenzen sind keine Sondierung: Module ohne Buchung fragt die Oberfläche teils trotzdem an)
_BENIGN_CODES = frozenset({"step_up_required", "mfa_setup_required", "admin_step_up_required", "feature_not_booked", "feature_read_only"})
# 42501 = insufficient_privilege (auch «new row violates row-level security policy»)
PRIVILEGE_SQLSTATE = "42501"
_RLS_EVENT_MIN_INTERVAL_SECONDS = 10.0


@dataclass(frozen=True)
class Actor:
    """Angemeldetes Mandantenkonto der laufenden Anfrage (nur für die Zählung)."""

    user_id: int
    tenant_id: int
    email: str


def remember_actor(request, *, user_id: int, tenant_id: int, email: str) -> None:
    if request is None:
        return
    try:
        request.state.hocx_actor = Actor(user_id=user_id, tenant_id=tenant_id, email=email)
    except Exception:  # noqa: BLE001 - Request-Attrappe in Tests ohne state: nur keine Zählung
        pass


def actor_of(request) -> Actor | None:
    state = getattr(request, "state", None)
    actor = getattr(state, "hocx_actor", None) if state is not None else None
    return actor if isinstance(actor, Actor) else None


def _detail_code(detail) -> str | None:
    return detail.get("code") if isinstance(detail, dict) and isinstance(detail.get("code"), str) else None


def counts_as_denied(status_code: int, detail) -> bool:
    return status_code in (403, 404) and _detail_code(detail) not in _BENIGN_CODES


def _without_path():
    """Kontext der Anfrage ohne Pfad (Security-Review M1): Pfade tragen fremde IDs oder Tokens."""
    import dataclasses

    from app.auth_security import context as request_context

    return dataclasses.replace(request_context.current(), endpoint=None)


def note_denied(actor: Actor, status_code: int, endpoint: str | None = None) -> int | None:
    """Zählt eine Ablehnung (synchron, im Threadpool aufrufen). Liefert den Zählerstand oder None
    (Redis weg). Beim Erreichen der Schwelle: ein Ereignis ``access.denied_burst``.

    Mit ``endpoint`` zusätzlich die Enumerations-Erkennung (D-01, 1.17): wie viele *verschiedene*
    Objekte ein Konto erfolglos anfragt (403/404). Viele Ablehnungen auf dieselbe Stelle sind kein
    Durchprobieren; viele *verschiedene* Ziele schon. Gezählt wird über HyperLogLog je Konto und
    Fenster; der Pfad dient nur als Element der Schätzung (HLL speichert ihn nicht lesbar) und steht
    nie im Ereignis - dort nur die Zahl. Beim Erreichen von ``auth_alert_enum_distinct`` genau ein
    Ereignis ``access.enumeration`` je Fenster."""
    from app.auth_security import events
    from app.core.auth_pseudonym import subject_hash
    from app.core.config import settings
    from app.core.rate_limit import _FIXED_LUA, LimiterUnavailable, _run, hll_observe, redis_key

    threshold = max(1, int(settings.auth_alert_authz_denials))
    try:
        total = int(_run("fixed", _FIXED_LUA, [redis_key("authz-denied", str(actor.user_id))], [DENIED_WINDOW_SECONDS])[0])
    except LimiterUnavailable:
        return None
    if total == threshold:
        events.record(
            ctx=_without_path(),
            event_type="access.denied_burst", outcome="failure", user_id=actor.user_id, tenant_id=actor.tenant_id,
            subject_hash=subject_hash(actor.email), details={"count": total, "minutes": DENIED_WINDOW_SECONDS // 60},
        )
    if endpoint:
        enum_threshold = max(1, int(settings.auth_alert_enum_distinct))
        try:
            distinct = hll_observe("authz-enum", str(actor.user_id), endpoint, window_seconds=DENIED_WINDOW_SECONDS)
            if distinct >= enum_threshold:
                # Genau ein Ereignis je Fenster: der Zähler wird erst ab der Schwelle hochgezählt und
                # nur beim ersten Erreichen (== 1) gemeldet - auch wenn danach dieselbe Stelle wiederkehrt
                # (HLL bleibt dann gleich, meldete sonst erneut).
                fired = int(_run("fixed", _FIXED_LUA, [redis_key("authz-enum-fired", str(actor.user_id))], [DENIED_WINDOW_SECONDS])[0])
                if fired == 1:
                    events.record(
                        ctx=_without_path(),
                        event_type="access.enumeration", outcome="failure", user_id=actor.user_id, tenant_id=actor.tenant_id,
                        subject_hash=subject_hash(actor.email), details={"distinct": distinct, "minutes": DENIED_WINDOW_SECONDS // 60},
                    )
        except LimiterUnavailable:
            return total
    return total


# ── Datenbankfehler 42501 ────────────────────────────────────────────────────────────────

_rls_lock = threading.Lock()
_rls_last = 0.0


def sqlstates_of(exc: BaseException | None) -> set[str]:
    """Alle SQLSTATEs der Ausnahmekette (SQLAlchemy ``orig``, psycopg ``sqlstate``, ``__cause__``,
    ``__context__``) - ein 42501 kann hinter einem Folgefehler (25P02) stecken."""
    codes: set[str] = set()
    seen: set[int] = set()
    stack = [exc]
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        code = getattr(current, "sqlstate", None) or getattr(current, "pgcode", None)
        if isinstance(code, str) and code:
            codes.add(code)
        stack += [getattr(current, "orig", None), current.__cause__, current.__context__]
    return codes


def note_privilege_error(exc: BaseException, *, tenant_id: int | None = None, user_id: int | None = None) -> bool:
    """Meldet einen Datenbankfehler 42501 als Sicherheitsereignis (höchstens eines je 10 s und
    Prozess - ein Fehler in einer Schleife soll die Ereignistabelle nicht fluten). Wirft nie."""
    global _rls_last
    try:
        if PRIVILEGE_SQLSTATE not in sqlstates_of(exc):
            return False
        now = time.monotonic()
        with _rls_lock:
            if now - _rls_last < _RLS_EVENT_MIN_INTERVAL_SECONDS:
                return True
            _rls_last = now
        from app.auth_security import events

        events.record(
            ctx=_without_path(),
            event_type="access.rls_violation", outcome="failure", user_id=user_id, tenant_id=tenant_id,
            actor_kind="user" if user_id else "system", details={"error": PRIVILEGE_SQLSTATE},
        )
        return True
    except Exception:  # noqa: BLE001 - Erkennung darf die Fehlerbehandlung nie stören
        _logger.exception("42501-Erkennung fehlgeschlagen")
        return False
