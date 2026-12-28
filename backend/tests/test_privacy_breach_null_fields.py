"""Datenschutzverletzungen: ein ausdrückliches ``null`` bei Feldern mit NOT NULL (Risiko, Rolle,
Quelle, Status Behörde/Betroffene, sensible Daten) ist per PATCH kein Serverfehler, sondern
«zurück auf den Standard» bzw. unverändert. Vorher: IntegrityError → HTTP 500."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.api.routes import admin_privacy_breaches as routes
from tests.test_privacy_breach_db import _admin, _create, _clean  # noqa: F401  (autouse-Fixture)

pytestmark = pytest.mark.owner_setup(reason="leert das Register privacy_breach (für hocx_app nicht löschbar, nur Purge-Funktion)")


@pytest.mark.parametrize(
    "field,default",
    [
        ("risk_level", "unknown"),
        ("operator_role", "processor"),
        ("detection_source", "other"),
        ("sensitive_data", "unknown"),
        ("authority_status", "open"),
        ("subjects_status", "open"),
    ],
)
def test_patch_with_explicit_null_on_not_null_field(db, field, default):
    admin = _admin(db)
    row = _create(db, admin)
    payload = routes.BreachUpdate.model_validate({field: None})

    result = routes.update_privacy_breach(row.id, payload, db=db, admin=admin)

    assert getattr(result, field) == default
