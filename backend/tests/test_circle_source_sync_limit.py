"""L1-O1 (1.17): zusätzliche absolute Grenze für Änderungen an Lesekreisen über Listen/Matrizen.

Ein einzelner Abgleich darf einem Kreis nicht auf einen Schlag sehr viele neue Mitglieder geben -
auch nicht über einen automatischen Weg ohne handelnde Person (Import, Nachtabgleich). So kann eine
korrupte oder böswillig befüllte Liste einen Lesekreis nicht in einem Schritt weit aufreissen.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.models import Circle, CircleMember
from app.models.entities import CircleSource
from app.services import circle_source_service as css
from app.services.circle_source_service import _Diff, _Plan
from tests.factories import make_tenant


def _code(exc: pytest.ExceptionInfo) -> str:
    detail = exc.value.detail
    return detail.get("code") if isinstance(detail, dict) else str(detail)


def test_sync_add_limit_blocks_an_automated_ballooning_through_write_diffs(db):
    """Der Schreib-Chokepoint lehnt ab, auch für actor=None (automatischer Abgleich), und schreibt
    dabei keine Mitgliedschaft."""
    tenant = make_tenant(db, "L1-O1 Limit")
    source = CircleSource(tenant_id=tenant.id, kind=css.KIND_COLUMN)
    circle = Circle(tenant_id=tenant.id, name="Technik")
    db.add_all([source, circle])
    db.flush()
    circle.source_id = source.id

    # Eine einzige Quelle wollte dem Kreis MAX_ADDED_PER_SYNC + 1 Personen auf einmal geben.
    diff = _Diff(circle=circle, plan=_Plan(circle, None, None, set()), added=set(range(1, css.MAX_ADDED_PER_SYNC + 2)))
    assert diff.changed

    with pytest.raises(HTTPException) as exc:
        css.write_diffs(db, source, [diff], actor=None, reason="list_imported", audit_changes=False, notify=False)
    assert exc.value.status_code == 409
    assert _code(exc) == "circle_sync_limit"

    members = db.scalar(select(func.count()).select_from(CircleMember).where(CircleMember.circle_id == circle.id))
    assert members == 0


def test_sync_add_limit_allows_changes_up_to_the_ceiling():
    """Genau an der Decke bleibt zulässig; erst darüber greift die Grenze - normale Lesekreise bleiben
    unberührt."""
    at_limit = _Diff(circle=None, plan=_Plan(None, None, "Kreis", set()), added=set(range(css.MAX_ADDED_PER_SYNC)), created=True)
    css._enforce_sync_add_limit([at_limit])  # kein Fehler

    over = _Diff(circle=None, plan=_Plan(None, None, "Kreis", set()), added=set(range(css.MAX_ADDED_PER_SYNC + 1)), created=True)
    with pytest.raises(HTTPException):
        css._enforce_sync_add_limit([over])
