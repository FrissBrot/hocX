"""Hauptzyklus je Mandant (1.11, Migration 0511): der erste Zyklus wird Hauptzyklus, genau einer
bleibt markiert, wechselbar, und der Hauptzyklus lässt sich nicht löschen, solange es andere gibt."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import cycle_configs as routes
from app.models.entities import CycleConfig
from app.schemas.cycle_config import CycleConfigCreate
from tests.factories import make_current_user, make_tenant


def _primaries(db, tenant_id: int) -> list[str]:
    return list(db.scalars(select(CycleConfig.name).where(CycleConfig.tenant_id == tenant_id, CycleConfig.is_primary.is_(True))))


def test_first_cycle_becomes_primary_and_stays_unique(db):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    first = routes.create_cycle_config(CycleConfigCreate(name="Scharjahr", reset_month=7, reset_day=31), db=db, user=admin)
    second = routes.create_cycle_config(CycleConfigCreate(name="Kalenderjahr"), db=db, user=admin)
    assert first.is_primary is True and second.is_primary is False
    assert _primaries(db, tenant.id) == ["Scharjahr"]
    # Liste: Hauptzyklus zuerst
    assert [c.name for c in routes.list_cycle_configs(db=db, user=admin)] == ["Scharjahr", "Kalenderjahr"]

    third = routes.create_cycle_config(CycleConfigCreate(name="Saison", reset_month=6, reset_day=30, is_primary=True), db=db, user=admin)
    assert third.is_primary is True
    assert _primaries(db, tenant.id) == ["Saison"]


def test_switching_primary_and_delete_guard(db):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    first = routes.create_cycle_config(CycleConfigCreate(name="A"), db=db, user=admin)
    second = routes.create_cycle_config(CycleConfigCreate(name="B"), db=db, user=admin)

    with pytest.raises(HTTPException) as blocked:
        routes.delete_cycle_config(first.public_id, db=db, user=admin)
    assert blocked.value.status_code == 409 and blocked.value.detail["code"] == "primary_cycle"

    switched = routes.set_primary_cycle_config(second.public_id, db=db, user=admin)
    assert switched.is_primary is True
    assert _primaries(db, tenant.id) == ["B"]

    routes.delete_cycle_config(first.public_id, db=db, user=admin)
    # Der einzige (Haupt-)Zyklus darf gelöscht werden
    routes.delete_cycle_config(second.public_id, db=db, user=admin)
    assert _primaries(db, tenant.id) == []


def test_set_primary_needs_templates_manage_and_own_tenant(db):
    tenant, foreign = make_tenant(db), make_tenant(db, "Fremd")
    admin = make_current_user(tenant.id, role="admin")
    cycle = routes.create_cycle_config(CycleConfigCreate(name="A"), db=db, user=admin)
    with pytest.raises(HTTPException) as denied:
        routes.set_primary_cycle_config(cycle.public_id, db=db, user=make_current_user(tenant.id, role="reader"))
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as missing:
        routes.set_primary_cycle_config(cycle.public_id, db=db, user=make_current_user(foreign.id, role="admin"))
    assert missing.value.status_code == 404


def test_unique_index_prevents_two_primaries(db):
    from sqlalchemy.exc import IntegrityError

    tenant = make_tenant(db)
    db.add(CycleConfig(tenant_id=tenant.id, name="X", reset_month=12, reset_day=31, is_primary=True))
    db.flush()
    nested = db.begin_nested()
    db.add(CycleConfig(tenant_id=tenant.id, name="Y", reset_month=12, reset_day=31, is_primary=True))
    with pytest.raises(IntegrityError):
        db.flush()
    nested.rollback()
