"""Nebenläufigkeit: Antrag auf Organisations-Bestätigung gleichzeitig mit einem zweiten Antrag
bzw. mit der direkten Bestätigung durch den Plattform-Admin.

``request_verification`` prüfte «schon bestätigt?» und «schon ein offener Antrag?» am ungesperrten,
früher geladenen Stand und fügte dann ein:

- Zwei Anträge gleichzeitig (Doppelklick, zwei Admins): der zweite scheitert am Unique-Index
  ``uq_identity_verification_request_pending`` - HTTP 500 und ein Eintrag im Fehlerprotokoll statt
  «es gibt bereits einen offenen Antrag».
- Antrag, während der Plattform-Admin direkt bestätigt (ohne Antrag, z. B. nach telefonischer
  Prüfung): beides gelingt, die Organisation ist bestätigt UND hat einen offenen Antrag, der in
  der Antragsliste des Adminportals stehen bleibt.

Erwartet: Der Antrag wartet auf die laufende Entscheidung und wird danach sauber abgelehnt.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite wartet in einem Thread auf die erste.
"""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import IdentityVerificationRequest, Tenant
from app.models.entities import PlatformAdmin
from app.services import identity_verification_service as verification
from app.services.identity_verification_service import VerificationStateError
from tests.factories import make_current_user, make_tenant

ADMIN_EMAIL = "ops-antrag-race@hocx.example"


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def ids():
    session = _session()
    try:
        tenant = make_tenant(session, "Musikverein Antrag")
        admin = PlatformAdmin(email=ADMIN_EMAIL, display_name="Ops", password_hash="x", role="owner")
        session.add(admin)
        session.commit()
        values = (tenant.id, admin.id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        # Festgeschriebene Audit-Einträge entfernen: andere Tests zählen Aktionen global
        connection.execute(text("DELETE FROM audit_log WHERE tenant_id = :tid OR actor_email = :email"), {"tid": values[0], "email": ADMIN_EMAIL})
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.execute(text("DELETE FROM platform_admin WHERE id = :aid"), {"aid": values[1]})
        connection.commit()


@pytest.fixture(autouse=True)
def _audit_without_commit(monkeypatch):
    """``audit.log`` schreibt im Service sofort fest; das Fenster zwischen Prüfung und Commit ist
    dort nur wenige Anweisungen breit. Für den Test bleibt die erste Transaktion offen, bis die
    zweite Anfrage unterwegs ist - der Audit-Eintrag wird mit dem Commit des Tests geschrieben."""
    real_log = verification.audit.log
    monkeypatch.setattr(verification.audit, "log", lambda db, **kwargs: real_log(db, **{**kwargs, "commit": False}))


def _request_while_open(tenant_id: int, first: Session) -> dict:
    """``first`` hat geschrieben, aber noch nicht festgeschrieben. Währenddessen stellt ein
    Vereins-Admin in einer eigenen Transaktion einen Antrag; danach schreibt ``first`` fest."""
    outcome: dict = {}

    def request() -> None:
        session = _session()
        try:
            tenant = session.get(Tenant, tenant_id)
            verification.request_verification(session, tenant, actor=make_current_user(tenant_id, role="admin"), message=None)
            session.commit()
            outcome["result"] = "requested"
        except VerificationStateError as exc:
            session.rollback()
            outcome["result"] = str(exc)
        except Exception as exc:  # noqa: BLE001 - im Test sichtbar machen
            session.rollback()
            outcome["result"] = exc
        finally:
            _close(session)

    worker = threading.Thread(target=request)
    worker.start()
    worker.join(timeout=2)
    first.commit()
    worker.join(timeout=30)
    assert not worker.is_alive()
    return outcome


def _pending(tenant_id: int) -> int:
    with Session(engine) as check:
        return len(check.scalars(
            select(IdentityVerificationRequest).where(IdentityVerificationRequest.tenant_id == tenant_id, IdentityVerificationRequest.status == "pending")
        ).all())


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert append-only-Protokolle (audit_log, erasure_journal)")
def test_second_request_at_the_same_time_is_rejected_cleanly(ids):
    tenant_id, _admin_id = ids
    first = _session()
    try:
        verification.request_verification(first, first.get(Tenant, tenant_id), actor=make_current_user(tenant_id, role="admin"), message="erster")
        outcome = _request_while_open(tenant_id, first)
    finally:
        _close(first)

    assert outcome["result"] == "apiError.verificationAlreadyPending"
    assert _pending(tenant_id) == 1


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert append-only-Protokolle (audit_log, erasure_journal)")
def test_request_during_a_direct_approval_does_not_leave_a_pending_request(ids):
    tenant_id, admin_id = ids
    admin = _session()
    try:
        verification.approve(admin, admin.get(Tenant, tenant_id), admin_id=admin_id, admin_email=ADMIN_EMAIL, note=None)
        outcome = _request_while_open(tenant_id, admin)
    finally:
        _close(admin)

    assert outcome["result"] == "apiError.verificationAlreadyVerified"
    assert _pending(tenant_id) == 0, "bestätigte Organisation hat einen offenen Antrag"


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert append-only-Protokolle (audit_log, erasure_journal)")
def test_withdraw_during_an_approval_keeps_the_request_approved(ids):
    """Zurückziehen, während der Plattform-Admin den Antrag bestätigt: ohne Sperre las das
    Zurückziehen noch «offen» und überschrieb den bestätigten Antrag danach mit «zurückgezogen»."""
    tenant_id, admin_id = ids
    setup = _session()
    try:
        verification.request_verification(setup, setup.get(Tenant, tenant_id), actor=make_current_user(tenant_id, role="admin"), message=None)
        setup.commit()
    finally:
        _close(setup)

    outcome: dict = {}

    def withdraw() -> None:
        session = _session()
        try:
            verification.withdraw_request(session, session.get(Tenant, tenant_id), actor=make_current_user(tenant_id, role="admin"))
            session.commit()
            outcome["result"] = "withdrawn"
        except VerificationStateError as exc:
            session.rollback()
            outcome["result"] = str(exc)
        except Exception as exc:  # noqa: BLE001 - im Test sichtbar machen
            session.rollback()
            outcome["result"] = exc
        finally:
            _close(session)

    admin = _session()
    try:
        verification.approve(admin, admin.get(Tenant, tenant_id), admin_id=admin_id, admin_email=ADMIN_EMAIL, note=None)
        worker = threading.Thread(target=withdraw)
        worker.start()
        worker.join(timeout=2)
        admin.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        _close(admin)

    assert outcome["result"] == "apiError.verificationNoPending"
    with Session(engine) as check:
        statuses = check.scalars(select(IdentityVerificationRequest.status).where(IdentityVerificationRequest.tenant_id == tenant_id)).all()
    assert statuses == ["approved"]
