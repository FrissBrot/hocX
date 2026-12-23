"""Nebenläufigkeit: Forderungsabgleich parallel zur Änderung des Abo-Starts.

``sync_charges`` lud die fälligen Mandanten ohne Zeilensperre. Änderte ein Plattform-Admin
gleichzeitig den Abo-Start (``reset_open_charges`` setzt den Cursor zurück), erzeugte der Abgleich
Forderungen nach dem alten Start und schrieb den alten Cursor zurück: Forderungen für Zeiträume
vor dem neuen Start, der Cursor passt nicht mehr zum Abo.
Erwartet: der Abgleich wartet auf die Änderung und rechnet mit dem frischen Stand.
"""
from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Plan, Tenant, TenantCharge
from app.services import cashflow_service, nonprofit_service

pytestmark = pytest.mark.serial


@pytest.fixture
def priced_tenant():
    code = f"race_{uuid.uuid4().hex[:8]}"
    with Session(engine) as setup:
        setup.add(Plan(code=code, name="Race", price_monthly_rp=2000, price_yearly_rp=20000))
        setup.flush()
        tenant = Tenant(name="Abgleich parallel", plan_code=code, billing_cycle="monthly", billing_start_date=date(2026, 1, 15))
        setup.add(tenant)
        setup.commit()
        tenant_id = tenant.id
    yield tenant_id
    with Session(engine) as cleanup:
        # Forderungen bleiben beim Löschen des Mandanten bestehen (tenant_id wird NULL)
        cleanup.execute(delete(TenantCharge).where(TenantCharge.tenant_id == tenant_id))
        cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
        cleanup.execute(delete(Plan).where(Plan.code == code))
        cleanup.commit()


def _sync(tenant_id: int) -> None:
    with Session(engine) as db:
        cashflow_service.sync_charges(db, today=date(2026, 3, 20), tenant_ids=[tenant_id])


def test_sync_waits_for_billing_start_change(priced_tenant):
    tenant_id = priced_tenant
    admin = Session(engine)
    try:
        tenant = admin.get(Tenant, tenant_id)
        nonprofit_service.lock_tenant(admin, tenant)
        tenant.billing_start_date = date(2026, 3, 1)
        cashflow_service.reset_open_charges(admin, tenant)
        admin.flush()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(_sync, tenant_id)
            time.sleep(1.0)  # mit Sperre wartet der Abgleich, ohne rechnet er mit dem alten Start
            admin.commit()
            future.result(timeout=30)
    finally:
        admin.close()
    with Session(engine) as check:
        starts = list(check.scalars(select(TenantCharge.period_start).where(TenantCharge.tenant_id == tenant_id).order_by(TenantCharge.period_start)))
        cursor = check.get(Tenant, tenant_id).billing_charged_until
    assert starts == [date(2026, 3, 1)], f"Forderungen nach altem Abo-Start: {starts}"
    assert cursor == date(2026, 4, 1)
