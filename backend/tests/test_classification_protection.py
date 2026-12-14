"""Klassifizierung - Schutz vertraulich (hocX 1.16, Paket K8).

- Downloads ab «vertraulich» nur verschlüsselt: GET-Wege lehnen ab (409 bzw. 303 auf die
  Passwort-Seite), der POST-Weg liefert PDF bzw. ZIP mit Passwort (AES-256); Passwort nie im Echo.
- Herabstufen: eine Regel (Begründung, MFA-Sitzung, Step-up, Audit) in allen Routen.
- Pendenzen-Busse behält ihre Stufe nach dem Löschen der Pendenz (Migration 1240).
- Echtheitsprüfung: vertrauliche Dokumente nur «echt», ohne Titel, Status, Version, Datum.
"""
from __future__ import annotations

import asyncio
import inspect
import io
import uuid
from dataclasses import replace
from datetime import date

import pytest
import pyzipper
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

from app.api.routes import classification as classification_routes
from app.api.routes import events as event_routes
from app.api.routes import files as files_routes
from app.api.routes import finance_receipts as finance_receipt_routes
from app.api.routes import submission_assignments as submission_routes
from app.models.entities import DocumentRegistry, ProtocolTodo, TodoFine
from app.services import classification_change, notification_classification, protected_download
from tests.factories import (
    make_app_user,
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)
from tests.test_share_link_routes import _isolated_storage_root, _make_file  # noqa: F401 - Fixture

INTERNAL, CONFIDENTIAL = 1, 2
PASSWORD = "k8-" + uuid.uuid4().hex  # zur Laufzeit erzeugt (SECURITY-RULES 5.1)


class _Request:
    def __init__(self, headers: dict[str, str] | None = None) -> None:
        self.headers = headers or {}


def _pdf_bytes() -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(72, 72)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


async def _body(response) -> bytes:
    if hasattr(response, "body_iterator"):
        return b"".join([chunk async for chunk in response.body_iterator])
    if hasattr(response, "path"):
        with open(response.path, "rb") as handle:
            return handle.read()
    return response.body


def _protected(db, user, stored, method="zip"):
    payload = files_routes.StoredFileProtectedDownload(password=PASSWORD, method=method)

    async def run():
        response = await files_routes.protected_download_stored_file(stored.public_id, payload, _Request(), db, user)
        content = await _body(response)
        if response.background is not None:
            await response.background()
        return response, content

    return asyncio.run(run())


# ── Verschlüsselte Downloads ────────────────────────────────────────────────────────────────


def test_confidential_file_is_not_served_plain(db):
    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "geheim.png")
    photo.classification = CONFIDENTIAL
    plain = _make_file(db, tenant.id, "normal.png")
    db.flush()
    admin = make_current_user(tenant.id, role="admin")

    with pytest.raises(HTTPException) as fetched:
        files_routes.download_stored_file(photo.public_id, _Request(), "image", db, admin)
    assert fetched.value.status_code == 409 and fetched.value.detail["code"] == protected_download.ENCRYPTION_REQUIRED
    assert fetched.value.detail["protected_path"].startswith(f"/api/stored-files/{photo.public_id}/protected-download")

    with pytest.raises(HTTPException) as navigated:
        files_routes.download_stored_file(photo.public_id, _Request({"sec-fetch-dest": "document"}), "image", db, admin)
    assert navigated.value.status_code == 303
    assert navigated.value.headers["Location"].startswith(f"{protected_download.PAGE_PATH}?target=%2Fapi%2Fstored-files%2F")

    # «intern» bleibt unverändert
    assert files_routes.download_stored_file(plain.public_id, _Request(), "image", db, admin).status_code == 200
    # wer die Datei nicht sieht, bekommt weiterhin 404 (kein Stufen-Orakel)
    with pytest.raises(HTTPException) as hidden:
        files_routes.download_stored_file(photo.public_id, _Request(), "image", db, make_current_user(tenant.id, role="writer"))
    assert hidden.value.status_code == 404


def test_protected_download_is_an_aes_zip_and_audited(db):
    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "geheim.png")
    photo.classification = CONFIDENTIAL
    db.flush()
    admin = make_current_user(tenant.id, role="admin")

    response, content = _protected(db, admin, photo)
    assert response.media_type == "application/zip" and response.headers["cache-control"] == "private, no-store"
    with pyzipper.AESZipFile(io.BytesIO(content)) as archive:
        assert archive.infolist()[0].compress_type is not None
        with pytest.raises(RuntimeError):
            archive.read("geheim.png")  # ohne Passwort nicht lesbar
        archive.setpassword(PASSWORD.encode())
        assert archive.read("geheim.png").startswith(b"\x89PNG")
    row = db.execute(
        text("SELECT details_json FROM audit_log WHERE action = 'file.download_protected' ORDER BY id DESC LIMIT 1")
    ).scalar()
    assert row["method"] == "zip" and PASSWORD not in str(row)


def test_pdf_with_password_opens_only_with_the_password(db):
    from pypdf import PdfReader

    tenant = make_tenant(db)
    stored = _make_file(db, tenant.id, "bericht.pdf", content=_pdf_bytes(), mime_type="application/pdf")
    stored.classification = CONFIDENTIAL
    db.flush()
    response, content = _protected(db, make_current_user(tenant.id, role="admin"), stored, method="pdf")
    assert response.media_type == "application/pdf"
    reader = PdfReader(io.BytesIO(content))
    assert reader.is_encrypted
    assert not reader.decrypt("falsch-falsch-falsch")
    assert reader.decrypt(PASSWORD) and len(reader.pages) == 1


def test_protocol_image_inherits_the_protocol_level_for_downloads(db):
    from app.models.entities import ProtocolImage

    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {})
    photo = _make_file(db, tenant.id, "bild.png")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=photo.id))
    db.flush()
    assert protected_download.download_level(db, photo.id) == INTERNAL
    protocol.classification = CONFIDENTIAL
    db.flush()
    assert protected_download.download_level(db, photo.id) == CONFIDENTIAL


def test_password_is_never_echoed():
    with pytest.raises(HTTPException) as short:
        protected_download.validated_password(protected_download.ProtectedDownloadRequest(password="kurz"))
    assert short.value.status_code == 422 and "kurz" not in str(short.value.detail)
    with pytest.raises(ValidationError) as too_long:
        protected_download.ProtectedDownloadRequest(password="x" * 600)
    assert "x" * 600 not in str(too_long.value)
    assert "geheim" not in repr(protected_download.ProtectedDownloadRequest(password="geheim-geheim-geheim"))


def test_confidential_document_export_cannot_skip_encryption():
    from app.api.routes import documents

    source = inspect.getsource(documents.export_document_format)
    assert "protected_download.requires_encryption" in source and "export_encryption_required" in source


# ── Herabstufen: eine Regel ────────────────────────────────────────────────────────────────

LOWERING_ROUTES = [
    (classification_routes.put_protocol_classification, "protocol.classification_lower"),
    (event_routes.put_event_classification, "event.classification_lower"),
    (submission_routes.put_assignment_classification, "submission_assignment.classification_lower"),
    (files_routes._change_file_levels, "file.classification_lower"),
    (files_routes.put_album_classification, "album.classification_lower"),
    (finance_receipt_routes.put_receipt_classification, "finance_receipt.classification_lower"),
]


@pytest.mark.parametrize(("route", "action"), LOWERING_ROUTES, ids=[action for _, action in LOWERING_ROUTES])
def test_every_lowering_route_uses_the_one_rule(route, action):
    source = inspect.getsource(route)
    assert f'classification_change.ensure_lowering_allowed(user, action="{action}", reason=payload.reason)' in source
    assert "classification_change.audit_action(" in source and "classification_change.audit_details(" in source


def test_lowering_checks_reason_before_mfa_and_step_up():
    user = replace(make_current_user(1, role="admin"), mfa_verified=False)
    with pytest.raises(HTTPException) as no_reason:
        classification_change.ensure_lowering_allowed(user, action="x.classification_lower", reason=" a ")
    assert no_reason.value.status_code == 422
    with pytest.raises(HTTPException) as no_mfa:
        classification_change.ensure_lowering_allowed(user, action="x.classification_lower", reason="Versehen")
    assert no_mfa.value.detail["code"] == "classification_mfa_required"
    assert classification_change.audit_details(2, 1, lowering=True, reason=" Versehen ") == {"from": 2, "to": 1, "reason": "Versehen"}
    assert classification_change.audit_action("event", False) == "event.classification_raised"


# ── Pendenzen-Busse behält ihre Stufe ──────────────────────────────────────────────────────


def _fine(db, tenant_id: int, todo: ProtocolTodo | None, user_id: int) -> TodoFine:
    fine = TodoFine(
        tenant_id=tenant_id, protocol_todo_id=todo.id if todo else None, participant_id=user_id, participant_name_snapshot="Anna A",
        task_snapshot="Pendenz", due_date=date(2026, 1, 1), completed_on=date(2026, 1, 3), days_late=2, amount=5,
    )
    db.add(fine)
    db.flush()
    db.refresh(fine)
    return fine


def test_todo_fine_keeps_its_level_after_the_todo_is_deleted(db):
    tenant = make_tenant(db)
    anna = make_app_user(db, f"anna-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="todo")
    todo = make_protocol_todo(db, block.id, task="Pendenz", tenant_id=tenant.id)

    fine = _fine(db, tenant.id, todo, anna.id)
    assert fine.classification == INTERNAL
    # Protokoll später hochgestuft, dann Pendenz gelöscht: die Busse übernimmt die letzte Stufe
    protocol.classification = CONFIDENTIAL
    db.flush()
    db.delete(todo)
    db.flush()
    db.refresh(fine)
    assert fine.protocol_todo_id is None and fine.classification == CONFIDENTIAL
    levels = notification_classification.todo_fine_levels(db, tenant.id, [fine.id])
    assert levels == {str(fine.id): CONFIDENTIAL}


def test_new_fine_of_a_confidential_todo_is_confidential(db):
    tenant = make_tenant(db)
    anna = make_app_user(db, f"anna-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    protocol.classification = CONFIDENTIAL
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="todo")
    todo = make_protocol_todo(db, block.id, task="Pendenz", tenant_id=tenant.id)
    db.flush()
    assert _fine(db, tenant.id, todo, anna.id).classification == CONFIDENTIAL


# ── Echtheitsprüfung ───────────────────────────────────────────────────────────────────────


def test_verify_confirms_only_authenticity_for_confidential_documents(db):
    tenant = make_tenant(db)
    open_hash, secret_hash = uuid.uuid4().hex * 2, uuid.uuid4().hex * 2
    for sha, level, title in ((open_hash, INTERNAL, "Jahresbericht"), (secret_hash, CONFIDENTIAL, "Personalsache Muster")):
        db.add(DocumentRegistry(
            tenant_id=tenant.id, sha256=sha, document_type="protocol", title=title, status_code="abgeschlossen",
            version_label="1.0", classification=level,
        ))
    db.flush()
    row = lambda sha: db.execute(text("SELECT * FROM verify_document(:h)"), {"h": sha}).mappings().one()  # noqa: E731
    shown = row(open_hash)
    assert shown["title"] == "Jahresbericht" and shown["confidential"] is False
    hidden = row(secret_hash)
    assert hidden["confidential"] is True and hidden["document_id"] is not None
    assert hidden["title"] is None and hidden["status_code"] is None and hidden["version_label"] is None and hidden["created_at"] is None


# ── Connector: Opt-in «vertraulich» bleibt aus ─────────────────────────────────────────────


def test_connector_cap_stays_internal():
    """K8 bereitet das Opt-in nur vor: die Obergrenze des Kanals bleibt «intern» (harte Grenze K4).
    Wer sie anhebt, muss Policies 1220/1240 und die Sicherheitsseite im selben Change nachführen."""
    from app.services import content_access

    assert content_access._cap("connector", 99) == INTERNAL
    connector = content_access.clearance_for(make_current_user(1, role="admin"), "connector")
    assert connector.max_level == INTERNAL


def test_assistant_cap_stays_internal():
    """KI-Assistent (1.17, T0): eigener Kanal, höchstens «intern» - unabhängig vom Connector-Kanal
    (dessen Opt-in «vertraulich» darf den Assistenten nie mitöffnen)."""
    from app.services import content_access

    assert content_access._cap("assistant", 99) == INTERNAL
    assistant = content_access.clearance_for(make_current_user(1, role="admin"), "assistant")
    assert assistant.max_level == INTERNAL and assistant.channel == "assistant"


def test_saving_a_confidential_abgabe_pdf_needs_encryption_viewing_does_not(db):
    from tests.document_support import submission_document

    tenant = make_tenant(db)
    assignment, upload, stored = submission_document(db, tenant.id, "bericht.pdf", _pdf_bytes())
    assignment.classification = CONFIDENTIAL
    db.flush()
    admin = make_current_user(tenant.id, role="admin")
    viewed = submission_routes.get_submission_file_content(upload.public_id, stored.public_id, None, db, admin)
    assert viewed.status_code == 200 and viewed.headers["cache-control"] == "private, no-store"
    with pytest.raises(HTTPException) as saving:
        submission_routes.get_submission_file_content(upload.public_id, stored.public_id, None, db, admin, download=True)
    assert saving.value.status_code == 409 and saving.value.detail["protected_path"].endswith("/protected-download")


def test_broken_pdf_falls_back_to_zip(tmp_path):
    broken = tmp_path / "kaputt.pdf"
    broken.write_bytes(b"%PDF-kein-pdf")
    assert protected_download._encrypt_pdf(broken, PASSWORD) is None
