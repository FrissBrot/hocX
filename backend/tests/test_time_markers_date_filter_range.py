"""Nachtlauf 2026-12-31 (dateien-fotos/fehlerbehandlung): der Datumsfilter «bis» der Aktivitätenliste
rechnete «date_to + 1 Tag» und scheiterte am Kalenderende (9999-12-31) mit OverflowError -> 500 statt
einer (leeren) Liste."""
from __future__ import annotations

from datetime import date

from app.api.routes import time_markers as routes
from tests.factories import make_current_user, make_tenant


def _list(db, user, **kwargs):
    params = dict(source_id=None, origin="all", kind=None, q=None, date_from=None, date_to=None, limit=10, offset=0, previews=0)
    params.update(kwargs)
    return routes.list_markers(db=db, user=user, **params)


def test_date_to_at_calendar_end_does_not_crash(db):
    tenant = make_tenant(db)
    viewer = make_current_user(tenant.id, role="reader", permissions=frozenset({"photos.read"}))
    assert _list(db, viewer, date_to=date(9999, 12, 31)).total == 0


def test_date_filters_at_calendar_start_and_end(db):
    tenant = make_tenant(db)
    viewer = make_current_user(tenant.id, role="reader", permissions=frozenset({"photos.read"}))
    assert _list(db, viewer, date_from=date(1, 1, 1), date_to=date(1, 1, 1)).total == 0
    assert _list(db, viewer, date_from=date(9999, 12, 31)).total == 0
