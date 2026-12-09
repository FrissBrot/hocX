"""Nachtlauf 2026-11-29, Review der Sicherheitsfixes für 1.8 (dokumente/datenschutz).

1. ``members.active_count`` lädt dieselbe Gruppe wie ``members.active``: der Lader vermerkte
   «writer» und den Platzhalter «contactsHidden» schon, wenn nur die Anzahl gebraucht wurde - eine
   Rolle ohne ``participants.contacts`` bekam so eine eingeschränkte Fassung (Entwurfs-Wasserzeichen,
   keine Version) für ein Dokument ohne Kontaktdaten.
2. Bilder aus Ablage/Fotos (Bausteine ``image``/``image_gallery``) wurden nicht vermerkt: eine
   Rolle ohne ``photos.read`` lud einen fremden Export mit diesen Bildern.
3. Finanzdaten aus Protokollelementen (Kontostand, Buchungen) wurden nicht vermerkt.
4. Exporte MIT Protokollbezug ignorierten die gespeicherten Datenrechte: eine eigene
   Protokollvorlage mit Mitgliederliste ging über das gemeinsame PDF an die Kasse."""
from __future__ import annotations

import asyncio
import io
from datetime import date

import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select

from app.api.routes.documents import list_document_exports
from app.core.storage import MAIN, get_object_store
from app.documents import service, template_service
from app.documents.bindings import BindingEnvironment, BindingResolver
from app.documents.catalog import BlockSpec
from app.documents.compiler import build_blocks
from app.documents.context import BuildContext
from app.documents.layout import TemplateContent
from app.documents.service import DocumentRequest
from app.documents.strings import strings_for
from app.documents.system_templates import bind, content, data, lit, text
from app.models import DocumentExport, DocumentRegistry, StoredFile
from app.services.access_service import AccessService
from app.services.document_read_service import version_view_allowed
from tests.factories import (
    make_current_user,
    make_finance_account,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_template,
    make_tenant,
)

access = AccessService()
PROTOCOL_WRITER = frozenset({"meetings.read", "meetings.read_drafts", "meetings.edit", "reports.personal"})


@pytest.fixture
def club(db):
    tenant = make_tenant(db, "Review-Nachtlauf")
    people = {name: make_participant(db, tenant.id, name) for name in ("Admin", "Admin Zwei", "Kasse", "Protokoll", "Ablage", "Fotos", "Schatz")}
    people["Admin"].email = "admin@example.ch"
    make_finance_account(db, tenant.id)
    db.flush()
    users = {
        "admin": make_current_user(tenant.id, role="admin", user_id=people["Admin"].id),
        "admin2": make_current_user(tenant.id, role="admin", user_id=people["Admin Zwei"].id),
        "kassier": make_current_user(tenant.id, role="kassier", user_id=people["Kasse"].id),
        # Protokollführung: Personendaten (meetings.edit), aber kein Kontaktrecht
        "minutes": make_current_user(tenant.id, user_id=people["Protokoll"].id, permissions=PROTOCOL_WRITER),
        # Vollständige Exporte (reports.personal), ohne meetings.read_drafts: Ablage ja, Fotos
        # nein bzw. Fotos ja (Einbettungsregel der Dateien)
        "files": make_current_user(tenant.id, user_id=people["Ablage"].id, permissions=frozenset({"meetings.read", "files.read", "reports.personal"})),
        "photos": make_current_user(
            tenant.id, user_id=people["Fotos"].id,
            permissions=frozenset({"meetings.read", "files.read", "photos.read", "reports.personal"}),
        ),
        # Gemeinsame Sicht («full») mit Personendaten, aber ohne Kontaktrecht
        "treasurer_minutes": make_current_user(
            tenant.id, user_id=people["Schatz"].id,
            permissions=frozenset({"meetings.read", "meetings.read_drafts", "meetings.edit", "finances.read", "finances.manage", "reports.personal"}),
        ),
    }
    return tenant, users


def _can_download(db, user, export: DocumentExport) -> bool:
    try:
        access.ensure_can_read_stored_file(db, user, export.stored_file_id)
    except HTTPException as exc:
        assert exc.status_code == 404  # wie unbekannt, kein Existenz-Orakel
        return False
    return True


def _listed(db, user, protocol=None) -> set:
    rows = list_document_exports(
        protocol_id=protocol.public_id if protocol is not None else None, document_type=None, limit=100, offset=0, db=db, user=user,
    )
    return {row.id for row in rows}


def _template(db, tenant, document_type: str, body: list) -> object:
    template, _revision = template_service.create_template(
        db, tenant.id, name=f"Eigene Vorlage {document_type}", document_type=document_type, content=TemplateContent.model_validate(content(body)),
    )
    template_service.publish(db, template, user_id=None)
    return template


def _render(db, tenant, user, **request) -> DocumentExport:
    return asyncio.run(service.render(db, user, tenant.id, DocumentRequest(**request))).export


def _png(db, tenant) -> StoredFile:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 20, 30)).save(buffer, format="PNG")
    key = f"uploads/tenant-{tenant.id}/foto-review.png"
    get_object_store().put_bytes(db, MAIN, key, buffer.getvalue())
    row = StoredFile(tenant_id=tenant.id, original_name="foto.png", mime_type="image/png", storage_path=key, file_size_bytes=len(buffer.getvalue()), scan_status="clean")
    db.add(row)
    db.flush()
    return row


# ── 1. Mitgliederzahl ohne Kontaktrecht ─────────────────────────────────────


def test_member_count_needs_no_personal_data_and_marks_nothing(db, club):
    tenant, users = club
    for name in ("minutes", "kassier"):
        ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=users[name])
        resolver = BindingResolver(ctx, BindingEnvironment(), strings=strings_for("de"))
        assert resolver.resolve("members.active_count") == 7, name
        assert ctx.restrictions == [] and ctx.used_access == set(), name


def test_member_names_still_mark_writer_and_hide_contacts(db, club):
    tenant, users = club
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=users["minutes"])
    resolver = BindingResolver(ctx, BindingEnvironment(), strings=strings_for("de"))
    assert resolver.resolve("members.active_count") == 7
    assert ctx.restrictions == []
    assert all(item["email"] == "" for item in resolver.resolve("members.active"))
    assert ctx.restrictions == ["contactsHidden"] and ctx.used_access == {"writer"}


def test_member_count_without_contacts_permission_gives_a_normal_pdf(db, club):
    tenant, users = club
    template = _template(db, tenant, "custom", [text("count", lit("Mitglieder: "), bind("members.active_count"))])
    export = _render(db, tenant, users["minutes"], document_type="custom", template_id=template.public_id)
    assert export.options_json["restricted"] == [] and export.options_json["access"] == []
    registry = db.scalar(select(DocumentRegistry).where(DocumentRegistry.public_id == export.public_id))
    assert registry.document_type == "custom"  # keine «custom_restricted»-Fassung
    # Ohne Datenrechte im Inhalt bleibt der Export für die Kasse im gemeinsamen Verlauf
    assert _can_download(db, users["kassier"], export) and export.public_id in _listed(db, users["kassier"])


# ── 2. Bilder aus Ablage/Fotos ──────────────────────────────────────────────


def test_images_from_photos_need_photos_read_for_foreign_exports(db, club):
    tenant, users = club
    photo = _png(db, tenant)
    template = _template(db, tenant, "custom", [
        data("image", "image", params={"file_id": str(photo.public_id)}),
        data("gallery", "image_gallery", params={"file_ids": [str(photo.public_id)]}),
    ])
    export = _render(db, tenant, users["admin"], document_type="custom", template_id=template.public_id)
    assert export.options_json["access"] == ["photos"]
    assert not _can_download(db, users["files"], export)
    assert export.public_id not in _listed(db, users["files"])
    # Kasse: meetings.read_drafts liest das Foto auch direkt (Einbettungsregel)
    for name in ("kassier", "photos", "admin2", "admin"):
        assert _can_download(db, users[name], export), name
        assert export.public_id in _listed(db, users[name]), name


def test_gallery_alone_marks_photos(db, club):
    tenant, users = club
    photo = _png(db, tenant)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=users["admin"])
    build_blocks(ctx, [BlockSpec(type="image_gallery", params={"file_ids": [str(photo.public_id)]})])
    assert ctx.used_access == {"photos"}
    # Protokollbild: über das Protokoll lesbar, keine Marke
    from app.models import ProtocolImage

    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="B-1")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="image")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=photo.id))
    db.flush()
    linked = BuildContext(db=db, tenant_id=tenant.id, language="de", user=users["admin"])
    build_blocks(linked, [BlockSpec(type="image", params={"file_id": str(photo.public_id)})])
    assert linked.used_access == set()
    # Ohne Bild nichts vermerkt
    empty = BuildContext(db=db, tenant_id=tenant.id, language="de", user=users["admin"])
    build_blocks(empty, [BlockSpec(type="image", hide_if_empty=False)])
    assert empty.used_access == set()


# ── 3. Finanzdaten aus Protokollelementen ───────────────────────────────────


def _protocol_with_finance(db, tenant, status="durchgeführt"):
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="F-1", protocol_date=date(2026, 3, 1), status=status)
    account = make_finance_account(db, tenant.id, name="Vereinskonto")
    element = make_protocol_element(db, protocol.id, section_name="Finanzen")
    make_protocol_element_block(db, element.id, {"finance_account_id": account.id}, element_type_code="finance_balance")
    return protocol


def test_finance_from_protocol_element_is_marked(db, club):
    tenant, users = club
    protocol = _protocol_with_finance(db, tenant)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", protocol=protocol, user=users["kassier"])
    build_blocks(ctx, [BlockSpec(type="protocol_element")])
    assert "finance" in ctx.used_access and ctx.restrictions == []
    # Ohne finances.read: Platzhalter, kein Vermerk (die Daten fehlen)
    hidden = BuildContext(db=db, tenant_id=tenant.id, language="de", protocol=protocol, user=users["minutes"])
    build_blocks(hidden, [BlockSpec(type="protocol_element")])
    assert "finance" not in hidden.used_access and hidden.restrictions == ["financeHidden"]


def test_finance_in_protocol_pdf_is_stored_as_access(db, club):
    tenant, users = club
    protocol = _protocol_with_finance(db, tenant)
    export = _render(db, tenant, users["admin"], protocol_id=protocol.public_id, document_type="protocol")
    assert export.options_json["access"] == ["finance"]
    assert _can_download(db, users["kassier"], export)  # Kasse hat finances.read


# ── 4. Exporte mit Protokollbezug ───────────────────────────────────────────


def _protocol_with_member_list(db, tenant, status="durchgeführt", columns=("email",)):
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="M-1", protocol_date=date(2026, 3, 1), status=status)
    element = make_protocol_element(db, protocol.id, section_name="Traktandum")
    block = make_protocol_element_block(db, element.id, {}, element_type_code="text")
    make_protocol_text(db, block.id, "Inhalt")
    document_template = _template(db, tenant, "protocol", [
        data("items", "protocol_element"),
        data("members", "member_list", params={"columns": list(columns)}),
    ])
    return protocol, document_template


def test_protocol_export_with_member_list_is_not_shared_with_roles_without_contacts(db, club):
    tenant, users = club
    protocol, document_template = _protocol_with_member_list(db, tenant)
    export = _render(db, tenant, users["admin"], protocol_id=protocol.public_id, document_type="protocol", template_id=document_template.public_id)
    assert export.protocol_id == protocol.id and export.options_json["access"] == ["contacts", "writer"]
    # Kasse: gemeinsame Sicht («full»), aber kein Teilnehmer-/Kontaktrecht - Liste und Download
    # wie unbekannt (404), mit und ohne Protokollfilter
    kassier = users["kassier"]
    assert service.document_view_key(db, kassier) == service.FULL_VIEW
    assert not _can_download(db, kassier, export)
    assert export.public_id not in _listed(db, kassier)
    assert export.public_id not in _listed(db, kassier, protocol)
    # Dieselben Datenrechte: weiter gemeinsam; eigener Export immer
    for name in ("admin2", "admin"):
        assert _can_download(db, users[name], export), name
        assert export.public_id in _listed(db, users[name], protocol), name


def test_protocol_export_legacy_without_access_stays_readable(db, club):
    tenant, users = club
    protocol, document_template = _protocol_with_member_list(db, tenant)
    export = _render(db, tenant, users["admin"], protocol_id=protocol.public_id, document_type="protocol", template_id=document_template.public_id)
    export.options_json = {key: value for key, value in export.options_json.items() if key != "access"}
    db.flush()
    # Ohne «Alle Pendenzen sehen» nicht mehr (Altbestand konnte Pendenzen ohne Protokoll enthalten)
    assert not _can_download(db, users["kassier"], export)
    assert export.public_id not in _listed(db, users["kassier"], protocol)
    kassier_all = make_current_user(tenant.id, user_id=users["kassier"].user_id, permissions=users["kassier"].permissions | {"todos.read_all"})
    assert _can_download(db, kassier_all, export)
    assert export.public_id in _listed(db, kassier_all, protocol)


def test_own_protocol_export_is_readable_and_others_are_not_reused(db, club):
    tenant, users = club
    protocol, document_template = _protocol_with_member_list(db, tenant, status="abgeschlossen")
    protocol.title = "Sitzung"  # finale PDFs tragen einen Titel im Register (_reuse_closed_export)
    db.flush()
    request = DocumentRequest(protocol_id=protocol.public_id, document_type="protocol", template_id=document_template.public_id)
    export = _render(db, tenant, users["admin"], **request.model_dump(exclude_unset=True))
    prepared = service.prepare(db, users["admin2"], tenant.id, request)
    # Gleiche Datenrechte: das finale PDF wird wiederverwendet
    reused = service.reuse_closed_export(db, users["admin2"], request, prepared)
    assert reused is not None and reused.export.id == export.id
    # Kasse: nie das PDF mit den Kontaktdaten (sie bekäme 404 statt eines eigenen PDFs)
    assert service._reuse_closed_export(db, request, prepared, service.FULL_VIEW, user=users["kassier"]) is None


def test_protocol_export_document_version_follows_data_permissions(db, club):
    """Dateien-Tab (logisches Dokument des Protokollexports): dieselbe Regel wie der Download."""
    from app.models import Document, DocumentFile, DocumentVersion

    tenant, users = club
    protocol, document_template = _protocol_with_member_list(db, tenant)
    export = _render(db, tenant, users["admin"], protocol_id=protocol.public_id, document_type="protocol", template_id=document_template.public_id)
    version = db.scalar(
        select(DocumentVersion).join(DocumentFile, DocumentFile.document_version_id == DocumentVersion.id).where(DocumentFile.stored_file_id == export.stored_file_id)
    )
    if version is None:
        pytest.skip("Export ohne Dokumentversion (Dateien-Tab nicht beteiligt)")
    document = db.get(Document, version.document_id)
    assert not version_view_allowed(db, users["kassier"], document, version.id)
    assert version_view_allowed(db, users["admin2"], document, version.id)


# ── Review 9b725771: nie das finale PDF verdrängen ─────────────────────────


def _closed(protocol):
    protocol.status = "abgeschlossen"
    protocol.title = "Sitzung"  # finale PDFs tragen einen Titel im Register (_reuse_closed_export)


def _registry(db, export):
    return db.scalar(select(DocumentRegistry).where(DocumentRegistry.public_id == export.public_id))


def test_closed_protocol_with_image_block_keeps_its_final_pdf_for_the_treasurer(db, club):
    """Logo per file_id in der Protokollvorlage: die Kasse (Sicht «full», meetings.read_drafts, kein
    photos.read) bekommt dasselbe finale PDF wie alle - danach auch der Admin."""
    tenant, users = club
    photo = _png(db, tenant)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="L-1", protocol_date=date(2026, 3, 1), status="abgeschlossen")
    element = make_protocol_element(db, protocol.id)
    make_protocol_text(db, make_protocol_element_block(db, element.id, {}, element_type_code="text").id, "Inhalt")
    document_template = _template(db, tenant, "protocol", [data("logo", "image", params={"file_id": str(photo.public_id)}), data("items", "protocol_element")])
    _closed(protocol)
    db.flush()
    request = {"protocol_id": protocol.public_id, "document_type": "protocol", "template_id": document_template.public_id}
    final = asyncio.run(service.render(db, None, tenant.id, DocumentRequest(**request))).export  # Auto-PDF
    assert final.options_json["access"] == ["photos"]
    assert _render(db, tenant, users["kassier"], **request).id == final.id
    assert _render(db, tenant, users["admin"], **request).id == final.id


def test_personal_pdf_never_displaces_the_final_pdf(db, club):
    """Mitgliederliste mit E-Mail: eine Rolle ohne Kontaktrecht darf das finale PDF nicht laden. Ihr
    eigenes PDF bleibt persönlich (kein Register-Status, keine Dokumentversion, keine Freigabe des
    finalen PDFs); danach bekommt der Admin weiterhin das finale PDF mit derselben ID."""
    from app.models import DocumentFile

    tenant, users = club
    protocol, document_template = _protocol_with_member_list(db, tenant)
    _closed(protocol)
    db.flush()
    request = {"protocol_id": protocol.public_id, "document_type": "protocol", "template_id": document_template.public_id}
    final = _render(db, tenant, users["admin"], **request)
    final_file = final.stored_file_id
    minutes = users["treasurer_minutes"]
    assert service.document_view_key(db, minutes) == service.FULL_VIEW
    personal = _render(db, tenant, minutes, **request)
    # Ohne Kontaktrecht fehlt die E-Mail-Spalte: eingeschränkte Fassung, zusätzlich persönlich
    assert personal.id != final.id and personal.options_json["personal"] is True
    assert personal.options_json["restricted"] == ["contactsHidden"]
    assert _registry(db, personal).status_code is None
    assert db.scalar(select(DocumentFile.id).where(DocumentFile.stored_file_id == personal.stored_file_id)) is None
    db.refresh(final)
    assert final.stored_file_id == final_file and _registry(db, final).status_code == "abgeschlossen"
    # Alle anderen: weiterhin das finale PDF, nie das persönliche
    assert _render(db, tenant, users["admin2"], **request).id == final.id
    assert _render(db, tenant, users["admin"], **request).id == final.id


def test_member_list_without_email_column_is_shared_with_roles_without_contacts(db, club):
    tenant, users = club
    protocol, document_template = _protocol_with_member_list(db, tenant, columns=("joined_at",))
    _closed(protocol)
    db.flush()
    request = {"protocol_id": protocol.public_id, "document_type": "protocol", "template_id": document_template.public_id}
    final = _render(db, tenant, users["admin"], **request)
    assert final.options_json["access"] == ["writer"]
    minutes = users["treasurer_minutes"]
    assert _can_download(db, minutes, final)
    assert _render(db, tenant, minutes, **request).id == final.id
    assert _render(db, tenant, users["admin"], **request).id == final.id


def test_unrestricted_personal_pdf_is_reused_but_never_becomes_final(db, club):
    """Gleicher Inhalt, aber das finale PDF ist für die Person nicht ladbar (hier: Export vor
    access_version 2, «writer» schloss E-Mail-Adressen ein): ihr PDF ist keine eingeschränkte
    Fassung, bleibt aber persönlich - kein Register-Status, keine Dokumentversion, das finale PDF
    bleibt für alle anderen; beim erneuten Öffnen kommt dasselbe persönliche PDF."""
    from app.models import DocumentFile

    tenant, users = club
    protocol, document_template = _protocol_with_member_list(db, tenant, columns=("joined_at",))
    _closed(protocol)
    db.flush()
    request = {"protocol_id": protocol.public_id, "document_type": "protocol", "template_id": document_template.public_id}
    final = _render(db, tenant, users["admin"], **request)
    final.options_json = {key: value for key, value in final.options_json.items() if key != "access_version"}
    db.flush()
    final_file = final.stored_file_id
    minutes = users["treasurer_minutes"]
    assert not _can_download(db, minutes, final)
    personal = _render(db, tenant, minutes, **request)
    assert personal.id != final.id and personal.options_json["personal"] is True and personal.options_json["restricted"] == []
    assert _registry(db, personal).status_code is None
    assert db.scalar(select(DocumentFile.id).where(DocumentFile.stored_file_id == personal.stored_file_id)) is None
    assert _can_download(db, minutes, personal)
    db.refresh(final)
    assert final.stored_file_id == final_file and _registry(db, final).status_code == "abgeschlossen"
    assert _render(db, tenant, minutes, **request).id == personal.id
    assert _render(db, tenant, users["admin2"], **request).id == final.id
    assert _render(db, tenant, users["admin"], **request).id == final.id
