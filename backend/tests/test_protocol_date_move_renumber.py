"""Protokolldatum nach hinten verschieben: Nummern der offenen Protokolle bleiben in Datumsreihenfolge.

Das verschobene Protokoll steht beim Umnummerieren schon mit dem neuen Datum in der DB. Die späteren
Geschwister dürfen es deshalb nicht zusätzlich als «virtuelles» Protokoll zählen (doppelt gezählt →
Lücke, Nummer um eins zu hoch), und die Protokolle zwischen altem und neuem Datum rücken um eins nach vorn.
"""
from __future__ import annotations

from datetime import date

from app.models import Protocol
from app.schemas.protocol import ProtocolUpdate
from app.services.protocol_service import ProtocolService

from tests.factories import make_protocol, make_template, make_tenant


def test_moving_date_later_keeps_numbers_in_date_order(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    template.protocol_number_pattern = "P-{n}"
    template.title_pattern = "{n}. Hock"
    db.flush()
    a = make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2025, 9, 1), status="geplant")
    b = make_protocol(db, tenant.id, template.id, protocol_number="P-2", protocol_date=date(2025, 10, 14), status="geplant")
    c = make_protocol(db, tenant.id, template.id, protocol_number="P-3", protocol_date=date(2026, 2, 24), status="geplant")

    # a wandert zwischen b und c
    ProtocolService().update_protocol(db, a.id, ProtocolUpdate(protocol_date=date(2025, 11, 1)))
    db.flush()
    for p in (a, b, c):
        db.refresh(p)

    assert (b.protocol_number, a.protocol_number, c.protocol_number) == ("P-1", "P-2", "P-3")


def test_moving_date_earlier_shifts_the_ones_in_between_up(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    template.protocol_number_pattern = "P-{n}"
    db.flush()
    a = make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2025, 9, 1), status="geplant")
    b = make_protocol(db, tenant.id, template.id, protocol_number="P-2", protocol_date=date(2025, 10, 14), status="geplant")
    c = make_protocol(db, tenant.id, template.id, protocol_number="P-3", protocol_date=date(2026, 2, 24), status="geplant")

    ProtocolService().update_protocol(db, c.id, ProtocolUpdate(protocol_date=date(2025, 8, 1)))
    db.flush()
    for p in (a, b, c):
        db.refresh(p)

    assert (c.protocol_number, a.protocol_number, b.protocol_number) == ("P-1", "P-2", "P-3")
