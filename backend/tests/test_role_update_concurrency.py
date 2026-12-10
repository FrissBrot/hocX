"""Nebenläufigkeit: dieselbe Rolle gleichzeitig ändern.

Erwartet: das Ergebnis entspricht einer Hintereinanderausführung (die zuletzt Speichernde gewinnt).

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite läuft in einem Thread.
"""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.core.security import build_current_user
from app.models import AppUser, TenantRole
from app.schemas.role import RoleCreate, RoleUpdate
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
        tenant = make_tenant(session, "Rolle parallel")
        admin = make_app_user(session, "rolle-admin@example.com", tenant_id=tenant.id, role_code="admin")
        actor = build_current_user(session, admin, mfa_verified=True)
        role = role_service.create_role(session, actor, RoleCreate(name="Parallel", permissions=["meetings.read"]))
        session.commit()
        values = (tenant.id, admin.id, role.public_id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def test_concurrent_role_updates_apply_in_order(ids):
    tenant_id, admin_id, role_public_id = ids
    errors: list[BaseException] = []

    def update(session: Session, permissions: list[str]) -> None:
        actor = build_current_user(session, session.get(AppUser, admin_id), mfa_verified=True)
        role = role_service.get_role(session, tenant_id, role_public_id)
        role_service.update_role(session, actor, role, RoleUpdate(permissions=permissions))

    first = _session()
    try:
        update(first, ["meetings.read", "meetings.edit"])
        first.flush()  # Mandantenzeile gesperrt, noch nicht festgeschrieben

        def run_second() -> None:
            second = _session()
            try:
                update(second, ["meetings.read"])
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
        role = check.scalar(select(TenantRole).where(TenantRole.public_id == role_public_id))
        held = role_service._role_permissions(check, [role.id]).get(role.id, frozenset())
    assert held == frozenset({"meetings.read"})
