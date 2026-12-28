"""Wartungsfenster (Plattform-Admin): Zeitangaben ohne Zeitzone dürfen weder beim Anlegen noch
beim Ändern einen Serverfehler (TypeError «naive und aware») auslösen."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.api.routes import admin_maintenance as routes
from app.core.admin_security import CurrentAdmin
from app.services import maintenance_service


def _admin() -> CurrentAdmin:
    import uuid

    return CurrentAdmin(admin_id=1, admin_public_id=uuid.uuid4(), email="wartung@example.com", display_name="Admin", role="owner")


def _naive(days: int) -> datetime:
    return (datetime.now(UTC) + timedelta(days=days)).replace(tzinfo=None)


def test_start_now_with_naive_end_is_rejected_as_422(db):
    # Pydantic-Fehler = HTTP 422 (vorher: TypeError «naive und aware» im Handler = 500)
    with pytest.raises(ValidationError):
        routes.MaintenanceCreate(kind="full", start_now=True, scheduled_end_at=_naive(1))


def test_start_now_with_aware_end_still_works(db):
    payload = routes.MaintenanceCreate(kind="full", start_now=True, scheduled_end_at=datetime.now(UTC) + timedelta(days=1))
    assert routes.create_maintenance(payload, db=db, admin=_admin()).scheduled_end_at is not None


def test_update_with_naive_end_is_rejected_as_422(db):
    window = maintenance_service.create_window(
        db, kind="full", reason_code="manual", scheduled_start_at=datetime.now(UTC) + timedelta(days=1),
        scheduled_end_at=datetime.now(UTC) + timedelta(days=2),
    )
    with pytest.raises(ValidationError):
        routes.MaintenanceUpdate(scheduled_end_at=_naive(3))
    aware = routes.MaintenanceUpdate(scheduled_end_at=datetime.now(UTC) + timedelta(days=3))
    assert routes.update_maintenance(window.id, aware, db=db, admin=_admin()).scheduled_end_at is not None
