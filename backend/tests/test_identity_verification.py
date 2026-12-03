"""Verifizierung der Organisation: Antrag (Mandanten-Admin), Bestätigung/Ablehnung/Entzug
(Plattform-Admin), gesperrter Name nach der Verifizierung (1.12: nur der Support ändert ihn);
Einstellungen der Prüfseite."""
from __future__ import annotations

import asyncio
import re

import pytest
from fastapi import HTTPException

from app.api.routes import admin_identity_verification as admin_routes
from app.api.routes import document_verification as routes
from app.core.admin_security import CurrentAdmin
from sqlalchemy import text

from app.models import IdentityVerificationRequest, Tenant
from app.models.entities import PlatformAdmin
from app.schemas.user import TenantUpdate
from app.services.admin_tenant_service import AdminTenantService
from app.services.tenant_service import TenantService
from tests.factories import make_current_user, make_tenant


def _audit_count(db, action: str) -> int:
    return db.scalar(text("SELECT count(*) FROM audit_log WHERE action = :action"), {"action": action})


def _audit_actions(db) -> set[str]:
    return set(db.scalars(text("SELECT action FROM audit_log")).all())


@pytest.fixture
def setup(db, monkeypatch):
    tenant = make_tenant(db, "Musikverein Beispiel")
    admin_row = PlatformAdmin(email="ops@hocx.example", display_name="Ops", password_hash="x", role="owner")
    db.add(admin_row)
    db.flush()
    # Routen committen; der Test läuft in einer äusseren Transaktion
    monkeypatch.setattr(db, "rollback", lambda: None)
    admin = CurrentAdmin(admin_id=admin_row.id, admin_public_id=admin_row.public_id, email=admin_row.email, display_name="Ops")
    return tenant, make_current_user(tenant.id, role="admin"), admin


def test_settings_default_and_update_are_audited(db, setup):
    tenant, user, _ = setup
    state = routes.get_document_verification(db=db, user=user)
    assert state.show_identity is False and state.show_newer_version is True and state.verified_at is None
    assert state.verify_base_url.endswith("/verify")
    state = routes.update_document_verification(routes.DocumentVerificationWrite(show_identity=True), db=db, user=user)
    assert state.show_identity is True and state.show_newer_version is True
    assert _audit_count(db, "document_verification.settings_updated") == 1


def test_only_admins_change_settings_or_request(db, setup):
    tenant, _, _ = setup
    writer = make_current_user(tenant.id, role="writer")
    with pytest.raises(HTTPException):
        routes.update_document_verification(routes.DocumentVerificationWrite(show_identity=True), db=db, user=writer)
    with pytest.raises(HTTPException):
        routes.request_identity_verification(routes.VerificationRequestWrite(message="bitte"), db=db, user=writer)


def test_request_approve_and_reject_flow(db, setup):
    tenant, user, admin = setup
    state = routes.request_identity_verification(routes.VerificationRequestWrite(message="Vereinsregister CHE-123"), db=db, user=user)
    assert state.request.status == "pending" and state.request.tenant_name == "Musikverein Beispiel"
    with pytest.raises(HTTPException) as exc:
        routes.request_identity_verification(routes.VerificationRequestWrite(), db=db, user=user)
    assert exc.value.status_code == 409

    pending = admin_routes.list_identity_verification_requests(status="pending", db=db, _=admin)
    assert [row.tenant_id for row in pending] == [tenant.public_id]
    assert pending[0].message == "Vereinsregister CHE-123"

    # Ablehnen braucht eine Begründung
    with pytest.raises(HTTPException):
        admin_routes.reject_identity_verification(tenant.public_id, admin_routes.AdminVerificationDecision(note=""), db=db, admin=admin)
    rejected = admin_routes.reject_identity_verification(tenant.public_id, admin_routes.AdminVerificationDecision(note="Kein Nachweis"), db=db, admin=admin)
    assert rejected.verified_at is None and rejected.requests[0].status == "rejected"
    assert routes.get_document_verification(db=db, user=user).request.decision_note == "Kein Nachweis"

    routes.request_identity_verification(routes.VerificationRequestWrite(message="Statuten angehängt"), db=db, user=user)
    approved = admin_routes.approve_identity_verification(tenant.public_id, admin_routes.AdminVerificationDecision(note="Statuten geprüft", expected_name=tenant.name), db=db, admin=admin)
    assert approved.verified_at is not None and approved.verified_by_email == "ops@hocx.example" and approved.note == "Statuten geprüft"
    actions = _audit_actions(db)
    assert {"identity_verification.requested", "admin.identity_verification_rejected", "admin.identity_verification_approved"} <= actions


def test_withdraw_and_admin_revoke(db, setup):
    tenant, user, admin = setup
    routes.request_identity_verification(routes.VerificationRequestWrite(), db=db, user=user)
    assert routes.withdraw_identity_verification(db=db, user=user).request.status == "withdrawn"
    with pytest.raises(HTTPException):
        routes.withdraw_identity_verification(db=db, user=user)
    admin_routes.approve_identity_verification(tenant.public_id, admin_routes.AdminVerificationDecision(note="telefonisch", expected_name=tenant.name), db=db, admin=admin)
    revoked = admin_routes.revoke_identity_verification(tenant.public_id, admin_routes.AdminVerificationDecision(note="Missbrauch"), db=db, admin=admin)
    assert revoked.verified_at is None and revoked.revoked_reason == "admin"
    with pytest.raises(HTTPException):
        admin_routes.revoke_identity_verification(tenant.public_id, admin_routes.AdminVerificationDecision(), db=db, admin=admin)


def _verify(db, tenant, user, admin) -> None:
    routes.request_identity_verification(routes.VerificationRequestWrite(), db=db, user=user)
    admin_routes.approve_identity_verification(tenant.public_id, admin_routes.AdminVerificationDecision(expected_name=tenant.name), db=db, admin=admin)


def test_tenant_cannot_rename_a_verified_organisation(db, setup):
    """1.12: Ist der Name verifiziert, lehnt PATCH /tenants/{id} eine Namensänderung mit 409 und
    stabilem Code ab (gilt auch für den Einrichtungs-Assistenten, der dieselbe Route nutzt).
    Die Verifizierung bleibt, der Name ebenso."""
    tenant, user, admin = setup
    _verify(db, tenant, user, admin)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(TenantService().update_tenant(db, tenant.id, user, TenantUpdate(name="Ganz anderer Verein")))
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "tenant_name_verified"
    db.refresh(tenant)
    assert tenant.name == "Musikverein Beispiel"
    assert tenant.identity_verified_at is not None
    assert _audit_count(db, "tenant.renamed") == 0


def test_verified_tenant_can_still_save_other_master_data(db, setup):
    """Gleicher Name (das Formular schickt ihn mit) und Sprache: erlaubt, keine Sperre."""
    tenant, user, admin = setup
    _verify(db, tenant, user, admin)
    result = asyncio.run(TenantService().update_tenant(db, tenant.id, user, TenantUpdate(name="Musikverein Beispiel", default_language="fr")))
    assert result.name == "Musikverein Beispiel" and result.default_language == "fr"
    assert result.identity_verified is True


def test_platform_admin_renames_a_verified_organisation_with_audit(db, setup):
    """Support-Weg: der Plattform-Admin darf umbenennen, die Verifizierung bleibt, Audit mit altem
    und neuem Namen."""
    tenant, user, admin = setup
    _verify(db, tenant, user, admin)
    asyncio.run(AdminTenantService().update_tenant(db, tenant.id, TenantUpdate(name="Musikverein Beispiel-Dorf"), admin_email=admin.email))
    db.refresh(tenant)
    assert tenant.name == "Musikverein Beispiel-Dorf"
    assert tenant.identity_verified_at is not None
    details = db.scalar(text("SELECT details_json FROM audit_log WHERE action = 'admin.tenant_renamed'"))
    assert details == {"old_name": "Musikverein Beispiel", "new_name": "Musikverein Beispiel-Dorf", "identity_verified": True}
    # Vermerk in der Verifizierungsnotiz (die Notiz vom Bestätigen bleibt davor stehen)
    note = tenant.identity_verification_note or ""
    assert note.splitlines()[-1].startswith("umbenannt von Musikverein Beispiel am ")
    assert re.fullmatch(r"umbenannt von Musikverein Beispiel am \d{2}\.\d{2}\.\d{4}", note.splitlines()[-1])


def test_admin_rename_of_unverified_organisation_leaves_the_note_alone(db, setup):
    tenant, _, admin = setup
    asyncio.run(AdminTenantService().update_tenant(db, tenant.id, TenantUpdate(name="Musikverein Neu"), admin_email=admin.email))
    db.refresh(tenant)
    assert tenant.name == "Musikverein Neu"
    assert tenant.identity_verification_note is None


def test_rename_note_keeps_the_limit_and_the_newest_entry():
    from datetime import UTC, datetime

    from app.services.identity_verification_service import _note_with_rename

    now = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)  # in Zürich schon der 1.1.
    assert _note_with_rename(None, "Alt", now) == "umbenannt von Alt am 01.01.2027"
    assert _note_with_rename("Geprüft per Handelsregister", "Alt", now) == "Geprüft per Handelsregister\numbenannt von Alt am 01.01.2027"
    long = _note_with_rename("x" * 2000, "Alt", now)
    assert len(long) == 2000 and long.endswith("umbenannt von Alt am 01.01.2027")


def test_rename_withdraws_a_pending_request_and_same_name_changes_nothing(db, setup):
    tenant, user, _ = setup
    routes.request_identity_verification(routes.VerificationRequestWrite(), db=db, user=user)
    asyncio.run(TenantService().update_tenant(db, tenant.id, user, TenantUpdate(name="Musikverein Beispiel")))
    assert db.query(IdentityVerificationRequest).filter_by(tenant_id=tenant.id, status="pending").count() == 1
    asyncio.run(TenantService().update_tenant(db, tenant.id, user, TenantUpdate(name="Neuer Name")))
    assert db.query(IdentityVerificationRequest).filter_by(tenant_id=tenant.id, status="pending").count() == 0
    assert db.get(Tenant, tenant.id).identity_verified_at is None
    assert _audit_count(db, "tenant.renamed") == 1


def test_approve_requires_and_checks_the_expected_name(db, setup):
    """Review 1.5.2 (N7): Bestätigen nur mit dem geprüften Namen; ein anderer Name ergibt 409."""
    tenant, user, admin = setup
    with pytest.raises(HTTPException) as missing:
        admin_routes.approve_identity_verification(tenant.public_id, admin_routes.AdminVerificationDecision(), db=db, admin=admin)
    assert missing.value.status_code == 422
    with pytest.raises(HTTPException) as changed:
        admin_routes.approve_identity_verification(tenant.public_id, admin_routes.AdminVerificationDecision(expected_name="Anderer Name"), db=db, admin=admin)
    assert changed.value.status_code == 409


def test_support_admin_does_not_see_requester_email(db, setup):
    """Plattform-Admins mit Rolle «support» sehen keine Personendaten der Mandanten (Konten,
    Fehler- und Audit-Log, Benutzersuche sind owner-only). Die Antragsliste der Identitätsprüfung
    darf die E-Mail der antragstellenden Person deshalb nur owner-Admins zeigen."""
    tenant, user, owner = setup
    routes.request_identity_verification(routes.VerificationRequestWrite(message="bitte"), db=db, user=user)
    support_row = PlatformAdmin(email="support@hocx.example", display_name="Support", password_hash="x", role="support")
    db.add(support_row)
    db.flush()
    support = CurrentAdmin(
        admin_id=support_row.id, admin_public_id=support_row.public_id, email=support_row.email, display_name="Support", role="support",
    )

    as_owner = admin_routes.list_identity_verification_requests(status="pending", db=db, _=owner)
    assert as_owner[0].requested_by_email is not None

    as_support = admin_routes.list_identity_verification_requests(status="pending", db=db, _=support)
    assert [row.tenant_id for row in as_support] == [tenant.public_id]
    assert as_support[0].requested_by_email is None
    detail = admin_routes.get_tenant_identity_verification(tenant.public_id, db=db, _=support)
    assert detail.requests[0].requested_by_email is None


def test_counts_per_status_for_the_filter_chips(db, setup):
    """Zähler an den Filtern der Seite «Prüfungen»: nur Anzahlen, für jeden Admin (auch support)."""
    tenant, user, owner = setup
    before = admin_routes.count_identity_verification_requests(db=db, _=owner)
    assert set(before) == {"pending", "approved", "rejected", "withdrawn", "all"}
    routes.request_identity_verification(routes.VerificationRequestWrite(message="bitte"), db=db, user=user)
    after = admin_routes.count_identity_verification_requests(db=db, _=owner)
    assert after["pending"] == before["pending"] + 1
    assert after["all"] == before["all"] + 1
    assert after["approved"] == before["approved"]


def test_counts_route_requires_an_admin_session(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.core.db import get_db

    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    assert TestClient(app).get("/api/admin/identity-verification-requests/counts").status_code in (401, 403)
