"""Nebenläufigkeit: Organisation umbenennen, während der Plattform-Admin sie bestätigt.

Seit 1.12 ist ein verifizierter Name gesperrt (``rename_by_tenant``). Die Umbenennung
(``TenantService.update_tenant``) lädt den Mandanten aber am Anfang und benennt erst nach dem
Logo-Upload (Virenscan, Sekunden) um. Bestätigt der Plattform-Admin in diesem Fenster den alten
Namen, darf der veraltete Stand die Sperre nicht übersehen: sonst zeigten Prüfseite und Exporte
«bestätigte Organisation» mit einem Namen, den niemand geprüft hat. Erwartet: Umbenennung abgelehnt.

Ohne ``db``-Fixture: zwei echte, festgeschriebene Transaktionen.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import IdentityVerificationRequest, Tenant
from app.models.entities import PlatformAdmin
from app.services import identity_verification_service as verification
from tests.factories import make_tenant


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
        tenant = make_tenant(session, "Musikverein Geprüft")
        admin = PlatformAdmin(email="ops-race@hocx.example", display_name="Ops", password_hash="x", role="owner")
        session.add(admin)
        session.flush()
        session.add(IdentityVerificationRequest(tenant_id=tenant.id, tenant_name=tenant.name, requested_by=None))
        session.commit()
        values = (tenant.id, admin.id)
    finally:
        _close(session)
    yield values
    # Aufräumen ausserhalb der Testtransaktion als Eigentümerrolle: audit_log ist für hocx_app
    # append-only (0370) - im RLS-Testmodus scheiterte sonst der Teardown.
    from tests.conftest import _owner_engine

    with _owner_engine().connect() as connection:
        # Festgeschriebene Audit-Einträge entfernen: andere Tests zählen Aktionen global
        connection.execute(text("DELETE FROM audit_log WHERE tenant_id = :tid OR actor_email = 'ops-race@hocx.example'"), {"tid": values[0]})
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.execute(text("DELETE FROM platform_admin WHERE id = :aid"), {"aid": values[1]})
        connection.commit()


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert append-only-Protokolle (audit_log, erasure_journal)")
def _actor(tenant_id: int):
    return SimpleNamespace(current_tenant_id=tenant_id, user_id=None, email="vorstand@hocx.example")


def test_rename_loaded_before_approval_is_rejected(ids):
    tenant_id, admin_id = ids
    renamer = _session()
    try:
        # Umbenennung: Mandant geladen (noch nicht verifiziert), Logo-Upload läuft noch
        tenant = renamer.get(Tenant, tenant_id)
        assert not verification.name_locked(tenant)

        # Plattform-Admin bestätigt in diesem Fenster den geprüften (alten) Namen
        admin = _session()
        try:
            verification.approve(admin, admin.get(Tenant, tenant_id), admin_id=admin_id, admin_email="ops-race@hocx.example", note=None)
            admin.commit()
        finally:
            _close(admin)

        with pytest.raises(verification.TenantNameLockedError):
            verification.rename_by_tenant(renamer, tenant, "Ganz Anderer Verein", actor=_actor(tenant_id))
        renamer.rollback()
    finally:
        _close(renamer)

    with Session(engine) as check:
        saved = check.get(Tenant, tenant_id)
        assert saved.name == "Musikverein Geprüft", "ungeprüfter Name trotz Bestätigung gespeichert"
        assert saved.identity_verified_at is not None


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert append-only-Protokolle (audit_log, erasure_journal)")
def test_approval_waiting_for_a_rename_does_not_confirm_the_new_name(ids):
    """Security-Review 1.5.2, umgekehrte Reihenfolge: die Umbenennung hat die Zeile gesperrt (Antrag
    zurückgezogen), der Plattform-Admin bestätigt gleichzeitig. «Bestätigen» wartet auf die
    Sperre und sieht danach den neuen Namen - mit dem geprüften Namen als Erwartung lehnt es ab."""
    import threading

    from app.services.identity_verification_service import VerificationStateError

    tenant_id, admin_id = ids
    renamer = _session()
    outcome: dict = {}
    try:
        tenant = renamer.get(Tenant, tenant_id)
        old_name = tenant.name
        verification.rename_by_tenant(renamer, tenant, "Umbenannt Während Prüfung", actor=_actor(tenant_id))
        renamer.flush()

        def approve():
            admin = _session()
            try:
                verification.approve(admin, admin.get(Tenant, tenant_id), admin_id=admin_id, admin_email="ops-race@hocx.example",
                                     note=None, expected_name=old_name)
                admin.commit()
                outcome["result"] = "approved"
            except VerificationStateError as exc:
                admin.rollback()
                outcome["result"] = str(exc)
            finally:
                _close(admin)

        worker = threading.Thread(target=approve)
        worker.start()
        worker.join(timeout=2)
        assert worker.is_alive(), "Bestätigen wartet nicht auf die Umbenennung"
        renamer.add(tenant)
        renamer.commit()
        worker.join(timeout=30)
    finally:
        _close(renamer)

    assert outcome.get("result") == "apiError.verificationNameChanged"
    with Session(engine) as check:
        saved = check.get(Tenant, tenant_id)
        assert saved.name == "Umbenannt Während Prüfung"
        assert saved.identity_verified_at is None
