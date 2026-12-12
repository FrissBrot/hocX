"""Belegablage an Buchungen (1.16, Migration 1190).

Prüft: Upload über die gemeinsame Pipeline (PDF/Bild, Magic-Bytes, Virenbefund, Kontext
«finanzen»), Rechte (finances.read sieht, finances.manage lädt hoch/löscht), Mandantentrennung
(fremde Buchung/fremder Beleg = 404), allgemeine Dateiwege lehnen Belege ab, Klassifizierung (K5),
eingefrorene Buchungen (Storno: ergänzen ja, löschen nein), Löschen der Buchung entfernt die
Dateien, Belege-Export der Abrechnung je Termin als AES-ZIP."""
from __future__ import annotations

import asyncio
import io
import secrets
import uuid
from datetime import date
from decimal import Decimal

import pyzipper
import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from sqlalchemy import select
from starlette.datastructures import Headers

from app import scanner
from app.api.routes import finance as finance_routes
from app.api.routes import finance_receipts as receipt_routes
from app.models import FinanceReceipt, StoredFile
from app.schemas.finance import EventSettlementReceiptsExport, FinanceTransactionCreate, FinanceTransactionReverse
from app.services.access_service import AccessService
from tests.factories import make_app_user, make_current_user, make_event, make_finance_account, make_tenant

PDF = b"%PDF-1.7\n%Quittung\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
# Testpasswort zur Laufzeit (SECURITY-RULES 5.1)
PASSWORD = secrets.token_urlsafe(18)


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 10, 10)).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))

    async def clean(contents, **_kwargs):
        return ["clean" for _ in contents]

    monkeypatch.setattr(scanner, "scan_many", clean)


def _file(content: bytes, name: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(content), filename=name, headers=Headers({"content-type": "application/octet-stream"}))


def _upload(db, user, tx_id, *files: tuple[bytes, str]):
    return asyncio.run(receipt_routes.upload_receipts(tx_id, files=[_file(c, n) for c, n in files], db=db, user=user))


def _setup(db, name: str):
    tenant = make_tenant(db, name)
    person = make_app_user(db, email=f"{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id)
    account = make_finance_account(db, tenant.id, name="Lagerkasse")
    camp = make_event(db, tenant.id, title="Sommerlager", event_date=date(2026, 7, 8))
    kassier = make_current_user(tenant.id, role="kassier", user_id=person.id)
    tx = finance_routes.create_transaction(
        account.public_id,
        FinanceTransactionCreate(amount=Decimal("-42.50"), description="Einkauf Migros", transaction_date=date(2026, 7, 9), event_id=camp.public_id),
        db=db, user=kassier,
    )
    return tenant, account, camp, kassier, tx


def test_upload_pdf_and_image_stores_files_in_finance_context(db):
    tenant, account, _camp, kassier, tx = _setup(db, "Beleg Upload")
    result = _upload(db, kassier, tx.id, (PDF, "quittung.pdf"), (_png(), "foto.png"), (b"MZ\x90\x00 kein pdf", "virus.pdf"))

    assert [item.file_name for item in result.created] == ["quittung.pdf", "foto.png"]
    assert [item.code for item in result.rejected] == ["unsupported_format"]
    assert all(item.classification == 1 for item in result.created)  # Standard «intern»
    files = db.scalars(select(StoredFile).join(FinanceReceipt, FinanceReceipt.stored_file_id == StoredFile.id)).all()
    assert {f.context_type for f in files} == {"finanzen"}
    assert {f.mime_type for f in files} == {"application/pdf", "image/png"}

    listed = receipt_routes.list_receipts(tx.id, db=db, user=kassier)
    assert len(listed) == 2 and all(item.deletable for item in listed)
    items = finance_routes.list_transactions(account.public_id, skip=0, limit=50, db=db, user=kassier)
    assert items[0].receipt_count == 2

    content = receipt_routes.get_receipt_content(listed[0].id, db=db, user=kassier)
    assert content.headers["x-content-type-options"] == "nosniff"
    assert content.headers["content-disposition"].startswith("inline")
    download = receipt_routes.get_receipt_content(listed[0].id, download=True, db=db, user=kassier)
    assert download.headers["content-disposition"].startswith("attachment")


def test_reader_sees_but_cannot_upload_or_delete(db):
    tenant, _account, _camp, kassier, tx = _setup(db, "Beleg Leser")
    receipt = _upload(db, kassier, tx.id, (PDF, "quittung.pdf")).created[0]
    reader = make_current_user(tenant.id, permissions=frozenset({"finances.read"}), user_id=kassier.user_id)
    assert [item.id for item in receipt_routes.list_receipts(tx.id, db=db, user=reader)] == [receipt.id]
    with pytest.raises(HTTPException) as upload:
        _upload(db, reader, tx.id, (PDF, "zweite.pdf"))
    assert upload.value.status_code == 403
    with pytest.raises(HTTPException) as delete:
        receipt_routes.delete_receipt(receipt.id, db=db, user=reader)
    assert delete.value.status_code == 403
    nobody = make_current_user(tenant.id, permissions=frozenset({"files.read", "files.manage", "meetings.read"}), user_id=kassier.user_id)
    with pytest.raises(HTTPException) as no_finance:
        receipt_routes.list_receipts(tx.id, db=db, user=nobody)
    assert no_finance.value.status_code == 403


def test_foreign_tenant_gets_the_same_404(db):
    _tenant, _account, _camp, kassier, tx = _setup(db, "Beleg Mandant A")
    receipt = _upload(db, kassier, tx.id, (PDF, "quittung.pdf")).created[0]
    _other, _a, _c, foreign, _tx = _setup(db, "Beleg Mandant B")
    for call in (
        lambda: receipt_routes.list_receipts(tx.id, db=db, user=foreign),
        lambda: _upload(db, foreign, tx.id, (PDF, "fremd.pdf")),
        lambda: receipt_routes.get_receipt_content(receipt.id, db=db, user=foreign),
        lambda: receipt_routes.get_receipt_thumbnail(receipt.id, db=db, user=foreign),
        lambda: receipt_routes.delete_receipt(receipt.id, db=db, user=foreign),
        lambda: receipt_routes.get_receipt_content(uuid.uuid4(), db=db, user=kassier),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    assert db.scalar(select(FinanceReceipt).where(FinanceReceipt.public_id == receipt.id)) is not None


def test_general_file_routes_refuse_receipts(db):
    tenant, _account, _camp, kassier, tx = _setup(db, "Beleg Dateiwege")
    _upload(db, kassier, tx.id, (PDF, "quittung.pdf"))
    stored = db.scalar(select(StoredFile).join(FinanceReceipt, FinanceReceipt.stored_file_id == StoredFile.id))
    admin = make_current_user(tenant.id, role="admin", user_id=kassier.user_id)
    with pytest.raises(HTTPException) as exc:
        AccessService().ensure_can_read_stored_file(db, admin, stored.id)
    assert exc.value.status_code == 404


def test_classification_hides_receipts_above_clearance(db):
    tenant, account, _camp, kassier, tx = _setup(db, "Beleg Stufe")
    receipt = _upload(db, kassier, tx.id, (PDF, "quittung.pdf")).created[0]
    stored = db.scalar(select(StoredFile).join(FinanceReceipt, FinanceReceipt.stored_file_id == StoredFile.id))
    stored.classification = 2  # vertraulich
    db.flush()
    internal_only = make_current_user(tenant.id, role="kassier", user_id=kassier.user_id, max_classification=1)
    assert receipt_routes.list_receipts(tx.id, db=db, user=internal_only) == []
    assert finance_routes.list_transactions(account.public_id, skip=0, limit=50, db=db, user=internal_only)[0].receipt_count == 0
    with pytest.raises(HTTPException) as exc:
        receipt_routes.get_receipt_content(receipt.id, db=db, user=internal_only)
    assert exc.value.status_code == 404


def test_reversed_transaction_receipts_can_be_added_but_not_deleted(db):
    _tenant, _account, _camp, kassier, tx = _setup(db, "Beleg Storno")
    receipt = _upload(db, kassier, tx.id, (PDF, "quittung.pdf")).created[0]
    finance_routes.reverse_transaction(tx.id, FinanceTransactionReverse(reason="Doppelt erfasst"), db=db, user=kassier)

    assert all(not item.deletable for item in receipt_routes.list_receipts(tx.id, db=db, user=kassier))
    with pytest.raises(HTTPException) as exc:
        receipt_routes.delete_receipt(receipt.id, db=db, user=kassier)
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "transaction_frozen"
    added = _upload(db, kassier, tx.id, (PDF, "nachtrag.pdf"))
    assert len(added.created) == 1


def test_delete_receipt_and_transaction_remove_files(db):
    _tenant, _account, _camp, kassier, tx = _setup(db, "Beleg Löschen")
    first, second = _upload(db, kassier, tx.id, (PDF, "a.pdf"), (PDF + b" ", "b.pdf")).created
    receipt_routes.delete_receipt(first.id, db=db, user=kassier)
    assert len(receipt_routes.list_receipts(tx.id, db=db, user=kassier)) == 1
    assert db.scalar(select(StoredFile).where(StoredFile.original_name == "a.pdf")) is None

    finance_routes.delete_transaction(tx.id, db=db, user=kassier)
    assert db.scalar(select(StoredFile).where(StoredFile.original_name == "b.pdf")) is None
    assert db.scalar(select(FinanceReceipt).where(FinanceReceipt.public_id == second.id)) is None


def test_pending_scan_is_quarantined(db, monkeypatch):
    _tenant, _account, _camp, kassier, tx = _setup(db, "Beleg Quarantäne")

    async def pending(contents, **_kwargs):
        return ["pending" for _ in contents]

    monkeypatch.setattr(scanner, "scan_many", pending)
    receipt = _upload(db, kassier, tx.id, (PDF, "quittung.pdf")).created[0]
    assert receipt.scan_status == "pending"
    with pytest.raises(HTTPException) as exc:
        receipt_routes.get_receipt_content(receipt.id, db=db, user=kassier)
    assert exc.value.status_code == 425


def test_event_settlement_receipts_export_is_an_encrypted_zip(db, tmp_path):
    _tenant, _account, camp, kassier, tx = _setup(db, "Beleg Export")
    _upload(db, kassier, tx.id, (PDF, "quittung.pdf"))
    settlement = finance_routes.get_event_settlement(camp.public_id, db=db, user=kassier)
    assert settlement.accounts[0].transactions[0].receipt_count == 1

    with pytest.raises(Exception):
        EventSettlementReceiptsExport(password="kurz")
    response = receipt_routes.export_event_receipts(camp.public_id, EventSettlementReceiptsExport(password=PASSWORD), db=db, user=kassier)
    with pyzipper.AESZipFile(response.path) as archive:
        with pytest.raises(RuntimeError):
            archive.read("belege.csv")  # ohne Passwort nicht lesbar
        archive.setpassword(PASSWORD.encode())
        names = archive.namelist()
        assert "belege.csv" in names
        receipt_member = next(name for name in names if name.endswith("quittung.pdf"))
        assert archive.read(receipt_member) == PDF
        index = archive.read("belege.csv").decode("utf-8-sig")
        assert "Einkauf Migros" in index and receipt_member in index


def _receipt_rows(db, tenant_id: int):
    return db.execute(
        select(FinanceReceipt, StoredFile)
        .join(StoredFile, StoredFile.id == FinanceReceipt.stored_file_id)
        .where(FinanceReceipt.tenant_id == tenant_id)
    ).all()


def test_clone_copies_receipts_and_remaps_event(db):
    from app.models import Event, FinanceTransaction
    from app.services.tenant_clone_service import TenantCloneService

    tenant, _account, _camp, kassier, tx = _setup(db, "Beleg Klon")
    _upload(db, kassier, tx.id, (PDF, "quittung.pdf"))
    cloned = TenantCloneService().clone_full(db, tenant.id, "Beleg Klon (Kopie)")

    rows = _receipt_rows(db, cloned.id)
    assert len(rows) == 1
    receipt, stored = rows[0]
    assert stored.tenant_id == cloned.id and stored.context_type == "finanzen"
    copied_tx = db.get(FinanceTransaction, receipt.transaction_id)
    # Termin der Buchung zeigt auf den kopierten Termin, nie auf den der Quelle
    assert db.get(Event, copied_tx.event_id).tenant_id == cloned.id


def test_export_import_roundtrip_keeps_receipts_and_remaps_event(db, monkeypatch):
    from app.models import Event, FinanceTransaction
    from app.services import tenant_import_service as import_module
    from app.services.tenant_export_service import TenantExportService
    from app.services.tenant_import_service import TenantImportService

    monkeypatch.setattr(import_module.scanner, "scan_file", lambda *args, **kwargs: "clean")
    monkeypatch.setattr(import_module.scanner, "scan_bytes", lambda *args, **kwargs: "clean")
    tenant, _account, _camp, kassier, tx = _setup(db, "Beleg Export Import")
    _upload(db, kassier, tx.id, (PDF, "quittung.pdf"))

    zip_path, _ = TenantExportService().export(db, tenant.id, "full", include_credentials=True)
    try:
        new_tenant, _warnings = TenantImportService().import_zip(db, zip_path, "Beleg Import")
    finally:
        zip_path.unlink(missing_ok=True)
    rows = _receipt_rows(db, new_tenant.id)
    assert len(rows) == 1
    receipt, stored = rows[0]
    assert stored.original_name == "quittung.pdf" and stored.context_type == "finanzen"
    imported_tx = db.get(FinanceTransaction, receipt.transaction_id)
    assert db.get(Event, imported_tx.event_id).tenant_id == new_tenant.id


def test_general_file_routes_refuse_finance_files_even_without_link(db):
    """Verknüpfung weg (z. B. Busse wiedereröffnet, Buchung per Kaskade gelöscht), Datei noch da:
    der Kontext «finanzen» sperrt die allgemeinen Dateiwege weiter (Security-Review 1.16)."""
    tenant, _account, _camp, kassier, tx = _setup(db, "Beleg ohne Verknüpfung")
    _upload(db, kassier, tx.id, (PDF, "quittung.pdf"))
    receipt = db.scalar(select(FinanceReceipt).join(StoredFile, StoredFile.id == FinanceReceipt.stored_file_id).where(StoredFile.tenant_id == tenant.id))
    stored_id = receipt.stored_file_id
    db.delete(receipt)
    db.flush()
    admin = make_current_user(tenant.id, role="admin", user_id=kassier.user_id)
    with pytest.raises(HTTPException) as exc:
        AccessService().ensure_can_read_stored_file(db, admin, stored_id)
    assert exc.value.status_code == 404
