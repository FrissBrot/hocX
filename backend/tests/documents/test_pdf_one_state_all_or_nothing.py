"""PDF: ein Stand, alles oder nichts (1.14, Entscheid 10.12.2026).

1. Ein Dokument (PDF, CSV/Excel, Markdown, Kalender) erstellt nur, wer ALLE Datenrechte hat, die der
   Inhalt braucht. Fehlt eines: 403 mit den fehlenden Rechten (Katalogschlüssel, Anzeigename, wofür)
   statt einer eingeschränkten Fassung.
2. Ein PDF pro Protokollstand: alle Leser eines abgeschlossenen Protokolls bekommen dasselbe
   gespeicherte PDF; das Auto-PDF beim Abschliessen ist vollständig.
3. Entwürfe: das PDF eines offenen Protokolls nur für Personen mit Bearbeitungsrecht (Aufdruck
   «Entwurf»).
4. Fassungen aus der Zeit vor 1.14 (eingeschränkt, persönlich, eigene Sicht) werden nie mehr
   ausgeliefert.
"""
from __future__ import annotations

import asyncio
import secrets
from datetime import date

import pytest
from fastapi import HTTPException

from app.api.routes import documents as document_routes
from app.core.storage import MAIN, get_object_store
from app.documents import service
from app.documents.context import DocumentAccessMissing, DocumentNotFoundError
from app.documents.service import DocumentRequest
from app.models import AttendanceFine, DocumentExport, DocumentRegistry, StoredFile
from app.services.access_service import AccessService
from tests.documents.conftest import pdf_text
from tests.factories import (
    make_current_user,
    make_finance_account,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_protocol_todo,
    make_template,
    make_tenant,
    system_role_permissions,
)

access = AccessService()
READER = frozenset({"meetings.read"})


@pytest.fixture
def club(db):
    tenant = make_tenant(db, "Ein Stand")
    template = make_template(db, tenant.id)
    people = {name: make_participant(db, tenant.id, name) for name in ("Anna Admin", "Kurt Kasse", "Lea Leserin", "Paul Protokoll")}
    people["Anna Admin"].email = "anna@example.invalid"
    account = make_finance_account(db, tenant.id)
    db.flush()
    users = {
        "admin": make_current_user(tenant.id, role="admin", user_id=people["Anna Admin"].id),
        "kassier": make_current_user(tenant.id, role="kassier", user_id=people["Kurt Kasse"].id),
        "reader": make_current_user(tenant.id, user_id=people["Lea Leserin"].id, permissions=READER),
        # Protokollführung ohne Finanzen und ohne Personendaten aller
        "minutes": make_current_user(
            tenant.id, user_id=people["Paul Protokoll"].id,
            permissions=frozenset({"meetings.read", "meetings.read_drafts", "meetings.edit"}),
        ),
    }
    return tenant, template, people, account, users


def _protocol_with_fines(db, tenant, template, people, account, *, status: str):
    protocol = make_protocol(db, tenant.id, template.id, protocol_number=f"S-{secrets.token_hex(2)}", protocol_date=date(2026, 5, 1), status=status)
    element = make_protocol_element(db, protocol.id, section_name="Traktandum")
    make_protocol_text(db, make_protocol_element_block(db, element.id, {}, element_type_code="text").id, "Inhalt des Protokolls")
    make_protocol_element_block(db, element.id, {}, element_type_code="fine_list", sort_index=1)
    for name in ("Anna Admin", "Kurt Kasse"):
        db.add(AttendanceFine(
            protocol_id=protocol.id, participant_id=people[name].id, participant_name_snapshot=name,
            fine_type="absent", amount=10, account_id=account.id, status="pending",
        ))
    db.flush()
    return protocol


def _missing(db, user, tenant, request: DocumentRequest) -> DocumentAccessMissing:
    with pytest.raises(DocumentAccessMissing) as caught:
        service.prepare(db, user, tenant.id, request)
    return caught.value


# ── 1. Alles oder nichts: 403 mit Detail je Datenart ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("document_type", "user_key", "tag"),
    [
        ("members", "reader", "writer"),  # Mitgliederliste: Personendaten
        ("finance", "reader", "finance"),  # Kassenbuch
        ("transactions", "minutes", "finance"),  # Buchungen
    ],
)
def test_missing_right_is_a_403_with_detail(db, club, document_type, user_key, tag):
    tenant, _template, _people, _account, users = club
    exc = _missing(db, users[user_key], tenant, DocumentRequest(document_type=document_type))
    assert tag in {entry.tag for entry in exc.missing}
    error = document_routes.http_error(users[user_key], exc)
    assert error.status_code == 403
    detail = error.detail
    assert detail["code"] == "documentAccessMissing"
    item = next(entry for entry in detail["missing"] if entry["tag"] == tag)
    assert item["permissions"] and all(label for label in item["labels"])
    assert detail["message"].startswith("Für dieses PDF fehlt dir:")
    # Wer alle Rechte hat, bekommt das Dokument
    assert service.prepare(db, users["admin"], tenant.id, DocumentRequest(document_type=document_type)).missing == []


def test_member_contacts_name_permission_and_block(db, club):
    tenant, _template, _people, _account, _users = club
    manager = make_current_user(tenant.id, permissions=system_role_permissions("admin") - {"participants.contacts"})
    exc = _missing(db, manager, tenant, DocumentRequest(document_type="members"))
    detail = document_routes.http_error(manager, exc).detail
    contacts = next(entry for entry in detail["missing"] if entry["tag"] == "contacts")
    assert contacts["permissions"] == ["participants.contacts"]
    assert contacts["labels"] == ["Kontaktdaten ansehen"]
    assert contacts["for"]  # Baustein, für den das Recht gebraucht wird
    assert "Kontaktdaten ansehen (" in detail["message"]


def test_fines_of_others_need_personal_data_of_everyone(db, club):
    tenant, template, people, account, users = club
    _protocol_with_fines(db, tenant, template, people, account, status="abgeschlossen")
    cash = make_current_user(tenant.id, user_id=users["reader"].user_id, permissions=frozenset({"meetings.read", "finances.read"}))
    exc = _missing(db, cash, tenant, DocumentRequest(document_type="fines"))
    assert "fines_all" in {entry.tag for entry in exc.missing}
    detail = document_routes.http_error(cash, exc).detail
    assert "Personenbezogene Daten aller" in detail["message"]


def test_table_exports_follow_the_same_rule(db, club):
    tenant, _template, _people, _account, users = club
    body = document_routes.FormatExportRequest(document_type="members", format="csv", encrypt=False)
    with pytest.raises(HTTPException) as caught:
        document_routes.export_document_format(body=body, db=db, user=users["reader"])
    assert caught.value.status_code == 403
    assert caught.value.detail["code"] == "documentAccessMissing"
    assert caught.value.detail["message"].startswith("Für diesen Export fehlt dir:")
    # Mit allen Rechten: normaler Export, ohne Zusatz im Dateinamen
    response = document_routes.export_document_format(body=body, db=db, user=users["admin"])
    assert response.status_code == 200
    assert "eingeschraenkt" not in response.headers["content-disposition"]


def test_markdown_todos_need_all_todos(db, club):
    tenant, _template, people, _account, users = club
    from app.models import ProtocolTodo, TodoStatus
    from sqlalchemy import select

    open_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open"))
    db.add(ProtocolTodo(tenant_id=tenant.id, task="Fremde Pendenz", todo_status_id=open_id, assigned_participant_id=people["Anna Admin"].id, sort_index=0))
    db.flush()
    lacking = make_current_user(tenant.id, permissions=system_role_permissions("admin") - {"todos.read_all"}, user_id=people["Paul Protokoll"].id)
    body = document_routes.FormatExportRequest(document_type="todos", format="markdown")
    with pytest.raises(HTTPException) as caught:
        document_routes.export_document_format(body=body, db=db, user=lacking)
    assert caught.value.status_code == 403
    assert "todos" in {entry["tag"] for entry in caught.value.detail["missing"]}


def test_preview_names_missing_rights_instead_of_failing(db, club):
    tenant, _template, _people, _account, users = club
    prepared = service.prepare(db, users["reader"], tenant.id, DocumentRequest(document_type="finance"), preview=True)
    assert "finance" in {entry.tag for entry in prepared.missing}


# ── 2. Ein PDF pro Protokollstand, Auto-PDF vollständig ───────────────────────────────────────


def test_auto_pdf_on_close_is_complete_and_the_one_pdf_for_all_readers(db, club):
    tenant, template, people, account, users = club
    protocol = _protocol_with_fines(db, tenant, template, people, account, status="abgeschlossen")
    request = DocumentRequest(protocol_id=protocol.public_id, document_type="protocol")
    auto = asyncio.run(service.render(db, None, tenant.id, request))
    options = auto.export.options_json
    assert options["view"] == "full" and "personal" not in options and "restricted" not in options
    text = pdf_text(get_object_store().get_bytes(MAIN, auto.stored_file.storage_path))
    assert "Anna Admin" in text and "Kurt Kasse" in text  # alle Bussen, keine Platzhalter
    assert "Berechtigung" not in text
    registry = db.get(DocumentRegistry, auto.export.public_id) or db.query(DocumentRegistry).filter_by(public_id=auto.export.public_id).one()
    assert registry.document_type == "protocol" and registry.status_code == "abgeschlossen"
    # Leserin ohne Finanz-/Personenrechte, Kasse und Verwaltung: dasselbe gespeicherte PDF
    for key in ("reader", "kassier", "admin", "minutes"):
        result = asyncio.run(service.render(db, users[key], tenant.id, request))
        assert result.export.public_id == auto.export.public_id, key
        access.ensure_can_read_stored_file(db, users[key], auto.export.stored_file_id)


def test_closed_protocol_pdf_by_a_reader_is_complete_too(db, club):
    """Gibt es noch kein PDF, erstellt eine Leserin das vollständige: die Bussen und Finanzen des
    Protokolls gehören zum Protokollinhalt (Nutzerentscheid 1.12.2)."""
    tenant, template, people, account, users = club
    protocol = _protocol_with_fines(db, tenant, template, people, account, status="abgeschlossen")
    request = DocumentRequest(protocol_id=protocol.public_id, document_type="protocol")
    first = asyncio.run(service.render(db, users["reader"], tenant.id, request))
    text = pdf_text(get_object_store().get_bytes(MAIN, first.stored_file.storage_path))
    assert "Anna Admin" in text and "Kurt Kasse" in text
    again = asyncio.run(service.render(db, users["admin"], tenant.id, request))
    assert again.export.public_id == first.export.public_id


# ── 3. Entwurf nur für Bearbeitende ───────────────────────────────────────────────────────────


def test_draft_pdf_only_for_editors(db, club):
    tenant, template, _people, _account, users = club
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="E-1", protocol_date=date(2026, 6, 1), status="durchgeführt")
    element = make_protocol_element(db, protocol.id, section_name="Traktandum")
    make_protocol_text(db, make_protocol_element_block(db, element.id, {}, element_type_code="text").id, "Entwurfsinhalt")
    request = DocumentRequest(protocol_id=protocol.public_id, document_type="protocol")
    drafts_reader = make_current_user(tenant.id, permissions=frozenset({"meetings.read", "meetings.read_drafts"}), user_id=users["reader"].user_id)

    exc = _missing(db, drafts_reader, tenant, request)
    assert [entry.tag for entry in exc.missing] == ["draft_edit"]
    detail = document_routes.http_error(drafts_reader, exc).detail
    assert detail["missing"][0]["permissions"] == ["meetings.edit"]
    with pytest.raises(DocumentAccessMissing):
        asyncio.run(service.render(db, drafts_reader, tenant.id, request))

    result = asyncio.run(service.render(db, users["minutes"], tenant.id, request))
    assert "Entwurf" in pdf_text(get_object_store().get_bytes(MAIN, result.stored_file.storage_path))
    # Die Leserin bekommt das Entwurfs-PDF auch nicht über Download oder Exportliste
    with pytest.raises(HTTPException) as caught:
        access.ensure_can_read_stored_file(db, drafts_reader, result.export.stored_file_id)
    assert caught.value.status_code == 404
    listed = document_routes.list_document_exports(protocol_id=protocol.public_id, document_type=None, limit=100, offset=0, db=db, user=drafts_reader)
    assert result.export.public_id not in {row.id for row in listed}
    # Eine andere Person mit Bearbeitungsrecht bekommt dasselbe PDF
    again = asyncio.run(service.render(db, users["admin"], tenant.id, request))
    assert again.export.public_id == result.export.public_id


def test_preview_pdf_of_a_draft_only_for_editors(db, club):
    tenant, template, _people, _account, users = club
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="E-2", protocol_date=date(2026, 6, 2), status="vorbereitet")
    drafts_reader = make_current_user(tenant.id, permissions=frozenset({"meetings.read", "meetings.read_drafts"}))
    request = DocumentRequest(protocol_id=protocol.public_id, document_type="protocol", options={"watermark": "on"})
    with pytest.raises(DocumentAccessMissing):
        asyncio.run(service.preview_pdf(db, drafts_reader, tenant.id, request, real_data=True))


# ── Fremd-Mandant ─────────────────────────────────────────────────────────────────────────────


def test_foreign_tenant_gets_nothing(db, club):
    tenant, template, people, account, users = club
    protocol = _protocol_with_fines(db, tenant, template, people, account, status="abgeschlossen")
    request = DocumentRequest(protocol_id=protocol.public_id, document_type="protocol")
    auto = asyncio.run(service.render(db, None, tenant.id, request))
    other = make_tenant(db, "Fremd Ein Stand")
    stranger = make_current_user(other.id, role="admin", user_id=users["admin"].user_id)
    with pytest.raises(DocumentNotFoundError):
        service.prepare(db, stranger, other.id, request)
    with pytest.raises(HTTPException) as caught:
        access.ensure_can_read_stored_file(db, stranger, auto.export.stored_file_id)
    assert caught.value.status_code == 404


# ── 4. Altbestand: eingeschränkte/persönliche Fassungen nie mehr ausliefern ───────────────────


def _legacy_export(db, protocol, *, options: dict, created_by: int) -> DocumentExport:
    key = f"exports/generated/{secrets.token_hex(6)}.pdf"
    get_object_store().put_bytes(db, MAIN, key, secrets.token_bytes(16), content_type="application/pdf")
    stored = StoredFile(tenant_id=protocol.tenant_id, original_name="alt.pdf", mime_type="application/pdf", storage_path=key, scan_status="clean")
    db.add(stored)
    db.flush()
    export = DocumentExport(
        tenant_id=protocol.tenant_id, protocol_id=protocol.id, document_type="protocol", title="Alt", stored_file_id=stored.id,
        language="de", content_hash="c", design_hash="d", options_json={"access": [], "access_version": 3, **options}, created_by=created_by,
    )
    db.add(export)
    db.flush()
    db.add(DocumentRegistry(public_id=export.public_id, tenant_id=protocol.tenant_id, sha256=secrets.token_hex(32), document_type="protocol",
                            title="Alt", status_code="abgeschlossen", source_public_id=protocol.public_id))
    db.flush()
    return export


@pytest.mark.parametrize("options", [{"view": "full", "personal": True}, {"view": "full", "restricted": ["finesHidden"]}, {"view": "user:7"}])
def test_legacy_variants_are_never_delivered(db, club, options):
    tenant, template, people, account, users = club
    protocol = _protocol_with_fines(db, tenant, template, people, account, status="abgeschlossen")
    legacy = _legacy_export(db, protocol, options=options, created_by=users["reader"].user_id)
    for key in ("reader", "admin"):
        with pytest.raises(HTTPException):
            access.ensure_can_read_stored_file(db, users[key], legacy.stored_file_id)
        listed = document_routes.list_document_exports(protocol_id=protocol.public_id, document_type=None, limit=100, offset=0, db=db, user=users[key])
        assert legacy.public_id not in {row.id for row in listed}
    # «PDF öffnen» liefert nie die alte Fassung, sondern ein vollständiges PDF
    result = asyncio.run(service.render(db, users["reader"], tenant.id, DocumentRequest(protocol_id=protocol.public_id, document_type="protocol")))
    assert result.export.public_id != legacy.public_id
    # ... und das neue PDF gibt die Datei der alten Fassung frei
    db.refresh(legacy)
    assert legacy.stored_file_id is None


# ── Pendenzen-Rest: Vorgänger-Pendenzen nur, wenn sichtbar ────────────────────────────────────


def test_predecessor_todos_only_when_visible(db, club):
    from datetime import date as _date

    from sqlalchemy import select

    from app.models import ProtocolElement, ProtocolElementBlock, ProtocolTodo
    from app.schemas.protocol import ProtocolCreateFromTemplate
    from app.services.protocol_service import ProtocolService
    from tests.factories import element_type_id, make_element_definition, make_template_element

    tenant, _template, _people, _account, users = club
    template = make_template(db, tenant.id, name="Vorstand Pendenzen")
    block_def = {
        "id": 10, "title": "Pendenzen", "description": None, "block_title": None, "default_content": "",
        "copy_from_last_protocol": False, "element_type_id": element_type_id(db, "todo"), "render_type_id": 2,
        "is_editable": True, "allows_multiple_values": False, "export_visible": True, "is_visible": True,
        "sort_index": 10, "render_order": 10, "configuration_json": {},
    }
    definition = make_element_definition(db, tenant.id, "Pendenzen", blocks=[block_def])
    template_element = make_template_element(db, template.id, definition.id, sort_index=10, section_name="Pendenzen")

    def previous_with_todo(number: str, day: int):
        previous = make_protocol(db, tenant.id, template.id, protocol_number=number, protocol_date=_date(2026, 9, day), status="durchgeführt")
        element = ProtocolElement(protocol_id=previous.id, template_element_id=template_element.id, sort_index=10, section_name_snapshot="Pendenzen")
        db.add(element)
        db.flush()
        block = ProtocolElementBlock(
            protocol_element_id=element.id, element_type_id=element_type_id(db, "todo"), render_type_id=2,
            title_snapshot="Pendenzen", is_editable_snapshot=True, sort_index=10, configuration_snapshot_json={},
        )
        db.add(block)
        db.flush()
        make_protocol_todo(db, block.id, task="Geheime Vorstandspendenz")

    def new_block(protocol_id: int):
        return db.scalar(select(ProtocolElementBlock).join(ProtocolElement).where(
            ProtocolElement.protocol_id == protocol_id, ProtocolElementBlock.element_type_id == element_type_id(db, "todo"),
        ))

    service_ = ProtocolService()
    # Anlegende Person sieht den Entwurf des Vorgängers nicht: nicht übernehmen, neutraler Hinweis
    previous_with_todo("P-1", 1)
    blind = make_current_user(tenant.id, permissions=frozenset({"meetings.read"}), user_id=users["reader"].user_id)
    hidden_id = service_.create_from_template(
        db, ProtocolCreateFromTemplate(template_id=template.public_id, protocol_number="P-2", protocol_date=_date(2026, 10, 1)),
        tenant_id=tenant.id, created_by=None, actor=blind,
    )
    block = new_block(hidden_id)
    assert not list(db.scalars(select(ProtocolTodo).where(ProtocolTodo.protocol_element_block_id == block.id)))
    assert block.configuration_snapshot_json.get("predecessor_todos_hidden") is True
    assert "Geheime" not in str(block.configuration_snapshot_json)

    # Sichtbar (Entwürfe ansehen): wie bisher übernommen, ohne Hinweis
    previous_with_todo("P-3", 15)
    visible_id = service_.create_from_template(
        db, ProtocolCreateFromTemplate(template_id=template.public_id, protocol_number="P-4", protocol_date=_date(2026, 11, 1)),
        tenant_id=tenant.id, created_by=None, actor=users["minutes"],
    )
    block = new_block(visible_id)
    assert [todo.task for todo in db.scalars(select(ProtocolTodo).where(ProtocolTodo.protocol_element_block_id == block.id))] == ["Geheime Vorstandspendenz"]
    assert not (block.configuration_snapshot_json or {}).get("predecessor_todos_hidden")
