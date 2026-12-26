"""Organisationsname ändern (PATCH /tenants/{id}, Einstellungen): ein leerer oder nur aus Leerraum
bestehender Name darf nicht gespeichert werden (die Organisation hätte keinen Namen mehr in
Kopfzeile, Mails, Dokumenten und Plattformliste); ein überlanger Name wird abgelehnt."""
from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from app.api.routes import tenants as tenant_routes
from tests.factories import make_app_user, make_current_user, make_tenant


def _patch(db, tenant, user, name):
    return asyncio.run(tenant_routes._patch_tenant_impl(tenant_id=tenant.public_id, name=name, profile_image=None, db=db, user=user))


@pytest.mark.parametrize("bad", ["", "   ", "\t\n"])
def test_blank_name_is_rejected(db, bad):
    tenant = make_tenant(db, "Verein Muster")
    account = make_app_user(db, "name-admin@example.com", tenant_id=tenant.id, role_code="admin")
    user = make_current_user(tenant.id, role="admin", user_id=account.id)

    with pytest.raises(HTTPException) as caught:
        _patch(db, tenant, user, bad)

    assert caught.value.status_code in (400, 422)
    db.refresh(tenant)
    assert tenant.name == "Verein Muster"


def test_overlong_name_is_rejected(db):
    tenant = make_tenant(db, "Verein Lang")
    account = make_app_user(db, "name-lang@example.com", tenant_id=tenant.id, role_code="admin")
    user = make_current_user(tenant.id, role="admin", user_id=account.id)

    with pytest.raises(HTTPException) as caught:
        _patch(db, tenant, user, "x" * 5000)

    assert caught.value.status_code in (400, 422)
