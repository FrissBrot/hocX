"""Nebenläufigkeit: dieselbe Authenticator-Einrichtung zweimal gleichzeitig bestätigt
(Doppelklick, Wiederholung nach Zeitüberschreitung).

Erwartet: genau ein Faktor, die zweite Anfrage ergibt «Vorgang abgelaufen».

Ohne ``db``-Fixture: zwei echte Transaktionen in Threads, ein Barrier lässt beide den Vorgang lesen.
"""
from __future__ import annotations

import threading

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.core.redis_client import get_redis_sync
from app.core.security import build_current_user
from app.core.totp import current_totp_code
from app.models import AppUser, UserMfaFactor
from app.services import mfa_service
from app.services.mfa_service import MfaService
from tests.factories import make_app_user, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture(autouse=True)
def _clean_redis():
    client = get_redis_sync()
    for pattern in ("ratelimit:*", "authsec:*", "mfa:flow:*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    yield


@pytest.fixture
def ids():
    session = _session()
    try:
        tenant = make_tenant(session, "TOTP parallel")
        user = make_app_user(session, "totp-parallel@example.com", tenant_id=tenant.id)
        session.commit()
        values = (tenant.id, user.id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def test_concurrent_enrollment_confirmation_creates_one_factor(ids, monkeypatch):
    _tenant_id, user_id = ids
    service = MfaService()
    setup = _session()
    try:
        actor = build_current_user(setup, setup.get(AppUser, user_id), mfa_verified=True)
        start = service.start_self_totp_enrollment(setup, actor)
    finally:
        _close(setup)
    code = current_totp_code(start.secret)

    barrier = threading.Barrier(2, timeout=5)
    original = mfa_service.verify_totp_code

    def verify_after_both_loaded(*args, **kwargs):
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass  # eine Anfrage ist schon fertig (Vorgang verbraucht): richtig
        return original(*args, **kwargs)

    monkeypatch.setattr(mfa_service, "verify_totp_code", verify_after_both_loaded)
    results: list[object] = []

    def run() -> None:
        session = _session()
        try:
            who = build_current_user(session, session.get(AppUser, user_id), mfa_verified=True)
            results.append(service.complete_self_totp_enrollment(session, who, flow_token=start.flow_token, code=code, label=None))
        except HTTPException as exc:
            session.rollback()
            results.append(exc)
        finally:
            _close(session)

    workers = [threading.Thread(target=run) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=30)

    with Session(engine) as check:
        factors = check.scalars(select(UserMfaFactor.id).where(UserMfaFactor.user_id == user_id)).all()
    assert len(factors) == 1, (len(factors), results)
