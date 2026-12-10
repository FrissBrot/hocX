"""Nebenläufigkeit: die Rollen eines Kontos gleichzeitig setzen.

Erwartet: das Ergebnis entspricht einer Hintereinanderausführung (die zweite Anfrage gewinnt
vollständig), ohne Fehler.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite läuft in einem Thread.
"""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import AppUser, TenantRole, UserRole
from app.services import role_service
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
        tenant = make_tenant(session, "Rollen parallel")
        make_app_user(session, "rollen-admin@example.com", tenant_id=tenant.id, role_code="admin")
        user = make_app_user(session, "rollen-member@example.com", tenant_id=tenant.id, role_code="reader")
        session.commit()
        values = (tenant.id, user.id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def _set_roles_concurrently(tenant_id: int, user_id: int, first_codes: list[str], second_codes: list[str]):
    errors: list[BaseException] = []
    first = _session()
    try:
        target = first.get(AppUser, user_id)
        roles = [role_service.system_role(first, tenant_id, code) for code in first_codes]
        role_service.set_user_roles(first, None, target, roles)
        first.flush()  # Mandantenzeile gesperrt, noch nicht festgeschrieben

        def run_second() -> None:
            second = _session()
            try:
                other = second.get(AppUser, user_id)
                wanted = [role_service.system_role(second, tenant_id, code) for code in second_codes]
                role_service.set_user_roles(second, None, other, wanted)
                second.commit()
            except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
                second.rollback()
                errors.append(exc)
            finally:
                _close(second)

        worker = threading.Thread(target=run_second)
        worker.start()
        worker.join(timeout=2)  # die zweite Anfrage hat den Ausgangsstand gelesen und wartet
        first.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        _close(first)
    with Session(engine) as check:
        held = set(
            check.scalars(
                select(TenantRole.system_key).join(UserRole, UserRole.role_id == TenantRole.id).where(UserRole.user_id == user_id)
            ).all()
        )
    return errors, held


def test_concurrent_role_assignment_same_roles(ids):
    tenant_id, user_id = ids
    errors, held = _set_roles_concurrently(tenant_id, user_id, ["reader", "writer"], ["reader", "writer"])
    assert not errors, errors
    assert held == {"reader", "writer"}


def test_concurrent_role_assignment_different_roles(ids):
    tenant_id, user_id = ids
    errors, held = _set_roles_concurrently(tenant_id, user_id, ["reader", "writer"], ["reader", "kassier"])
    assert not errors, errors
    assert held == {"reader", "kassier"}
