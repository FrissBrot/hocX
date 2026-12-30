"""Plattform-Admin-Rollen (hocX 1.20, RBAC Phase 1 Paket RB1, Register TM-05/B-4).

Prüft die feste Rollen-Matrix (Entscheid R1), die zentrale Rechteprüfung je Route (Router-Abhängigkeit in
``main.py``, fail closed), die Übernahme bestehender Admins (R7), Default «Nur lesen» (R8), «Vergabe nur
nach unten», kein Selbstentzug, den Rückweg-Schalter und die Datenbank-Trigger der Migration 3060
(Spalte bis 1.19 gleich halten, letzter aktiver Owner).
"""
from __future__ import annotations

import importlib
import secrets
import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core import admin_security, platform_authz
from app.core.admin_security import CurrentAdmin, get_current_admin, require_platform_route_permission
from app.core.db import get_db
from app.core.platform_admin_catalog import (
    BILLING,
    CUSTOMER_SUPPORT,
    OWNER,
    PERMISSIONS,
    READONLY,
    ROLE_ORDER,
    ROLES,
    ROUTES,
    SELF,
    SUPPORT_READABLE,
    TECHNICAL,
)
from app.models import PlatformAdmin, PlatformAdminRoleAssignment
from app.schemas.admin import PlatformAdminCreate, PlatformAdminUpdate
from app.services.admin_user_service import PlatformAdminService

BACKEND = Path(__file__).resolve().parents[1]

# Nur Owner (Matrix der Bau-Prüfung §3): Admins, unumkehrbare und abflussrelevante Aktionen, Sicherheit
OWNER_ONLY = {
    "platform.admins.manage", "platform.admins.read", "platform.settings.manage", "platform.catalog.manage",
    "platform.legal.manage", "tenants.create", "tenants.delete", "tenants.export", "tenants.announce",
    "tenants.users.manage", "users.manage", "users.mfa_reset", "users.erase",
    "backups.restore", "backups.settings", "storage.destructive",
    "security.audit.read", "security.blocks.manage", "security.blocks.read", "security.dashboard.read",
    "security.events.read", "security.events.resolve", "security.export", "security.incidents.manage",
    "security.incidents.read", "security.privacy_breaches.manage", "security.privacy_breaches.read",
}


def _routes_for(role: str) -> set[str]:
    return {key for key, (permission, _) in ROUTES.items() if permission == SELF or permission in ROLES[role]}


# ── Matrix ──────────────────────────────────────────────────────────────────────────────


def test_five_fixed_roles_with_known_permissions():
    assert set(ROLES) == {OWNER, TECHNICAL, CUSTOMER_SUPPORT, BILLING, READONLY} == set(ROLE_ORDER)
    assert ROLES[OWNER] == frozenset(PERMISSIONS)
    for role, permissions in ROLES.items():
        assert permissions <= set(PERMISSIONS), role


def test_readonly_role_equals_former_support_reads():
    """Übernahme support -> «Nur lesen» ohne Rechteänderung (R7): genau die bis 1.19 lesbaren Routen."""
    readable = {key for key in _routes_for(READONLY) if ROUTES[key][0] != SELF}
    assert readable == SUPPORT_READABLE


def test_owner_only_permissions_stay_with_owner():
    for role in (TECHNICAL, CUSTOMER_SUPPORT, BILLING, READONLY):
        assert not (ROLES[role] & OWNER_ONLY), (role, sorted(ROLES[role] & OWNER_ONLY))


def test_non_owner_roles_never_write_with_readonly_and_read_only_role_has_no_write():
    assert all(PERMISSIONS[p][0] == "R" for p in ROLES[READONLY])


def test_matrix_rows():
    technical, support, billing = ROLES[TECHNICAL], ROLES[CUSTOMER_SUPPORT], ROLES[BILLING]
    # Technik: Betrieb ja, Personen/Inhalte/Abrechnung nein, Organisationen nur als Liste
    assert {"operations.jobs.manage", "operations.maintenance.manage", "storage.manage", "backups.manage", "tenants.list"} <= technical
    assert not technical & {"tenants.read", "users.read", "finance.billing.read", "backups.restore", "storage.destructive"}
    # Support: Organisationen betreuen, Konten lesen, Zugangslink; kein Löschen/Export/MFA/Abrechnung/Betrieb
    assert {"tenants.update", "tenants.features.manage", "tenants.domains.manage", "tenants.notes.manage",
            "tenants.verification.manage", "users.read", "users.credentials"} <= support
    assert not support & {"finance.billing.read", "operations.status.read", "tenants.subscription.manage"}
    # Abrechnung: Cashflow, Abo/Pakete, Liste; keine Personen, kein Betrieb
    assert {"finance.billing.manage", "tenants.subscription.manage", "tenants.list"} <= billing
    assert not billing & {"tenants.read", "users.read", "operations.status.read"}


def test_deciding_verifications_implies_seeing_requesters():
    """Entscheidungsantworten zeigen Personendaten der Antragstellenden (admin_identity_verification/_nonprofit)."""
    for role, permissions in ROLES.items():
        if "tenants.verification.manage" in permissions:
            assert "users.read" in permissions, role


def test_grant_only_downwards():
    assert platform_authz.can_grant(ROLES[OWNER], TECHNICAL)
    assert platform_authz.can_grant(ROLES[OWNER], OWNER)
    for role in (TECHNICAL, CUSTOMER_SUPPORT, BILLING, READONLY):
        assert not platform_authz.can_grant(ROLES[role], READONLY)


def test_legacy_input_and_unknown_roles():
    assert platform_authz.normalize_role("support") == READONLY
    assert platform_authz.normalize_role("owner") == OWNER
    with pytest.raises(ValueError):
        platform_authz.normalize_role("superuser")


# ── Durchsetzung je Route ───────────────────────────────────────────────────────────────


def _calls(dependant) -> set:
    found = {dependant.call}
    for sub in dependant.dependencies:
        found |= _calls(sub)
    return found


def test_every_admin_router_is_included_with_the_central_check():
    source = (BACKEND / "app/main.py").read_text(encoding="utf-8")
    includes = re.findall(r'app\.include_router\((\w+)\.router, prefix="(/api/admin[^"]*)"([^)\n]*)\)', source)
    assert len(includes) >= 20
    for module, prefix, rest in includes:
        if module == "admin_auth":
            assert prefix == "/api/admin/auth" and "_PLATFORM_ADMIN_GUARD" not in rest
            continue
        assert prefix == "/api/admin", module  # admin_path_format setzt dieses Präfix voraus
        assert "dependencies=_PLATFORM_ADMIN_GUARD" in rest, module
    assert "_PLATFORM_ADMIN_GUARD = [Depends(require_platform_route_permission)]" in source


def test_central_check_runs_first_in_the_real_app(monkeypatch):
    """Im echten App-Objekt: ohne Recht 403 vom zentralen Check, bevor Body, Passkey oder Daten zählen."""
    from app.main import app

    monkeypatch.setattr(admin_security, "_audit_denied", lambda *args, **kwargs: None)
    app.dependency_overrides[get_current_admin] = lambda: _admin(TECHNICAL)
    try:
        client = TestClient(app)
        response = client.post("/api/admin/admins", json={})
        assert response.status_code == 403 and response.json()["detail"]["permission"] == "platform.admins.manage"
        response = client.get("/api/admin/cashflow/overview")
        assert response.status_code == 403 and response.json()["detail"]["permission"] == "finance.billing.read"
    finally:
        app.dependency_overrides.pop(get_current_admin, None)


def test_path_format_must_match_the_request():
    assert platform_authz.admin_path_format("/tenants/{tenant_id}", "/api/admin/tenants/abc") == "/api/admin/tenants/{tenant_id}"
    assert platform_authz.admin_path_format("/tenants/{tenant_id}", "/api/admin/other/tenants/abc") is None
    assert platform_authz.admin_path_format(None, "/api/admin/tenants") is None


def _request(method: str, path: str):
    concrete = re.sub(r"\{[^/]+\}", "x", path)
    return SimpleNamespace(method=method, scope={"route": SimpleNamespace(path=path.removeprefix("/api/admin")), "path": concrete},
                           url=SimpleNamespace(path=concrete))


def _admin(role: str) -> CurrentAdmin:
    return CurrentAdmin(admin_id=0, admin_public_id=uuid.uuid4(), email=f"{role}@example.com", display_name=role, role=role)


def test_unknown_route_is_denied(monkeypatch):
    monkeypatch.setattr(admin_security, "_audit_denied", lambda *args, **kwargs: None)
    with pytest.raises(HTTPException) as caught:
        require_platform_route_permission(_request("GET", "/api/admin/not-in-catalog"), _admin(OWNER), db=None)
    assert caught.value.status_code == 403


@pytest.mark.parametrize("role", ROLE_ORDER)
def test_each_role_reaches_exactly_its_routes(role, monkeypatch):
    monkeypatch.setattr(admin_security, "_audit_denied", lambda *args, **kwargs: None)
    admin = _admin(role)
    allowed = _routes_for(role)
    for key in ROUTES:
        method, path = key.split(" ", 1)
        if key in allowed:
            assert require_platform_route_permission(_request(method, path), admin, db=None) is admin
        else:
            with pytest.raises(HTTPException) as caught:
                require_platform_route_permission(_request(method, path), admin, db=None)
            assert caught.value.status_code == 403
            assert caught.value.detail["permission"] == ROUTES[key][0]


def _client(db, actor: CurrentAdmin) -> TestClient:
    from app.api.routes import admin as admin_routes
    from app.api.routes import admin_cashflow, admin_maintenance

    app = FastAPI()
    for module in (admin_routes, admin_cashflow, admin_maintenance):
        app.include_router(module.router, prefix="/api/admin", dependencies=[Depends(require_platform_route_permission)])
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    return TestClient(app)


def _db_admin(db, role: str, *, active: bool = True) -> CurrentAdmin:
    admin = PlatformAdmin(email=f"rb1-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name=f"Admin {role}", role="support", is_active=active)
    db.add(admin)
    db.flush()
    platform_authz.set_admin_role(db, admin.id, role, actor_email="test", actor_admin_id=None)
    db.flush()
    roles = platform_authz.load_roles(db, admin.id)
    return CurrentAdmin(
        admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name,
        role=platform_authz.legacy_role_for(roles), roles=roles, permissions=platform_authz.permissions_for_roles(roles),
    )


def test_http_role_checks_and_denial_audit(db):
    technical = _db_admin(db, TECHNICAL)
    client = _client(db, technical)
    listed = client.get("/api/admin/tenants")
    assert listed.status_code == 200, listed.text
    denied = client.get("/api/admin/cashflow/overview")
    assert denied.status_code == 403
    assert denied.json()["detail"]["permission"] == "finance.billing.read"
    # gedrosselt: ein zweiter Versuch schreibt keinen zweiten Eintrag
    client.get("/api/admin/cashflow/overview")
    rows = db.execute(
        text("SELECT details_json FROM audit_log WHERE action = 'admin.authz_denied' AND entity_id = :id"), {"id": technical.admin_id}
    ).scalars().all()
    assert len(rows) == 1 and rows[0]["permission"] == "finance.billing.read"
    assert client.get("/api/admin/maintenance").status_code == 200

    billing = _db_admin(db, BILLING)
    assert _client(db, billing).get("/api/admin/cashflow/overview").status_code == 200
    assert _client(db, billing).get("/api/admin/maintenance").status_code == 403


def test_step_up_is_not_consumed_without_permission(db):
    """Ohne Recht 403 «admin_permission_required» vor der Passkey-Abfrage (nie «admin_step_up_required»)."""
    readonly = _db_admin(db, READONLY)
    response = _client(db, readonly).post("/api/admin/admins", json={"email": "x@example.com", "display_name": "X", "password": "x" * 16})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "admin_permission_required"


# ── Übernahme, Trigger, Dienst ──────────────────────────────────────────────────────────


def test_new_admin_without_assignment_gets_role_from_legacy_column(db):
    owner = PlatformAdmin(email=f"rb1-o-{uuid.uuid4().hex[:6]}@example.com", password_hash="x", display_name="O", role="owner")
    support = PlatformAdmin(email=f"rb1-s-{uuid.uuid4().hex[:6]}@example.com", password_hash="x", display_name="S", role="support")
    db.add_all([owner, support])
    db.flush()
    assert platform_authz.load_roles(db, owner.id) == (OWNER,)
    assert platform_authz.load_roles(db, support.id) == (READONLY,)


def test_legacy_column_follows_assignments_and_back(db):
    admin = _db_admin(db, TECHNICAL)
    assert db.scalar(select(PlatformAdmin.role).where(PlatformAdmin.id == admin.admin_id)) == "support"
    platform_authz.set_admin_role(db, admin.admin_id, OWNER, actor_email="test", actor_admin_id=None)
    db.flush()
    assert db.scalar(text("SELECT role FROM platform_admin WHERE id = :id"), {"id": admin.admin_id}) == "owner"
    # alter Weg: Spalte direkt -> Zuweisung folgt («support» = «Nur lesen»)
    db.execute(text("UPDATE platform_admin SET role = 'support' WHERE id = :id"), {"id": admin.admin_id})
    assert platform_authz.load_roles(db, admin.admin_id) == (READONLY,)
    db.execute(text("UPDATE platform_admin SET role = 'owner' WHERE id = :id"), {"id": admin.admin_id})
    assert platform_authz.load_roles(db, admin.admin_id) == (OWNER,)


def test_role_change_is_audited_with_before_and_after(db):
    admin = _db_admin(db, READONLY)
    platform_authz.set_admin_role(db, admin.admin_id, CUSTOMER_SUPPORT, actor_email="owner@example.com", actor_admin_id=None)
    db.flush()
    actions = dict(db.execute(
        text("SELECT action, details_json FROM audit_log WHERE entity_id = :id AND entity_type = 'platform_admin'"), {"id": admin.admin_id}
    ).all())
    assert actions["admin.role_granted"]["role"] == CUSTOMER_SUPPORT
    assert actions["admin.role_revoked"]["role"] == READONLY


def _only_these_active(db, ids: list[int]) -> None:
    db.execute(text("UPDATE platform_admin SET is_active = false WHERE NOT (id = ANY(:ids))"), {"ids": ids})


def test_database_keeps_the_last_active_owner(db):
    first, second, helper = _db_admin(db, OWNER), _db_admin(db, OWNER), _db_admin(db, READONLY)
    _only_these_active(db, [first.admin_id, second.admin_id, helper.admin_id])
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    platform_authz.set_admin_role(db, first.admin_id, READONLY, actor_email="test", actor_admin_id=None)
    db.flush()
    with pytest.raises(DBAPIError) as caught:
        with db.begin_nested():
            db.execute(text("DELETE FROM platform_admin_role_assignment WHERE platform_admin_id = :id"), {"id": second.admin_id})
    assert "active owner" in str(caught.value)
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("UPDATE platform_admin SET is_active = false WHERE id = :id"), {"id": second.admin_id})
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def test_service_rules_self_change_last_owner_and_default(db, monkeypatch):
    monkeypatch.setattr("app.services.admin_user_service.ensure_password_acceptable", lambda *args, **kwargs: None)
    service = PlatformAdminService()
    owner = _db_admin(db, OWNER)
    _only_these_active(db, [owner.admin_id])
    created = service.create_admin(
        db, PlatformAdminCreate(email=f"rb1-n-{uuid.uuid4().hex[:6]}@example.com", display_name="Neu", password=secrets.token_urlsafe(18)),
        actor_email=owner.email, actor_admin_id=owner.admin_id,
    )
    assert created.roles == [READONLY] and created.role == "support"  # Default «Nur lesen» (R8)
    new_id = db.scalar(select(PlatformAdmin.id).where(PlatformAdmin.public_id == created.id))
    updated = service.update_admin(db, new_id, PlatformAdminUpdate(role=TECHNICAL), current_admin_id=owner.admin_id)
    assert updated.roles == [TECHNICAL]
    with pytest.raises(HTTPException) as own:
        service.update_admin(db, owner.admin_id, PlatformAdminUpdate(role=READONLY), current_admin_id=owner.admin_id)
    assert own.value.status_code == 400
    # Technik darf keine Admins verwalten
    with pytest.raises(HTTPException) as forbidden:
        service.update_admin(db, owner.admin_id, PlatformAdminUpdate(display_name="x"), current_admin_id=new_id)
    assert forbidden.value.status_code == 403
    granted = db.scalar(select(PlatformAdminRoleAssignment.granted_by_admin_id).where(PlatformAdminRoleAssignment.platform_admin_id == new_id))
    assert granted == owner.admin_id


def test_rollback_switch_uses_the_legacy_column(monkeypatch):
    monkeypatch.setattr(platform_authz.settings, "platform_rbac_enforce", False)
    assert platform_authz.effective_permissions((TECHNICAL,), "support") == ROLES[READONLY]
    assert platform_authz.effective_permissions((READONLY,), "owner") == ROLES[OWNER]
    monkeypatch.setattr(platform_authz.settings, "platform_rbac_enforce", True)
    assert platform_authz.effective_permissions((TECHNICAL,), "support") == ROLES[TECHNICAL]
    assert platform_authz.effective_permissions((), "owner") == frozenset()


def test_no_role_code_comparisons_outside_platform_authz():
    pattern = re.compile(r"""role\s*(?:==|!=)\s*["'](?:owner|support)["']|role\s*=\s*'owner'""")
    offenders = [
        str(path.relative_to(BACKEND)) for path in (BACKEND / "app").rglob("*.py")
        if path.name != "platform_authz.py" and pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_catalog_module_has_no_imports():
    """Der Katalog bleibt reine Daten (scripts/sync-route-permissions.py liest ihn ohne App-Abhängigkeiten)."""
    source = (BACKEND / "app/core/platform_admin_catalog.py").read_text(encoding="utf-8")
    assert not re.search(r"^(?:from|import) (?!__future__)", source, re.M)
    importlib.import_module("app.core.platform_admin_catalog")


# ── Sichten je Rolle (Security-Review RB1) ─────────────────────────────────────────────


def test_overview_access_per_role():
    from app.services.admin_overview_service import OverviewAccess

    technical = OverviewAccess.from_permissions(ROLES[TECHNICAL])
    assert technical.status and technical.errors and technical.jobs and technical.backups
    assert not (technical.finance or technical.domains or technical.users or technical.audit or technical.security)
    support = OverviewAccess.from_permissions(ROLES[CUSTOMER_SUPPORT])
    assert support.users and support.domains and not (support.finance or support.status or support.errors)
    billing = OverviewAccess.from_permissions(ROLES[BILLING])
    assert billing.finance and not (billing.users or billing.domains or billing.status)
    # «Nur lesen» sieht in der Übersicht, was «support» bis 1.19 sah
    assert OverviewAccess.from_permissions(ROLES[READONLY]) == OverviewAccess.legacy(False)
    assert OverviewAccess.from_permissions(ROLES[OWNER]) == OverviewAccess.legacy(True)


def test_overview_hides_revenue_without_billing_permission(db):
    from app.services import admin_overview_service as svc

    technical = svc.build_overview(db, access=svc.OverviewAccess.from_permissions(ROLES[TECHNICAL]))
    assert technical["kpis"]["mrr"] is None
    assert all(todo["key"] not in ("overdueCharges", "unhealthyDomains") for todo in technical["todos"])
    assert svc.build_overview(db, access=svc.OverviewAccess.from_permissions(ROLES[BILLING]))["kpis"]["mrr"] is not None


def test_technical_error_log_and_uploads_are_redacted(db):
    from app.api.routes.admin import _masked_file_name, _redact_error_page
    from app.schemas.admin import SystemErrorLogPage

    page = SystemErrorLogPage.model_validate({"items": [{
        "id": str(uuid.uuid4()), "created_at": "2026-12-29T10:00:00Z", "source": "backend", "tenant_name": "Muster Organisation",
        "actor_email": "anna.beispiel@example.com", "error_type": "ValueError", "error_message": "x",
    }], "total": 1})
    item = _redact_error_page(page).items[0]
    assert item.tenant_name is None and item.actor_email == "a***@example.com"
    assert _masked_file_name("Anna Beispiel Lebenslauf.pdf") == "….pdf"
    assert "storage.reports.read" not in ROLES[TECHNICAL]


def test_backups_redacted_unless_operating_them():
    from app.api.routes.admin_backups import _support as redacted

    assert redacted(_admin(READONLY)) and redacted(_admin(BILLING))
    assert not redacted(_admin(TECHNICAL)) and not redacted(_admin(OWNER))


def test_creating_an_admin_needs_the_right_to_grant_the_role(db, monkeypatch):
    monkeypatch.setattr("app.services.admin_user_service.ensure_password_acceptable", lambda *args, **kwargs: None)
    technical = _db_admin(db, TECHNICAL)
    with pytest.raises(HTTPException) as caught:
        PlatformAdminService().create_admin(
            db, PlatformAdminCreate(email=f"rb1-x-{uuid.uuid4().hex[:6]}@example.com", display_name="X", password=secrets.token_urlsafe(18)),
            actor_email=technical.email, actor_admin_id=technical.admin_id,
        )
    assert caught.value.status_code == 403


@pytest.mark.serial
@pytest.mark.owner_setup(reason="legt Admin-Konten mit eigenen Verbindungen an (nicht unter hocx_app)")
def test_two_sessions_cannot_remove_both_owners():
    """Zwei Transaktionen nehmen je einem von zwei Ownern die Rolle: die zweite scheitert beim Commit."""
    from app.core.db import engine

    emails = [f"rb1-race-{key}-{uuid.uuid4().hex[:6]}@example.com" for key in ("a", "b", "c")]
    with engine.begin() as conn:
        ids = [conn.execute(text(
            "INSERT INTO platform_admin (email, password_hash, display_name, role) VALUES (:email, 'x', 'R', :role) RETURNING id"),
            {"email": email, "role": role}).scalar_one() for email, role in zip(emails, ("owner", "owner", "support"), strict=True)]
        # andere aktive Owner (Altbestand der Test-Datenbank) für die Dauer des Tests ruhen lassen
        others = conn.execute(text(
            "SELECT a.id FROM platform_admin a JOIN platform_admin_role_assignment r ON r.platform_admin_id = a.id AND r.role_code = 'owner' "
            "WHERE a.is_active AND NOT (a.id = ANY(:ids))"), {"ids": ids}).scalars().all()
        conn.execute(text("UPDATE platform_admin SET is_active = false WHERE id = ANY(:others)"), {"others": list(others)})
    first, second = engine.connect(), engine.connect()
    try:
        tx1, tx2 = first.begin(), second.begin()
        first.execute(text("UPDATE platform_admin SET role = 'support' WHERE id = :id"), {"id": ids[0]})
        second.execute(text("UPDATE platform_admin SET role = 'support' WHERE id = :id"), {"id": ids[1]})
        tx1.commit()
        with pytest.raises(DBAPIError):
            tx2.commit()
    finally:
        first.close()
        second.close()
        with engine.begin() as conn:
            conn.execute(text("UPDATE platform_admin SET is_active = true WHERE id = ANY(:others)"), {"others": list(others)})
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            conn.execute(text("DELETE FROM platform_admin WHERE id = ANY(:ids)"), {"ids": ids})


def test_audit_entries_name_the_admin_by_id(db):
    """Plan RBAC Phase 1, B-7 (1.20): Audit-Einträge angemeldeter Anfragen der Konsole tragen die ID der Admin-Person."""
    from app.services.audit_service import PLATFORM_ADMIN_ACTOR_KEY, AuditService

    admin = _db_admin(db, OWNER)
    db.info[PLATFORM_ADMIN_ACTOR_KEY] = {"public_id": str(admin.admin_public_id), "email": admin.email}
    try:
        AuditService().log(db, action="admin.test_b7", actor_email=admin.email, details={"x": 1}, commit=False)
        AuditService().log(db, action="admin.test_b7_other", actor_email="cli", commit=False)
    finally:
        db.info.pop(PLATFORM_ADMIN_ACTOR_KEY, None)
    rows = dict(db.execute(text("SELECT action, details_json FROM audit_log WHERE action LIKE 'admin.test_b7%'")).all())
    assert rows["admin.test_b7"] == {"x": 1, "actor_admin_id": str(admin.admin_public_id)}
    assert "actor_admin_id" not in rows["admin.test_b7_other"]
