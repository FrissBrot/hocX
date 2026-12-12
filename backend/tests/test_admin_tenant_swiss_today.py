"""Adminportal: der Filter «Vertrag läuft aus» rechnet mit dem Schweizer Datum.

Container laufen in UTC; zwischen 00:00 und 02:00 Schweizer Zeit ist UTC noch beim Vortag, ein
Vertragsende hätte sonst bis zu zwei Stunden zu spät gewirkt."""
from __future__ import annotations

from datetime import date, timedelta

from app.services import todo_fine_service
from app.services.admin_tenant_service import CONTRACT_ENDING_DAYS, AdminTenantService
from tests.factories import make_tenant


def test_contract_ending_filter_uses_swiss_today(db, monkeypatch):
    swiss = date(2099, 1, 1)  # weit weg vom echten (UTC-)Datum
    monkeypatch.setattr(todo_fine_service, "today", lambda: swiss)
    tenant = make_tenant(db, name="Vertragsende Schweizer Tag")
    tenant.contract_ends_on = swiss + timedelta(days=CONTRACT_ENDING_DAYS - 1)
    db.flush()
    page = AdminTenantService().list_tenants(db, status="contract_ending", q="Vertragsende Schweizer Tag")
    assert [item.name for item in page.items] == ["Vertragsende Schweizer Tag"]

