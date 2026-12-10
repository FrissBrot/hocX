"""Routen Document Studio: Vorlagen-Lebenszyklus (Entwurf, Autosave mit Konflikterkennung,
Veröffentlichung, Unveränderlichkeit, Vergleich, Wiederherstellung, Archiv), Systemvorlagen,
Zuweisungen und Prioritätsregel, Brand-Profile, Assets, Komponenten, Rechte, Mandantentrennung."""
from __future__ import annotations

import asyncio
import io
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from starlette.datastructures import Headers, UploadFile

from app.api.routes import document_studio as studio
from app.api.routes import documents as routes
from app.documents import template_service
from app.documents.service import DocumentRequest
from app.models import DocumentTemplate, DocumentTemplateRevision
from tests.factories import make_app_user, make_current_user, make_element_definition, make_protocol, make_template, make_template_element, make_tenant
from tests.render_helpers import render_now

SIMPLE = {"masters": [{"id": "default"}], "body": [{"type": "text", "id": "t", "content": {"default": [{"t": "text", "v": "Erster Stand"}]}}]}


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", lambda: None)


@pytest.fixture
def world(db):
    tenant = make_tenant(db, "Studio-Verein")
    other = make_tenant(db, "Fremder Verein")
    users = {role: make_app_user(db, email=f"{role}@studio.example", tenant_id=tenant.id, role_code=role) for role in ("reader", "writer", "admin")}
    foreign = make_app_user(db, email="admin@fremd.example", tenant_id=other.id, role_code="admin")
    protocol_template = make_template(db, tenant.id, name="Vorstand")
    protocol = make_protocol(db, tenant.id, protocol_template.id, protocol_number="S-1", protocol_date=date(2026, 6, 1))
    return {
        "tenant": tenant,
        "protocol_template": protocol_template,
        "protocol": protocol,
        "reader": make_current_user(tenant.id, role="reader", user_id=users["reader"].id),
        "writer": make_current_user(tenant.id, role="writer", user_id=users["writer"].id),
        "admin": make_current_user(tenant.id, role="admin", user_id=users["admin"].id),
        "foreign": make_current_user(other.id, role="admin", user_id=foreign.id),
    }


def _create(db, world, **extra):
    body = studio.TemplateCreate(name="Mein Protokoll", document_type="protocol", content=SIMPLE, **extra)
    return studio.create_document_template(body, db=db, user=world["writer"])


def test_template_lifecycle(db, world):
    created = _create(db, world)
    assert created.origin == "tenant" and created.draft_revision.revision_no == 1 and created.published_revision is None
    assert created.editable and not created.is_default

    lock = created.draft_revision.lock_version
    changed = {**SIMPLE, "body": [{"type": "text", "id": "t", "content": {"default": [{"t": "text", "v": "Zweiter Stand"}]}}]}
    saved = studio.save_document_template_draft(created.id, studio.DraftSave(content=changed, lock_version=lock), db=db, user=world["writer"])
    assert saved.revision.lock_version == lock + 1 and saved.diagnostics == []
    with pytest.raises(HTTPException) as excinfo:
        studio.save_document_template_draft(created.id, studio.DraftSave(content=SIMPLE, lock_version=lock), db=db, user=world["writer"])
    assert excinfo.value.status_code == 409 and excinfo.value.detail["lock_version"] == lock + 1

    with pytest.raises(HTTPException) as excinfo:
        studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["writer"])
    assert excinfo.value.status_code == 403
    published = studio.publish_document_template(created.id, studio.PublishBody(note="v1"), db=db, user=world["admin"])
    assert published.published_revision.revision_no == 1 and published.draft_revision is None

    # Veröffentlichte Revision ist unveränderlich (DB-Trigger)
    revision = db.scalar(select(DocumentTemplateRevision).where(DocumentTemplateRevision.public_id == published.published_revision.id))
    savepoint = db.begin_nested()
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE document_template_revision SET content_json = '{}'::jsonb WHERE id = :id"), {"id": revision.id})
    savepoint.rollback()

    # Neuer Entwurf, zweite Veröffentlichung, Vergleich und Wiederherstellung
    studio.save_document_template_draft(created.id, studio.DraftSave(content=SIMPLE), db=db, user=world["writer"])
    second = studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    revisions = studio.list_document_template_revisions(created.id, db=db, user=world["reader"])
    assert [(item.revision_no, item.status) for item in revisions] == [(2, "published"), (1, "superseded")]
    diff = studio.compare_document_template_revisions(created.id, from_revision=revisions[1].id, to_revision=revisions[0].id, db=db, user=world["reader"])
    # Rich Text ist eine Liste: nur das Feld, keine Alt-/Neuwerte
    assert diff["nodes"] == [{"change": "modified", "node_id": "t", "type": "text", "name": None, "area": "body", "fields": ["content"], "values": []}]
    restored = studio.restore_document_template_revision(created.id, revisions[1].id, db=db, user=world["writer"])
    assert restored.draft_revision.revision_no == 3 and restored.content["body"][0]["content"]["default"][0]["v"] == "Zweiter Stand"
    discarded = studio.discard_document_template_draft(created.id, db=db, user=world["writer"])
    assert discarded.draft_revision is None and second.published_revision.revision_no == 2


def test_readers_only_see_the_published_revision(db, world):
    """STUDIO-018: Leser sehen weder Inhalt noch Revision eines Entwurfs."""
    created = _create(db, world)
    published = studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    changed = {**SIMPLE, "body": [{"type": "text", "id": "t", "content": {"default": [{"t": "text", "v": "Geheimer Entwurf"}]}}]}
    draft = studio.save_document_template_draft(created.id, studio.DraftSave(content=changed), db=db, user=world["writer"]).revision

    as_reader = studio.get_document_template(created.id, db=db, user=world["reader"])
    assert as_reader.working_revision_id == published.published_revision.id
    assert as_reader.content["body"][0]["content"]["default"][0]["v"] == "Erster Stand"
    assert [item.status for item in studio.list_document_template_revisions(created.id, db=db, user=world["reader"])] == ["published"]
    with pytest.raises(HTTPException) as excinfo:
        studio.get_document_template_revision(created.id, draft.id, db=db, user=world["reader"])
    assert excinfo.value.status_code == 404
    with pytest.raises(HTTPException) as excinfo:
        studio.compare_document_template_revisions(created.id, from_revision=published.published_revision.id, to_revision=draft.id, db=db, user=world["reader"])
    assert excinfo.value.status_code == 404

    as_writer = studio.get_document_template(created.id, db=db, user=world["writer"])
    assert as_writer.working_revision_id == draft.id and as_writer.content["body"][0]["content"]["default"][0]["v"] == "Geheimer Entwurf"
    assert studio.get_document_template_revision(created.id, draft.id, db=db, user=world["writer"])["revision"]["status"] == "draft"


def test_invalid_layout_is_never_saved(db, world):
    created = _create(db, world)
    with pytest.raises(HTTPException) as excinfo:
        studio.save_document_template_draft(created.id, studio.DraftSave(content={"masters": [{"id": "default"}], "body": [{"type": "text", "id": "a"}, {"type": "text", "id": "a"}]}), db=db, user=world["writer"])
    assert excinfo.value.status_code == 422 and excinfo.value.detail["code"] == "duplicateId"
    with pytest.raises(HTTPException) as excinfo:
        studio.save_document_template_draft(created.id, studio.DraftSave(content={"body": [{"type": "script", "id": "x"}]}), db=db, user=world["writer"])
    assert excinfo.value.status_code == 422 and excinfo.value.detail["code"] == "schema"


def test_publish_is_blocked_by_errors(db, world):
    broken = {"masters": [{"id": "default"}], "body": [{"type": "data_block", "id": "x", "component": "todo_table", "params": {"status": "kaputt"}}]}
    created = studio.create_document_template(studio.TemplateCreate(name="Kaputt", document_type="todos", content=broken), db=db, user=world["writer"])
    assert [item["code"] for item in created.diagnostics] == ["invalidParams"]
    with pytest.raises(HTTPException) as excinfo:
        studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    assert excinfo.value.status_code == 422 and excinfo.value.detail["diagnostics"][0]["node_id"] == "x"


def test_system_templates_are_read_only_and_copyable(db, world):
    system = db.query(DocumentTemplate).filter(DocumentTemplate.system_key == "protocol_formal").one()
    listed = {item.system_key: item for item in studio.list_document_templates(document_type="protocol", include_archived=False, db=db, user=world["reader"])}
    assert set(listed) >= {"protocol_standard", "protocol_formal", "protocol_compact", "protocol_short", "protocol_decisions"}
    assert listed["protocol_standard"].is_default and not listed["protocol_formal"].editable
    with pytest.raises(HTTPException) as excinfo:
        studio.save_document_template_draft(system.public_id, studio.DraftSave(content=SIMPLE), db=db, user=world["admin"])
    assert excinfo.value.status_code == 403
    copy = studio.duplicate_document_template(system.public_id, studio.DuplicateBody(name="Unser Protokoll"), db=db, user=world["writer"])
    assert copy.origin == "copy" and copy.source_system_key == "protocol_formal" and copy.editable
    assert copy.content == template_service.revision_content(template_service.published_revision(db, system)).model_dump(mode="json")


def test_tenant_isolation(db, world):
    created = _create(db, world)
    with pytest.raises(HTTPException) as excinfo:
        studio.get_document_template(created.id, db=db, user=world["foreign"])
    assert excinfo.value.status_code == 404
    with pytest.raises(HTTPException):
        studio.save_document_template_draft(created.id, studio.DraftSave(content=SIMPLE), db=db, user=world["foreign"])
    assert all(item.id != created.id for item in studio.list_document_templates(document_type=None, include_archived=True, db=db, user=world["foreign"]))
    brands = studio.list_document_brands(include_archived=False, db=db, user=world["admin"])
    with pytest.raises(HTTPException) as excinfo:
        studio.get_document_brand(brands[0].id, db=db, user=world["foreign"])
    assert excinfo.value.status_code == 404
    # Fremde Asset-ID im eigenen Brand-Profil wird abgelehnt
    with pytest.raises(HTTPException) as excinfo:
        studio.create_document_brand(studio.BrandCreate(name="X", tokens={"assets": {"logo": "0192f0aa-0000-7000-8000-00000000abcd"}}), db=db, user=world["admin"])
    assert excinfo.value.status_code == 422


def test_tenant_isolation_of_assets_components_assignments_and_revisions(db, world):
    """STUDIO-020: Fremde IDs für Assets, Komponenten, Zuweisungen und Revisionen ergeben 404/422,
    nie Zugriff auf Daten eines anderen Mandanten."""
    from app.models import DocumentAsset

    asset = DocumentAsset(tenant_id=world["tenant"].id, kind="image", category="image", name="Bild", storage_path="document_assets/x.png", mime_type="image/png")
    db.add(asset)
    db.flush()
    foreign = world["foreign"]
    for call in (
        lambda: studio.get_document_asset_content(asset.public_id, db=db, user=foreign),
        lambda: studio.get_document_asset_references(asset.public_id, db=db, user=foreign),
        lambda: studio.delete_document_asset(asset.public_id, db=db, user=foreign),
    ):
        with pytest.raises(HTTPException) as excinfo:
            call()
        assert excinfo.value.status_code == 404
    assert db.get(DocumentAsset, asset.id) is not None

    component = studio.create_document_component(studio.ComponentWrite(name="Kopf", node={"type": "spacer", "id": "s"}), db=db, user=world["writer"])
    for call in (
        lambda: studio.update_document_component(component.id, studio.ComponentWrite(name="Fremd"), db=db, user=foreign),
        lambda: studio.delete_document_component(component.id, db=db, user=foreign),
    ):
        with pytest.raises(HTTPException) as excinfo:
            call()
        assert excinfo.value.status_code == 404
    assert all(item.id != component.id for item in studio.list_document_components(db=db, user=foreign))

    # Zuweisung mit Protokollvorlage eines anderen Mandanten
    with pytest.raises(HTTPException) as excinfo:
        studio.set_document_template_assignment(studio.AssignmentWrite(document_type="protocol", protocol_template_id=world["protocol_template"].public_id), db=db, user=foreign)
    assert excinfo.value.status_code in (404, 422)

    created = _create(db, world)
    revisions = studio.list_document_template_revisions(created.id, db=db, user=world["writer"])
    with pytest.raises(HTTPException) as excinfo:
        studio.restore_document_template_revision(created.id, revisions[0].id, db=db, user=foreign)
    assert excinfo.value.status_code == 404
    with pytest.raises(HTTPException) as excinfo:
        studio.get_document_template_revision(created.id, revisions[0].id, db=db, user=foreign)
    assert excinfo.value.status_code == 404

    # Verweis auf die Komponente eines anderen Mandanten wird nicht aufgelöst
    alien = studio.create_document_component(studio.ComponentWrite(name="Fremd", node={"type": "spacer", "id": "f"}), db=db, user=foreign)
    referencing = {**SIMPLE, "body": [{"type": "component_ref", "id": "r", "component_id": str(alien.id)}]}
    saved = studio.save_document_template_draft(created.id, studio.DraftSave(content=referencing), db=db, user=world["writer"])
    assert [(item["node_id"], item["severity"]) for item in saved.diagnostics] == [("r", "error")]


def test_roles(db, world):
    with pytest.raises(HTTPException) as excinfo:
        _create(db, {**world, "writer": world["reader"]})
    assert excinfo.value.status_code == 403
    reader = studio.get_capabilities(user=world["reader"], db=db)
    assert reader["export"] and not reader["edit_templates"] and not reader["publish_templates"] and not reader["manage_brand"]
    assert studio.get_capabilities(user=world["admin"], db=db)["publish_templates"] is True
    with pytest.raises(HTTPException) as excinfo:
        studio.create_document_brand(studio.BrandCreate(name="X"), db=db, user=world["writer"])
    assert excinfo.value.status_code == 403


def test_brand_of_published_template_requires_publish_right(db, world):
    """STUDIO-003: Das Brand-Profil einer veröffentlichten Vorlage wirkt sofort auf Exporte -
    ändern darf es nur, wer auch veröffentlichen darf."""
    created = _create(db, world)
    brand = studio.create_document_brand(studio.BrandCreate(name="Anders", preset="forest"), db=db, user=world["admin"])
    # Unveröffentlicht: Schreibrolle darf das Profil wählen
    assert studio.update_document_template(created.id, studio.TemplateMetaUpdate(brand_id=brand.id), db=db, user=world["writer"]).brand_id == brand.id
    studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    for body in (studio.TemplateMetaUpdate(clear_brand=True), studio.TemplateMetaUpdate(brand_id=brand.id)):
        with pytest.raises(HTTPException) as excinfo:
            studio.update_document_template(created.id, body, db=db, user=world["writer"])
        assert excinfo.value.status_code == 403
    # Name bleibt für die Schreibrolle änderbar
    assert studio.update_document_template(created.id, studio.TemplateMetaUpdate(name="Neu"), db=db, user=world["writer"]).name == "Neu"
    assert studio.update_document_template(created.id, studio.TemplateMetaUpdate(clear_brand=True), db=db, user=world["admin"]).brand_id is None


def test_brand_pinned_by_a_revision_cannot_be_deleted(db, world):
    """STUDIO-005: Eine mit «festhalten» veröffentlichte Revision verweist auf die
    Brand-Revision des damaligen Standardprofils; Löschen würde das Pinning still aufheben."""
    old_default = next(item for item in studio.list_document_brands(include_archived=False, db=db, user=world["admin"]) if item.is_default)
    created = _create(db, world)
    lock = created.draft_revision.lock_version
    studio.save_document_template_draft(created.id, studio.DraftSave(content=SIMPLE, lock_version=lock, brand_mode="pinned"), db=db, user=world["writer"])
    published = studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    assert published.published_revision.brand_mode == "pinned"
    studio.create_document_brand(studio.BrandCreate(name="Neu", is_default=True), db=db, user=world["admin"])
    with pytest.raises(HTTPException) as excinfo:
        studio.delete_document_brand(old_default.id, db=db, user=world["admin"])
    assert excinfo.value.status_code in (409, 422)
    revision = db.scalar(select(DocumentTemplateRevision).where(DocumentTemplateRevision.public_id == published.published_revision.id))
    assert revision.brand_revision_id is not None


def test_assignment_priority_and_export_uses_it(db, world):
    created = _create(db, world)
    studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    compact = db.query(DocumentTemplate).filter(DocumentTemplate.system_key == "protocol_compact").one()
    tenant_id = world["tenant"].id
    assert template_service.resolve_template(db, tenant_id, "protocol").source == "platform_default"
    studio.set_document_template_assignment(studio.AssignmentWrite(document_type="protocol", template_id=compact.public_id), db=db, user=world["admin"])
    assert template_service.resolve_template(db, tenant_id, "protocol").template.id == compact.id
    brand = studio.create_document_brand(studio.BrandCreate(name="Untergruppe", preset="forest"), db=db, user=world["admin"])
    studio.set_document_template_assignment(
        studio.AssignmentWrite(document_type="protocol", protocol_template_id=world["protocol_template"].public_id, template_id=created.id, brand_id=brand.id), db=db, user=world["admin"]
    )
    resolved = template_service.resolve_template(db, tenant_id, "protocol", protocol_template_id=world["protocol_template"].id)
    assert resolved.source == "protocol_template" and resolved.template.public_id == created.id
    result = render_now(DocumentRequest(protocol_id=world["protocol"].public_id), db=db, user=world["writer"])
    assert result.template_id == created.id
    explicit = render_now(DocumentRequest(protocol_id=world["protocol"].public_id, template_id=compact.public_id), db=db, user=world["writer"])
    assert explicit.template_id == compact.public_id
    with pytest.raises(HTTPException) as excinfo:
        studio.set_document_template_assignment(studio.AssignmentWrite(document_type="todos", template_id=compact.public_id), db=db, user=world["admin"])
    assert excinfo.value.status_code == 422
    assert {item.document_type for item in studio.list_document_template_assignments(db=db, user=world["reader"])} == {"protocol"}
    assert studio.set_document_template_assignment(studio.AssignmentWrite(document_type="protocol"), db=db, user=world["admin"]) is None
    assert template_service.resolve_template(db, tenant_id, "protocol").source == "platform_default"


def _protocol_template_assignment(db, world):
    created = _create(db, world)
    studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    brand = studio.create_document_brand(studio.BrandCreate(name="Untergruppe", preset="forest"), db=db, user=world["admin"])
    studio.set_document_template_assignment(
        studio.AssignmentWrite(document_type="protocol", protocol_template_id=world["protocol_template"].public_id, template_id=created.id, brand_id=brand.id), db=db, user=world["admin"]
    )
    return created, brand


def test_duplicating_a_protocol_template_keeps_its_pdf_assignment(db, world):
    """STUDIO-012: Die Kopie einer Protokollvorlage übernimmt PDF-Vorlage und Brand-Profil."""
    from app.models import DocumentTemplateAssignment
    from app.services.template_service import TemplateService

    created, brand = _protocol_template_assignment(db, world)
    copy = TemplateService().duplicate_template(db, world["protocol_template"].id, new_name="Vorstand (Kopie)", created_by=None)
    row = db.scalar(select(DocumentTemplateAssignment).where(DocumentTemplateAssignment.protocol_template_id == copy.id))
    assert row is not None and row.document_type == "protocol"
    resolved = template_service.resolve_template(db, world["tenant"].id, "protocol", protocol_template_id=copy.id)
    assert resolved.source == "protocol_template" and resolved.template.public_id == created.id
    assert row.brand_id == db.scalar(select(studio.DocumentBrand.id).where(studio.DocumentBrand.public_id == brand.id))


def test_deleting_an_assigned_template_keeps_the_brand_assignment(db, world):
    """STUDIO-019: Wie beim Archivieren bleibt das Brand-Profil einer Zuweisung erhalten."""
    created, brand = _protocol_template_assignment(db, world)
    studio.delete_document_template(created.id, db=db, user=world["admin"])
    rows = studio.list_document_template_assignments(db=db, user=world["reader"])
    kept = [row for row in rows if row.protocol_template_id == world["protocol_template"].public_id]
    assert len(kept) == 1 and kept[0].template_id is None and kept[0].brand_id == brand.id


def test_archive_and_delete_rules(db, world):
    created = _create(db, world)
    studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    render_now(DocumentRequest(protocol_id=world["protocol"].public_id, template_id=created.id), db=db, user=world["admin"])
    with pytest.raises(HTTPException) as excinfo:
        studio.delete_document_template(created.id, db=db, user=world["admin"])
    assert excinfo.value.status_code == 422
    archived = studio.archive_document_template(created.id, studio.ArchiveBody(archived=True), db=db, user=world["admin"])
    assert archived.status == "archived"
    assert all(item.id != created.id for item in studio.list_document_templates(document_type="protocol", include_archived=False, db=db, user=world["reader"]))
    unused = _create(db, world)
    studio.delete_document_template(unused.id, db=db, user=world["admin"])
    with pytest.raises(HTTPException):
        studio.get_document_template(unused.id, db=db, user=world["admin"])


def test_brand_revisions_conflicts_and_defaults(db, world):
    default = studio.list_document_brands(include_archived=False, db=db, user=world["admin"])[0]
    assert default.is_default and default.revision == 1
    same = studio.update_document_brand(default.id, studio.BrandUpdate(lock_version=default.lock_version, tokens=default.tokens), db=db, user=world["admin"])
    assert same.revision == 1  # unveränderte Tokens erzeugen keine Revision
    changed = studio.update_document_brand(default.id, studio.BrandUpdate(lock_version=same.lock_version, tokens={**default.tokens, "colors": {**default.tokens["colors"], "primary": "#A83F2F"}}), db=db, user=world["admin"])
    assert changed.revision == 2 and changed.tokens["colors"]["primary"] == "#A83F2F"
    with pytest.raises(HTTPException) as excinfo:
        studio.update_document_brand(default.id, studio.BrandUpdate(lock_version=same.lock_version, name="Alt"), db=db, user=world["admin"])
    assert excinfo.value.status_code == 409
    revisions = studio.list_document_brand_revisions(default.id, db=db, user=world["admin"])
    restored = studio.restore_document_brand_revision(default.id, revisions[-1].id, db=db, user=world["admin"])
    assert restored.revision == 3 and restored.tokens["colors"]["primary"] == default.tokens["colors"]["primary"]
    with pytest.raises(HTTPException):
        studio.archive_document_brand(default.id, studio.ArchiveBody(archived=True), db=db, user=world["admin"])
    second = studio.create_document_brand(studio.BrandCreate(name="Zweit", from_brand_id=default.id), db=db, user=world["admin"])
    promoted = studio.update_document_brand(second.id, studio.BrandUpdate(lock_version=second.lock_version, is_default=True), db=db, user=world["admin"])
    assert promoted.is_default and not studio.get_document_brand(default.id, db=db, user=world["admin"]).is_default


def test_asset_upload_validation_and_usage(db, world, monkeypatch):
    from PIL import Image

    from app import scanner

    async def clean(contents, **kwargs):
        return ["clean" for _ in contents]

    monkeypatch.setattr(scanner, "scan_many", clean)
    bad = UploadFile(io.BytesIO(b"#let x = 1"), filename="evil.typ")
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(studio.upload_document_asset(kind="image", category="logo", name=None, file=bad, db=db, user=world["admin"]))
    assert excinfo.value.status_code == 422
    buffer = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 10, 10)).save(buffer, format="PNG")
    upload = UploadFile(io.BytesIO(buffer.getvalue()), filename="logo.png", headers=Headers({"content-type": "image/png"}))
    asset = asyncio.run(studio.upload_document_asset(kind="image", category="logo", name="Logo", file=upload, db=db, user=world["admin"]))
    assert asset.category == "logo" and asset.width_px == 40
    brand = studio.list_document_brands(include_archived=False, db=db, user=world["admin"])[0]
    studio.update_document_brand(brand.id, studio.BrandUpdate(lock_version=brand.lock_version, tokens={**brand.tokens, "assets": {**brand.tokens["assets"], "logo": str(asset.id)}}), db=db, user=world["admin"])
    references = studio.get_document_asset_references(asset.id, db=db, user=world["admin"])
    assert references and references[0]["kind"] == "brand"
    with pytest.raises(HTTPException) as excinfo:
        studio.delete_document_asset(asset.id, db=db, user=world["admin"])
    assert excinfo.value.status_code == 422
    with pytest.raises(HTTPException):
        studio.get_document_asset_content(asset.id, db=db, user=world["foreign"])
    # Das Logo erscheint in der Vorschau einer Vorlage mit Logo-Kopf
    preview = asyncio.run(routes.preview_document(DocumentRequest(document_type="custom", data_mode="sample"), _ConnectedRequest(), max_pages=1, db=db, user=world["writer"]))
    assert preview.pages


def test_reusable_components(db, world):
    component = studio.create_document_component(studio.ComponentWrite(name="Briefkopf", node={"type": "text", "id": "k", "content": {"default": [{"t": "bind", "path": "organization.name"}]}}), db=db, user=world["writer"])
    content = {"masters": [{"id": "default"}], "body": [{"type": "component_ref", "id": "ref", "component_id": str(component.id)}]}
    created = studio.create_document_template(studio.TemplateCreate(name="Mit Komponente", document_type="custom", content=content), db=db, user=world["writer"])
    assert created.diagnostics == []
    preview = asyncio.run(routes.preview_document(DocumentRequest(document_type="custom", content=content, data_mode="sample"), _ConnectedRequest(), max_pages=1, db=db, user=world["writer"]))
    assert preview.diagnostics == []
    with pytest.raises(HTTPException) as excinfo:
        studio.delete_document_component(component.id, db=db, user=world["writer"])
    assert excinfo.value.status_code == 422
    with pytest.raises(HTTPException) as excinfo:
        studio.create_document_component(studio.ComponentWrite(name="Zirkel", node={"type": "component_ref", "id": "z", "component_id": str(component.id)}), db=db, user=world["writer"])
    assert excinfo.value.status_code == 422
    foreign = studio.create_document_template(studio.TemplateCreate(name="Fremd", document_type="custom", content=content), db=db, user=world["foreign"])
    assert [item["code"] for item in foreign.diagnostics] == ["componentNotFound"]


def test_catalog_and_thumbnail(db, world):
    catalog = studio.get_studio_catalog(db=db, user=world["reader"])
    assert {"node_types", "library", "data_components", "bindings", "document_types", "color_references", "fonts", "brand_presets"} <= set(catalog)
    # Schemas bleiben serverseitig (Validierung beim Speichern), der Katalog bleibt klein
    assert "content_schema" not in catalog and all("schema" not in meta for meta in catalog["node_types"].values())
    template = db.query(DocumentTemplate).filter(DocumentTemplate.system_key == "invitation_letter").one()
    response = asyncio.run(studio.get_document_template_thumbnail(template.public_id, db=db, user=world["reader"]))
    assert response.body.startswith(b"\x89PNG")


def test_builtin_fonts_for_the_canvas(db, world):
    response = studio.get_builtin_font("LiberationSans-Bold.ttf", user=world["reader"])
    assert response.media_type == "font/ttf" and len(response.body) > 10_000
    for name in ("../config.py", "NotoColorEmoji.ttf", "LiberationSans-Bold.otf", "Inter-Regular.ttf/../x"):
        with pytest.raises(HTTPException) as excinfo:
            studio.get_builtin_font(name, user=world["reader"])
        assert excinfo.value.status_code == 404


# --- STUDIO-015: Bibliothek ohne N+1, Thumbnails dauerhaft gecacht -----------------------------


def test_default_template_ids_match_the_per_type_resolution(db, world):
    from app.models import DocumentTemplateAssignment

    created = _create(db, world)
    template = db.query(DocumentTemplate).filter(DocumentTemplate.public_id == created.id).one()
    template_service.publish(db, template, user_id=None)
    db.add(DocumentTemplateAssignment(tenant_id=world["tenant"].id, document_type="protocol", document_template_id=template.id))
    db.flush()
    expected: dict[str, int] = {}
    for document_type in template_service.DOCUMENT_TYPES:
        try:
            expected[document_type] = template_service.resolve_template(db, world["tenant"].id, document_type).template.id
        except template_service.TemplateStateError:
            continue
    assert template_service.default_template_ids(db, world["tenant"].id) == expected


def test_library_query_count_does_not_grow_with_templates(db, world):
    from sqlalchemy import event

    def count_queries() -> int:
        statements: list[str] = []

        def record(*args, **kwargs):
            statements.append(args[2])

        connection = db.connection()
        event.listen(connection, "before_cursor_execute", record)
        try:
            studio.list_document_templates(document_type=None, include_archived=True, db=db, user=world["writer"])
        finally:
            event.remove(connection, "before_cursor_execute", record)
        return len(statements)

    _create(db, world)
    few = count_queries()
    for index in range(5):
        studio.create_document_template(studio.TemplateCreate(name=f"Weitere {index}", document_type="custom", content=SIMPLE), db=db, user=world["writer"])
    assert count_queries() == few


def test_thumbnail_is_cached_on_disk(db, world, monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    studio._THUMBNAILS.clear()
    template = db.query(DocumentTemplate).filter(DocumentTemplate.system_key == "invitation_letter").one()
    first = asyncio.run(studio.get_document_template_thumbnail(template.public_id, db=db, user=world["reader"]))
    files = list((tmp_path / studio.THUMBNAIL_DIR / f"tenant-{world['tenant'].id}").glob("*.png"))
    assert len(files) == 1 and files[0].read_bytes() == first.body

    # Neuer Prozess (leerer Speicher-Cache): kein erneutes Rendern
    studio._THUMBNAILS.clear()

    async def no_render(*args, **kwargs):
        raise AssertionError("Thumbnail wurde neu gerendert")

    monkeypatch.setattr(studio.get_renderer(), "render", no_render)
    second = asyncio.run(studio.get_document_template_thumbnail(template.public_id, db=db, user=world["reader"]))
    assert second.body == first.body


class _ConnectedRequest:
    """Stand-in für den Request der Vorschau-Route: der Client bleibt verbunden."""

    async def is_disconnected(self) -> bool:
        return False


def test_session_template_gets_its_own_design_and_writers_publish_it(db, world):
    """Vorlagen-Editor: eigene Gestaltung je Sitzungsdokument; sie gehört allein dieser
    Vorlage, Schreibende dürfen sie veröffentlichen, gemeinsame Gestaltungen nicht."""
    session_template = world["protocol_template"]
    designs = studio.list_session_designs(session_template.public_id, db=db, user=world["reader"])
    protocol_design = next(item for item in designs if item.document_type == "protocol")
    assert protocol_design.owned is False
    body = studio.SessionDesignCustomize(name="Vorstand – Protokoll")
    own = studio.customize_session_design(session_template.public_id, "protocol", body, db=db, user=world["writer"])
    assert own.session_template_id == session_template.public_id and own.published_revision is not None
    again = studio.customize_session_design(session_template.public_id, "protocol", body, db=db, user=world["writer"])
    assert again.id == own.id
    assert next(item for item in studio.list_session_designs(session_template.public_id, db=db, user=world["reader"]) if item.document_type == "protocol").owned
    # Schreibende veröffentlichen die eigene Gestaltung …
    studio.save_document_template_draft(own.id, studio.DraftSave(content=SIMPLE, lock_version=None), db=db, user=world["writer"])
    studio.publish_document_template(own.id, studio.PublishBody(), db=db, user=world["writer"])
    # … aber keine gemeinsame
    shared = _create(db, world)
    with pytest.raises(HTTPException) as excinfo:
        studio.publish_document_template(shared.id, studio.PublishBody(), db=db, user=world["writer"])
    assert excinfo.value.status_code == 403
    # Fremder Mandant: Sitzungsvorlage nicht auffindbar
    with pytest.raises(HTTPException) as excinfo:
        studio.list_session_designs(session_template.public_id, db=db, user=world["foreign"])
    assert excinfo.value.status_code == 404
    with pytest.raises(HTTPException) as excinfo:
        studio.customize_session_design(session_template.public_id, "protocol", body, db=db, user=world["reader"])
    assert excinfo.value.status_code == 403


def test_session_designs_list_every_session_template_that_uses_them(db, world):
    """Gestaltungs-Übersicht: «Verwendet in» folgt der tatsächlichen Auflösung (eigene Zuweisung,
    sonst Standard) und nennt nur Sitzungsvorlagen des eigenen Mandanten."""
    vorstand = world["protocol_template"]
    tk = make_template(db, world["tenant"].id, name="TK-Sitzung")
    make_template(db, make_tenant(db, "Dritter Verein").id, name="Fremd")

    def protocol_design(session_template):
        return next(item for item in studio.list_session_designs(session_template.public_id, db=db, user=world["reader"]) if item.document_type == "protocol")

    shared = protocol_design(vorstand)
    assert {ref.name for ref in shared.used_in} == {"Vorstand", "TK-Sitzung"}
    assert shared.editable is False  # hocX-Vorlage

    own = studio.customize_session_design(vorstand.public_id, "protocol", studio.SessionDesignCustomize(name="Vorstand – Protokoll"), db=db, user=world["writer"])
    assert [ref.name for ref in own.used_in] == ["Vorstand"]
    assert own.source_template_name is not None
    assert [ref.name for ref in protocol_design(tk).used_in] == ["TK-Sitzung"]
    assert protocol_design(vorstand).editable is False  # Lesende bearbeiten nie
    assert next(item for item in studio.list_session_designs(vorstand.public_id, db=db, user=world["writer"]) if item.document_type == "protocol").editable is True

    # TK übernimmt die Kopie: geteilt, gehört keiner Vorlage mehr allein
    studio.set_document_template_assignment(studio.AssignmentWrite(document_type="protocol", protocol_template_id=tk.public_id, template_id=own.id), db=db, user=world["admin"])
    listed = next(item for item in studio.list_document_templates(document_type=None, include_archived=False, db=db, user=world["reader"]) if item.id == own.id)
    assert {ref.name for ref in listed.used_in} == {"Vorstand", "TK-Sitzung"}
    assert listed.session_template_id is None and protocol_design(vorstand).owned is False


def test_protocol_structure_lists_the_building_blocks_of_the_owning_session_template(db, world):
    """Designer: Bausteine einzeln gestalten geht nur in einer Gestaltung, die allein einer
    Sitzungsvorlage gehört; ausgeblendete Bausteine und Sitzungsnotizen fehlen."""
    session_template = world["protocol_template"]
    tenant_id = session_template.tenant_id
    definition = make_element_definition(db, tenant_id, "Finanzen", [
        {"id": 1, "title": "Bericht", "sort_index": 10, "element_type_id": 1, "render_type_id": 2, "configuration_json": {}},
        {"id": 2, "title": "Aufgaben", "sort_index": 20, "element_type_id": 2, "render_type_id": 3, "configuration_json": {}},
        {"id": 3, "title": "Intern", "sort_index": 30, "element_type_id": 1, "render_type_id": 2, "configuration_json": {}},
    ])
    element = make_template_element(db, session_template.id, definition.id, 50, "Finanzen", configuration_json={"block_overrides": {"3": {"export_visible": False}}})
    shared = _create(db, world)
    assert studio.get_protocol_structure(shared.id, db=db, user=world["reader"]).owned is False

    own = studio.customize_session_design(session_template.public_id, "protocol", studio.SessionDesignCustomize(name="Eigen"), db=db, user=world["writer"])
    structure = studio.get_protocol_structure(own.id, db=db, user=world["reader"])
    assert structure.owned and structure.session_template_name == session_template.name
    finance = next(item for item in structure.elements if item.id == element.public_id)
    assert [(block.key, block.title, block.appearance_kinds) for block in finance.blocks] == [
        (f"{element.public_id}:1", "Bericht", ["text"]),
        (f"{element.public_id}:2", "Aufgaben", ["todo", "table"]),
    ]
    with pytest.raises(HTTPException) as excinfo:
        studio.get_protocol_structure(own.id, db=db, user=world["foreign"])
    assert excinfo.value.status_code == 404


# ── Gestaltung auf Abruf: Aufräumen, Nutzung, Duplikate ─────────────────────


def _age(db, public_id, days):
    from datetime import UTC, datetime, timedelta

    template = db.scalar(select(DocumentTemplate).where(DocumentTemplate.public_id == public_id))
    template.created_at = datetime.now(UTC) - timedelta(days=days)
    db.flush()
    return template


def test_cleanup_archives_only_unused_older_templates(db, world):
    from datetime import UTC, datetime, timedelta

    from app.models import DocumentExport

    unused = _create(db, world, description=None)
    exported = _create(db, world)
    recent = _create(db, world)
    _age(db, unused.id, 90)
    exported_row = _age(db, exported.id, 90)
    db.add(DocumentExport(tenant_id=world["tenant"].id, document_type="protocol", template_id=exported_row.id, created_at=datetime.now(UTC) - timedelta(days=20)))
    db.flush()

    listed = {item.id: item for item in studio.list_document_templates(document_type=None, include_archived=False, db=db, user=world["admin"])}
    assert listed[unused.id].cleanup_candidate
    assert not listed[exported.id].cleanup_candidate and listed[exported.id].export_count == 1
    assert not listed[recent.id].cleanup_candidate
    # Ohne Recht zum Archivieren keine Kandidaten
    assert not any(item.cleanup_candidate for item in studio.list_document_templates(document_type=None, include_archived=False, db=db, user=world["writer"]))

    with pytest.raises(HTTPException) as excinfo:
        studio.archive_unused_document_templates(studio.ArchiveUnusedBody(template_ids=[unused.id]), db=db, user=world["writer"])
    assert excinfo.value.status_code == 403
    # Fremde Mandanten archivieren nichts; nicht kandidierende IDs werden übergangen
    assert studio.archive_unused_document_templates(studio.ArchiveUnusedBody(template_ids=[unused.id]), db=db, user=world["foreign"]).archived == 0
    result = studio.archive_unused_document_templates(studio.ArchiveUnusedBody(template_ids=[unused.id, exported.id, recent.id]), db=db, user=world["admin"])
    assert result.archived == 1
    statuses = {item.id: item.status for item in studio.list_document_templates(document_type=None, include_archived=True, db=db, user=world["admin"])}
    assert statuses[unused.id] == "archived" and statuses[exported.id] == "active" and statuses[recent.id] == "active"


def test_default_template_is_never_a_cleanup_candidate(db, world):
    created = _create(db, world)
    studio.publish_document_template(created.id, studio.PublishBody(), db=db, user=world["admin"])
    studio.set_document_template_assignment(studio.AssignmentWrite(document_type="protocol", template_id=created.id), db=db, user=world["admin"])
    _age(db, created.id, 400)
    assert all(item.id != created.id for item in template_service.cleanup_candidates(db, world["tenant"].id))


def test_copy_of_system_template_shows_catalog_update(db, world):
    system = db.scalar(select(DocumentTemplate).where(DocumentTemplate.system_key == "protocol_standard"))
    copy = studio.create_document_template(studio.TemplateCreate(name="Kopie", document_type="protocol", from_template_id=system.public_id), db=db, user=world["writer"])
    assert copy.origin == "copy" and copy.update_revision_no is None
    # Neue Katalog-Fassung der Systemvorlage
    current = db.get(DocumentTemplateRevision, system.published_revision_id)
    newer = DocumentTemplateRevision(template_id=system.id, revision_no=current.revision_no + 1, status="published", schema_version=current.schema_version, content_json=current.content_json, content_hash=current.content_hash + "x", brand_mode="follow")
    current.status = "superseded"
    db.add(newer)
    db.flush()
    system.published_revision_id = newer.id
    db.flush()
    refreshed = studio.get_document_template(copy.id, db=db, user=world["writer"])
    assert refreshed.update_revision_no == newer.revision_no


def test_brand_usage_counts_templates(db, world):
    brands = studio.list_document_brands(include_archived=False, db=db, user=world["admin"])
    default = next(item for item in brands if item.is_default)
    before = default.template_count
    _create(db, world)
    extra = studio.create_document_brand(studio.BrandCreate(name="Zweites Profil"), db=db, user=world["admin"])
    listed = {item.id: item for item in studio.list_document_brands(include_archived=False, db=db, user=world["admin"])}
    assert listed[default.id].template_count == before + 1
    assert listed[extra.id].template_count == 0 and not listed[extra.id].assigned


def test_asset_duplicates_are_listed_and_merged(db, world):
    from app.models import DocumentAsset

    tenant_id = world["tenant"].id

    def asset(name, checksum):
        row = DocumentAsset(tenant_id=tenant_id, kind="image", category="logo", name=name, storage_path=f"document_assets/tenant-{tenant_id}/{name}.png", mime_type="image/png", checksum_sha256=checksum)
        db.add(row)
        db.flush()
        return row

    used = asset("a", "same")
    spare = asset("b", "same")
    other = asset("c", "different")
    brand = studio.list_document_brands(include_archived=False, db=db, user=world["admin"])[0]
    studio.update_document_brand(brand.id, studio.BrandUpdate(lock_version=brand.lock_version, tokens={**brand.tokens, "assets": {**brand.tokens["assets"], "logo": str(spare.public_id)}}), db=db, user=world["admin"])

    listed = {item.id: item for item in studio.list_document_assets(kind=None, db=db, user=world["admin"])}
    assert listed[used.public_id].duplicate_count == 2 and listed[spare.public_id].duplicate_count == 2
    assert listed[other.public_id].duplicate_count == 0
    assert listed[spare.public_id].used_in == [brand.name] and listed[used.public_id].used_in == []

    with pytest.raises(HTTPException) as excinfo:
        studio.merge_duplicate_document_assets(db=db, user=world["writer"])
    assert excinfo.value.status_code == 403
    assert studio.merge_duplicate_document_assets(db=db, user=world["foreign"]).removed == 0
    assert studio.merge_duplicate_document_assets(db=db, user=world["admin"]).removed == 1
    # Die verwendete Datei bleibt, die unbenutzte Kopie ist weg
    assert db.get(DocumentAsset, spare.id) is not None and db.get(DocumentAsset, used.id) is None
    assert db.get(DocumentAsset, other.id) is not None


# ── Studio P3: Konflikt mit wer/wann, Werte im Vergleich, Verwendung der Komponenten ──────────


def test_conflict_names_the_colleague_and_time(db, world):
    created = _create(db, world)
    lock = created.draft_revision.lock_version
    studio.save_document_template_draft(created.id, studio.DraftSave(content=SIMPLE, lock_version=lock), db=db, user=world["writer"])
    with pytest.raises(HTTPException) as excinfo:
        studio.save_document_template_draft(created.id, studio.DraftSave(content=SIMPLE, lock_version=lock), db=db, user=world["admin"])
    detail = excinfo.value.detail
    assert excinfo.value.status_code == 409 and detail["lock_version"] == lock + 1
    assert detail["updated_by_name"] == "Test User" and detail["updated_at"]


def test_conflict_hides_names_without_studio_access_or_from_other_tenants(db, world):
    created = _create(db, world)
    draft = db.scalar(select(DocumentTemplateRevision).where(DocumentTemplateRevision.public_id == created.draft_revision.id))
    reader = make_app_user(db, email="leser2@studio.example", tenant_id=world["tenant"].id, role_code="reader", first_name="Lea", last_name="Leser")
    stranger_tenant = make_tenant(db, "Dritter Verein")
    stranger = make_app_user(db, email="admin@dritt.example", tenant_id=stranger_tenant.id, role_code="admin", first_name="Fritz", last_name="Fremd")
    inactive = make_app_user(db, email="weg@studio.example", tenant_id=world["tenant"].id, role_code="writer", first_name="Ina", last_name="Inaktiv", is_active=False)
    for user_id in (reader.id, stranger.id, inactive.id, None):
        draft.updated_by = user_id
        db.flush()
        with pytest.raises(HTTPException) as excinfo:
            studio.save_document_template_draft(created.id, studio.DraftSave(content=SIMPLE, lock_version=draft.lock_version - 1), db=db, user=world["admin"])
        assert excinfo.value.status_code == 409
        assert excinfo.value.detail["updated_by_name"] is None
        assert all(name not in str(excinfo.value.detail) for name in ("Leser", "Fremd", "Inaktiv"))


def test_compare_shows_old_and_new_values_and_reordering():
    old = template_service.parse_content({
        "masters": [{"id": "default"}],
        "page": {"size": "A4"},
        "body": [
            {"type": "image", "id": "logo", "name": "Logo", "style": {"width": "32mm"}},
            {"type": "text", "id": "todos", "name": "Pendenzen", "content": {"default": []}},
            {"type": "text", "id": "events", "name": "Termine", "content": {"default": []}},
            {"type": "text", "id": "end", "name": "Schluss", "content": {"default": []}},
        ],
    })
    new = template_service.parse_content({
        "masters": [{"id": "default"}],
        "page": {"size": "A5"},
        "body": [
            {"type": "image", "id": "logo", "name": "Logo", "style": {"width": "44mm"}},
            {"type": "text", "id": "events", "name": "Termine", "content": {"default": []}},
            {"type": "text", "id": "end", "name": "Schluss", "content": {"default": []}},
            {"type": "text", "id": "todos", "name": "Pendenzen", "content": {"default": []}},
            {"type": "text", "id": "kpi", "name": "Kennzahlen", "content": {"default": []}},
        ],
    })
    diff = template_service.compare_revisions(old, new)
    by_change = {(item["change"], item["node_id"]): item for item in diff["nodes"]}
    assert by_change[("modified", "logo")]["values"] == [{"field": "style", "path": "style.width", "old": "32mm", "new": "44mm"}]
    # Nur der wirklich verschobene Knoten, mit seinem neuen Nachfolger
    moved = [item for item in diff["nodes"] if item["change"] == "moved"]
    assert [item["node_id"] for item in moved] == ["todos"]
    assert moved[0]["before"] == {"node_id": "kpi", "type": "text", "name": "Kennzahlen"}
    assert ("added", "kpi") in by_change
    assert diff["settings"] == ["page"]
    assert {"area": "page", "field": "size", "path": "size", "old": "A4", "new": "A5"} in diff["setting_values"]


def test_compare_truncates_long_values():
    long_text = "x" * 500
    old = template_service.parse_content({"masters": [{"id": "default"}], "body": [{"type": "text", "id": "t", "name": "kurz", "content": {"default": []}}]})
    new = template_service.parse_content({"masters": [{"id": "default"}], "body": [{"type": "text", "id": "t", "name": long_text[:120], "content": {"default": []}}]})
    values = template_service.compare_revisions(old, new)["nodes"][0]["values"]
    assert len(values[0]["new"]) <= template_service.DIFF_VALUE_MAX


def test_component_usage_counts_drafts_and_published_of_the_own_tenant(db, world):
    component = studio.create_document_component(studio.ComponentWrite(name="Briefkopf", node={"type": "text", "id": "k", "content": {"default": []}}), db=db, user=world["writer"])
    assert component.usage_count == 0
    content = {"masters": [{"id": "default"}], "body": [{"type": "stack", "id": "s", "children": [{"type": "component_ref", "id": "ref", "component_id": str(component.id)}]}]}
    published = studio.create_document_template(studio.TemplateCreate(name="Veröffentlicht", document_type="custom", content=content), db=db, user=world["writer"])
    studio.publish_document_template(published.id, studio.PublishBody(), db=db, user=world["admin"])
    # Entwurf zählt mit, auch wenn die veröffentlichte Fassung die Komponente ebenfalls hat
    studio.save_document_template_draft(published.id, studio.DraftSave(content=content), db=db, user=world["writer"])
    studio.create_document_template(studio.TemplateCreate(name="Nur Entwurf", document_type="custom", content=content), db=db, user=world["writer"])
    # Ohne Verweis bzw. nur in einer abgelösten Fassung: zählt nicht
    without = studio.create_document_template(studio.TemplateCreate(name="Ohne", document_type="custom", content=content), db=db, user=world["writer"])
    studio.publish_document_template(without.id, studio.PublishBody(), db=db, user=world["admin"])
    studio.save_document_template_draft(without.id, studio.DraftSave(content=SIMPLE), db=db, user=world["writer"])
    studio.publish_document_template(without.id, studio.PublishBody(), db=db, user=world["admin"])
    # Fremder Mandant mit derselben ID im Inhalt: zählt nicht
    studio.create_document_template(studio.TemplateCreate(name="Fremd", document_type="custom", content=content), db=db, user=world["foreign"])

    listed = {item.id: item for item in studio.list_document_components(db=db, user=world["writer"])}
    assert listed[component.id].usage_count == 2
    updated = studio.update_document_component(component.id, studio.ComponentWrite(name="Briefkopf neu", lock_version=listed[component.id].lock_version), db=db, user=world["writer"])
    assert updated.usage_count == 2
    with pytest.raises(HTTPException) as excinfo:
        studio.update_document_component(component.id, studio.ComponentWrite(name="Veraltet", lock_version=listed[component.id].lock_version), db=db, user=world["admin"])
    assert excinfo.value.status_code == 409 and excinfo.value.detail["updated_by_name"] == "Test User"


def test_compare_handles_large_flat_reordering_quickly():
    ids = [f"n{index}" for index in range(500)]
    def content(order):
        return template_service.parse_content({"masters": [{"id": "default"}], "body": [{"type": "text", "id": node_id, "content": {"default": []}} for node_id in order]})
    old, new = content(ids), content(list(reversed(ids)))
    import time
    started = time.monotonic()
    moved = [item for item in template_service.compare_revisions(old, new)["nodes"] if item["change"] == "moved"]
    assert time.monotonic() - started < 2
    assert len(moved) == len(ids) - 1
