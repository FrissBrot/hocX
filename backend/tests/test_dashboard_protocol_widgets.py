"""Dashboard «Entwürfe» und «Zu genehmigen»: gezählt werden alle Protokolle im Status, nicht nur
die 60 zuletzt angelegten Protokolle."""
from __future__ import annotations

from datetime import date, timedelta

from app.services import dashboard_service
from tests.factories import make_protocol, make_template, make_tenant
from tests.test_dashboard import _account


def test_zu_genehmigen_findet_aelteres_protokoll_hinter_60_neueren(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    admin = _account(db, tenant, "admin")
    old = make_protocol(db, tenant.id, template.id, "P-0", date(2025, 1, 1), status="durchgeführt")
    for index in range(1, 70):
        make_protocol(db, tenant.id, template.id, f"P-{index}", date(2025, 1, 1) + timedelta(days=7 * index), status="abgeschlossen")
    approve = dashboard_service._approve(db, admin)
    assert approve["count"] == 1 and approve["items"][0]["protocol_number"] == "P-0"
    drafts = dashboard_service._drafts(db, admin)
    assert drafts["count"] == 1 and drafts["items"][0]["protocol_number"] == old.protocol_number
