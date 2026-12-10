"""«PDF herunterladen» aus der Studio-Vorschau (1.14, Studio P2, Entscheid 9.12.2026).

Beispieldaten frei für alle mit Vorschau-Recht; echte Daten nur mit Export-Recht, immer mit
Wasserzeichen «Entwurf», ohne Register-Eintrag und auditiert wie ein Export."""
from __future__ import annotations

import asyncio
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy import text as sql

from app.api.routes import documents as routes
from app.documents import service
from app.documents.renderer import RenderOutput
from app.documents.service import DocumentRequest, ExportOptions
from app.models import DocumentExport
from tests.factories import make_app_user, make_current_user, make_protocol, make_template, make_tenant

CONTENT = {"masters": [{"id": "default"}], "body": [{"type": "text", "id": "t", "content": {"default": [{"t": "text", "v": "Hallo"}]}}]}


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", lambda: None)


@pytest.fixture
def rendered(monkeypatch):
    """Renderer-Ersatz: hält fest, was gerendert würde (Flags), und liefert ein Mini-PDF."""
    calls: list[dict] = []

    class _Renderer:
        async def render_pdf(self, data, assets=None, *, tenant_id=None):
            calls.append(data)
            return RenderOutput(pdf=b"%PDF-1.7 test")

    monkeypatch.setattr(service, "get_renderer", lambda: _Renderer())
    return calls


@pytest.fixture
def setup(db):
    tenant = make_tenant(db, "PDF-Verein")
    other = make_tenant(db, "Fremder Verein")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2026, 6, 1))
    users = {role: make_app_user(db, email=f"{role}@pdf.example", tenant_id=tenant.id, role_code=role) for role in ("reader", "kassier", "writer")}
    db.flush()
    return {
        "tenant": tenant,
        "protocol": protocol,
        "reader": make_current_user(tenant.id, role="reader", user_id=users["reader"].id),
        "kassier": make_current_user(tenant.id, role="kassier", user_id=users["kassier"].id),
        "writer": make_current_user(tenant.id, role="writer", user_id=users["writer"].id),
        "other_admin": make_current_user(other.id, role="admin", user_id=users["writer"].id),
        "nobody": make_current_user(tenant.id, role="reader", user_id=users["reader"].id, permissions=frozenset()),
    }


def _download(db, user, body):
    return asyncio.run(routes.preview_document_pdf(body, db=db, user=user))


def _audits(db) -> int:
    return db.execute(sql("SELECT count(*) FROM audit_log WHERE action = 'document.preview_pdf'")).scalar_one()


def _exports(db) -> int:
    return db.scalar(select(func.count()).select_from(DocumentExport))


def test_sample_data_pdf_is_free_and_not_audited(db, setup, rendered):
    before, exports = _audits(db), _exports(db)
    response = _download(db, setup["writer"], DocumentRequest(document_type="custom", content=CONTENT, data_mode="sample"))
    assert response.media_type == "application/pdf"
    assert response.body.startswith(b"%PDF")
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["cache-control"] == "no-store"
    assert _audits(db) == before
    assert _exports(db) == exports


def test_real_data_pdf_always_carries_draft_watermark_and_is_audited(db, setup, rendered):
    before, exports = _audits(db), _exports(db)
    # Auch ein ausdrückliches «off» lässt das Wasserzeichen nicht weg
    body = DocumentRequest(protocol_id=setup["protocol"].public_id, options=ExportOptions(watermark="off"))
    _download(db, setup["writer"], body)
    assert rendered[-1]["flags"]["draft"] is True
    assert _audits(db) == before + 1
    # Kein Register-Eintrag, keine Version: das PDF ist kein offizielles Dokument
    assert _exports(db) == exports
    details = db.execute(sql("SELECT details_json::text FROM audit_log WHERE action = 'document.preview_pdf' ORDER BY id DESC LIMIT 1")).scalar_one()
    assert str(setup["protocol"].public_id) in details


def test_unsaved_content_needs_edit_rights(db, setup, rendered):
    with pytest.raises(HTTPException) as denied:
        _download(db, setup["reader"], DocumentRequest(document_type="custom", content=CONTENT, data_mode="sample"))
    assert denied.value.status_code == 403
    assert rendered == []


def test_real_data_needs_export_rights(db, setup, rendered):
    # Ohne meetings.read: weder Vorschau noch Export (beide Prüfungen sind heute meetings.read)
    with pytest.raises(HTTPException) as denied:
        _download(db, setup["nobody"], DocumentRequest(protocol_id=setup["protocol"].public_id))
    assert denied.value.status_code == 403
    assert rendered == []


def test_foreign_protocol_is_not_found(db, setup, rendered):
    with pytest.raises(HTTPException) as missing:
        _download(db, setup["other_admin"], DocumentRequest(protocol_id=setup["protocol"].public_id))
    assert missing.value.status_code == 404
    assert rendered == []


def test_sample_mode_with_a_protocol_counts_as_real_data(db, setup, rendered):
    """Security-Review P2 (M1): Beispieldaten mit Protokoll übernehmen Kopfdaten bzw. mit
    Sitzungsvorlage Traktanden und Inhalte der echten Sitzung - also Wasserzeichen, Export-Recht, Audit."""
    before = _audits(db)
    _download(db, setup["writer"], DocumentRequest(protocol_id=setup["protocol"].public_id, data_mode="sample"))
    assert rendered[-1]["flags"]["draft"] is True
    assert _audits(db) == before + 1
    with pytest.raises(HTTPException) as denied:
        _download(db, setup["nobody"], DocumentRequest(protocol_id=setup["protocol"].public_id, data_mode="sample"))
    assert denied.value.status_code == 403


def test_unsaved_revision_needs_edit_rights(db, setup, rendered):
    import uuid

    with pytest.raises(HTTPException) as denied:
        _download(db, setup["reader"], DocumentRequest(document_type="custom", revision_id=uuid.uuid4(), data_mode="sample"))
    assert denied.value.status_code == 403
    assert rendered == []


def test_draft_pdf_download_only_with_edit_rights(db, setup, rendered):
    """1.14 (Entscheid 10.12.2026): das PDF eines offenen Protokolls nur für Bearbeitende - auch
    über «PDF herunterladen» der Vorschau; Entwürfe lesen genügt nicht."""
    with pytest.raises(HTTPException) as denied:
        _download(db, setup["kassier"], DocumentRequest(protocol_id=setup["protocol"].public_id))
    assert denied.value.status_code == 403
    assert denied.value.detail["code"] == "documentAccessMissing"
    assert rendered == []
