"""X-02 (1.17): Fehlermeldungen geben keine internen Texte an den Client weiter.

Interne Einzelheiten (Stacktrace, SQL, Pfade) bleiben im Fehlerprotokoll; die Antwort bekommt eine
neutrale Meldung mit einer Fehler-ID, die auf den vollständigen Protokolleintrag verweist.
"""
from __future__ import annotations

import asyncio
import json
import re

from sqlalchemy import select
from starlette.requests import Request

from app.core.error_log import record_system_error
from app.models import SystemErrorLog
from tests.factories import make_tenant

_REFERENCE = re.compile(r"^[0-9a-f]{8}$")


def _request(path: str = "/api/x") -> Request:
    return Request({"type": "http", "method": "POST", "path": path, "headers": [], "query_string": b""})


def test_internal_exception_is_logged_fully_and_returns_a_reference(db):
    """Der Log-Eintrag ist vollständig (Typ, interner Text), seine Kennung steht ihm voran."""
    tenant = make_tenant(db, "X-02 Fehler-ID")
    internal = "interner Pfad /srv/app/geheim.py Zeile 42: SELECT secret FROM app_user WHERE id=7"

    reference = record_system_error(db, exc=RuntimeError(internal), request=_request(), tenant_id=tenant.id, status_code=500)

    assert _REFERENCE.match(reference), reference
    entry = db.scalars(select(SystemErrorLog).where(SystemErrorLog.tenant_id == tenant.id)).one()
    assert entry.error_type == "RuntimeError"
    # Die internen Einzelheiten stehen vollständig im Protokoll, mit der Fehler-ID als Präfix.
    assert entry.error_message.startswith(f"[{reference}] ")
    assert internal in entry.error_message
    assert "geheim.py" in (entry.traceback or "")


def test_global_handler_answers_neutral_with_the_reference(monkeypatch):
    """Eine unerwartete Ausnahme ergibt 500 mit neutraler Meldung und der Fehler-ID - nie der
    interne Text."""
    from app import main

    async def _fake_record(request, exc, status_code):  # noqa: ANN001
        return "deadbeef"

    monkeypatch.setattr(main, "record_request_error", _fake_record)
    response = asyncio.run(main.unhandled_exception_handler(_request(), RuntimeError("SECRET /srv/sql SELECT *")))

    assert response.status_code == 500
    assert json.loads(response.body) == {"detail": "Ein interner Fehler ist aufgetreten.", "error_id": "deadbeef"}
    assert b"SECRET" not in response.body and b"sql" not in response.body.lower()


def test_neutral_response_stays_neutral_without_a_reference(monkeypatch):
    """Ist das Protokoll überlastet (keine Fehler-ID), bleibt die Antwort trotzdem neutral."""
    from app import main

    async def _no_reference(request, exc, status_code):  # noqa: ANN001
        return None

    monkeypatch.setattr(main, "record_request_error", _no_reference)
    response = asyncio.run(main.unhandled_exception_handler(_request(), RuntimeError("SECRET")))

    assert response.status_code == 500
    assert json.loads(response.body) == {"detail": "Ein interner Fehler ist aufgetreten."}
