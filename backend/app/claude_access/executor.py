"""Ein Werkzeugaufruf von Anfang bis Ende (ohne MCP-Protokoll, damit testbar):
Principal auflösen → Sperren/Bereich/Recht → Aufruflimit → Eingabe prüfen → Werkzeug →
``policy.emit`` → Zugriffsprotokoll. Jeder Ausgang wird protokolliert (ok/denied/limited/error).

Seit 1.17 (Paket T0) ist der Kern ``run_tool`` für beide Kanäle derselbe (Aufruflimit, Kanal der
Registry, Sperre, Bereich, Recht, Eingabeprüfung, Werkzeug, ``emit``). Davor stehen dünne Eingänge:
``execute`` (MCP: Token → ``ConnectionPrincipal``, Zugriffsprotokoll der Verbindung) und - mit A2 -
der Assistent (Sitzung → ``AssistantPrincipal``, Zählzeile ohne Inhalte).

Läuft synchron in einem Thread (eigene DB-Session je Aufruf, wie eine Anfrage der App)."""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from app.claude_access import access_log, limits, policy
from app.claude_access.context import READ_PROOF_PERMISSIONS, ToolContext
from app.claude_access.tools.registry import ToolSpec, load_all
from app.core.rate_limit import LimiterUnavailable
from app.core.security import require_permission

_logger = logging.getLogger("hocx.claude_access")


def invalid_arguments_message(spec: ToolSpec, exc: ValidationError) -> str:
    """Fehlermeldung einer ungültigen Eingabe mit dem Weg zurück (1.19): unbekannte Parameter mit der Liste der
    erlaubten, falsche Werte mit den erlaubten Werten. Alles statisch aus dem Eingabemodell - nie der gesendete Wert."""
    fields, unknown, hints = [], [], []
    for error in exc.errors():
        # Parametername kann vom Modell stammen (unbekannter Parameter): nur Wortzeichen, gekürzt
        name = re.sub(r"[^\w.]", "", ".".join(str(part) for part in error.get("loc", ())))[:40] or "Parameter"
        if error.get("type") == "extra_forbidden":
            unknown.append(name)
            continue
        fields.append(name)
        expected = (error.get("ctx") or {}).get("expected")
        if error.get("type") in ("literal_error", "enum") and isinstance(expected, str) and len(expected) <= 200:
            hints.append(f"{name}: erlaubt {expected}")
    parts = []
    if fields:
        parts.append(f"Ungültige Eingabe: {', '.join(sorted(set(fields))[:10])}.")
    if hints:
        parts.append("; ".join(sorted(set(hints))[:5]) + ".")
    if unknown:
        allowed = ", ".join(spec.input_model.model_fields) or "keine"
        parts.append(f"Unbekannter Parameter: {', '.join(sorted(set(unknown))[:10])} (erlaubt: {allowed}).")
    return " ".join(parts) or "Ungültige Eingabe: Parameter."


@dataclass
class ToolCallResult:
    text: str
    images: list[tuple[bytes, str]] = field(default_factory=list)
    is_error: bool = False
    # Ergebnis fürs Protokoll/Tests
    outcome: str = "ok"
    reason: str | None = None


def _error(message: str, outcome: str, reason: str | None) -> ToolCallResult:
    return ToolCallResult(text=f"[hocX] {message}", is_error=True, outcome=outcome, reason=reason)


def busy_result() -> ToolCallResult:
    """Kein Bildplatz oder keine DB-Verbindung frei (1.10.2): klare Antwort statt «Interner Fehler»."""
    return _error(policy.BUSY_MESSAGE, "limited", "busy")


def _release_reservations(principal: ToolContext) -> None:
    """Bucht die Bild-/Original-Reservierungen dieses Aufrufs zurück - nur auf Pfaden ohne
    Auslieferung (Fehler, Ablehnung, ausgelastet). Redis weg: Reservierung bleibt gezählt."""
    pending, principal.reservations = list(principal.reservations), []
    for reservation in pending:
        try:
            limits.release(reservation)
        except LimiterUnavailable:
            _logger.warning("claude-connector: Rückbuchung der Bildreservierung nicht möglich (Limiter nicht verfügbar)")


# Protokoll eines Ausgangs: (Werkzeug oder None, Ergebnis, Grund, IDs, Anzahl, Bytes)
LogFn = Callable[..., None]

_BLOCKED_MESSAGE = {
    "connector": "Der Claude-Zugriff ist für diese Verbindung gerade gesperrt.",
    "assistant": "Datenfragen sind gerade nicht verfügbar.",
}


def _tool_role_bound(db) -> bool:
    from app.claude_access.tool_db_role import TOOL_ROLE, TOOL_ROLE_KEY

    return db.info.get(TOOL_ROLE_KEY) == TOOL_ROLE


def run_tool(db, ctx: ToolContext, name: str, arguments: dict | None, *, log: LogFn) -> ToolCallResult:
    """Kern eines Werkzeugaufrufs für jeden Kanal. ``log(spec, outcome, reason=…, object_ids=…,
    object_count=…, bytes_out=…)`` protokolliert jeden Ausgang (``spec`` None = unbekannt bzw. im
    Kanal nicht angeboten - wortgleich «Unbekanntes Werkzeug», kein Orakel)."""
    tools = load_all()
    spec: ToolSpec | None = tools.get(name)
    if spec is not None and not spec.offered_to(ctx.channel):
        spec = None
    # Als Zahl festhalten: nach dem Commit vor dem Bildladen (sources.photos.load_image) sind die
    # Attribute abgelaufen, und bei erschöpftem Pool darf die Fehlerbehandlung nicht neu laden.
    tenant_id = ctx.tenant_id
    try:
        # Aufruflimit zuerst - auch Ablehnungen zählen (sonst unbegrenzt Protokollzeilen)
        limits.consume(ctx.limit_key, calls=1)
    except limits.LimitExceeded as exc:
        log(spec, "limited", reason=exc.kind)
        return _error(f"Mengenlimit erreicht ({exc.kind}). Bitte in {exc.retry_after} Sekunden erneut versuchen.", "limited", exc.kind)
    except LimiterUnavailable:
        log(spec, "error", reason="limiter_unavailable")
        return _error("Vorübergehend nicht verfügbar, bitte gleich nochmals versuchen.", "error", "limiter_unavailable")
    if spec is None:
        log(None, "denied", reason="unknown_tool")
        return _error("Unbekanntes Werkzeug.", "denied", "unknown_tool")
    try:
        if ctx.channel == "assistant" and not _tool_role_bound(db):
            # Zweite Linie (Migration 1620, Rolle hocx_assistant): Werkzeuge des Assistenten nur in tool_db_role.tool_session
            _logger.error("assistant: Werkzeug %s ohne Werkzeug-Rolle aufgerufen", name)
            raise policy.ToolDenied("tool_role_missing", "Datenfragen sind gerade nicht verfügbar.")
        if ctx.blocked_reason is not None:
            raise policy.ToolDenied(ctx.blocked_reason, policy.PASSKEY_SETUP_DUE_MESSAGE if ctx.blocked_reason == policy.PASSKEY_SETUP_DUE
                                    else _BLOCKED_MESSAGE.get(ctx.channel, _BLOCKED_MESSAGE["connector"]))
        if spec.area is not None:
            denial = ctx.area_denial(spec.area)
            if denial is not None:
                raise policy.ToolDenied(denial)
        if any(not ctx.user.has_feature(code, write=False) for code in spec.features):
            raise policy.ToolDenied("feature_missing")
        if spec.permission is not None:
            if spec.permission.value in READ_PROOF_PERMISSIONS:
                # Lesenachweis aus der vollen Rolle (1.17, Paket W: Listen), nie im gekürzten Benutzer
                if spec.permission.value not in ctx.read_proofs:
                    raise policy.ToolDenied("permission_missing")
            else:
                try:
                    require_permission(ctx.user, spec.permission)
                except HTTPException as exc:
                    raise policy.ToolDenied("permission_missing") from exc
        try:
            args = spec.input_model.model_validate(arguments or {})
        except ValidationError as exc:
            raise policy.ToolDenied("invalid_arguments", invalid_arguments_message(spec, exc)) from None
        limit = getattr(args, "limit", None)
        if isinstance(limit, int) and limit > ctx.budget.list_rows:
            # Listenlänge je Kanal (Assistent höchstens 15 Zeilen; Connector 50 = Höchstwert, unverändert)
            args = args.model_copy(update={"limit": ctx.budget.list_rows})
        try:
            output = spec.handler(db, ctx, args)
            emitted = policy.emit(db, ctx, output)
        except BaseException:
            # Nichts ausgeliefert: Bilder/Originale zählen nicht gegen das Tageslimit (1.10.2).
            # Nach erfolgreichem emit gibt es keinen Rückbuchungspfad mehr.
            _release_reservations(ctx)
            raise
    except limits.LimitExceeded as exc:
        log(spec, "limited", reason=exc.kind)
        return _error(f"Mengenlimit erreicht ({exc.kind}). Bitte in {exc.retry_after} Sekunden erneut versuchen.", "limited", exc.kind)
    except (policy.Busy, PoolTimeout) as exc:
        if isinstance(exc, PoolTimeout):
            db.rollback()
        _logger.warning("claude-connector: Werkzeug %s ausgelastet (Bildplätze oder DB-Pool)", name)
        log(spec, "limited", reason="busy")
        return busy_result()
    except policy.ToolDenied as exc:
        log(spec, "denied", reason=exc.reason)
        return _error(exc.message, "denied", exc.reason)
    except LimiterUnavailable:
        log(spec, "error", reason="limiter_unavailable")
        return _error("Vorübergehend nicht verfügbar, bitte gleich nochmals versuchen.", "error", "limiter_unavailable")
    except Exception as exc:  # noqa: BLE001 - unerwartet: ins Fehlerprotokoll, das Modell bekommt keine Details
        db.rollback()
        from app.core.error_log import record_system_error

        _logger.exception("claude-connector: Werkzeug %s fehlgeschlagen", name)
        record_system_error(db, exc=exc, tenant_id=tenant_id)
        log(spec, "error", reason="internal")
        return _error("Interner Fehler. Der Vorfall wurde protokolliert.", "error", "internal")
    log(spec, "ok", object_ids=emitted.object_ids, object_count=len(emitted.object_ids), bytes_out=emitted.bytes_out)
    return ToolCallResult(text=emitted.text, images=emitted.images)


def execute(db, access_token: str, name: str, arguments: dict | None) -> ToolCallResult:
    """Eingang MCP (Claude-Connector): Token → ``ConnectionPrincipal``, Zugriffsprotokoll der Verbindung."""
    principal = policy.resolve(db, access_token)
    if principal is None:
        # Token zwischen Prüfung und Aufruf ungültig geworden (Widerruf) - Claude meldet neu an
        return _error("Die Anmeldung ist abgelaufen oder wurde widerrufen.", "denied", "unauthenticated")
    started = time.monotonic()
    connection = principal.connection
    tenant_id = connection.tenant_id

    def log(spec: ToolSpec | None, outcome: str, *, reason: str | None = None, object_ids=None, object_count: int | None = None,
            bytes_out: int = 0) -> None:
        try:
            access_log.record(db, connection=connection, tool=name if spec is not None else "unknown",
                              area=spec.area if spec is not None else None, outcome=outcome,
                              deny_reason=reason, object_ids=object_ids, object_count=object_count, bytes_out=bytes_out,
                              duration_ms=policy.elapsed_ms(started))
        except Exception as exc:  # noqa: BLE001 - Protokoll darf den Aufruf nicht verdecken, Fehler aber erfassen
            db.rollback()
            if isinstance(exc, PoolTimeout):
                # Keine Verbindung frei: auch das Fehlerprotokoll bekäme keine
                _logger.warning("claude-connector: Zugriffsprotokoll ausgelassen (DB-Pool ausgelastet)")
                return
            from app.core.error_log import record_system_error

            record_system_error(db, exc=exc, tenant_id=tenant_id)

    return run_tool(db, principal, name, arguments, log=log)
