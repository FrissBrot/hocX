"""Plattform-Admin ohne Passkey: befristete Ersteinrichtung und Notausgang (hocX 1.9.1, Security-Audit
B-02 Teil 2, B-07)."""
from __future__ import annotations

import secrets
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select, text

from app.core.config import settings
from app.models.entities import PlatformAdmin, UserMfaFactor
from app.schemas.admin import AdminLoginRequest, PlatformAdminCreate, PlatformAdminUpdate
from app.services import admin_mfa_service as mfa_module
from app.services import system_health_service
from app.services.admin_auth_service import AdminAuthService
from app.services.admin_user_service import PlatformAdminService
from tests.soft_passkey import SoftPasskey

RP_ID = "admin.hocx.example"
ORIGIN = f"https://{RP_ID}"
PASSWORD = "admin-password-lang"


@pytest.fixture(autouse=True)
def _admin_domain(monkeypatch):
    monkeypatch.setattr(mfa_module.settings, "traefik_admin_domain", RP_ID)


def _make_admin(db, email: str, *, setup_until: datetime | None = None, role: str = "owner") -> PlatformAdmin:
    from app.core.security import hash_password

    admin = PlatformAdmin(email=email, password_hash=hash_password(PASSWORD), display_name="Ops", role=role, passkey_setup_until=setup_until)
    db.add(admin)
    db.flush()
    return admin


def _login(db, email: str):
    return AdminAuthService().login(db, Response(), AdminLoginRequest(email=email, password=PASSWORD))


@contextmanager
def _same(db):
    yield db


def test_setup_within_deadline_works(db):
    admin = _make_admin(db, "frist-offen@example.com", setup_until=datetime.now(UTC) + timedelta(hours=1))
    pending = _login(db, admin.email)
    assert pending.mfa.status == "setup_required"
    start = AdminAuthService().start_login_passkey_setup(db, ticket=pending.mfa.ticket, request_host=None, request_origin=ORIGIN)
    session = AdminAuthService().complete_login_passkey_setup(
        db, Response(), flow_token=start.flow_token, label=None, credential=SoftPasskey().create(start.public_key, origin=ORIGIN)
    )
    assert session.authenticated is True


def test_login_after_deadline_is_rejected_with_clear_code(db):
    admin = _make_admin(db, "frist-abgelaufen@example.com", setup_until=datetime.now(UTC) - timedelta(minutes=1))
    with pytest.raises(HTTPException) as exc_info:
        _login(db, admin.email)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["code"] == "passkey_setup_expired"


def test_setup_is_rejected_when_deadline_passes_after_the_password(db):
    admin = _make_admin(db, "frist-knapp@example.com", setup_until=datetime.now(UTC) + timedelta(minutes=5))
    pending = _login(db, admin.email)
    admin.passkey_setup_until = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    with pytest.raises(HTTPException) as exc_info:
        AdminAuthService().start_login_passkey_setup(db, ticket=pending.mfa.ticket, request_host=None, request_origin=ORIGIN)
    assert exc_info.value.detail["code"] == "passkey_setup_expired"


def test_default_deadline_counts_from_creation(db):
    admin = _make_admin(db, "frist-standard@example.com")
    db.refresh(admin)
    expected = admin.created_at + timedelta(hours=settings.admin_passkey_setup_hours)
    assert mfa_module.passkey_setup_deadline(admin) == expected
    assert mfa_module.passkey_setup_open(admin, admin.created_at + timedelta(hours=settings.admin_passkey_setup_hours - 1))
    assert not mfa_module.passkey_setup_open(admin, admin.created_at + timedelta(hours=settings.admin_passkey_setup_hours + 1))


def test_admin_with_passkey_is_not_affected_by_the_deadline(db):
    admin = _make_admin(db, "frist-mit-passkey@example.com", setup_until=datetime.now(UTC) + timedelta(hours=1))
    passkey = SoftPasskey()
    pending = _login(db, admin.email)
    start = AdminAuthService().start_login_passkey_setup(db, ticket=pending.mfa.ticket, request_host=None, request_origin=ORIGIN)
    AdminAuthService().complete_login_passkey_setup(db, Response(), flow_token=start.flow_token, label=None, credential=passkey.create(start.public_key, origin=ORIGIN))
    admin.passkey_setup_until = datetime.now(UTC) - timedelta(days=30)
    db.flush()
    assert _login(db, admin.email).mfa.status == "verification_required"


def test_created_admin_gets_a_deadline(db):
    # Zufallspasswort, das die Regel sicher erfüllt: token_urlsafe traf gelegentlich Name, Folgen oder
    # häufige Wörter (password_weak, flaky in der CI)
    from app.core.password_policy import evaluate_password

    password = secrets.token_urlsafe(24)
    while not evaluate_password(password, personal=["Neu", "neu-frist@example.com"]).acceptable:
        password = secrets.token_urlsafe(24)
    created = PlatformAdminService().create_admin(db, PlatformAdminCreate(
        email="neu-frist@example.com", display_name="Neu", password=password, is_active=True, role="support",
    ))
    admin = db.scalars(select(PlatformAdmin).where(PlatformAdmin.public_id == created.id)).one()
    assert admin.passkey_setup_until is not None
    assert admin.passkey_setup_until - datetime.now(UTC) <= timedelta(hours=settings.admin_passkey_setup_hours)


def test_owner_reactivation_reopens_the_setup_window(db):
    owner = _make_admin(db, "owner-reakt@example.com", setup_until=None)
    target = _make_admin(db, "reaktiviert@example.com", setup_until=datetime.now(UTC) - timedelta(days=3), role="support")
    target.is_active = False
    db.flush()
    PlatformAdminService().update_admin(db, target.id, PlatformAdminUpdate(is_active=True), current_admin_id=owner.id)
    db.refresh(target)
    assert mfa_module.passkey_setup_open(target)


def test_cli_allow_passkey_setup(db, monkeypatch, capsys):
    from app import admin_cli

    admin = _make_admin(db, "cli-freigabe@example.com", setup_until=datetime.now(UTC) - timedelta(days=1))
    monkeypatch.setattr(admin_cli, "SessionLocal", lambda: _same(db))
    assert admin_cli.main(["allow-passkey-setup", "--email", admin.email]) == 0
    assert "freigegeben" in capsys.readouterr().out
    assert _login(db, admin.email).mfa.status == "setup_required"
    assert db.execute(
        text("SELECT 1 FROM audit_log WHERE action = 'admin.passkey_setup_allowed' AND actor_email = 'cli' AND entity_id = :id"), {"id": admin.id}
    ).first() is not None


def test_cli_reset_passkeys_sets_a_new_deadline(db, monkeypatch):
    from app import admin_cli

    admin = _make_admin(db, "cli-reset-frist@example.com", setup_until=datetime.now(UTC) - timedelta(days=1))
    monkeypatch.setattr(admin_cli, "SessionLocal", lambda: _same(db))
    monkeypatch.setattr(admin_cli, "clear_admin_lockouts", lambda _admin: 0)
    assert admin_cli.main(["reset-passkeys", "--email", admin.email]) == 0
    db.refresh(admin)
    assert mfa_module.passkey_setup_open(admin)


def test_cli_set_role_and_activation_keep_one_active_owner(db, monkeypatch):
    from app import admin_cli

    db.execute(text("UPDATE platform_admin SET is_active = false"))
    owner = _make_admin(db, "letzter-owner@example.com")
    monkeypatch.setattr(admin_cli, "SessionLocal", lambda: _same(db))
    assert admin_cli.main(["set-role", "--email", owner.email, "--role", "support"]) == 1
    assert admin_cli.main(["deactivate", "--email", owner.email]) == 1
    helper = _make_admin(db, "zweiter@example.com", role="support")
    assert admin_cli.main(["set-role", "--email", helper.email, "--role", "owner"]) == 0
    assert admin_cli.main(["set-role", "--email", owner.email, "--role", "support"]) == 0
    assert admin_cli.main(["deactivate", "--email", owner.email]) == 0
    db.refresh(owner)
    assert owner.is_active is False and owner.session_revoke_at is not None
    assert admin_cli.main(["activate", "--email", owner.email]) == 0
    db.refresh(owner)
    assert owner.is_active is True and mfa_module.passkey_setup_open(owner)
    assert db.execute(text("SELECT count(*) FROM audit_log WHERE actor_email = 'cli' AND action IN ('admin.role_changed', 'admin.activated', 'admin.deactivated')")).scalar() >= 4


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert append-only-Protokolle (audit_log, erasure_journal)")
def test_concurrent_demotions_leave_one_owner():
    """Zwei Owner stufen sich gleichzeitig gegenseitig herunter: genau eine Änderung gelingt (B-07)."""
    from app.core.db import SessionLocal
    from app.core.security import hash_password

    with SessionLocal() as session:
        # Vorhandene aktive Owner (Bootstrap-Konto) für die Dauer des Tests ausblenden, danach zurück
        others = list(session.scalars(text("SELECT id FROM platform_admin WHERE is_active AND role = 'owner'")))
        session.execute(text("UPDATE platform_admin SET role = 'support' WHERE id = ANY(:ids)"), {"ids": others})
        first = PlatformAdmin(email="race-a@example.com", password_hash=hash_password(PASSWORD), display_name="A", role="owner")
        second = PlatformAdmin(email="race-b@example.com", password_hash=hash_password(PASSWORD), display_name="B", role="owner")
        session.add_all([first, second])
        session.commit()
        ids = (first.id, second.id)
    results: list[str] = []
    barrier = threading.Barrier(2)

    def demote(target: int, actor: int) -> None:
        with SessionLocal() as session:
            barrier.wait()
            try:
                PlatformAdminService().update_admin(session, target, PlatformAdminUpdate(role="support"), current_admin_id=actor)
                results.append("ok")
            except HTTPException:
                session.rollback()
                results.append("rejected")

    try:
        threads = [threading.Thread(target=demote, args=(ids[0], ids[1])), threading.Thread(target=demote, args=(ids[1], ids[0]))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert sorted(results) == ["ok", "rejected"]
    finally:
        with SessionLocal() as session:
            session.execute(text("DELETE FROM audit_log WHERE entity_type = 'platform_admin' AND entity_id = ANY(:ids)"), {"ids": list(ids)})
            session.execute(text("DELETE FROM platform_admin WHERE id = ANY(:ids)"), {"ids": list(ids)})
            session.execute(text("UPDATE platform_admin SET role = 'owner' WHERE id = ANY(:ids)"), {"ids": others})
            session.commit()


def test_system_check_counts_expired_setups(db):
    _make_admin(db, "check-abgelaufen@example.com", setup_until=datetime.now(UTC) - timedelta(hours=1))
    check = system_health_service._check_admin_without_passkey(db, datetime.now(UTC))
    assert check.status == "warning" and check.params["expired"] >= 1


def test_step_up_flow_has_its_own_short_ttl(db):
    """B-06: Bestätigungsvorgänge gelten 2 Minuten, Login/Einrichtung weiterhin 10 Minuten."""
    from app.core.redis_client import get_redis_sync

    admin = _make_admin(db, "stepup-ttl@example.com", setup_until=datetime.now(UTC) + timedelta(hours=1))
    pending = _login(db, admin.email)
    service = AdminAuthService()
    start = service.start_login_passkey_setup(db, ticket=pending.mfa.ticket, request_host=None, request_origin=ORIGIN)
    service.complete_login_passkey_setup(db, Response(), flow_token=start.flow_token, label=None, credential=SoftPasskey().create(start.public_key, origin=ORIGIN))
    redis = get_redis_sync()
    login_ticket = _login(db, admin.email).mfa.ticket
    assert 500 < redis.ttl(f"admin-mfa:flow:{login_ticket}") <= mfa_module.FLOW_TTL_SECONDS
    step = mfa_module.AdminMfaService().start_step_up(
        db, admin_id=admin.id, purpose="admin-manage", binding="POST /api/admin/x 0", request_host=None, request_origin=ORIGIN,
    )
    assert 0 < redis.ttl(f"admin-mfa:flow:{step.flow_token}") <= mfa_module.STEP_UP_FLOW_TTL_SECONDS == 120
