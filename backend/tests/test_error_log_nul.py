"""Fehlerprotokoll mit NUL-Zeichen: Postgres-Textfelder nehmen kein NUL an. Trug der Pfad (%00) oder
der Fehlertext eines, scheiterte der Eintrag still und der Fehler fehlte ganz im Fehlerprotokoll."""
from __future__ import annotations

from sqlalchemy import select
from starlette.requests import Request

from app.core import error_log
from app.core.error_log import record_system_error
from app.models import SystemErrorLog
from tests.factories import make_tenant


def _request(path: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": b""})


def test_nul_in_path_and_message_is_still_recorded(db):
    tenant = make_tenant(db, "Fehlerprotokoll NUL")

    reference = record_system_error(
        db, exc=ValueError("kaputt\x00drin"), request=_request("/api/lists/a\x00b"), tenant_id=tenant.id, status_code=500
    )

    entry = db.scalars(select(SystemErrorLog).where(SystemErrorLog.tenant_id == tenant.id)).one()
    assert entry.request_path == "/api/lists/a\\x00b"
    # Fehler-ID (X-02) als Präfix, danach der bereinigte Text ohne NUL
    assert entry.error_message == f"[{reference}] kaputt\\x00drin"
    assert "\x00" not in (entry.traceback or "")


def test_redaction_helpers_remove_nul():
    assert error_log.redact("a\x00b") == "a\\x00b"
    assert error_log.redact_path("/x\x00") == "/x\\x00"
    assert error_log.redact_path(None) is None
