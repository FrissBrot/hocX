"""Monatssperre (1.19 Design): die Liste nennt, wer gesperrt hat («Gesperrt am … von …»), nur aus dem eigenen
Mandanten; gelöschte Konten ergeben keinen Namen. Nur erfundene Testdaten."""
from __future__ import annotations

from datetime import date

from sqlalchemy import text

from app.api.routes import time_tracking as routes
from app.schemas import time_tracking as sch
from tests.test_time_tracking import MANAGE, TRACK, _user, org  # noqa: F401 - Fixture

__all__ = ["org"]


def test_locks_list_names_who_locked(db, org):  # noqa: F811 - Fixture
    tenant_id = org["tenant"].id
    manager = _user(tenant_id, MANAGE, user_id=org["anna"].id)
    routes.lock_month(sch.LockRequest(month=date(2026, 1, 1)), db=db, user=manager)
    routes.lock_month(sch.LockRequest(month=date(2026, 2, 1)), db=db, user=manager)
    # Ein Monat ohne sperrende Person (Konto gelöscht: SET NULL)
    db.execute(text("UPDATE time_period_lock SET locked_by = NULL WHERE tenant_id = :t AND month = :m"),
               {"t": tenant_id, "m": date(2026, 1, 1)})

    reader = _user(tenant_id, TRACK, user_id=org["carla"].id)
    rows = {row.month: row for row in routes.list_locks(db=db, user=reader)}
    assert rows[date(2026, 2, 1)].locked_by == org["anna"].display_name
    assert rows[date(2026, 1, 1)].locked_by is None
