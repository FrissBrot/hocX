"""422-Antwort bei ungültiger Anfrage ohne die Eingabe (1.9.1).

FastAPIs Standardantwort gibt zu jedem Pydantic-Fehler die fehlerhafte Eingabe (``input``) und den
Kontext (``ctx``, z. B. die Ausnahme eines Validators samt Wert) zurück. So kam etwa ein Passwort mit
falschem Typ im Klartext in die Antwort (und in Proxy-, Browser- oder Client-Logs), und ein tief
verschachtelter Wert liess ``jsonable_encoder`` in einen RecursionError laufen (500). Die Antwort
behält ``type``, ``loc`` und ``msg``; Frontend und Abgabebox lesen nur diese.
"""
from __future__ import annotations

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

KEPT_FIELDS = ("type", "loc", "msg")


def _loc(value) -> list:
    return [part if isinstance(part, (int, str)) else str(part) for part in (value or ())]


def sanitized_errors(exc: RequestValidationError) -> list[dict]:
    result: list[dict] = []
    for error in exc.errors():
        item = {"type": str(error.get("type", "")), "loc": _loc(error.get("loc")), "msg": str(error.get("msg", ""))}
        result.append(item)
    return result


def validation_error_response(exc: RequestValidationError) -> JSONResponse:
    try:
        detail = sanitized_errors(exc)
    except RecursionError:
        detail = [{"type": "json_too_deep", "loc": ["body"], "msg": "JSON is nested too deeply"}]
    return JSONResponse(status_code=422, content={"detail": detail})
