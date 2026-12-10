"""Persönliche UI-Einstellungen (1.14, ``user_ui_preference``): nur Allowlist-Schlüssel, strenge
Wertform, nur das eigene Konto im aktiven Mandanten, RLS je Mandant."""
from __future__ import annotations

import dataclasses
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.api.routes import ui_preferences as routes
from app.services import ui_preference_service
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_tenant_rls import as_app

KEY = "document_studio.panels"


def _account(db, tenant, role: str = "reader"):
    row = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code=role)
    return make_current_user(tenant.id, role=role, user_id=row.id)


def _put(db, user, key, value):
    return routes.put_my_ui_preference(routes.UiPreferenceWrite(value=value), key=key, db=db, user=user)


def test_save_and_read_own_panels_any_role(db):
    tenant = make_tenant(db)
    reader = _account(db, tenant)
    assert routes.get_my_ui_preferences(db=db, user=reader).values == {}
    assert _put(db, reader, KEY, {"left": False, "right": True}).values == {KEY: {"left": False, "right": True}}
    # Überschreiben (Upsert), nicht zweite Zeile
    _put(db, reader, KEY, {"left": True, "right": True})
    assert routes.get_my_ui_preferences(db=db, user=reader).values == {KEY: {"left": True, "right": True}}
    assert db.execute(text("SELECT count(*) FROM user_ui_preference WHERE user_id = :u"), {"u": reader.user_id}).scalar_one() == 1


@pytest.mark.parametrize(
    "value",
    [{"left": True}, {"left": "yes", "right": True}, {"left": True, "right": False, "extra": 1}, [True, False], "x" * 50, None],
)
def test_invalid_values_are_rejected(db, value):
    tenant = make_tenant(db)
    user = _account(db, tenant)
    with pytest.raises(HTTPException) as invalid:
        _put(db, user, KEY, value)
    assert invalid.value.status_code == 422


def test_unknown_key_is_not_found(db):
    tenant = make_tenant(db)
    user = _account(db, tenant)
    with pytest.raises(HTTPException) as missing:
        _put(db, user, "free.storage", {"left": True, "right": True})
    assert missing.value.status_code == 404


def test_other_people_and_tenants_stay_separate(db):
    tenant = make_tenant(db)
    other = make_tenant(db, "Fremd")
    me = _account(db, tenant)
    colleague = _account(db, tenant, "writer")
    stranger = _account(db, other)
    _put(db, me, KEY, {"left": False, "right": False})
    _put(db, stranger, KEY, {"left": True, "right": False})
    # Kollegin im selben Mandanten sieht nichts von mir
    assert routes.get_my_ui_preferences(db=db, user=colleague).values == {}
    # Gleiches Konto in einem anderen Mandanten: eigener Zustand
    assert routes.get_my_ui_preferences(db=db, user=dataclasses.replace(me, current_tenant_id=other.id)).values == {}
    # Laufzeitrolle mit RLS: nur Zeilen des gebundenen Mandanten
    with as_app(db, tenant.id):
        rows = db.execute(text("SELECT tenant_id FROM user_ui_preference")).scalars().all()
        changed = db.execute(text("UPDATE user_ui_preference SET value = '{}'::jsonb WHERE tenant_id = :t"), {"t": other.id}).rowcount
    assert set(rows) == {tenant.id}
    assert changed == 0


def test_stale_stored_values_are_dropped_on_read(db):
    tenant = make_tenant(db)
    user = _account(db, tenant)
    db.execute(
        text("INSERT INTO user_ui_preference (user_id, tenant_id, key, value) VALUES (:u, :t, 'old.key', '{}'::jsonb), (:u, :t, :k, '{\"left\": 1}'::jsonb)"),
        {"u": user.user_id, "t": tenant.id, "k": KEY},
    )
    assert ui_preference_service.load_all(db, user) == {}
