"""«Design ändern» im Protokoll (Designer D4, 1.15): geltende Gestaltung über die Sitzungsvorlage,
Rechte (eigene / geteilte / hocX-Gestaltung), Kopie «nur für diese Sitzungsvorlage», fremder und
eigener Entwurf, Mandantentrennung, Doppelklick auf «Eigene Gestaltung» (F-130)."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.routes import document_studio as studio
from app.documents import session_design, template_service
from app.models import DocumentTemplate, DocumentTemplateAssignment
from tests.factories import make_app_user, make_current_user, make_protocol, make_template, make_tenant

CONTENT = {
    "masters": [{"id": "default"}],
    "body": [
        {"type": "text", "id": "title", "role": "title", "content": {"default": [{"t": "text", "v": "Protokoll"}]}},
        {"type": "data_block", "id": "todos", "component": "todo_table"},
        {"type": "divider", "id": "line"},
    ],
}


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", lambda: None)


@pytest.fixture
def world(db):
    tenant = make_tenant(db, "Design-Verein")
    other = make_tenant(db, "Anderer Verein")
    users = {role: make_app_user(db, email=f"{role}@d4.example", tenant_id=tenant.id, role_code=role) for role in ("reader", "writer", "admin")}
    second_writer = make_app_user(db, email="writer2@d4.example", tenant_id=tenant.id, role_code="writer")
    foreign = make_app_user(db, email="admin@anders.example", tenant_id=other.id, role_code="admin")
    vorstand = make_template(db, tenant.id, name="Vorstand")
    tk = make_template(db, tenant.id, name="TK")
    protocol = make_protocol(db, tenant.id, vorstand.id, protocol_number="D4-1", protocol_date=date(2026, 12, 10))
    return {
        "tenant": tenant,
        "vorstand": vorstand,
        "tk": tk,
        "protocol": protocol,
        "reader": make_current_user(tenant.id, role="reader", user_id=users["reader"].id),
        "writer": make_current_user(tenant.id, role="writer", user_id=users["writer"].id),
        "writer2": make_current_user(tenant.id, role="writer", user_id=second_writer.id),
        "admin": make_current_user(tenant.id, role="admin", user_id=users["admin"].id),
        "foreign": make_current_user(other.id, role="admin", user_id=foreign.id),
    }


def _get(db, world, user="writer"):
    return studio.get_protocol_design(world["protocol"].public_id, db=db, user=world[user])


def _apply(db, world, panel, *, scope, user="writer", changes=None, copy_name=None):
    body = studio.ProtocolDesignApply(
        template_id=panel.design.template_id,
        scope=scope,
        changes=session_design.QuickChanges(**(changes if changes is not None else {"appearance_base": "alpin"})),
        copy_name=copy_name,
    )
    return studio.apply_protocol_design(world["protocol"].public_id, body, db=db, user=world[user])


def _shared_design(db, world):
    """Eigene Gestaltung, zugewiesen an Vorstand und TK (geteilt)."""
    created = studio.create_document_template(studio.TemplateCreate(name="Gemeinsam", document_type="protocol", content=CONTENT), db=db, user=world["admin"])
    studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    for session in (world["vorstand"], world["tk"]):
        studio.set_document_template_assignment(
            studio.AssignmentWrite(document_type="protocol", protocol_template_id=session.public_id, template_id=created.id), db=db, user=world["admin"]
        )
    return created


def test_system_design_only_via_copy_for_this_session_template(db, world):
    panel = _get(db, world)
    assert panel.session_template.name == "Vorstand" and panel.design.editable is False
    assert panel.can_apply is False and panel.can_customize is True and panel.draft == "none"
    assert {ref.name for ref in panel.design.used_in} == {"Vorstand", "TK"}

    with pytest.raises(HTTPException) as excinfo:
        _apply(db, world, panel, scope="design")
    assert excinfo.value.status_code == 422

    section = panel.sections[0].id
    applied = _apply(db, world, panel, scope="session", copy_name="Vorstand – Protokoll", changes={"appearance_base": "alpin", "primary": "#2f5f9e", "sections": {section: False}})
    assert applied.design.owned and applied.design.template_name == "Vorstand – Protokoll"
    assert applied.can_apply and applied.can_customize is False
    overrides = applied.content["settings"]["brand_overrides"]
    assert overrides["appearance_base"] == "alpin" and overrides["primary"] == "#2f5f9e" and overrides["heading"] == "#2f5f9e"
    assert next(item for item in applied.sections if item.id == section).enabled is False
    # Veröffentlicht (kein Entwurf übrig), TK behält die hocX-Gestaltung
    template = db.scalar(select(DocumentTemplate).where(DocumentTemplate.public_id == applied.design.template_id))
    assert template_service.draft_revision(db, template) is None and template.published_revision_id is not None
    tk_design = next(item for item in studio.list_session_designs(world["tk"].public_id, db=db, user=world["reader"]) if item.document_type == "protocol")
    assert tk_design.template_id == panel.design.template_id

    # Danach genügt templates.edit für die eigene Gestaltung
    again = _apply(db, world, applied, scope="design", changes={"appearance_base": None})
    assert again.content["settings"]["brand_overrides"]["appearance_base"] is None and again.design.template_id == applied.design.template_id


def test_shared_design_needs_settings_manage_or_a_copy(db, world):
    shared = _shared_design(db, world)
    panel = _get(db, world)
    assert panel.design.template_id == shared.id and not panel.design.owned
    assert panel.can_apply is False and panel.can_customize is True
    with pytest.raises(HTTPException) as excinfo:
        _apply(db, world, panel, scope="design")
    assert excinfo.value.status_code == 403

    as_admin = _get(db, world, "admin")
    assert as_admin.can_apply is True
    applied = _apply(db, world, as_admin, scope="design", user="admin")
    assert applied.design.template_id == shared.id and applied.content["settings"]["brand_overrides"]["appearance_base"] == "alpin"

    # Schreibende gehen den Weg «nur für diese Sitzungsvorlage»
    copy = _apply(db, world, panel, scope="session", copy_name="Nur Vorstand", changes={"primary": "#b4413c"})
    assert copy.design.owned and copy.design.template_id != shared.id
    # Die Kopie trägt den geltenden Stand weiter (Stil von eben) plus die neue Farbe
    assert copy.content["settings"]["brand_overrides"]["appearance_base"] == "alpin"
    assert copy.content["settings"]["brand_overrides"]["primary"] == "#b4413c"


def test_foreign_draft_blocks_own_draft_is_published(db, world):
    shared = _shared_design(db, world)
    changed = {**CONTENT, "body": CONTENT["body"][:1]}
    studio.save_document_template_draft(shared.id, studio.DraftSave(content=changed), db=db, user=world["writer2"])

    as_admin = _get(db, world, "admin")
    assert as_admin.draft == "foreign" and as_admin.can_apply is False
    # Inhalt des fremden Entwurfs wird nicht gezeigt (veröffentlichte Fassung)
    assert len(as_admin.content["body"]) == 3
    with pytest.raises(HTTPException) as excinfo:
        _apply(db, world, as_admin, scope="design", user="admin")
    assert excinfo.value.status_code == 409 and excinfo.value.detail["code"] == "foreignDraft"
    # Kopie für die Sitzungsvorlage bleibt möglich: ohne den fremden Entwurf
    copy = _apply(db, world, _get(db, world), scope="session", copy_name="Vorstand eigen")
    assert len(copy.content["body"]) == 3

    # Eigener Entwurf: Panel startet davon und veröffentlicht ihn mit
    studio.discard_document_template_draft(shared.id, db=db, user=world["admin"])
    studio.set_document_template_assignment(
        studio.AssignmentWrite(document_type="protocol", protocol_template_id=world["vorstand"].public_id, template_id=shared.id), db=db, user=world["admin"]
    )
    studio.save_document_template_draft(shared.id, studio.DraftSave(content=changed), db=db, user=world["admin"])
    own = _get(db, world, "admin")
    assert own.draft == "own" and len(own.content["body"]) == 1
    applied = _apply(db, world, own, scope="design", user="admin")
    assert applied.draft == "none" and len(applied.content["body"]) == 1


def test_draft_changed_by_someone_else_stays_shared_when_the_creator_saves_again(db, world):
    shared = _shared_design(db, world)
    changed = {**CONTENT, "body": CONTENT["body"][:1]}
    # A legt den Entwurf an, B ändert ihn, danach speichert A wieder
    studio.save_document_template_draft(shared.id, studio.DraftSave(content=CONTENT), db=db, user=world["admin"])
    assert _get(db, world, "admin").draft == "own"
    studio.save_document_template_draft(shared.id, studio.DraftSave(content=changed), db=db, user=world["writer2"])
    studio.save_document_template_draft(shared.id, studio.DraftSave(content=CONTENT), db=db, user=world["admin"])

    as_admin = _get(db, world, "admin")
    assert as_admin.draft == "shared" and as_admin.can_apply is False
    # Der Entwurf wird nicht als «eigener» mitveröffentlicht
    assert len(as_admin.content["body"]) == 3
    with pytest.raises(HTTPException) as excinfo:
        _apply(db, world, as_admin, scope="design", user="admin")
    assert excinfo.value.status_code == 409 and excinfo.value.detail["code"] == "foreignDraft"
    assert _get(db, world, "writer2").draft == "foreign"

    # Nach dem Verwerfen ist wieder alles frei, ein neuer Entwurf ist wieder «eigen»
    studio.discard_document_template_draft(shared.id, db=db, user=world["admin"])
    studio.save_document_template_draft(shared.id, studio.DraftSave(content=changed), db=db, user=world["admin"])
    assert _get(db, world, "admin").draft == "own"


def test_stale_panel_and_unknown_sections_conflict(db, world):
    panel = _get(db, world)
    _apply(db, world, panel, scope="session", copy_name="Eigen")
    # Das Panel kennt noch die hocX-Gestaltung
    with pytest.raises(HTTPException) as excinfo:
        _apply(db, world, panel, scope="session", copy_name="Eigen")
    assert excinfo.value.status_code == 409 and excinfo.value.detail["code"] == "designChanged"
    fresh = _get(db, world)
    with pytest.raises(HTTPException) as excinfo:
        _apply(db, world, fresh, scope="design", changes={"sections": {"gibt-es-nicht": False}})
    assert excinfo.value.status_code == 409


def test_rights_and_tenant_isolation(db, world):
    with pytest.raises(HTTPException) as excinfo:
        _get(db, world, "reader")
    assert excinfo.value.status_code == 403
    with pytest.raises(HTTPException) as excinfo:
        _get(db, world, "foreign")
    assert excinfo.value.status_code == 404
    panel = _get(db, world)
    with pytest.raises(HTTPException) as excinfo:
        _apply(db, world, panel, scope="session", user="foreign", copy_name="X")
    assert excinfo.value.status_code == 404


def test_customize_twice_keeps_one_copy_and_skips_open_drafts(db, world):
    """F-130: zweiter Aufruf (Doppelklick) findet die Kopie des ersten; die Kopie nimmt die
    veröffentlichte Fassung, nicht einen offenen Entwurf."""
    shared = _shared_design(db, world)
    studio.save_document_template_draft(shared.id, studio.DraftSave(content={**CONTENT, "body": []}), db=db, user=world["writer2"])
    body = studio.SessionDesignCustomize(name="Vorstand – Protokoll")
    first = studio.customize_session_design(world["vorstand"].public_id, "protocol", body, db=db, user=world["writer"])
    second = studio.customize_session_design(world["vorstand"].public_id, "protocol", body, db=db, user=world["writer"])
    assert first.id == second.id
    assert len(first.content["body"]) == 3
    copies = db.scalar(select(func.count()).select_from(DocumentTemplate).where(DocumentTemplate.tenant_id == world["tenant"].id, DocumentTemplate.name == "Vorstand – Protokoll"))
    assert copies == 1
    assert db.scalar(select(func.count()).select_from(DocumentTemplateAssignment).where(DocumentTemplateAssignment.protocol_template_id == world["vorstand"].id)) >= 1


def test_system_design_assigned_only_to_this_session_template_is_copied_not_changed(db, world):
    """Security-Review D4: eine Vorlage von hocX, die allein dieser Sitzungsvorlage zugewiesen ist,
    gilt nicht als «eigene» Gestaltung - «So übernehmen» legt eine Kopie an."""
    system = _get(db, world).design
    studio.set_document_template_assignment(
        studio.AssignmentWrite(document_type="protocol", protocol_template_id=world["vorstand"].public_id, template_id=system.template_id), db=db, user=world["admin"]
    )
    panel = _get(db, world)
    assert panel.design.template_id == system.template_id and panel.design.owned is False and panel.can_apply is False
    template = db.scalar(select(DocumentTemplate).where(DocumentTemplate.public_id == system.template_id))
    published_before = template.published_revision_id
    applied = _apply(db, world, panel, scope="session", copy_name="Vorstand eigen")
    assert applied.design.template_id != system.template_id and applied.design.owned
    db.refresh(template)
    assert template.published_revision_id == published_before
    assert template_service.draft_revision(db, template) is None
