"""Existenz-Orakel über Konto- und Faktor-IDs (Nachtlauf 2026-11-29, mitglieder-rollen/mandantentrennung).

Die Routen unter ``/users/{user_id}`` lösten ``user_id`` und ``factor_id`` ohne Mandanten- bzw.
Besitzerbindung auf und prüften das Recht erst danach im Service. Dadurch unterschieden sich die
Antworten für «gibt es nirgends» und «gehört jemand anderem»:

- ohne ``access.manage``: unbekannte Konto-ID → 404, vorhandene (auch fremder Mandant) → 403;
- MFA-Faktor eines fremden Kontos löschen: fremdes Konto → «MFA factor not found», unbekanntes
  Konto → «User not found»;
- eigener bzw. verwalteter Faktor: fremder Faktor → «MFA-Faktor nicht gefunden», unbekannter →
  «MFA factor not found».

SECURITY-RULES 1.1/1.3/1.6: IDs aus dem Pfad sind an den Mandanten gebunden, das Recht wird vor dem
Laden geprüft, fremde und unbekannte IDs ergeben dieselbe Antwort. Die Tests laufen ohne RLS (wie
die übrige Suite); mit RLS verdeckt die Datenbank den Unterschied zwischen Mandanten, nicht aber
den innerhalb des eigenen Mandanten."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

from app.api.routes import users as users_routes
from app.models import UserMfaFactor
from app.schemas.user import UserUpdate
from tests.factories import confirmed, unconfirmed  # noqa: F401 (1.13 Faktor-Bestätigung)
from tests.factories import make_app_user, make_current_user, make_mfa_enrolled_user, make_tenant


def _answer(call) -> tuple[int, object]:
    with pytest.raises(HTTPException) as caught:
        call()
    return caught.value.status_code, caught.value.detail


def _request() -> Request:
    return Request({"type": "http", "method": "DELETE", "path": "/", "headers": [], "query_string": b""})


def _factor_public_id(db, user_id: int) -> uuid.UUID:
    return db.query(UserMfaFactor).filter(UserMfaFactor.user_id == user_id).one().public_id


@pytest.fixture
def setup(db):
    tenant = make_tenant(db, "Verein A")
    other = make_tenant(db, "Verein B")
    admin, _ = make_mfa_enrolled_user(db, email="admin-a@example.com", tenant_id=tenant.id, role_code="admin")
    member = make_app_user(db, email="member-a@example.com", tenant_id=tenant.id, role_code="reader")
    foreign, _ = make_mfa_enrolled_user(db, email="admin-b@example.com", tenant_id=other.id, role_code="admin")
    return {
        "admin": admin,
        "member": member,
        "foreign": foreign,
        "admin_actor": make_current_user(tenant.id, role="admin", user_id=admin.id),
        "member_actor": make_current_user(tenant.id, role="reader", user_id=member.id),
    }


def test_member_without_access_manage_cannot_probe_account_ids(db, setup):
    """Ohne access.manage: immer 403, egal ob die ID existiert (eigener oder fremder Mandant)."""
    actor = setup["member_actor"]
    for target in (uuid.uuid4(), setup["admin"].public_id, setup["foreign"].public_id):
        assert _answer(lambda: users_routes.get_user(target, db=db, user=actor))[0] == 403
        assert _answer(lambda: users_routes.patch_user(target, UserUpdate(first_name="X"), db=db, user=actor))[0] == 403
        assert _answer(lambda: users_routes.delete_user(target, db=db, user=actor))[0] == 403
        assert _answer(lambda: users_routes.get_user_mfa(target, db=db, user=actor))[0] == 403
        assert _answer(lambda: users_routes.delete_user_mfa_factor(target, uuid.uuid4(), db=db, user=actor))[0] == 403


def test_foreign_account_answers_like_unknown_account_for_factor_reset(db, setup):
    """Fremdes Konto + beliebiger Faktor antwortet wie ein unbekanntes Konto."""
    actor = setup["admin_actor"]
    unknown = _answer(lambda: users_routes.delete_user_mfa_factor(uuid.uuid4(), uuid.uuid4(), db=db, user=actor))
    foreign = _answer(lambda: users_routes.delete_user_mfa_factor(setup["foreign"].public_id, uuid.uuid4(), db=db, user=actor))
    foreign_with_factor = _answer(lambda: users_routes.delete_user_mfa_factor(
        setup["foreign"].public_id, _factor_public_id(db, setup["foreign"].id), db=db, user=actor,
    ))
    assert unknown[0] == 404
    assert foreign == unknown
    assert foreign_with_factor == unknown


def test_foreign_factor_answers_like_unknown_factor_for_managed_account(db, setup):
    """Faktor eines anderen Kontos (hier: fremder Mandant) über ein eigenes Konto ansprechen."""
    actor = setup["admin_actor"]
    target = setup["member"].public_id
    unknown = _answer(lambda: users_routes.delete_user_mfa_factor(target, uuid.uuid4(), db=db, user=actor))
    foreign = _answer(lambda: users_routes.delete_user_mfa_factor(target, _factor_public_id(db, setup["foreign"].id), db=db, user=actor))
    assert unknown[0] == 404
    assert foreign == unknown
    # Der fremde Faktor bleibt bestehen
    assert db.query(UserMfaFactor).filter(UserMfaFactor.user_id == setup["foreign"].id).count() == 1


def test_foreign_factor_answers_like_unknown_factor_for_own_account(db, setup):
    """Eigenen Faktor löschen: ein fremder Faktor antwortet wie ein unbekannter."""
    actor = setup["member_actor"]
    unknown = _answer(lambda: users_routes.delete_my_mfa_factor(uuid.uuid4(), _request(), Response(), db=db, user=actor, confirmation=confirmed("mfa.remove")))
    foreign = _answer(lambda: users_routes.delete_my_mfa_factor(
        _factor_public_id(db, setup["foreign"].id), _request(), Response(), db=db, user=actor,confirmation=confirmed("mfa.remove")
    ))
    same_tenant = _answer(lambda: users_routes.delete_my_mfa_factor(
        _factor_public_id(db, setup["admin"].id), _request(), Response(), db=db, user=actor,confirmation=confirmed("mfa.remove")
    ))
    assert unknown[0] == 404
    assert foreign == unknown
    assert same_tenant == unknown
    assert db.query(UserMfaFactor).count() >= 2


def test_admin_still_manages_accounts_of_own_tenant(db, setup):
    """Gegenprobe: der normale Weg funktioniert weiter."""
    actor = setup["admin_actor"]
    assert users_routes.get_user(setup["member"].public_id, db=db, user=actor).email == "member-a@example.com"
    assert users_routes.get_user_mfa(setup["member"].public_id, db=db, user=actor).factors == []
    assert _answer(lambda: users_routes.get_user(setup["foreign"].public_id, db=db, user=actor)) == _answer(
        lambda: users_routes.get_user(uuid.uuid4(), db=db, user=actor)
    )
