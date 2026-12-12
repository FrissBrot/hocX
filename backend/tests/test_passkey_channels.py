"""Kanäle ohne Sitzung unter der Passkey-Pflicht (1.15, P4).

- Claude-Connector: Pflicht-Konto ohne nutzbaren Passkey wird gesperrt (Sperrgrund, kein 401),
  geprüft ohne Schreiben (Rolle hocx_connector ist nur lesend).
- Kalender-Abo und CalDAV (F-348, Entscheid E7 a): liefern nichts, solange der zweite Faktor bzw.
  der Passkey fällig ist.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.claude_access import policy
from app.core import passkey_policy
from app.core.mfa_policy import channel_blocked
from app.core.security import build_current_user
from app.models import UserMfaFactor
from app.services import calendar_feed_service
from tests.factories import make_mfa_enrolled_user, make_tenant


def _passkey(db, user_id: int) -> UserMfaFactor:
    factor = UserMfaFactor(
        user_id=user_id, factor_type="webauthn", webauthn_credential_id="c" + uuid.uuid4().hex,
        webauthn_public_key_pem="pem", webauthn_rp_id="localhost", webauthn_sign_count=0,
    )
    db.add(factor)
    db.flush()
    return factor


def test_connector_check_blocks_an_admin_without_passkey_read_only(db):
    tenant = make_tenant(db, "Kanal Connector")
    admin, _ = make_mfa_enrolled_user(db, email="chan-admin@example.com", tenant_id=tenant.id, role_code="admin")
    writer, _ = make_mfa_enrolled_user(db, email="chan-writer@example.com", tenant_id=tenant.id, role_code="writer")
    admin.first_login_at = datetime.now(UTC) - timedelta(days=10)
    db.flush()
    full = build_current_user(db, admin)
    assert passkey_policy.setup_due_read_only(db, admin, permissions=full.permissions, role_requires_passkey=full.role_requires_passkey)
    assert not passkey_policy.setup_due_read_only(db, writer)
    factor = _passkey(db, admin.id)
    assert not passkey_policy.setup_due_read_only(db, admin, permissions=full.permissions)
    # Ein gesperrter Passkey zählt nicht
    factor.locked_at = datetime.now(UTC)
    db.flush()
    assert passkey_policy.setup_due_read_only(db, admin, permissions=full.permissions)
    assert policy.PASSKEY_SETUP_DUE == "passkey_setup_due"


def test_feed_and_caldav_return_nothing_while_passkey_setup_is_due(db):
    tenant = make_tenant(db, "Kanal Kalender")
    admin, _ = make_mfa_enrolled_user(db, email="chan-feed@example.com", tenant_id=tenant.id, role_code="admin")
    admin.first_login_at = datetime.now(UTC) - timedelta(days=10)
    writer, _ = make_mfa_enrolled_user(db, email="chan-feed-writer@example.com", tenant_id=tenant.id, role_code="writer")
    db.flush()
    admin_user = build_current_user(db, admin, mfa_verified=True)
    feed, _created = calendar_feed_service.upsert(
        db, user=admin_user, kind="events", settings=calendar_feed_service.FeedSettings(calendar_name="Termine"),
    )
    db.flush()
    token = calendar_feed_service.token_of(feed)
    # Admin mit TOTP, ohne Passkey: Regel 1.15, keine Frist - Abo liefert nichts
    assert channel_blocked(db, admin_user, admin)
    assert calendar_feed_service.resolve(db, token) is None
    # Mit Passkey wieder da
    _passkey(db, admin.id)
    assert not channel_blocked(db, build_current_user(db, admin), admin)
    assert calendar_feed_service.resolve(db, token) is not None
    # Ohne Pflicht unberührt
    assert not channel_blocked(db, build_current_user(db, writer), writer)
