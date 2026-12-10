"""Routen Export Center: Export (PDF), Vorschau (inkl. Studio-Vorschau und Rechte), Zusatzformate,
Exporthistorie, Auswahlquellen, Mandantentrennung."""
from __future__ import annotations

import asyncio
from datetime import date

import pytest

from tests.render_helpers import render_now
import io
import secrets

import msoffcrypto
import pyzipper
from msoffcrypto.exceptions import InvalidKeyError
from openpyxl import load_workbook
from fastapi import HTTPException

from app.api.routes import documents as routes
from app.documents.service import DocumentRequest
from app.models import DocumentExport, DocumentTemplate, Protocol, Template
from tests.factories import (
    make_app_user,
    make_current_user,
    make_event,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_protocol_todo,
    make_template,
    make_tenant,
    system_role_permissions,
)


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    """Routen rollen bei kuratierten Fehlern zurück. In der Testsitzung würde das die ganze
    Testwelt verwerfen; die äussere Testtransaktion räumt ohnehin auf."""
    monkeypatch.setattr(db, "rollback", lambda: None)


@pytest.fixture
def setup(db):
    tenant = make_tenant(db, "API-Verein")
    other = make_tenant(db, "Anderer Verein")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="A-1", protocol_date=date(2026, 6, 1))
    element = make_protocol_element(db, protocol.id, section_name="Traktandum 1")
    text_block = make_protocol_element_block(db, element.id, {}, element_type_code="text")
    make_protocol_text(db, text_block.id, "Inhalt")
    todo_block = make_protocol_element_block(db, element.id, {}, element_type_code="todo", sort_index=1)
    # Pendenz ohne Protokoll: die Export-Tests laufen als reiner Leser, und Pendenzen aus dem
    # Protokollentwurf oben sieht ein Leser seit 1.12.2 (B-5) erst nach dem Abschluss.
    # Seit 1.14 sieht ein Leser eine Pendenz ohne Protokoll nur, wenn sie ihm zugewiesen ist.
    free_todo = make_protocol_todo(db, None, task="Getränke besorgen", tenant_id=tenant.id)
    make_event(db, tenant.id, title="Sommerfest", event_date=date(2099, 7, 4))
    users = {role: make_app_user(db, email=f"{role}@api.example", tenant_id=tenant.id, role_code=role) for role in ("reader", "kassier", "writer", "admin")}
    free_todo.assigned_participant_id = users["reader"].id
    db.flush()
    return {
        "tenant": tenant,
        "other": other,
        "protocol": protocol,
        "todo_block": todo_block,
        "reader": make_current_user(tenant.id, role="reader", user_id=users["reader"].id),
        # Liest Entwürfe (meetings.read_drafts), bearbeitet aber nichts - der Protokollentwurf
        # oben ist für einen reinen Leser seit RBAC S-2 auch per ID nicht mehr lesbar.
        "kassier": make_current_user(tenant.id, role="kassier", user_id=users["kassier"].id),
        "writer": make_current_user(tenant.id, role="writer", user_id=users["writer"].id),
        "admin": make_current_user(tenant.id, role="admin", user_id=users["admin"].id),
        "other_admin": make_current_user(other.id, role="admin", user_id=users["admin"].id),
    }


def test_render_protocol_and_list_exports(db, setup):
    body = DocumentRequest(protocol_id=setup["protocol"].public_id)
    # Entwurf: PDF nur mit Bearbeitungsrecht (1.14)
    result = render_now(body, db=db, user=setup["writer"])
    assert result.document_type == "protocol" and result.content_url
    assert result.verify_url.endswith(f"/verify?id={result.id}") and len(result.short_id) == 9
    assert result.template_system_key == "protocol_standard" and result.design_hash and result.content_hash
    listed = routes.list_document_exports(protocol_id=setup["protocol"].public_id, document_type=None, limit=5, offset=0, db=db, user=setup["admin"])
    assert [item.id for item in listed] == [result.id]


def test_export_list_hides_draft_protocol_exports_from_readers(db, setup):
    """Nachtlauf 2026-11-18 (dokumente/rechte): ohne protocol_id lieferte die Exportliste jedem
    Leser alle Exporte des Mandanten - auch Titel, Nummer und Prüf-ID von Exporten eines
    Protokollentwurfs, den er weder in der Protokollliste noch per ID sehen darf."""
    draft_export = render_now(DocumentRequest(protocol_id=setup["protocol"].public_id), db=db, user=setup["writer"])

    def listed_ids(user):
        return [item.id for item in routes.list_document_exports(protocol_id=None, document_type=None, limit=20, offset=0, db=db, user=user)]

    assert draft_export.id in listed_ids(setup["writer"])
    assert draft_export.id in listed_ids(setup["admin"])
    # 1.14: Entwurfs-PDFs nur für Bearbeitende - auch wer Entwürfe lesen darf, sieht sie nicht
    assert draft_export.id not in listed_ids(setup["kassier"])
    assert draft_export.id not in listed_ids(setup["reader"])


def test_foreign_protocol_and_template_are_not_found(db, setup):
    with pytest.raises(HTTPException) as excinfo:
        render_now(DocumentRequest(protocol_id=setup["protocol"].public_id), db=db, user=setup["other_admin"])
    assert excinfo.value.status_code == 404
    own = DocumentTemplate(tenant_id=setup["tenant"].id, origin="tenant", name="Eigen", document_type="todos")
    db.add(own)
    db.flush()
    with pytest.raises(HTTPException) as excinfo:
        render_now(DocumentRequest(document_type="todos", template_id=own.public_id), db=db, user=setup["other_admin"])
    assert excinfo.value.status_code == 404


def test_studio_preview_fields_are_rejected_on_export(db, setup):
    with pytest.raises(HTTPException) as excinfo:
        render_now(DocumentRequest(document_type="todos", data_mode="sample"), db=db, user=setup["admin"])
    assert excinfo.value.status_code == 422


def test_preview_returns_png_data_urls_and_diagnostics(db, setup):
    result = asyncio.run(routes.preview_document(DocumentRequest(protocol_id=setup["protocol"].public_id), _ConnectedRequest(), max_pages=1, db=db, user=setup["kassier"]))
    assert result.pages and result.pages[0].startswith("data:image/png;base64,")
    assert result.template_source == "platform_default" and result.diagnostics == []


def test_preview_of_unsaved_content_needs_edit_rights(db, setup):
    content = {"masters": [{"id": "default"}], "body": [{"type": "text", "id": "t", "content": {"default": [{"t": "bind", "path": "gibt.es_nicht"}]}}]}
    body = DocumentRequest(document_type="custom", content=content, data_mode="sample")
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(routes.preview_document(body, _ConnectedRequest(), max_pages=1, db=db, user=setup["reader"]))
    assert excinfo.value.status_code == 403
    result = asyncio.run(routes.preview_document(body, _ConnectedRequest(), max_pages=1, db=db, user=setup["writer"]))
    assert [(item.node_id, item.code) for item in result.diagnostics] == [("t", "unknownBinding")]
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(routes.preview_document(DocumentRequest(document_type="custom", brand_tokens={}), _ConnectedRequest(), max_pages=1, db=db, user=setup["writer"]))
    assert excinfo.value.status_code == 403


def test_canvas_returns_hints_brand_and_snippets_with_studio_rights(db, setup):
    """Arbeitsfläche des Designers: nur mit ungespeichertem Inhalt und Bearbeitungsrecht; liefert
    aufgelöste Texte, Brand-Werte und Fachkomponenten als SVG-Ausschnitt."""
    content = {"masters": [{"id": "default"}], "body": [
        {"type": "text", "id": "t", "content": {"default": [{"t": "bind", "path": "document.number"}]}},
        {"type": "data_block", "id": "todos", "component": "todo_table"},
    ]}
    body = DocumentRequest(document_type="protocol", content=content, data_mode="sample")
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(routes.preview_canvas(body, _ConnectedRequest(), db=db, user=setup["reader"]))
    assert excinfo.value.status_code == 403
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(routes.preview_canvas(DocumentRequest(protocol_id=setup["protocol"].public_id), _ConnectedRequest(), db=db, user=setup["writer"]))
    assert excinfo.value.status_code == 422
    result = asyncio.run(routes.preview_canvas(body, _ConnectedRequest(), db=db, user=setup["writer"]))
    assert result.hints["texts"]["t@"] == {"inlines": ["2026-03"]}
    assert result.brand["fonts"]["body"] and result.brand["typography"]["base_size"] > 0
    assert result.snippets["todos@"].startswith("data:image/svg+xml;base64,") and result.snippet_pad > 0
    # Fremder Mandant: die Protokoll-ID wird mandantengebunden aufgelöst
    foreign = DocumentRequest(document_type="protocol", content=content, protocol_id=setup["protocol"].public_id)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(routes.preview_canvas(foreign, _ConnectedRequest(), db=db, user=setup["other_admin"]))
    assert excinfo.value.status_code == 404


# Zur Laufzeit erzeugt (SECURITY-RULES §5.1), mindestens 12 Zeichen
EXPORT_PASSWORD = secrets.token_urlsafe(16)


def _decrypt(response, *, binary: bool = False):
    """Verschlüsselte Exporte kommen als Excel mit Passwort (SECURITY-RULES §4.4): entschlüsseln und
    alle Zellen als Text (oder die entschlüsselte .xlsx) zurückgeben."""
    assert response.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    office = msoffcrypto.OfficeFile(io.BytesIO(response.body))
    office.load_key(password=EXPORT_PASSWORD)
    plain = io.BytesIO()
    office.decrypt(plain)
    if binary:
        return plain.getvalue()
    workbook = load_workbook(plain)
    return "\n".join(";".join(str(value) for value in row if value is not None) for sheet in workbook for row in sheet.iter_rows(values_only=True))


def test_csv_and_xlsx_exports_require_a_password_and_are_encrypted(db, setup):
    """Exporte mit Personendaten verlassen den Server nur verschlüsselt."""
    with pytest.raises(HTTPException) as excinfo:
        routes.export_document_format(routes.FormatExportRequest(document_type="todos", format="csv"), db=db, user=setup["reader"])
    assert excinfo.value.status_code == 422
    with pytest.raises(HTTPException) as excinfo:
        routes.export_document_format(routes.FormatExportRequest(document_type="todos", format="csv", password=" " * 12), db=db, user=setup["reader"])
    assert excinfo.value.status_code == 422
    response = routes.export_document_format(routes.FormatExportRequest(document_type="todos", format="csv", password=EXPORT_PASSWORD), db=db, user=setup["reader"])
    assert "Getränke besorgen".encode("utf-8") not in response.body
    # Auch «CSV» kommt verschlüsselt als Excel (reiner Text kann kein Passwort tragen)
    assert response.headers["content-disposition"].endswith('.xlsx"')
    wrong = msoffcrypto.OfficeFile(io.BytesIO(response.body))
    wrong.load_key(password="falsches-passwort-123")
    with pytest.raises(InvalidKeyError):
        wrong.decrypt(io.BytesIO())
    assert "Getränke besorgen" in _decrypt(response)

    # Variante AES-ZIP: CSV bleibt CSV, nur mit dem Passwort lesbar
    zipped = routes.export_document_format(
        routes.FormatExportRequest(document_type="todos", format="csv", password=EXPORT_PASSWORD, encryption="zip"), db=db, user=setup["reader"]
    )
    assert zipped.media_type == "application/zip" and zipped.headers["content-disposition"].endswith('.csv.zip"')
    assert "Getränke besorgen".encode("utf-8") not in zipped.body
    with pyzipper.AESZipFile(io.BytesIO(zipped.body)) as archive:
        archive.setpassword(b"falsches-passwort-123")
        with pytest.raises(RuntimeError):
            archive.read(archive.namelist()[0])
        archive.setpassword(EXPORT_PASSWORD.encode("utf-8"))
        (name,) = archive.namelist()
        assert name.endswith(".csv") and "Getränke besorgen" in archive.read(name).decode("utf-8")

    # Bewusst abgewählt: unverschlüsselte Datei, im Audit vermerkt
    plain = routes.export_document_format(routes.FormatExportRequest(document_type="todos", format="csv", encrypt=False), db=db, user=setup["reader"])
    assert plain.media_type.startswith("text/csv") and "Getränke besorgen" in plain.body.decode("utf-8")


def test_extra_formats(db, setup):
    csv = routes.export_document_format(routes.FormatExportRequest(document_type="todos", format="csv", password=EXPORT_PASSWORD), db=db, user=setup["reader"])
    assert "Getränke besorgen" in _decrypt(csv)
    markdown = routes.export_document_format(routes.FormatExportRequest(document_type="todos", format="markdown"), db=db, user=setup["reader"])
    assert "Getränke besorgen" in markdown.body.decode("utf-8")
    ics = routes.export_document_format(routes.FormatExportRequest(document_type="events", format="ics"), db=db, user=setup["reader"])
    assert "BEGIN:VCALENDAR" in ics.body.decode("utf-8") and "Sommerfest" in ics.body.decode("utf-8")
    # Protokoll-Export braucht eine Tabelle: Pendenz im Protokoll (Entwurf: nur mit Bearbeitungsrecht)
    make_protocol_todo(db, setup["todo_block"].id, task="Im Protokoll", tenant_id=setup["tenant"].id)
    xlsx = routes.export_document_format(routes.FormatExportRequest(protocol_id=setup["protocol"].public_id, format="xlsx", password=EXPORT_PASSWORD), db=db, user=setup["admin"])
    assert xlsx.headers["content-disposition"].endswith('.xlsx"')
    assert _decrypt(xlsx, binary=True)[:2] == b"PK"
    with pytest.raises(HTTPException) as excinfo:
        routes.export_document_format(routes.FormatExportRequest(document_type="form", format="csv", password=EXPORT_PASSWORD), db=db, user=setup["reader"])
    assert excinfo.value.status_code == 422


def test_export_columns_can_be_deselected(db, setup):
    request = DocumentRequest(document_type="todos")
    columns = routes.export_document_columns(request, db=db, user=setup["reader"]).columns
    assert "Aufgabe" in columns and "Fällig" in columns

    csv = routes.export_document_format(
        routes.FormatExportRequest(document_type="todos", format="csv", password=EXPORT_PASSWORD, exclude_columns=["Fällig"]), db=db, user=setup["reader"]
    )
    csv = _decrypt(csv)
    assert "Getränke besorgen" in csv and "Fällig" not in csv

    markdown = routes.export_document_format(
        routes.FormatExportRequest(document_type="todos", format="markdown", exclude_columns=["Fällig", "Verantwortlich"]),
        db=db, user=setup["reader"],
    ).body.decode("utf-8")
    # WhatsApp: Aufgabe fett, keine Markdown-Überschriften/Tabellen, abgewählte Felder fehlen
    assert "*Getränke besorgen*" in markdown
    assert "#" not in markdown and "|" not in markdown
    assert "Fällig" not in markdown and "Verantwortlich" not in markdown

    with pytest.raises(HTTPException) as excinfo:
        routes.export_document_format(
            routes.FormatExportRequest(document_type="todos", format="csv", password=EXPORT_PASSWORD, exclude_columns=columns), db=db, user=setup["reader"]
        )
    assert excinfo.value.status_code == 422


def test_page_params_reach_matching_components(db, setup):
    # Filter der Todo-Seite: nur erledigte - keine Zeile, also keine Tabelle für CSV
    with pytest.raises(HTTPException) as excinfo:
        routes.export_document_format(routes.FormatExportRequest(document_type="todos", format="csv", password=EXPORT_PASSWORD, params={"status": "done"}), db=db, user=setup["reader"])
    assert excinfo.value.status_code == 422
    csv = routes.export_document_format(routes.FormatExportRequest(document_type="todos", format="csv", password=EXPORT_PASSWORD, params={"status": "all"}), db=db, user=setup["reader"])
    assert "Getränke besorgen" in _decrypt(csv)


def test_sources_are_tenant_scoped(db, setup):
    options = routes.list_source_options("protocols", protocol_id=None, db=db, user=setup["admin"])
    assert [option.label for option in options] == ["A-1"]
    assert routes.list_source_options("protocols", protocol_id=None, db=db, user=setup["other_admin"]) == []
    with pytest.raises(HTTPException):
        routes.list_source_options("gibts_nicht", protocol_id=None, db=db, user=setup["admin"])


def test_protocol_drafts_always_carry_the_watermark(db, setup):
    """Entwürfe tragen immer das Wasserzeichen «Entwurf», auch mit Schreibrecht und «off»
    (früher STUDIO-007: nur Leser behielten es)."""
    from app.documents import service
    from app.documents.context import DocumentAccessMissing
    from app.documents.service import ExportOptions

    request = DocumentRequest(protocol_id=setup["protocol"].public_id, options=ExportOptions(watermark="off"))
    as_admin = service.prepare(db, setup["admin"], setup["tenant"].id, request)
    as_writer = service.prepare(db, setup["writer"], setup["tenant"].id, request)
    assert as_admin.compiled.data["flags"]["draft"] is True
    assert as_writer.compiled.data["flags"]["draft"] is True
    # 1.14: Entwurf als PDF nur mit Bearbeitungsrecht - Lesen der Entwürfe genügt nicht
    with pytest.raises(DocumentAccessMissing):
        service.prepare(db, setup["kassier"], setup["tenant"].id, request)


def test_plain_readers_cannot_export_protocol_drafts_at_all(db, setup):
    """RBAC S-2: ohne meetings.read_drafts sind Entwürfe auch per ID nicht lesbar - auch nicht als
    PDF (vorher blendete nur die Protokollliste sie aus)."""
    with pytest.raises(HTTPException) as excinfo:
        render_now(DocumentRequest(protocol_id=setup["protocol"].public_id), db=db, user=setup["reader"])
    # Wie ein unbekanntes Protokoll (404), der Entwurf verrät seine Existenz nicht
    assert excinfo.value.status_code == 404


def test_overridden_protocol_title_is_noted_in_the_registry(db, setup):
    from sqlalchemy import select

    from app.documents.service import ExportOptions
    from app.models import DocumentRegistry

    plain = render_now(DocumentRequest(protocol_id=setup["protocol"].public_id), db=db, user=setup["writer"])
    renamed = render_now(
        DocumentRequest(protocol_id=setup["protocol"].public_id, options=ExportOptions(title="Genehmigtes Protokoll")), db=db, user=setup["writer"],
    )
    flags = dict(db.execute(select(DocumentRegistry.public_id, DocumentRegistry.title_overridden)).all())
    assert flags[plain.id] is False and flags[renamed.id] is True


def test_list_sources_and_list_export_require_writer(db, setup):
    """TYPST-002: Leser bekommen weder die Listenauswahl noch den Listeninhalt (wie GET /api/lists)."""
    with pytest.raises(HTTPException) as excinfo:
        routes.list_source_options("lists", protocol_id=None, db=db, user=setup["reader"])
    assert excinfo.value.status_code == 403
    with pytest.raises(HTTPException) as excinfo:
        render_now(DocumentRequest(document_type="list"), db=db, user=setup["reader"])
    assert excinfo.value.status_code == 403
    assert routes.list_source_options("lists", protocol_id=None, db=db, user=setup["writer"]) == []


def test_reader_can_download_own_rendered_pdf(db, setup):
    """TYPST-003: Leser dürfen ihre selbst erzeugten PDFs ohne Protokollbezug laden, andere
    Leser und fremde Mandanten nicht; Schreibende wie bisher."""
    from app.api.routes import files as file_routes
    from app.models import StoredFile
    from app.services.access_service import AccessService

    tenant = setup["tenant"]
    owner = make_app_user(db, "leser-pdf@example.com", tenant_id=tenant.id, role_code="reader")
    other = make_app_user(db, "anderer-leser@example.com", tenant_id=tenant.id, role_code="reader")
    reader = make_current_user(tenant.id, role="reader", user_id=owner.id)
    # Termine: braucht keine weiteren Datenrechte (Statistik enthielte fremde Pendenzen, 1.14)
    result = render_now(DocumentRequest(document_type="events"), db=db, user=reader)
    assert result.content_url
    response = file_routes.get_stored_file_content(result.generated_file_id, db=db, user=reader)
    assert response.status_code == 200

    stored = db.query(StoredFile).filter(StoredFile.public_id == result.generated_file_id).one()
    access = AccessService()
    with pytest.raises(HTTPException) as excinfo:
        access.ensure_can_read_stored_file(db, make_current_user(tenant.id, role="reader", user_id=other.id), stored.id)
    assert excinfo.value.status_code == 404
    with pytest.raises(HTTPException) as excinfo:
        access.ensure_can_read_stored_file(db, make_current_user(setup["other"].id, role="reader", user_id=owner.id), stored.id)
    assert excinfo.value.status_code == 404
    # Termine verlangen keine Datenrechte: wer alle Personendaten sieht, liest den Export mit
    assert db.query(DocumentExport).filter(DocumentExport.stored_file_id == stored.id).one().options_json["access"] == []
    writer_all = make_current_user(tenant.id, user_id=other.id, permissions=system_role_permissions("writer") | {"todos.read_all"})
    access.ensure_can_read_stored_file(db, writer_all, stored.id)


class _ConnectedRequest:
    """Stand-in für den Request der Vorschau-Route: der Client bleibt verbunden."""

    async def is_disconnected(self) -> bool:
        return False


def test_preview_with_session_template_uses_its_agenda_and_latest_session(db, setup):
    """Vorlagen-Editor: ohne Protokoll-ID die letzte Sitzung der Vorlage; eine fremde
    Sitzungsvorlage ist nicht auffindbar."""
    template_id = db.get(Protocol, setup["protocol"].id).template_id
    template_public_id = db.get(Template, template_id).public_id
    body = DocumentRequest(document_type="protocol", protocol_template_id=template_public_id)
    result = asyncio.run(routes.preview_document(body, _ConnectedRequest(), max_pages=1, db=db, user=setup["reader"]))
    assert result.pages
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(routes.preview_document(body, _ConnectedRequest(), max_pages=1, db=db, user=setup["other_admin"]))
    assert excinfo.value.status_code == 404
    with pytest.raises(HTTPException) as excinfo:
        render_now(body, db=db, user=setup["admin"])
    assert excinfo.value.status_code == 422



def test_todo_export_filters_by_due_date_tag_and_manual_selection(db, setup):
    """Export-Dialog: Fällig bis, nur mit Tag, einzelne Pendenzen abwählen."""
    from sqlalchemy import select
    from app.models import ProtocolTodo

    def exported(**params) -> str:
        try:
            return _decrypt(routes.export_document_format(
                routes.FormatExportRequest(document_type="todos", format="csv", password=EXPORT_PASSWORD, params={"status": "all", **params}), db=db, user=setup["reader"]
            ))
        except HTTPException as exc:
            assert exc.status_code == 422  # keine Zeile mehr -> keine Tabelle
            return ""

    assert "Getränke besorgen" in exported()
    todo = db.scalar(select(ProtocolTodo).where(ProtocolTodo.task == "Getränke besorgen"))
    assert "Getränke besorgen" not in exported(exclude_ids=[str(todo.public_id)])
    assert "Getränke besorgen" not in exported(tag="gibts-nicht")


def test_export_preview_matches_export_without_audit(db, setup, monkeypatch):
    """Vorschau im Export-Dialog: dieselben Daten wie der Export, aber kein Audit-Eintrag (sonst
    einer je Filteränderung) und keine Kalender-Vorschau."""
    logged: list[str] = []
    monkeypatch.setattr(routes.audit, "log", lambda db, action, **kwargs: logged.append(action))

    table = routes.export_document_preview(routes.FormatExportRequest(document_type="todos", format="csv", exclude_columns=["Fällig"]), db=db, user=setup["reader"])
    header, *rows = table.tables[0].rows
    assert "Aufgabe" in header and "Fällig" not in header
    assert any("Getränke besorgen" in row for row in rows) and table.tables[0].total_rows == len(rows)

    text = routes.export_document_preview(routes.FormatExportRequest(document_type="todos", format="markdown"), db=db, user=setup["reader"])
    assert "*Getränke besorgen*" in text.text and not text.tables
    assert logged == []

    # Neue Filter des Export-Dialogs kommen als Seitenkontext an
    overdue = routes.export_document_preview(
        routes.FormatExportRequest(document_type="todos", format="csv", params={"overdue_only": True, "status": "all"}), db=db, user=setup["reader"]
    )
    # «Getränke besorgen» hat keine Fälligkeit, ist also nicht überfällig
    assert not any("Getränke besorgen" in row for table in overdue.tables for row in table.rows)

    with pytest.raises(HTTPException) as excinfo:
        routes.export_document_preview(routes.FormatExportRequest(document_type="events", format="ics"), db=db, user=setup["reader"])
    assert excinfo.value.status_code == 422



def test_markdown_and_ics_exports_are_audited_without_content(db, setup):
    """SECURITY-RULES §4.4 (Ausnahme, Entscheid 1.6): ICS und Markdown gehen unverschlüsselt raus
    (Kalender-Import bzw. Zwischenablage), jeder Export steht aber im Audit-Log - ohne Inhalt."""
    from sqlalchemy import text as sql

    routes.export_document_format(routes.FormatExportRequest(document_type="todos", format="markdown"), db=db, user=setup["reader"])
    routes.export_document_format(routes.FormatExportRequest(document_type="events", format="ics"), db=db, user=setup["reader"])
    rows = db.execute(sql(
        "SELECT action, details_json::text FROM audit_log WHERE action IN ('document.export_markdown', 'document.export_ics') ORDER BY id"
    )).all()
    assert [row[0] for row in rows][-2:] == ["document.export_markdown", "document.export_ics"]
    for _, details in rows[-2:]:
        assert '"encrypted": false' in details
        assert "Getränke besorgen" not in details and "Sommerfest" not in details
