"""Migration 0290 und Anlage neuer Faktoren: keine gespeicherte deutsche Standardbezeichnung mehr.
Nur Bezeichnungen, die exakt der alten Standardbezeichnung entsprechen, werden geleert."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app.core.security import build_current_user
from app.core.totp import current_totp_code
from app.models import PlatformAdmin, UserMfaFactor
from app.services.mfa_service import MfaService
from tests.factories import make_app_user, make_tenant

BACKEND_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def migration(db, monkeypatch):
    spec = importlib.util.spec_from_file_location("migration_0290", BACKEND_ROOT / "alembic/versions/0290_mfa_factor_label_optional.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.op, "execute", lambda sql: db.execute(text(sql)), raising=False)
    return module


def _factor(db, label, *, user=None, admin=None, factor_type="totp", n=0):
    factor = UserMfaFactor(
        user_id=user.id if user else None, platform_admin_id=admin.id if admin else None, factor_type=factor_type, label=label,
        secret_encrypted="x" if factor_type == "totp" else None,
        webauthn_credential_id=f"cred-0290-{n}" if factor_type == "webauthn" else None,
    )
    db.add(factor)
    db.flush()
    return factor


@pytest.mark.owner_setup(reason="Migrationstest: Down-/Upgrade und DDL brauchen die Eigentümerrolle")
def test_migration_clears_only_exact_default_labels(db, migration):
    tenant = make_tenant(db)
    user = make_app_user(db, email="label-0290@example.com", tenant_id=tenant.id)
    other = make_app_user(db, email="other-0290@example.com", tenant_id=tenant.id)
    admin = PlatformAdmin(email="admin-0290@example.com", password_hash="x", display_name="Ops")
    db.add(admin)
    db.flush()
    default_totp = _factor(db, "Authenticator App für label-0290@example.com", user=user)
    default_passkey = _factor(db, "Passkey für label-0290@example.com", user=user, factor_type="webauthn", n=1)
    own = _factor(db, "Handy von Anna", user=user, n=2)
    # Standard eines anderen Kontos bzw. falscher Typ: nicht als Standard dieses Faktors erkennbar
    foreign = _factor(db, "Authenticator App für label-0290@example.com", user=other, n=3)
    wrong_type = _factor(db, "Passkey für label-0290@example.com", user=user, factor_type="totp", n=4)
    admin_default = _factor(db, "Passkey für admin-0290@example.com", admin=admin, factor_type="webauthn", n=5)
    admin_own = _factor(db, "YubiKey", admin=admin, factor_type="webauthn", n=6)

    migration.upgrade()
    db.expire_all()

    assert default_totp.label is None and default_passkey.label is None and admin_default.label is None
    assert own.label == "Handy von Anna" and admin_own.label == "YubiKey"
    assert foreign.label == "Authenticator App für label-0290@example.com"
    assert wrong_type.label == "Passkey für label-0290@example.com"


def test_new_factor_without_name_stores_no_label(db):
    tenant = make_tenant(db)
    tenant.require_mfa = True  # Admins richten seit 1.15 nur Passkeys ein
    user = make_app_user(db, email="label-new-0290@example.com", tenant_id=tenant.id, role_code="writer")
    service = MfaService()
    pending = service.prepare_login(db, user=user, current_user=build_current_user(db, user), request_host="app.example.com")
    enrollment = service.start_login_totp_enrollment(db, pending.ticket)
    service.complete_login_totp_enrollment(db, flow_token=enrollment.flow_token, code=current_totp_code(enrollment.secret), label="   ")
    factor = service._list_factors(db, user.id)[0]
    assert factor.label is None
    assert service._factor_read(factor).label is None


def test_custom_label_is_kept_and_trimmed():
    assert MfaService._custom_label("  Handy  ") == "Handy"
    assert MfaService._custom_label("") is None and MfaService._custom_label(None) is None
    assert len(MfaService._custom_label("x" * 500)) == 200
