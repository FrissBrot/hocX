"""Kennzahl «Termine» im Document Studio zählt keine Ferien & Feiertage (Bug-Bounty 2026-12-03,
dokumente/logik).

Info-Termine der Kategorie «Ferien & Feiertage» (OpenHolidays) zählen laut
`services/event_categories.py` nicht in die Statistik. `providers/statistics.py::_event_count`
(Kachel «Termine» und Platzhalter `statistics.events_count`) zählte sie mit: mit verbundenem
Ferienkalender standen im Jahresbericht Dutzende Termine zu viel."""
from __future__ import annotations

from datetime import date

from app.documents.bindings import BindingEnvironment, BindingResolver
from app.documents.catalog import BlockSpec, KpiTilesParams
from app.documents.context import BuildContext
from app.documents.providers import statistics as statistics_provider
from app.services.event_categories import HOLIDAY_CATEGORY_ID
from tests.factories import make_event, make_tenant

TODAY = date(2026, 9, 1)


def _tenant_with_holidays(db):
    tenant = make_tenant(db)
    make_event(db, tenant.id, title="Brunch", event_date=date(2026, 8, 2), event_category_id=4)
    make_event(db, tenant.id, title="Bundesfeiertag", event_date=date(2026, 8, 1), event_category_id=HOLIDAY_CATEGORY_ID)
    make_event(
        db, tenant.id, title="Sommerferien", event_date=date(2026, 7, 6), event_end_date=date(2026, 8, 8),
        event_category_id=HOLIDAY_CATEGORY_ID,
    )
    db.flush()
    return tenant


def test_kpi_tile_events_ignores_holiday_info_events(db):
    tenant = _tenant_with_holidays(db)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", today=TODAY)

    block = statistics_provider.provide_kpis(
        ctx, BlockSpec(type="kpi_tiles"), KpiTilesParams(relative="current_year", tiles=["events"]),
    )[0]

    assert block.tiles[0].value == "1"


def test_placeholder_statistics_events_count_ignores_holiday_info_events(db):
    tenant = _tenant_with_holidays(db)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", today=TODAY)

    resolver = BindingResolver(ctx, BindingEnvironment(), strings={})

    assert resolver.resolve("statistics.events_count") == 1
