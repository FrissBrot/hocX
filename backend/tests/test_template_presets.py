"""Protokollvorlagen-Presets (Einrichtung 1.11, E3): Vorlage mit Traktanden in der Vereinssprache,
Hauptzyklus als Vorgabe, Rechte und Mandantengrenze."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import templates as routes
from app.api.routes import cycle_configs as cycle_routes
from app.documents.strings import text
from app.models.entities import CycleConfig, TemplateElement
from app.schemas.cycle_config import CycleConfigCreate
from app.services.setup.template_presets import PRESETS
from tests.factories import make_current_user, make_tenant


@pytest.mark.parametrize("preset", sorted(PRESETS))
def test_preset_creates_template_with_items(db, preset):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    created = routes.create_template_from_preset(routes.TemplatePresetCreate(), preset, db=db, user=admin)
    assert created.name == text("de", f"setupPresets.{preset}.name")
    rows = db.scalars(select(TemplateElement).join(routes.Template, routes.Template.id == TemplateElement.template_id)
                      .where(routes.Template.public_id == created.public_id).order_by(TemplateElement.sort_index)).all()
    assert [row.section_name for row in rows] == [text("de", f"setupPresets.items.{item.key}") for item in PRESETS[preset]]
    # Elemente lassen sich wie gewohnt lesen (Blöcke gültig)
    elements = routes.list_template_elements(created.public_id, db=db, user=admin)
    assert len(elements) == len(PRESETS[preset])


def test_preset_uses_club_language_and_primary_cycle(db):
    tenant = make_tenant(db)
    tenant.default_language = "fr"
    db.flush()
    admin = make_current_user(tenant.id, role="admin")
    cycle = cycle_routes.create_cycle_config(CycleConfigCreate(name="Scharjahr", reset_month=7, reset_day=31), db=db, user=admin)
    created = routes.create_template_from_preset(routes.TemplatePresetCreate(), "gv", db=db, user=admin)
    assert created.name == text("fr", "setupPresets.gv.name")
    internal_cycle = db.scalar(select(CycleConfig.id).where(CycleConfig.public_id == cycle.public_id))
    template = db.scalar(select(routes.Template).where(routes.Template.public_id == created.public_id))
    assert template.cycle_config_id == internal_cycle


def test_preset_rights_and_foreign_cycle(db):
    tenant, foreign = make_tenant(db), make_tenant(db, "Fremd")
    with pytest.raises(HTTPException) as denied:
        routes.create_template_from_preset(routes.TemplatePresetCreate(), "leer", db=db, user=make_current_user(tenant.id, role="reader"))
    assert denied.value.status_code == 403
    foreign_admin = make_current_user(foreign.id, role="admin")
    foreign_cycle = cycle_routes.create_cycle_config(CycleConfigCreate(name="Fremd"), db=db, user=foreign_admin)
    with pytest.raises(HTTPException) as missing:
        routes.create_template_from_preset(
            routes.TemplatePresetCreate(cycle_config_id=foreign_cycle.public_id), "leer", db=db, user=make_current_user(tenant.id, role="admin")
        )
    assert missing.value.status_code == 404
    with pytest.raises(HTTPException):
        routes.create_template_from_preset(
            routes.TemplatePresetCreate(cycle_config_id=uuid.uuid4()), "leer", db=db, user=make_current_user(tenant.id, role="admin")
        )
