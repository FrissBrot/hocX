"""Sofortiger Entzug des Leserechts bei offener gemeinsamer Bearbeitung (K3-O1, 1.17).

- Änderungen an Rollen, Lesekreisen, Zuordnungen, Protokoll-Lesekreis/-Stufe/-Status und Konto
  erhöhen nach dem Commit den Zugriffsstand der Organisation (``app/core/access_epoch.py``);
  andere Änderungen nicht.
- Ein offener Socket prüft vor jedem Frame: geänderter Stand -> sofort neu prüfen (ohne Cache) und
  schliessen, bevor weiterer Inhalt gesendet wird. Unveränderter Stand -> keine Datenbank.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest
from redis.exceptions import RedisError
from sqlalchemy import delete

from app.api.routes import collaboration_ws as ws
from app.core import access_epoch
from app.core.redis_client import get_redis_sync
from app.core.security import create_session_token
from app.models import UserRole
from tests.factories import make_app_user, make_protocol, make_template, make_tenant
from tests.test_collaboration_revalidate import NOTES_CHANGED, _Shared, _Socket


class _Redis:
    """Async-Fassade über den synchronen Client (eigene Event-Loop je asyncio.run)."""

    def __init__(self, fail: bool = False):
        self.fail = fail

    async def mget(self, *keys):
        if self.fail:
            raise RedisError("weg")
        return get_redis_sync().mget(*keys)


@pytest.fixture
def world(db, monkeypatch):
    ws._revalidate_cache.clear()
    shared = _Shared(db)
    monkeypatch.setattr(ws, "SessionLocal", shared)
    tenant = make_tenant(db)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id, status="abgeschlossen")
    reader = make_app_user(db, email=f"ae-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="reader")
    get_redis_sync().delete(access_epoch.key(tenant.id), access_epoch.key(None))
    return shared, tenant, protocol, reader


def _forward(socket, guard, token, protocol, account):
    return asyncio.run(ws._forward_event(
        socket, NOTES_CHANGED, token=token, protocol_public_id=protocol.public_id, protocol_id=protocol.id,
        user_id=account.id, guard=guard,
    ))


def test_revoked_read_right_closes_the_socket_at_the_next_frame(world, db):
    shared, tenant, protocol, reader = world
    token = create_session_token(reader.id)
    redis = _Redis()
    guard = asyncio.run(ws.AccessGuard.start(redis, tenant.id))
    # Handshake/periodische Prüfung: berechtigt, Ergebnis im Cache
    assert ws._revalidate(token, protocol.public_id)[1] == protocol.id
    socket = _Socket()
    assert _forward(socket, guard, token, protocol, reader) is True

    # Leserecht entzogen (Rolle weg); der Cache sagt noch «berechtigt»
    db.execute(delete(UserRole).where(UserRole.user_id == reader.id))
    db.flush()
    assert None in db.info.get("access_epoch_tenants", set())
    access_epoch.bump({tenant.id})  # nach dem Commit (Test-Session committet nur Savepoints)
    assert ws._revalidate(token, protocol.public_id)[1] == protocol.id  # periodischer Weg: noch blind

    assert _forward(socket, guard, token, protocol, reader) is False
    assert socket.closed == [4403]
    assert socket.sent == [NOTES_CHANGED]


def test_unchanged_state_needs_no_database(world):
    shared, tenant, protocol, reader = world
    token = create_session_token(reader.id)
    guard = asyncio.run(ws.AccessGuard.start(_Redis(), tenant.id))
    opened = shared.opened
    socket = _Socket()
    for _ in range(3):
        assert _forward(socket, guard, token, protocol, reader) is True
    assert shared.opened == opened and len(socket.sent) == 3
    # Änderung in einer anderen Organisation: weiterhin keine Neuprüfung
    access_epoch.bump({tenant.id + 100000})
    assert _forward(socket, guard, token, protocol, reader) is True
    assert shared.opened == opened


def test_redis_unavailable_means_a_fresh_check_at_most_once_a_second(world, db):
    shared, tenant, protocol, reader = world
    token = create_session_token(reader.id)
    now = [100.0]
    guard = ws.AccessGuard(_Redis(fail=True), tenant.id, None, clock=lambda: now[0])
    ws._revalidate(token, protocol.public_id)
    socket = _Socket()
    opened = shared.opened
    assert _forward(socket, guard, token, protocol, reader) is True
    assert shared.opened == opened + 1
    # Viele Frames in derselben Sekunde: keine weitere Datenbank-Session
    for _ in range(5):
        assert _forward(socket, guard, token, protocol, reader) is True
    assert shared.opened == opened + 1
    reader.login_enabled = False
    db.flush()
    now[0] += 1.5
    assert _forward(socket, guard, token, protocol, reader) is False
    assert socket.closed == [4401]


def test_only_access_relevant_changes_raise_the_state(world, db):
    _shared, tenant, protocol, reader = world
    db.info.pop("access_epoch_tenants", None)
    protocol.title = "Neuer Titel"
    reader.display_name = "Anders"
    db.flush()
    assert not db.info.get("access_epoch_tenants")
    protocol.reading_circle_id = None
    protocol.classification = 2
    db.flush()
    assert db.info.get("access_epoch_tenants") == {tenant.id}
    db.info.pop("access_epoch_tenants", None)
    reader.is_active = False
    db.flush()
    assert db.info.get("access_epoch_tenants") == {tenant.id}


def test_new_rows_in_column_watched_tables_do_not_raise_the_state(world, db):
    """Anmeldungen, neue Protokolle oder Konten entziehen nichts: kein Neuprüfen offener Sockets."""
    _shared, tenant, _protocol, _reader = world
    db.info.pop("access_epoch_tenants", None)
    make_protocol(db, tenant.id, make_template(db, tenant.id).id, protocol_number="P-neu")
    db.flush()
    assert not db.info.get("access_epoch_tenants")


def test_bulk_updates_count_only_for_watched_columns(world, db):
    from sqlalchemy import false, func, update

    from app.models import AppUser, AuthSession

    db.info.pop("access_epoch_tenants", None)
    db.execute(update(AppUser).where(false()).values(passkey_grace_until=None))
    assert not db.info.get("access_epoch_tenants")
    db.execute(update(AppUser).where(false()).values(is_active=True))
    assert db.info.get("access_epoch_tenants") == {None}
    db.info.pop("access_epoch_tenants", None)
    db.execute(update(AuthSession).where(false()).values(revoked_at=func.now(), revoked_reason="test"))
    assert db.info.get("access_epoch_tenants") == {None}
    db.info.pop("access_epoch_tenants", None)


@pytest.mark.serial
def test_state_rises_only_with_the_outer_commit():
    """Echte Transaktion (nicht die Test-Session): ein freigegebener Savepoint erhöht noch nichts,
    erst der Commit der äusseren Transaktion; ein zurückgerollter Savepoint verliert nichts."""
    from sqlalchemy import false, update

    from app.core.db import SessionLocal
    from app.core.tenant_scope import bind_system_scope

    client = get_redis_sync()
    before = int(client.get(access_epoch.key(None)) or 0)
    session = SessionLocal()
    bind_system_scope(session, "test:access-epoch")
    try:
        nested = session.begin_nested()
        session.execute(update(UserRole).where(false()).values(role_id=UserRole.role_id))
        nested.commit()
        assert int(client.get(access_epoch.key(None)) or 0) == before
        failed = session.begin_nested()
        failed.rollback()
        session.commit()
        assert int(client.get(access_epoch.key(None)) or 0) == before + 1
        # Nichts gesammelt: der nächste Commit erhöht nicht
        session.commit()
        assert int(client.get(access_epoch.key(None)) or 0) == before + 1
    finally:
        session.close()
