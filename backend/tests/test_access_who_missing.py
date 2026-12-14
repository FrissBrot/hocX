"""«Wer fehlt?» (1.16): GET /api/users/mfa-policy nennt die Logins unter der Pflicht ohne zweiten
Faktor bzw. ohne Passkey - nur IDs (hat/hat nicht), nur mit access.manage, eigener Mandant, nur lesend."""
import pytest
from fastapi import HTTPException

from app.api.routes.users import get_mfa_policy
from app.core.security import build_current_user
from tests.factories import make_app_user, make_current_user, make_mfa_enrolled_user, make_tenant


def _setup(db):
    tenant = make_tenant(db, "Wer-fehlt-Verein")
    admin, _ = make_mfa_enrolled_user(db, email="who-missing-admin@example.com", tenant_id=tenant.id, role_code="admin")
    writer = make_app_user(db, email="who-missing-writer@example.com", tenant_id=tenant.id, role_code="writer")
    other = make_tenant(db, "Fremder Wer-fehlt-Verein")
    stranger = make_app_user(db, email="who-missing-stranger@example.com", tenant_id=other.id, role_code="admin")
    other.require_mfa = True
    db.flush()
    return tenant, admin, writer, stranger, build_current_user(db, admin, mfa_verified=True)


def test_lists_only_logins_under_the_duty(db):
    tenant, admin, writer, stranger, actor = _setup(db)

    policy = get_mfa_policy(db=db, user=actor)
    # Admin hat einen Faktor (TOTP), aber unter der festen Admin-Regel keinen Passkey
    assert policy.mfa_missing_user_ids == []
    assert policy.passkey_missing_user_ids == [admin.public_id]
    # Freiwillig ohne Faktor fehlt nicht; mit der Pflicht der Organisation schon
    tenant.require_mfa = True
    db.flush()
    policy = get_mfa_policy(db=db, user=actor)
    assert policy.mfa_missing_user_ids == [writer.public_id]
    assert writer.public_id not in policy.passkey_missing_user_ids
    # Fremde Mandanten erscheinen nie
    assert stranger.public_id not in policy.mfa_missing_user_ids + policy.passkey_missing_user_ids
    # Nur hat/hat nicht: keine Faktor-Details in der Antwort
    assert "factors" not in policy.model_dump()


def test_reading_changes_nothing(db):
    tenant, _admin, writer, _stranger, actor = _setup(db)
    tenant.require_mfa = True
    db.flush()
    grace_before = writer.mfa_grace_until
    get_mfa_policy(db=db, user=actor)
    assert not db.dirty and not db.new and not db.deleted
    assert writer.mfa_grace_until == grace_before


def test_needs_access_manage(db):
    tenant, *_ = _setup(db)
    with pytest.raises(HTTPException) as error:
        get_mfa_policy(db=db, user=make_current_user(tenant.id, role="writer"))
    assert error.value.status_code == 403
