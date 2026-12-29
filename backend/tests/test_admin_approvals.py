"""Vier-Augen-Prinzip der Plattform-Admins (hocX 1.20, RBAC Phase 1 Paket RB3, Register TM-05).

Prüft: welche Aktionen eine zweite Bestätigung brauchen (Inventar, Entscheid R3), Antrag -> Freigabe
durch einen anderen Owner bzw. die Server-Konsole (R4) -> Ausführung durch die antragstellende Person
genau einmal binnen 60 Minuten (R5), Ablauf nach 24 h, keine Selbstfreigabe (auch in der Datenbank),
Bindung an genau diese Anfrage und die Einbindung in die Passkey-Bestätigung.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core import platform_authz
from app.core.admin_security import CurrentAdmin, get_current_admin, require_platform_route_permission
from app.core.admin_step_up import PURPOSES, StepUpProof, require_step_up
from app.core.db import get_db
from app.core.platform_admin_catalog import FOUR_EYES, FOUR_EYES_CONDITIONAL, FOUR_EYES_GROUPS, OWNER, READONLY, ROLES, ROUTES
from app.models import PlatformAdmin, PlatformAdminApproval
from app.services import admin_approval_service as service

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(service, "_alert", lambda *args, **kwargs: None)


def _owner(db, role: str = OWNER) -> CurrentAdmin:
    admin = PlatformAdmin(email=f"va-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name="VA", role="support")
    db.add(admin)
    db.flush()
    platform_authz.set_admin_role(db, admin.id, role, actor_email="test", actor_admin_id=None)
    db.flush()
    return CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name="VA", role=role,
                        roles=(role,), permissions=ROLES[role])


def _request(db, admin: CurrentAdmin, *, binding: str | None = None, route: str = "POST /api/admin/restores", body: bytes = b"{}"):
    binding = binding or f"{route} {uuid.uuid4().hex}"
    with pytest.raises(HTTPException) as caught:
        service.enforce(db, admin_id=admin.admin_id, route_key=route, binding=binding, body=body)
    assert caught.value.status_code == 409 and caught.value.detail["code"] == "admin_approval_required"
    return binding, caught.value.detail["approval"]


# ── Inventar ────────────────────────────────────────────────────────────────────────────


def _step_up_routes() -> dict[str, set[str]]:
    from tests.test_platform_admin_action_inventory import _admin_routes, _step_up_purposes

    return {key: _step_up_purposes(calls) for key, calls in _admin_routes().items()}


def test_every_four_eyes_route_has_a_passkey_confirmation():
    """Vier-Augen läuft in der Passkey-Bestätigung (StepUpProof.verify): ohne sie keine zweite Bestätigung."""
    routes = _step_up_routes()
    for key in FOUR_EYES:
        assert key in ROUTES, key
        assert routes[key], f"{key}: Vier-Augen ohne Passkey-Bestätigung"


def test_the_eight_groups_of_decision_r3():
    assert set(FOUR_EYES.values()) == set(FOUR_EYES_GROUPS) and len(FOUR_EYES_GROUPS) == 8
    source = (BACKEND / "alembic/versions/3070_platform_admin_approval.py").read_text(encoding="utf-8")
    groups = set(re.findall(r'"(\w+)"', source.split("GROUPS = (", 1)[1].split(")", 1)[0]))
    assert groups == set(FOUR_EYES_GROUPS)
    # Vier-Augen-Aktionen haben nur Owner (sonst bräuchte es eine Freigabe über Rollengrenzen)
    for key in FOUR_EYES:
        permission = ROUTES[key][0]
        assert all(permission not in ROLES[role] for role in ROLES if role != OWNER), key
    assert "platform.approvals.decide" in ROLES[OWNER] and all("platform.approvals.decide" not in ROLES[r] for r in ROLES if r != OWNER)


def test_conditional_admin_changes():
    key = "PATCH /api/admin/admins/{admin_id}"
    assert key in FOUR_EYES_CONDITIONAL
    assert service.group_for(key, json.dumps({"password": "x" * 16}).encode()) == "admin_rights"
    assert service.group_for(key, json.dumps({"role": "owner"}).encode()) == "admin_rights"
    assert service.group_for(key, json.dumps({"role": "readonly"}).encode()) is None
    assert service.group_for(key, json.dumps({"is_active": False}).encode()) is None
    assert service.group_for(key, b"not json") == "admin_rights"
    assert service.group_for("POST /api/admin/admins", b"{}") == "admin_rights"
    assert service.group_for("GET /api/admin/tenants", b"") is None


def test_step_up_proof_runs_four_eyes_after_the_passkey(monkeypatch):
    calls = []
    monkeypatch.setattr("app.services.admin_mfa_service.AdminMfaService.verify_step_up", lambda self, db, **kwargs: calls.append("passkey"))
    monkeypatch.setattr(service, "enforce", lambda db, **kwargs: calls.append(("four-eyes", kwargs["route_key"])))
    StepUpProof("backup-restore", "t", {}, "POST /api/admin/restores h", route_key="POST /api/admin/restores", body=b"{}").verify(None, 1)
    assert calls == ["passkey", ("four-eyes", "POST /api/admin/restores")]


# ── Ablauf ──────────────────────────────────────────────────────────────────────────────


def test_request_approve_execute_once(db):
    requester, approver = _owner(db), _owner(db)
    binding, approval = _request(db, requester)
    assert approval["status"] == "pending" and approval["second_owner"] is True and re.fullmatch(r"[A-Z2-9]{8}", approval["code"])
    # dieselbe Anfrage erneut: derselbe offene Antrag, kein zweiter
    _, again = _request(db, requester, binding=binding)
    assert again["id"] == approval["id"]
    row = service.decide_in_panel(db, uuid.UUID(approval["id"]), admin_id=approver.admin_id, approve=True)
    assert row.status == "approved" and row.approved_until - row.decided_at == timedelta(minutes=60)
    # andere Anfrage (anderer Body) nutzt die Freigabe nicht
    _request(db, requester, binding=binding + "-anders")
    # eine andere Person auch nicht
    _request(db, approver, binding=binding)
    service.enforce(db, admin_id=requester.admin_id, route_key="POST /api/admin/restores", binding=binding, body=b"{}")
    assert db.get(PlatformAdminApproval, row.id).status == "executed"
    # eine Freigabe = ein Versuch
    _, fresh = _request(db, requester, binding=binding)
    assert fresh["id"] != approval["id"]
    actions = set(db.execute(text("SELECT action FROM audit_log WHERE entity_type = 'platform_admin_approval' AND entity_id = :id"),
                             {"id": row.id}).scalars())
    assert {"admin.approval_requested", "admin.approval_approved", "admin.approval_executed"} <= actions


def test_no_self_approval_in_service_and_database(db):
    requester = _owner(db)
    _, approval = _request(db, requester)
    with pytest.raises(service.ApprovalError) as caught:
        service.decide_in_panel(db, uuid.UUID(approval["id"]), admin_id=requester.admin_id, approve=True)
    assert caught.value.code == "self"


def test_database_rejects_self_approval(db):
    requester = _owner(db)
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(PlatformAdminApproval(
            code=service.new_code(), group_code="backup_restore", route_key="POST /api/admin/restores", binding="POST /api/admin/restores s",
            requested_by_admin_id=requester.admin_id, expires_at=datetime.now(UTC) + timedelta(hours=1), status="approved",
            decided_by_admin_id=requester.admin_id, decided_via="panel", decided_at=datetime.now(UTC),
            approved_until=datetime.now(UTC) + timedelta(hours=1),
        ))
        db.flush()


def test_single_owner_uses_the_server_console(db, monkeypatch):
    requester = _owner(db)
    db.execute(text("UPDATE platform_admin SET is_active = false WHERE id <> :id"), {"id": requester.admin_id})
    binding, approval = _request(db, requester)
    assert approval["second_owner"] is False
    row = service.decide_on_console(db, approval["code"].lower(), approve=True, note="telefonisch")
    assert row.decided_via == "cli" and row.decided_by_admin_id is None
    service.enforce(db, admin_id=requester.admin_id, route_key="POST /api/admin/restores", binding=binding, body=b"{}")


def test_cli_command_lists_and_approves(db, monkeypatch, capsys):
    from contextlib import contextmanager

    from app import admin_cli

    def same():
        yield db

    monkeypatch.setattr(admin_cli, "SessionLocal", contextmanager(same))
    requester = _owner(db)
    _, approval = _request(db, requester)
    assert admin_cli.main(["approve"]) == 0
    assert approval["code"] in capsys.readouterr().out
    assert admin_cli.main(["approve", approval["code"], "--reject"]) == 0
    assert db.scalar(select(PlatformAdminApproval.status).where(PlatformAdminApproval.code == approval["code"])) == "rejected"
    assert admin_cli.main(["approve", approval["code"]]) == 1


def test_rejected_and_expired_requests(db):
    requester, approver = _owner(db), _owner(db)
    binding, approval = _request(db, requester)
    service.decide_in_panel(db, uuid.UUID(approval["id"]), admin_id=approver.admin_id, approve=False, note="nein")
    _, second = _request(db, requester, binding=binding)
    assert second["id"] != approval["id"]
    row = db.scalar(select(PlatformAdminApproval).where(PlatformAdminApproval.public_id == uuid.UUID(second["id"])))
    assert service.expire_due(db, now=row.expires_at + timedelta(seconds=1)) >= 1
    assert db.get(PlatformAdminApproval, row.id).status == "expired"
    with pytest.raises(service.ApprovalError):
        service.decide_in_panel(db, row.public_id, admin_id=approver.admin_id, approve=True)
    # Freigabe, deren Ausführungsfenster vorbei ist, gilt nicht mehr
    binding, third = _request(db, requester)
    approved = service.decide_in_panel(db, uuid.UUID(third["id"]), admin_id=approver.admin_id, approve=True)
    db.execute(text("UPDATE platform_admin_approval SET approved_until = now() - interval '1 minute' WHERE id = :id"), {"id": approved.id})
    _request(db, requester, binding=binding)
    assert db.get(PlatformAdminApproval, approved.id, populate_existing=True).status == "expired"


def test_requester_can_cancel_only_own(db):
    requester, other = _owner(db), _owner(db)
    _, approval = _request(db, requester)
    with pytest.raises(service.ApprovalError):
        service.cancel(db, uuid.UUID(approval["id"]), admin_id=other.admin_id)
    assert service.cancel(db, uuid.UUID(approval["id"]), admin_id=requester.admin_id).status == "cancelled"


def test_open_requests_are_limited(db, monkeypatch):
    monkeypatch.setattr(service, "MAX_OPEN_PER_ADMIN", 2)
    requester = _owner(db)
    _request(db, requester)
    _request(db, requester)
    with pytest.raises(HTTPException) as caught:
        service.enforce(db, admin_id=requester.admin_id, route_key="POST /api/admin/restores", binding="POST /api/admin/restores z", body=b"{}")
    assert caught.value.status_code == 429


# ── Routen ──────────────────────────────────────────────────────────────────────────────


def _client(db, actor: CurrentAdmin) -> TestClient:
    from app.api.routes import admin_approvals

    app = FastAPI()
    app.include_router(admin_approvals.router, prefix="/api/admin", dependencies=[Depends(require_platform_route_permission)])
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    for purpose in PURPOSES:
        app.dependency_overrides[require_step_up(purpose)] = lambda: actor
    return TestClient(app)


def test_routes_list_approve_and_permissions(db):
    requester, approver, reader = _owner(db), _owner(db), _owner(db, READONLY)
    _, approval = _request(db, requester)
    listed = _client(db, approver).get("/api/admin/approvals").json()
    item = next(row for row in listed if row["id"] == approval["id"])
    assert item["own"] is False and item["method"] == "POST" and item["path"] == "/api/admin/restores"
    assert _client(db, requester).post(f"/api/admin/approvals/{approval['id']}/approve", json={}).status_code == 403
    response = _client(db, approver).post(f"/api/admin/approvals/{approval['id']}/approve", json={"note": "ok"})
    assert response.status_code == 200 and response.json()["status"] == "approved", response.text
    assert _client(db, approver).post(f"/api/admin/approvals/{approval['id']}/reject", json={}).status_code == 409
    assert _client(db, reader).get("/api/admin/approvals").status_code == 403
    assert _client(db, approver).post(f"/api/admin/approvals/{uuid.uuid4()}/approve", json={}).status_code == 404


def test_nav_counts_show_open_requests_to_owners(db):
    from app.services import admin_overview_service as overview

    _request(db, _owner(db))
    owner = overview.nav_counts(db, access=overview.OverviewAccess.from_permissions(ROLES[OWNER]))
    reader = overview.nav_counts(db, access=overview.OverviewAccess.from_permissions(ROLES[READONLY]))
    assert owner["approvals_open"] >= 1 and reader["approvals_open"] is None


def test_expiry_job_is_registered():
    from app.core.job_registry import JOB_DEFINITIONS
    from app.core.lock_ids import BACKGROUND_LOCK_IDS

    assert "admin_approval_expiry" in {job.name for job in JOB_DEFINITIONS}
    assert "admin_approval_expiry" in BACKGROUND_LOCK_IDS
    assert service.REQUEST_TTL == timedelta(hours=24) and service.EXECUTE_WINDOW == timedelta(minutes=60)


def test_cli_creates_an_admin_without_panel_approval(db, monkeypatch):
    import io
    import secrets as _secrets
    from contextlib import contextmanager

    from app import admin_cli

    def same():
        yield db

    monkeypatch.setattr(admin_cli, "SessionLocal", contextmanager(same))
    monkeypatch.setattr("app.services.admin_user_service.ensure_password_acceptable", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_cli, "_alert", lambda *args, **kwargs: None)
    email = f"va-cli-{uuid.uuid4().hex[:6]}@example.com"
    monkeypatch.setattr("sys.stdin", io.StringIO(_secrets.token_urlsafe(18)))
    assert admin_cli.main(["create-admin", "--email", email, "--display-name", "Zweite", "--role", "owner"]) == 0
    created = db.scalar(select(PlatformAdmin).where(PlatformAdmin.email == email))
    assert platform_authz.load_roles(db, created.id) == (OWNER,)
    monkeypatch.setattr("sys.stdin", io.StringIO("x"))
    assert admin_cli.main(["create-admin", "--email", email, "--display-name", "Zweite", "--role", "owner"]) == 0  # schon da


# ── Security-Review RB3 ─────────────────────────────────────────────────────────────────


def test_summary_shows_what_is_approved_without_secrets(db):
    from tests.factories import make_tenant

    tenant = make_tenant(db, "Muster Organisation VA")
    binding = f"POST /api/admin/tenants/{tenant.public_id}/export {uuid.uuid4().hex}"
    export_password = uuid.uuid4().hex
    body = json.dumps({"scope": "full", "password": export_password, "include_credentials": True, "note": "x" * 500}).encode()
    summary = service.summarize(db, binding=binding, body=body)
    assert summary["tenant"] == "Muster Organisation VA"
    assert summary["fields"]["password"] == "•••" and export_password not in json.dumps(summary)
    assert summary["fields"]["scope"] == "full" and len(summary["fields"]["note"]) == service.SUMMARY_MAX_TEXT
    requester = _owner(db)
    _, approval = _request(db, requester, route="POST /api/admin/tenants/{tenant_id}/export", binding=binding, body=body)
    stored = db.scalar(select(PlatformAdminApproval.summary).where(PlatformAdminApproval.code == approval["code"]))
    assert stored["fields"]["password"] == "•••"


def test_reactivating_an_owner_needs_four_eyes(db):
    key = "PATCH /api/admin/admins/{admin_id}"
    owner, reader = _owner(db), _owner(db, READONLY)
    db.execute(text("UPDATE platform_admin SET is_active = false WHERE id = ANY(:ids)"), {"ids": [owner.admin_id, reader.admin_id]})
    body = json.dumps({"is_active": True}).encode()
    assert service.group_for(key, body, db=db, binding=f"PATCH /api/admin/admins/{owner.admin_public_id} h") == "admin_rights"
    assert service.group_for(key, body, db=db, binding=f"PATCH /api/admin/admins/{reader.admin_public_id} h") is None


@pytest.mark.parametrize("role", ["OWNER", " owner", ["owner"], "superuser"])
def test_role_values_outside_the_codes_are_rejected(role):
    from pydantic import ValidationError

    from app.schemas.admin import PlatformAdminUpdate

    with pytest.raises(ValidationError):
        PlatformAdminUpdate.model_validate({"role": role})


def test_demoting_an_owner_ends_their_requests(db, monkeypatch):
    from app.schemas.admin import PlatformAdminUpdate
    from app.services.admin_user_service import PlatformAdminService

    actor, requester = _owner(db), _owner(db)
    _, approval = _request(db, requester)
    PlatformAdminService().update_admin(db, requester.admin_id, PlatformAdminUpdate(role="readonly"), current_admin_id=actor.admin_id)
    assert db.scalar(select(PlatformAdminApproval.status).where(PlatformAdminApproval.code == approval["code"])) == "expired"


def test_approve_route_needs_a_passkey_in_the_real_app(monkeypatch):
    from app.core import admin_security
    from app.main import app

    monkeypatch.setattr(admin_security, "_audit_denied", lambda *args, **kwargs: None)
    owner = CurrentAdmin(admin_id=0, admin_public_id=uuid.uuid4(), email="o@example.com", display_name="O", role=OWNER)
    app.dependency_overrides[get_current_admin] = lambda: owner
    try:
        response = TestClient(app).post(f"/api/admin/approvals/{uuid.uuid4()}/approve", json={})
        assert response.status_code == 403 and response.json()["detail"]["code"] == "admin_step_up_required"
    finally:
        app.dependency_overrides.pop(get_current_admin, None)


def test_terminal_output_is_neutralised_and_new_exfiltration_routes_are_listed():
    assert service.safe_text("a\x1b[2Kb‮c") == "a?[2Kb?c"
    assert FOUR_EYES["POST /api/admin/storage/migrations"] == "storage_destructive"
    assert FOUR_EYES["POST /api/admin/tenants/{tenant_id}/finance-archive"] == "tenant_export"
