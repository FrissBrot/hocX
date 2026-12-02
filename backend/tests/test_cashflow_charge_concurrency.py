"""Nebenläufigkeit: Forderung «neu berechnen», während sie als bezahlt markiert wird.

``recalculate_charge`` lehnt bezahlte Forderungen ab («bleiben unverändert»), prüfte den Status
aber am ungesperrt geladenen Stand. Markiert eine zweite Anfrage die Forderung in diesem Fenster
als bezahlt (zweiter Plattform-Admin, oder «bezahlt» direkt nach «neu berechnen» geklickt),
schreibt die Neuberechnung danach trotzdem Betrag und Positionen: eine bezahlte Forderung trägt
einen anderen Betrag als den bezahlten, und die Cashflow-Übersicht rechnet mit dem falschen.
Erwartet: Die Neuberechnung sieht «bezahlt» und lehnt ab.

Ohne ``db``-Fixture: zwei echte, festgeschriebene Transaktionen.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Plan, TenantCharge
from app.schemas.cashflow import TenantChargeUpdate
from app.services import cashflow_service
from tests.factories import make_tenant

PLAN = "cf_race_plan"


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def charge_id():
    session = _session()
    try:
        session.add(Plan(code=PLAN, name="Cashflow Wettlauf", price_monthly_rp=2000, price_yearly_rp=20000))
        session.flush()
        tenant = make_tenant(session, "Forderung-Wettlauf Verein")
        tenant.plan_code = PLAN
        tenant.billing_cycle = "monthly"
        tenant.billing_start_date = date(2026, 1, 1)
        # Forderung aus der Zeit vor einer Preiserhöhung: 1000 statt heute 2000
        charge = TenantCharge(
            tenant_id=tenant.id, tenant_name=tenant.name, period_start=date(2026, 1, 1), period_end=date(2026, 2, 1),
            billing_cycle="monthly", amount_rp=1000, lines=[],
        )
        session.add(charge)
        session.commit()
        values = (tenant.id, charge.id)
    finally:
        _close(session)
    yield values[1]
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant_charge WHERE id = :cid"), {"cid": values[1]})
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.execute(text("DELETE FROM plan WHERE code = :code"), {"code": PLAN})
        connection.commit()


def test_recalculate_does_not_change_a_charge_paid_in_the_meantime(charge_id):
    recalculating = _session()
    try:
        # «Neu berechnen» hat die Forderung bereits (offen) geladen ...
        loaded = recalculating.get(TenantCharge, charge_id)  # Referenz halten: die Identity-Map hält nur schwach
        assert loaded.status == "open"

        # ... da wird sie als bezahlt markiert (1000 sind eingegangen).
        paying = _session()
        try:
            cashflow_service.update_charge(paying, charge_id, TenantChargeUpdate(status="paid", paid_on=date(2026, 1, 20)))
        finally:
            _close(paying)

        with pytest.raises(ValueError):
            cashflow_service.recalculate_charge(recalculating, charge_id)
        recalculating.rollback()
    finally:
        _close(recalculating)

    with Session(engine) as check:
        charge = check.get(TenantCharge, charge_id)
        assert (charge.status, charge.amount_rp) == ("paid", 1000), "bezahlte Forderung wurde neu berechnet"
