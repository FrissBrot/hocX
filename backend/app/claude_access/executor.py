"""Ein Werkzeugaufruf von Anfang bis Ende (ohne MCP-Protokoll, damit testbar):
Principal auflösen → Sperren/Bereich/Recht → Aufruflimit → Eingabe prüfen → Werkzeug →
``policy.emit`` → Zugriffsprotokoll. Jeder Ausgang wird protokolliert (ok/denied/limited/error).

Läuft synchron in einem Thread (eigene DB-Session je Aufruf, wie eine Anfrage der App)."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from fastapi import HTTPException
from pydantic import ValidationError

from app.claude_access import access_log, limits, policy
from app.claude_access.tools.registry import load_all
from app.core.rate_limit import LimiterUnavailable
from app.core.security import require_permission

_logger = logging.getLogger("hocx.claude_access")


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


def execute(db, access_token: str, name: str, arguments: dict | None) -> ToolCallResult:
    tools = load_all()
    principal = policy.resolve(db, access_token)
    if principal is None:
        # Token zwischen Prüfung und Aufruf ungültig geworden (Widerruf) - Claude meldet neu an
        return _error("Die Anmeldung ist abgelaufen oder wurde widerrufen.", "denied", "unauthenticated")
    spec = tools.get(name)
    started = time.monotonic()
    connection = principal.connection
    area = spec.area if spec is not None else None

    def log(outcome: str, *, reason: str | None = None, object_ids=None, object_count: int | None = None, bytes_out: int = 0) -> None:
        try:
            access_log.record(db, connection=connection, tool=name if spec is not None else "unknown", area=area, outcome=outcome,
                              deny_reason=reason, object_ids=object_ids, object_count=object_count, bytes_out=bytes_out,
                              duration_ms=policy.elapsed_ms(started))
        except Exception as exc:  # noqa: BLE001 - Protokoll darf den Aufruf nicht verdecken, Fehler aber erfassen
            db.rollback()
            from app.core.error_log import record_system_error

            record_system_error(db, exc=exc, tenant_id=connection.tenant_id)

    try:
        # Aufruflimit zuerst - auch Ablehnungen zählen (sonst unbegrenzt Protokollzeilen)
        limits.consume(connection.id, calls=1)
    except limits.LimitExceeded as exc:
        log("limited", reason=exc.kind)
        return _error(f"Mengenlimit erreicht ({exc.kind}). Bitte in {exc.retry_after} Sekunden erneut versuchen.", "limited", exc.kind)
    except LimiterUnavailable:
        log("error", reason="limiter_unavailable")
        return _error("Vorübergehend nicht verfügbar, bitte gleich nochmals versuchen.", "error", "limiter_unavailable")
    if spec is None:
        log("denied", reason="unknown_tool")
        return _error("Unbekanntes Werkzeug.", "denied", "unknown_tool")
    try:
        if principal.blocked_reason is not None:
            raise policy.ToolDenied(principal.blocked_reason, "Der Claude-Zugriff ist für diese Verbindung gerade gesperrt.")
        if spec.area is not None:
            denial = principal.area_denial(spec.area)
            if denial is not None:
                raise policy.ToolDenied(denial)
        if spec.permission is not None:
            try:
                require_permission(principal.user, spec.permission)
            except HTTPException as exc:
                raise policy.ToolDenied("permission_missing") from exc
        try:
            args = spec.input_model.model_validate(arguments or {})
        except ValidationError as exc:
            fields = sorted({".".join(str(part) for part in error.get("loc", ())) for error in exc.errors()})[:10]
            raise policy.ToolDenied("invalid_arguments", f"Ungültige Eingabe: {', '.join(fields) or 'Parameter'}.") from None
        output = spec.handler(db, principal, args)
        emitted = policy.emit(db, principal, output)
    except limits.LimitExceeded as exc:
        log("limited", reason=exc.kind)
        return _error(f"Mengenlimit erreicht ({exc.kind}). Bitte in {exc.retry_after} Sekunden erneut versuchen.", "limited", exc.kind)
    except policy.ToolDenied as exc:
        log("denied", reason=exc.reason)
        return _error(exc.message, "denied", exc.reason)
    except LimiterUnavailable:
        log("error", reason="limiter_unavailable")
        return _error("Vorübergehend nicht verfügbar, bitte gleich nochmals versuchen.", "error", "limiter_unavailable")
    except Exception as exc:  # noqa: BLE001 - unerwartet: ins Fehlerprotokoll, Claude bekommt keine Details
        db.rollback()
        from app.core.error_log import record_system_error

        _logger.exception("claude-connector: Werkzeug %s fehlgeschlagen", name)
        record_system_error(db, exc=exc, tenant_id=connection.tenant_id)
        log("error", reason="internal")
        return _error("Interner Fehler. Der Vorfall wurde protokolliert.", "error", "internal")
    log("ok", object_ids=emitted.object_ids, object_count=len(emitted.object_ids), bytes_out=emitted.bytes_out)
    return ToolCallResult(text=emitted.text, images=emitted.images)
