"""Plattform-Admin-Katalog: Zahlen ausserhalb des Spaltenbereichs (INTEGER/BIGINT) müssen als 422
abgewiesen werden. Ohne Obergrenze lief PUT/POST /plans, /storage-packages und
PUT /tenants/{id}/storage-packages in ein DataError (500 plus Fehlerprotokoll)."""
from __future__ import annotations

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from app.schemas.admin import (
    AdminPlanWrite,
    AdminStoragePackageWrite,
    AdminTenantStoragePackageItem,
    AdminTenantSubscriptionUpdate,
)
from app.services.admin_tenant_service import AdminTenantService

INT_MAX = 2**31 - 1
BIGINT_MAX = 2**63 - 1
PRICE_MAX = 100_000_000


@pytest.mark.parametrize(
    "field", ["price_monthly_rp", "price_yearly_rp", "included_user_limit", "sort_order"]
)
def test_plan_write_rejects_integer_overflow(field):
    AdminPlanWrite(name="P", **{field: PRICE_MAX})
    with pytest.raises(ValidationError):
        AdminPlanWrite(name="P", **{field: INT_MAX + 1})


def test_plan_write_rejects_bigint_overflow_storage():
    AdminPlanWrite(name="P", included_storage_bytes=2**50)
    with pytest.raises(ValidationError):
        AdminPlanWrite(name="P", included_storage_bytes=BIGINT_MAX + 1)


@pytest.mark.parametrize("field", ["price_monthly_rp", "price_yearly_rp", "sort_order"])
def test_package_write_rejects_integer_overflow(field):
    AdminStoragePackageWrite(name="P", bytes=1, **{field: PRICE_MAX})
    with pytest.raises(ValidationError):
        AdminStoragePackageWrite(name="P", bytes=1, **{field: INT_MAX + 1})


def test_package_write_rejects_bigint_overflow_bytes():
    with pytest.raises(ValidationError):
        AdminStoragePackageWrite(name="P", bytes=BIGINT_MAX + 1)


def test_package_item_quantity_and_subscription_limit_bounded():
    AdminTenantStoragePackageItem(package_code="x", quantity=1000)
    with pytest.raises(ValidationError):
        AdminTenantStoragePackageItem(package_code="x", quantity=INT_MAX + 1)
    with pytest.raises(ValidationError):
        AdminTenantSubscriptionUpdate(user_limit_override=INT_MAX + 1)
    with pytest.raises(ValidationError):
        AdminTenantSubscriptionUpdate(user_limit_override=-1)


def test_service_would_hit_dataerror_without_schema_bound(db):
    """Belegt den Mechanismus: am Schema vorbei scheitert die Spalte mit DataError."""
    payload = AdminPlanWrite.model_construct(
        name="Overflow", price_monthly_rp=INT_MAX + 1, price_yearly_rp=None, included_user_limit=None,
        included_storage_bytes=None, sort_order=0, feature_codes=[], description=None, is_bookable=True,
        is_featured=False, load_priority=1, nonprofit_only=False, code=None,
    )
    with pytest.raises(sa.exc.DBAPIError):
        AdminTenantService().upsert_plan(db, "overflow_x", payload)
