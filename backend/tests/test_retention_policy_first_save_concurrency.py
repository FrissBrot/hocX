"""Nebenläufigkeit: die Aufbewahrungsfristen werden zum ersten Mal gespeichert - zweimal gleichzeitig.

``tenant_retention_policy`` hat erst nach dem ersten Speichern eine Zeile. ``save_policy`` prüfte
«gibt es die Zeile?» und fügte sonst ein. Kommen zwei Anfragen gleichzeitig (Doppelklick, zwei
Admins), sehen beide «keine Zeile»; die zweite scheitert am Primärschlüssel: HTTP 500 und ein
Eintrag im Fehlerprotokoll statt gespeicherter Fristen. Erwartet: Beide gelingen, der spätere
Wert gilt.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite wartet in einem Thread auf die erste.
"""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import TenantRetentionPolicy
from app.services import tenant_retention_service as retention
from tests.factories import make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def tenant_id():
    session = _session()
    try:
        tenant = make_tenant(session, "Erstes-Speichern Verein")
        session.commit()
        value = tenant.id
    finally:
        _close(session)
    yield value
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": value})
        connection.commit()


def _second_while_first_is_open(first_write, second_write) -> list[BaseException]:
    """``first_write`` hat geschrieben, aber noch nicht festgeschrieben; ``second_write`` läuft
    parallel dazu in einer eigenen Transaktion. Rückgabe: Fehler der zweiten Anfrage."""
    errors: list[BaseException] = []
    first = _session()
    try:
        first_write(first)

        def run_second() -> None:
            second = _session()
            try:
                second_write(second)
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
    return errors


def test_first_retention_policy_saved_twice_at_once(tenant_id):
    errors = _second_while_first_is_open(
        lambda db: retention.save_policy(db, tenant_id, {"submissions_months": 12, "unlinked_gallery_years": None, "auto_apply": False}),
        lambda db: retention.save_policy(db, tenant_id, {"submissions_months": 24, "unlinked_gallery_years": 3, "auto_apply": True}),
    )

    assert not errors, errors
    with Session(engine) as check:
        policy = check.get(TenantRetentionPolicy, tenant_id)
        assert (policy.submissions_months, policy.unlinked_gallery_years, policy.auto_apply) == (24, 3, True)

