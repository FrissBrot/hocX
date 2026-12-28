"""Dashboard «Meine Bussen»: Anzahl und Summe zählen alle offenen Bussen der Person, nicht nur die
ersten 50 der Liste."""
from __future__ import annotations

from app.services import dashboard_service
from tests.factories import make_finance_account, make_fine, make_protocol, make_template, make_tenant
from tests.test_dashboard import _account


def test_meine_bussen_zaehlen_ueber_50_hinaus(db):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset({"finance", "fines"}))
    account = make_finance_account(db, tenant.id)
    template = make_template(db, tenant.id)
    for index in range(55):
        protocol = make_protocol(db, tenant.id, template.id, f"P-{index}")
        fine = make_fine(db, protocol.id, account.id, amount=2)
        fine.participant_id = reader.user_id
    db.flush()
    data = dashboard_service.build_widget(db, reader, "myfines").data
    assert data["count"] == 55
    assert [(t["currency_label"], t["amount"]) for t in data["totals"]] == [(account.currency_label, 110.0)]
    assert len(data["items"]) == dashboard_service.LIST_LIMIT
