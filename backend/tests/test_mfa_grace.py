"""MFA je Rolle und 3-Tage-Frist für bestehende Konten (Migration 0192, Entscheid 18.11.2026).

- Neue Konten (noch nie angemeldet): keine Frist, MFA beim ersten Login.
- Bestehende Konten: Frist ab dem ersten Erkennen, fest gespeichert, danach Pflicht.
- Pflicht wegen Administrationsrechten: nie Frist.
- tenant_role.require_mfa macht MFA für alle mit dieser Rolle zur Pflicht.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.mfa_policy import MFA_GRACE, account_requires_mfa, mfa_grace_until
from app.models import TenantRole, UserRole
from tests.factories import make_participant, make_tenant

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
READER = frozenset({"meetings.read", "todos.complete_own"})


def _club(db, *, require_mfa: bool = True):
    tenant = make_tenant(db, "MFA Frist")
    tenant.require_mfa = require_mfa
    db.flush()
    return tenant


def test_new_account_gets_no_grace(db):
    tenant = _club(db)
    person = make_participant(db, tenant.id, "Neu")
    assert person.first_login_at is None
    assert mfa_grace_until(db, person.id, permissions=READER, tenant_id=tenant.id, now=NOW) is None


def test_existing_account_gets_three_days_once(db):
    tenant = _club(db)
    person = make_participant(db, tenant.id, "Bestehend")
    person.first_login_at = NOW - timedelta(days=100)
    db.flush()
    deadline = mfa_grace_until(db, person.id, permissions=READER, tenant_id=tenant.id, now=NOW)
    assert deadline == NOW + MFA_GRACE
    # Spätere Prüfungen verlängern nicht
    assert mfa_grace_until(db, person.id, permissions=READER, tenant_id=tenant.id, now=NOW + timedelta(days=1)) == deadline
    # Nach Ablauf: keine Frist mehr -> Pflicht greift
    assert mfa_grace_until(db, person.id, permissions=READER, tenant_id=tenant.id, now=NOW + timedelta(days=4)) is None


def test_admin_rights_never_get_grace(db):
    tenant = _club(db)
    person = make_participant(db, tenant.id, "Admin")
    person.first_login_at = NOW - timedelta(days=100)
    db.flush()
    admin_rights = READER | {"settings.manage"}
    assert mfa_grace_until(db, person.id, permissions=admin_rights, tenant_id=tenant.id, now=NOW) is None


def test_no_requirement_no_grace(db):
    tenant = _club(db, require_mfa=False)
    person = make_participant(db, tenant.id, "Frei")
    person.first_login_at = NOW - timedelta(days=100)
    db.flush()
    assert mfa_grace_until(db, person.id, permissions=READER, tenant_id=tenant.id, now=NOW) is None
    assert person.mfa_grace_until is None


def test_role_flag_requires_mfa(db):
    tenant = _club(db, require_mfa=False)
    person = make_participant(db, tenant.id, "Rolle")
    reader_role = db.scalar(select(TenantRole).where(TenantRole.tenant_id == tenant.id, TenantRole.system_key == "reader"))
    if not db.scalar(select(UserRole).where(UserRole.user_id == person.id, UserRole.role_id == reader_role.id)):
        db.add(UserRole(tenant_id=tenant.id, user_id=person.id, role_id=reader_role.id))
    db.flush()
    assert not account_requires_mfa(db, person.id, permissions=READER, tenant_id=tenant.id)
    reader_role.require_mfa = True
    db.flush()
    assert account_requires_mfa(db, person.id, permissions=READER, tenant_id=tenant.id)


def test_new_requirement_after_removed_factor_gets_a_new_grace(db):
    """Vorstand (Rolle mit MFA) richtet TOTP fristgerecht ein, tritt aus dem Vorstand aus und
    entfernt den Faktor; Monate später wieder Pflicht -> wieder 3 Tage Frist (neu Pflicht),
    nicht sofortige Sperre wegen der alten, längst abgelaufenen Frist."""
    from app.core.security import build_current_user
    from app.core.secret_crypto import encrypt_secret
    from app.core.totp import generate_totp_secret
    from app.models import UserMfaFactor
    from app.services.mfa_service import MfaService
    from tests.factories import make_app_user

    tenant = _club(db)
    person = make_app_user(db, email="vorstand-frist@example.com", tenant_id=tenant.id, role_code="reader")
    person.first_login_at = datetime.now(UTC) - timedelta(days=400)
    db.flush()
    # Erste Pflicht vor einem Jahr: Frist damals gestartet und längst abgelaufen
    assert mfa_grace_until(db, person.id, tenant_id=tenant.id, now=datetime.now(UTC) - timedelta(days=365)) is not None
    factor = UserMfaFactor(user_id=person.id, factor_type="totp", label="App", secret_encrypted=encrypt_secret(generate_totp_secret()))
    db.add(factor)
    tenant.require_mfa = False
    db.flush()
    MfaService().delete_self_factor(db, build_current_user(db, person, mfa_verified=True), factor.id)

    tenant.require_mfa = True
    db.flush()
    assert mfa_grace_until(db, person.id, tenant_id=tenant.id) is not None


# ── Pflicht entfällt und kommt wieder (Nachtlauf 2026-12-03) ────────────────────────────────────
# Die Frist ist «einmal, fest gespeichert». Entfiel die Pflicht zwischendurch ganz (Organisation
# schaltet MFA ab, Rolle verlangt es nicht mehr, Rolle entzogen), blieb die alte Frist stehen: beim
# nächsten Einschalten galt sie als längst abgelaufen und das Konto wurde sofort gesperrt statt
# wieder 3 Tage Zeit zu bekommen (Entscheid 18.11.2026: «neu Pflicht» = 3 Tage).


def _existing_member(db, tenant, email: str):
    from tests.factories import make_app_user

    person = make_app_user(db, email=email, tenant_id=tenant.id, role_code="reader")
    person.first_login_at = datetime.now(UTC) - timedelta(days=400)
    db.flush()
    return person


def _admin_actor(db, tenant, email: str):
    from app.core.security import build_current_user
    from tests.factories import make_app_user

    admin = make_app_user(db, email=email, tenant_id=tenant.id, role_code="admin")
    db.flush()
    return build_current_user(db, admin, mfa_verified=True)


def _expire_grace(db, person, tenant):
    """Erste Pflicht vor einem Jahr erkannt: Frist damals gestartet, heute längst abgelaufen."""
    assert mfa_grace_until(db, person.id, tenant_id=tenant.id, now=datetime.now(UTC) - timedelta(days=365)) is not None
    assert mfa_grace_until(db, person.id, tenant_id=tenant.id) is None


def test_tenant_policy_switched_off_and_on_again_gives_a_new_grace(db):
    from app.services.mfa_service import MfaService

    tenant = _club(db)
    person = _existing_member(db, tenant, "frist-aus-ein@example.com")
    actor = _admin_actor(db, tenant, "frist-aus-ein-admin@example.com")
    _expire_grace(db, person, tenant)

    MfaService().set_tenant_policy(db, actor, require_mfa=False)
    tenant.require_mfa = True
    db.flush()

    assert mfa_grace_until(db, person.id, tenant_id=tenant.id) is not None


def test_tenant_policy_off_keeps_the_grace_of_accounts_still_required_by_a_role(db):
    """Verlangt weiterhin eine Rolle MFA, war die Pflicht nie weg: keine neue Frist durch das
    Aus- und Einschalten der Organisations-Pflicht."""
    from app.services.mfa_service import MfaService

    tenant = _club(db)
    person = _existing_member(db, tenant, "frist-rolle-bleibt@example.com")
    actor = _admin_actor(db, tenant, "frist-rolle-bleibt-admin@example.com")
    reader_role = db.scalar(select(TenantRole).where(TenantRole.tenant_id == tenant.id, TenantRole.system_key == "reader"))
    reader_role.max_classification = 2  # «vertraulich» = MFA mit Frist (require_mfa ist seit 1.15 Passkey ohne Frist)
    db.flush()
    _expire_grace(db, person, tenant)

    MfaService().set_tenant_policy(db, actor, require_mfa=False)
    tenant.require_mfa = True
    db.flush()

    assert mfa_grace_until(db, person.id, tenant_id=tenant.id) is None


def test_role_flag_switched_off_and_on_again_gives_a_new_grace(db):
    from app.schemas.role import RoleUpdate
    from app.services import role_service

    tenant = _club(db, require_mfa=False)
    person = _existing_member(db, tenant, "frist-rollenflag@example.com")
    actor = _admin_actor(db, tenant, "frist-rollenflag-admin@example.com")
    reader_role = db.scalar(select(TenantRole).where(TenantRole.tenant_id == tenant.id, TenantRole.system_key == "reader"))
    reader_role.max_classification = 2  # «vertraulich» = MFA mit Frist (require_mfa ist seit 1.15 Passkey ohne Frist)
    db.flush()
    _expire_grace(db, person, tenant)

    role_service.update_role(db, actor, reader_role, RoleUpdate(max_classification=1))
    db.flush()
    reader_role.max_classification = 2  # «vertraulich» = MFA mit Frist (require_mfa ist seit 1.15 Passkey ohne Frist)
    db.flush()

    assert mfa_grace_until(db, person.id, tenant_id=tenant.id) is not None


def test_role_removed_and_assigned_again_gives_a_new_grace(db):
    from app.services import role_service

    tenant = _club(db, require_mfa=False)
    person = _existing_member(db, tenant, "frist-rollenwechsel@example.com")
    actor = _admin_actor(db, tenant, "frist-rollenwechsel-admin@example.com")
    board = TenantRole(tenant_id=tenant.id, name="Vorstand", max_classification=2)
    db.add(board)
    db.flush()
    reader_role = db.scalar(select(TenantRole).where(TenantRole.tenant_id == tenant.id, TenantRole.system_key == "reader"))
    assert role_service.set_user_roles(db, actor, person, [reader_role, board])
    db.flush()
    _expire_grace(db, person, tenant)

    assert role_service.set_user_roles(db, actor, person, [reader_role])
    db.flush()
    assert role_service.set_user_roles(db, actor, person, [reader_role, board])
    db.flush()

    assert mfa_grace_until(db, person.id, tenant_id=tenant.id) is not None


# ── Faktor durch Admin zurückgesetzt (Folgeauftrag 1.12) ─────────────────────────────────────────
# Ein Reset (z. B. nach Verdacht auf Kontoübernahme) gibt keine neue Frist. Entfällt die Pflicht
# danach und kommt wieder, löschte forget_ended_grace die alte Markierung (mfa_grace_until) mit -
# es gab wieder 3 Tage ohne Faktor. Die eigene Markierung bleibt bis zum Einrichten eines Faktors.


def _member_with_factor(db, tenant, email: str):
    from app.core.secret_crypto import encrypt_secret
    from app.core.totp import generate_totp_secret
    from app.models import UserMfaFactor

    person = _existing_member(db, tenant, email)
    factor = UserMfaFactor(user_id=person.id, factor_type="totp", label="App", secret_encrypted=encrypt_secret(generate_totp_secret()))
    db.add(factor)
    db.flush()
    return person, factor


def test_admin_reset_then_policy_off_and_on_gives_no_new_grace(db):
    from app.services.mfa_service import MfaService

    tenant = _club(db)
    person, factor = _member_with_factor(db, tenant, "reset-aus-ein@example.com")
    actor = _admin_actor(db, tenant, "reset-aus-ein-admin@example.com")

    MfaService().delete_managed_user_factor(db, actor, person.id, factor.id)
    assert mfa_grace_until(db, person.id, tenant_id=tenant.id) is None

    MfaService().set_tenant_policy(db, actor, require_mfa=False)
    tenant.require_mfa = True
    db.flush()

    assert mfa_grace_until(db, person.id, tenant_id=tenant.id) is None


def test_reset_marker_ends_when_the_account_has_a_factor_again(db):
    """Richtet die Person danach einen Faktor ein und entfernt ihn später selbst (ohne Pflicht),
    gilt eine neue Pflicht wieder als «neu Pflicht» mit 3 Tagen."""
    from app.core.secret_crypto import encrypt_secret
    from app.core.security import build_current_user
    from app.core.totp import generate_totp_secret
    from app.models import UserMfaFactor
    from app.services.mfa_service import MfaService

    tenant = _club(db)
    person, factor = _member_with_factor(db, tenant, "reset-neu@example.com")
    actor = _admin_actor(db, tenant, "reset-neu-admin@example.com")
    MfaService().delete_managed_user_factor(db, actor, person.id, factor.id)

    again = UserMfaFactor(user_id=person.id, factor_type="totp", label="Neu", secret_encrypted=encrypt_secret(generate_totp_secret()))
    db.add(again)
    MfaService().set_tenant_policy(db, actor, require_mfa=False)
    db.flush()
    MfaService().delete_self_factor(db, build_current_user(db, person, mfa_verified=True), again.id)

    tenant.require_mfa = True
    db.flush()
    assert mfa_grace_until(db, person.id, tenant_id=tenant.id) is not None
