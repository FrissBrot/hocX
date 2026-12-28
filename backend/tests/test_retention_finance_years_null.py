"""Aufbewahrung: ein ausdrückliches ``finance_years: null`` darf die Pflichtfrist (NOT NULL) nicht
anfassen. Vorher: Feld in ``model_fields_set`` → ``None`` gesetzt → IntegrityError → HTTP 500."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes import retention as routes
from tests.factories import make_current_user, make_tenant


def test_explicit_null_finance_years_is_rejected_not_500(db):
    tenant = make_tenant(db, "Frist null")
    user = make_current_user(tenant.id, role="admin")
    routes.update_retention_policy(routes.RetentionPolicyUpdate(finance_years=12), db, user)

    with pytest.raises((ValidationError, HTTPException)) as caught:
        payload = routes.RetentionPolicyUpdate.model_validate({"finance_years": None})
        routes.update_retention_policy(payload, db, user)

    if isinstance(caught.value, HTTPException):
        assert caught.value.status_code in (400, 422)
    # die bisherige Frist bleibt unverändert
    assert routes.get_retention_policy(db, user).finance_years == 12
