"""Vorabprüfung des Uploads bei Datenbankausfall (Nachtlauf 2026-12-31).

``_admission_precheck_sync`` fing nur den Pool-Timeout ab. Jeder andere Datenbankfehler (Verbindung
weg, Neustart der Datenbank) wanderte ungefangen durch die Upload-Annahme: 500 ohne Retry-After
statt der erwarteten 503, obwohl es dieselbe Ursache (Datenbank nicht erreichbar) ist."""
from sqlalchemy.exc import OperationalError

from app.public_errors import PublicError
from app.routes import public

PATH = "/api/public/" + "a" * 32 + "/assignments/fotos/elements/event-1/upload"


def test_precheck_database_down_is_503_not_exception(monkeypatch):
    def broken_session():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(public, "SessionLocal", broken_session)
    recorded = []
    monkeypatch.setattr("app.main._record_error", lambda request, exc, status: recorded.append(exc))
    result = public._admission_precheck_sync({"type": "http", "path": PATH, "headers": [], "client": ("127.0.0.1", 1)})
    assert isinstance(result, PublicError)
    assert result.status_code == 503
    assert result.headers and "Retry-After" in result.headers
    assert recorded and isinstance(recorded[0], OperationalError)
