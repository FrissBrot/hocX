"""Nebenläufigkeit: Claude-Zugang einer Person zum ersten Mal gleichzeitig setzen.

Erwartet: kein Fehler, die zuletzt Speichernde gewinnt.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite läuft in einem Thread.
"""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.claude_access import settings_service
from app.core.db import engine
from tests.factories import make_app_user, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def ids():
    session = _session()
    try:
        tenant = make_tenant(session, "Claude-Zugang parallel")
        admin = make_app_user(session, "claude-parallel-admin@example.com", tenant_id=tenant.id, role_code="admin")
        person = make_app_user(session, "claude-parallel-person@example.com", tenant_id=tenant.id, role_code="reader")
        session.commit()
        values = (tenant.id, admin.id, person.id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def test_first_user_state_set_twice_at_once(ids):
    tenant_id, admin_id, person_id = ids
    errors: list[BaseException] = []
    first = _session()
    try:
        settings_service.set_user_state(first, tenant_id, person_id, "allowed", actor_user_id=admin_id)

        def run_second() -> None:
            second = _session()
            try:
                settings_service.set_user_state(second, tenant_id, person_id, "blocked", actor_user_id=admin_id)
                second.commit()
            except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
                second.rollback()
                errors.append(exc)
            finally:
                _close(second)

        worker = threading.Thread(target=run_second)
        worker.start()
        worker.join(timeout=2)
        first.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        _close(first)

    assert not errors, errors
    with Session(engine) as check:
        assert settings_service.user_state(check, tenant_id, person_id) == "blocked"
        settings_service.set_user_state(check, tenant_id, person_id, "default", actor_user_id=admin_id)
        assert settings_service.user_state(check, tenant_id, person_id) == "default"
        check.rollback()
