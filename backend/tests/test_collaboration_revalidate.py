"""SEC-007-Revalidierung offener WebSockets: eine DB-Session je Prüfung, kurzer Cache je
(Token, Protokoll) für mehrere Tabs, gesperrter Login beendet die Verbindung."""

import uuid

import pytest

from app.api.routes import collaboration_ws as ws
from app.core.security import create_session_token
from tests.factories import make_app_user, make_protocol, make_template, make_tenant


class _Shared:
    """Fixture-Session für den Code unter Test; close() darf sie nicht schliessen."""

    def __init__(self, db):
        self._db = db
        self.opened = 0

    def __call__(self):
        self.opened += 1
        return self

    def close(self):
        pass

    def __getattr__(self, name):
        return getattr(self._db, name)


@pytest.fixture
def world(db, monkeypatch):
    ws._revalidate_cache.clear()
    shared = _Shared(db)
    monkeypatch.setattr(ws, "SessionLocal", shared)
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="geplant")
    account = make_app_user(db, email=f"ws-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="writer")
    return shared, protocol, account, create_session_token(account.id)


def test_revalidate_returns_user_and_protocol_with_one_session(world):
    shared, protocol, account, token = world
    current, protocol_id = ws._revalidate(token, protocol.public_id)
    assert current.user_id == account.id and protocol_id == protocol.id
    assert shared.opened == 1


def test_second_tab_within_the_cache_window_needs_no_database(world):
    shared, protocol, _account, token = world
    ws._revalidate(token, protocol.public_id)
    ws._revalidate(token, protocol.public_id)
    assert shared.opened == 1
    # Anderes Protokoll: eigener Eintrag
    ws._revalidate(token, uuid.uuid4())
    assert shared.opened == 2


def test_cache_expires_and_blocked_login_closes_the_connection(world, db, monkeypatch):
    shared, protocol, account, token = world
    ws._revalidate(token, protocol.public_id)
    account.login_enabled = False
    db.flush()
    monkeypatch.setattr(ws, "REVALIDATE_CACHE_SECONDS", 0)
    current, protocol_id = ws._revalidate(token, protocol.public_id)
    assert current is None and protocol_id is None


def test_open_socket_does_not_keep_an_idle_session_alive(world, db, monkeypatch):
    """Die Revalidierung alle 30 s ist keine Benutzeraktivität: ein offener (auch versteckter)
    Protokoll-Tab darf last_seen_at nicht auffrischen, sonst greift die Inaktivitätsgrenze
    (auth_session_idle_minutes) nie und die Session lebt bis zur absoluten Dauer."""
    from datetime import UTC, datetime, timedelta

    from app.auth_security import sessions
    from app.core.config import settings
    from app.models import AuthSession

    _shared, protocol, account, _token = world
    record = sessions.create(db, user_id=account.id, tenant_id=protocol.tenant_id, mfa=False, amr=["pwd"])
    stale = datetime.now(UTC) - timedelta(seconds=settings.auth_session_touch_seconds + 60)
    record.last_seen_at = stale
    db.flush()
    token = create_session_token(account.id, sid=str(record.id))

    assert ws._authenticate(token) is not None
    monkeypatch.setattr(ws, "REVALIDATE_CACHE_SECONDS", 0)
    current, protocol_id = ws._revalidate(token, protocol.public_id)
    assert current is not None and protocol_id == protocol.id
    db.expire_all()
    assert db.get(AuthSession, record.id).last_seen_at == stale

    # Inaktivität greift weiterhin: abgelaufene Session beendet die Verbindung
    db.get(AuthSession, record.id).last_seen_at = datetime.now(UTC) - timedelta(minutes=settings.auth_session_idle_minutes + 1)
    db.flush()
    assert ws._revalidate(token, protocol.public_id) == (None, None)


# ── Security-Review 1.7 (N2): Sofortprüfung beim Statuswechsel ──────────────────────────────


class _Socket:
    def __init__(self):
        self.sent: list[str] = []
        self.closed: list[int] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(data)

    async def close(self, code: int = 1000) -> None:
        self.closed.append(code)


def _forward(socket, data, token, protocol, account):
    import asyncio

    return asyncio.run(
        ws._forward_event(socket, data, token=token, protocol_public_id=protocol.public_id, protocol_id=protocol.id, user_id=account.id)
    )


STATUS_CHANGED = '{"type": "status_changed", "status": "durchgeführt", "user_id": "x", "display_name": "Anna", "revision": 7}'
NOTES_CHANGED = '{"type": "notes_changed", "session_notes": "vertraulich", "revision": 8}'


@pytest.fixture
def reader_world(db, monkeypatch):
    """Leser ohne meetings.read_drafts an einem abgeschlossenen Protokoll (für ihn lesbar)."""
    ws._revalidate_cache.clear()
    shared = _Shared(db)
    monkeypatch.setattr(ws, "SessionLocal", shared)
    tenant = make_tenant(db)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id, status="abgeschlossen")
    reader = make_app_user(db, email=f"ws-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="reader")
    writer = make_app_user(db, email=f"ws-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="writer")
    return shared, protocol, reader, writer


def test_reverted_protocol_closes_reader_socket_before_any_further_content(reader_world, db):
    shared, protocol, reader, _writer = reader_world
    token = create_session_token(reader.id)
    socket = _Socket()
    # Offen und berechtigt: Ergebnis liegt im Cache (wie nach Handshake/periodischer Prüfung)
    assert ws._revalidate(token, protocol.public_id)[1] == protocol.id
    assert _forward(socket, NOTES_CHANGED, token, protocol, reader) is True

    # Zurückgestuft: für den Leser wieder ein Entwurf (REST: 404). Der Cache sagt noch «berechtigt».
    protocol.status = "durchgeführt"
    db.flush()
    assert ws._revalidate(token, protocol.public_id)[1] == protocol.id  # periodische Prüfung: bis ~40 s blind

    assert _forward(socket, STATUS_CHANGED, token, protocol, reader) is False
    assert socket.closed == [4403]
    # Weder der Statuswechsel noch ein späterer Inhalt wurde gesendet
    assert socket.sent == [NOTES_CHANGED]


def test_status_change_keeps_sockets_that_may_still_read(reader_world, db):
    shared, protocol, _reader, writer = reader_world
    token = create_session_token(writer.id)
    socket = _Socket()
    ws._revalidate(token, protocol.public_id)
    protocol.status = "durchgeführt"
    db.flush()
    assert _forward(socket, STATUS_CHANGED, token, protocol, writer) is True
    assert socket.closed == [] and socket.sent == [STATUS_CHANGED]


def test_only_status_changes_trigger_the_immediate_check(reader_world):
    shared, protocol, reader, _writer = reader_world
    token = create_session_token(reader.id)
    socket = _Socket()
    opened = shared.opened
    # Inhalt, der das Wort nur enthält, und andere Ereignisse: keine Datenbank, direkt weiter
    for data in (NOTES_CHANGED, '{"type": "notes_changed", "session_notes": "status_changed"}', "kein json status_changed"):
        assert _forward(socket, data, token, protocol, reader) is True
    assert shared.opened == opened
    assert len(socket.sent) == 3


def test_tabs_of_one_account_share_the_immediate_check(reader_world, db):
    shared, protocol, reader, _writer = reader_world
    token = create_session_token(reader.id)
    ws._revalidate(token, protocol.public_id)
    opened = shared.opened
    first, second = _Socket(), _Socket()
    assert _forward(first, STATUS_CHANGED, token, protocol, reader) is True
    assert shared.opened == opened + 1  # frisch geprüft trotz gültigem Cache
    # Ein Ergebnis von vor dem Ereignis gilt nicht; eines von danach schon (not_before)
    import time

    current, _ = ws._revalidate(token, protocol.public_id, not_before=time.monotonic() - 5)
    assert current is not None and shared.opened == opened + 1
    ws._revalidate(token, protocol.public_id, not_before=time.monotonic() + 5)
    assert shared.opened == opened + 2
    assert second.closed == []
