"""Belegablage an Buchungen (hocX 1.16): Liste, Upload, Vorschau, Download, Löschen und Export der
Belege einer Abrechnung je Termin als verschlüsseltes ZIP.

Rechte: sehen mit ``finances.read``, hochladen und löschen mit ``finances.manage`` (Feature
«finance»: im Nur-Lesen-Abo bleiben Liste, Vorschau und Export). Jeder Beleg zusätzlich nur bis zur
Clearance der Person (Klassifizierung K5). Regeln: ``services/finance_receipt_service.py``.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask
from fastapi.responses import FileResponse

from app.core.config import settings
from app.core.db import get_db, release_for_stream
from app.core.http_cache import REVALIDATE, revalidated_file_response
from app.core.offload import run_coroutine_in_thread
from starlette.concurrency import run_in_threadpool
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.services import finance_confirm
from app.models.entities import FinanceTransaction, StoredFile
from app.core.objstore_client import StorageUnavailable, StorageWriteFenced
from app.core.storage import MAIN, get_object_store, object_response
from app.schemas.files import ClassificationChange
from app.schemas.finance import (
    EventSettlementReceiptsExport,
    FinanceReceiptRead,
    FinanceReceiptRejected,
    FinanceReceiptUploadResult,
    ReceiptScanResult,
)
from app.core.rate_limit import enforce_rate_limit
from app.services import classification_change, file_classification, finance_event_service, finance_receipt_ocr, finance_receipt_service as receipts, protected_download
from app.services.audit_service import AuditService
from app.services.upload_pipeline import MAX_UPLOAD_BYTES, _CONTROL_CHARS, stage_upload_to_disk

router = APIRouter()
audit = AuditService()

NOT_FOUND = "Receipt not found"


def _transaction_or_404(db: Session, user: CurrentUser, tx_id: uuid.UUID):
    transaction = receipts.transaction_in_tenant(db, user.current_tenant_id, tx_id)
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return transaction


def _receipt_or_404(db: Session, user: CurrentUser, receipt_id: uuid.UUID):
    found = receipts.receipt_in_tenant(db, user, receipt_id)
    if found is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return found


def _ensure_clean(stored_file) -> None:
    """Quarantäne bis zum sauberen Befund der Virenprüfung (wie die allgemeinen Dateiwege)."""
    if stored_file.scan_status == "infected":
        raise HTTPException(status_code=403, detail="Datei wurde von der Virenprüfung als infiziert erkannt und ist gesperrt")
    if stored_file.scan_status == "error":
        raise HTTPException(status_code=422, detail="Virenprüfung fehlgeschlagen – Datei ist gesperrt")
    if stored_file.scan_status == "pending":
        raise HTTPException(status_code=425, detail="Datei wird noch auf Schadsoftware geprüft, bitte in Kürze erneut versuchen")


def _error(exc: receipts.ReceiptError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.code})


@router.get("/finance/transactions/{tx_id}/receipts", response_model=list[FinanceReceiptRead])
def list_receipts(tx_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Belege einer Buchung (nur sichtbare, Klassifizierung K5)."""
    require_permission(user, P.FINANCES_READ)
    transaction = _transaction_or_404(db, user, tx_id)
    frozen = receipts.is_frozen(db, transaction)
    rows = receipts.list_for_transactions(db, user, [transaction.id]).get(transaction.id, [])
    return [receipts.read_model(row, transaction_public_id=transaction.public_id, frozen=frozen) for row in rows]


@router.post("/finance/transactions/{tx_id}/receipts", response_model=FinanceReceiptUploadResult, status_code=status.HTTP_201_CREATED)
async def upload_receipts(
    tx_id: uuid.UUID,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Belege (PDF oder Bild) an eine Buchung hängen - auch an eingefrorene (ergänzen). Gemeinsame
    Upload-Pipeline: Grösse, Magic-Bytes, ClamAV, Kontingent; Ergebnis je Datei."""
    # Ganze Verarbeitung im Worker-Thread (CONC-001), wie die übrigen Uploads
    return await run_coroutine_in_thread(_upload_receipts_impl, tx_id=tx_id, files=files, db=db, user=user)


async def _upload_receipts_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    tx_id: uuid.UUID, files: list[UploadFile], db: Session, user: CurrentUser,
) -> FinanceReceiptUploadResult:
    require_permission(user, P.FINANCES_MANAGE)
    transaction = _transaction_or_404(db, user, tx_id)
    if not files or len(files) > receipts.MAX_FILES_PER_UPLOAD:
        raise HTTPException(status_code=422, detail={"code": "file_count", "message": "file_count"})
    staging_dir = Path(settings.upload_root) / "_staging" / "receipts"
    staged: list[tuple[str, bytes]] = []
    for file in files:
        name = _CONTROL_CHARS.sub("", file.filename or "").strip() or "beleg"
        path = await stage_upload_to_disk(file, target_dir=staging_dir, max_bytes=MAX_UPLOAD_BYTES, suffix=Path(name).suffix.lower() or ".bin")
        try:
            staged.append((name, path.read_bytes()))
        finally:
            path.unlink(missing_ok=True)
    try:
        outcome = await receipts.add_receipts(db, user, transaction, staged)
    except receipts.ReceiptError as exc:
        db.rollback()
        raise _error(exc) from exc
    for receipt in outcome.created:
        audit.log(
            db, action="finance_receipt.uploaded", actor=user, entity_type="finance_transaction", entity_id=transaction.id,
            details={"receipt_id": str(receipt.public_id), "transaction_id": str(transaction.public_id)},
        )
    frozen = receipts.is_frozen(db, transaction)
    created_ids = {receipt.id for receipt in outcome.created}
    rows = [row for row in receipts.list_for_transactions(db, user, [transaction.id]).get(transaction.id, []) if row.receipt.id in created_ids]
    return FinanceReceiptUploadResult(
        created=[receipts.read_model(row, transaction_public_id=transaction.public_id, frozen=frozen) for row in rows],
        rejected=[FinanceReceiptRejected(name=item["name"], code=item.get("code"), params=item.get("params") or {}) for item in outcome.rejected],
    )


@router.post("/finance/receipts/scan", response_model=ReceiptScanResult)
async def scan_receipt(
    file: UploadFile = File(...),
    user: CurrentUser = Depends(get_current_user),
):
    """Beleg (PDF oder Bild) **lokal** auslesen und Buchungsfelder vorschlagen (1.18, Paket 8, OCR
    LOKAL - keine externe KI). Reine Vorbefüllung: nichts wird gespeichert, keine Buchung angelegt;
    hocX rechnet/bucht, der Nutzer bestätigt/korrigiert. Keine mandantengebundene Ressource im Spiel
    (verarbeitet nur die mitgeschickten Bytes), darum genügt die Rechteprüfung ``finances.manage``.
    Die Erkennung läuft im abgeschotteten Sandbox-Kindprozess (``finance_receipt_ocr``)."""
    require_permission(user, P.FINANCES_MANAGE)
    enforce_rate_limit(f"finance-receipt-ocr:{user.user_id}", limit=30, period_seconds=60)
    name = _CONTROL_CHARS.sub("", file.filename or "").strip() or "beleg"
    staging_dir = Path(settings.upload_root) / "_staging" / "receipts"
    path = await stage_upload_to_disk(file, target_dir=staging_dir, max_bytes=MAX_UPLOAD_BYTES, suffix=Path(name).suffix.lower() or ".bin")
    try:
        data = await run_in_threadpool(path.read_bytes)
    finally:
        path.unlink(missing_ok=True)
    try:
        outcome = await run_in_threadpool(finance_receipt_ocr.scan_receipt, data, name)
    except finance_receipt_ocr.ReceiptOcrError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.code}) from exc
    return ReceiptScanResult(
        available=outcome.available,
        amount_rappen=outcome.suggestion.amount_rappen,
        receipt_date=outcome.suggestion.date,
        vendor=outcome.suggestion.vendor,
    )


@router.delete("/finance/receipts/{receipt_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_receipt(receipt_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Beleg samt Datei löschen; an eingefrorenen Buchungen nicht (409 transaction_frozen)."""
    require_permission(user, P.FINANCES_MANAGE)
    finance_confirm.require_confirmation(user, "finance.receipt_delete")
    receipt, stored_file = _receipt_or_404(db, user, receipt_id)
    transaction_id, name = receipt.transaction_id, stored_file.original_name
    try:
        receipts.delete_receipt(db, receipt, stored_file)
    except receipts.ReceiptError as exc:
        # Geprüft, bevor etwas geändert wurde: nichts zurückzurollen
        raise _error(exc) from exc
    audit.log(
        db, action="finance_receipt.deleted", actor=user, entity_type="finance_transaction", entity_id=transaction_id,
        details={"receipt_id": str(receipt_id), "name": name},
    )


@router.put("/finance/receipts/{receipt_id}/classification", response_model=FinanceReceiptRead)
def put_receipt_classification(
    receipt_id: uuid.UUID, payload: ClassificationChange, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Stufe eines Belegs ändern («intern» Standard, «vertraulich», K5-Regeln): Hochstufen mit
    ``finances.manage`` und höchstens bis zur eigenen Clearance, Herabstufen zusätzlich nur mit
    MFA-Sitzung, Step-up und Begründung. Auch an eingefrorenen Buchungen (die Stufe ist keine
    Buchungsänderung). Auditiert."""
    require_permission(user, P.FINANCES_MANAGE)
    receipt, _stored = _receipt_or_404(db, user, receipt_id)
    # Zeile sperren und danach erneut prüfen: eine gleichzeitige Hochstufung über die eigene
    # Clearance hinaus macht den Beleg unsichtbar (404), statt ihn wieder senken zu lassen
    locked = db.scalar(
        select(StoredFile).where(StoredFile.id == receipt.stored_file_id, StoredFile.tenant_id == user.current_tenant_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if locked is None or not file_classification.file_allows(db, user, locked.id):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if file_classification.lowering_any([locked], payload.classification):
        classification_change.ensure_lowering_allowed(user, action="finance_receipt.classification_lower", reason=payload.reason)
    try:
        result = file_classification.change_files(db, user, [locked], payload.classification, reason=payload.reason)
    except file_classification.ClassificationChangeError as exc:
        raise exc.http() from exc
    if result.updated:
        audit.log(
            db, action=classification_change.audit_action("finance_receipt", result.lowered),
            actor=user, entity_type="finance_transaction", entity_id=receipt.transaction_id,
            details=classification_change.audit_details(
                None, payload.classification, lowering=result.lowered, reason=payload.reason, receipt_id=str(receipt.public_id),
            ),
            commit=False,
        )
    db.commit()
    transaction = db.get(FinanceTransaction, receipt.transaction_id)
    rows = receipts.list_for_transactions(db, user, [transaction.id]).get(transaction.id, [])
    row = next((item for item in rows if item.receipt.id == receipt.id), None)
    if row is None:
        # Hochgestuft über die eigene Anzeige hinaus ist ausgeschlossen (Clearance geprüft)
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return receipts.read_model(row, transaction_public_id=transaction.public_id, frozen=receipts.is_frozen(db, transaction))


@router.get("/finance/receipts/{receipt_id}/content")
def get_receipt_content(
    receipt_id: uuid.UUID,
    download: bool = False,
    request: Request = None,  # type: ignore[assignment]  # None nur bei direktem Aufruf in Tests
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschau (PDF/Bild inline, nosniff) bzw. Download (``download=true``) eines Belegs."""
    return _receipt_content(receipt_id, download, request, db, user, protected=False)


@router.post("/finance/receipts/{receipt_id}/protected-download")
async def protected_download_receipt(
    receipt_id: uuid.UUID,
    payload: protected_download.ProtectedDownloadRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Beleg mit Passwort (K8): Pflicht ab «vertraulich», Prüfungen wie GET .../content."""
    password = protected_download.validated_password(payload)
    await run_in_threadpool(protected_download.enforce_limit, user.user_id)
    plain = await run_in_threadpool(_receipt_content, receipt_id, True, request, db, user, protected=True)
    await run_in_threadpool(db.commit)  # Verbindung nicht während des Verschlüsselns halten
    response, method = await protected_download.protect_response(
        plain, password=password, method=payload.method, fallback_name="beleg", work_dir=protected_download.work_dir(),
    )
    await run_in_threadpool(
        audit.log, db, action="finance_receipt.download_protected", actor=user,
        details={"receipt_id": str(receipt_id), "method": method},
    )
    return response


def _receipt_content(receipt_id: uuid.UUID, download: bool, request, db: Session, user: CurrentUser, *, protected: bool):
    require_permission(user, P.FINANCES_READ)
    _receipt, stored_file = _receipt_or_404(db, user, receipt_id)
    _ensure_clean(stored_file)
    inline_ok = stored_file.mime_type in receipts.RECEIPT_IMAGE_MIMES | {"application/pdf"}
    attachment = download or not inline_ok
    level = protected_download.download_level(db, stored_file.id)
    if attachment and not protected:
        # Klassifizierung K8: vertrauliche Belege nur verschlüsselt speichern
        protected_download.gate(
            request, level, protected_path=f"/api/finance/receipts/{receipt_id}/protected-download", filename=stored_file.original_name,
        )
    return release_for_stream(db, object_response(
        request, MAIN, stored_file.storage_path, media_type=stored_file.mime_type, filename=stored_file.original_name,
        attachment=attachment, not_found_detail=NOT_FOUND,
        # Prüfung je Abruf (R-17): ein entzogenes Recht oder eine höhere Stufe wirkt sofort;
        # vertraulich (K8) nie im Browser-Cache
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": protected_download.cache_headers(level, REVALIDATE)},
    ))


@router.get("/finance/receipts/{receipt_id}/thumbnail")
def get_receipt_thumbnail(
    receipt_id: uuid.UUID,
    request: Request = None,  # type: ignore[assignment]
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Kleines Vorschaubild eines Bild-Belegs (im Parser-Dienst erzeugt)."""
    from app.services.file_service import FileService

    require_permission(user, P.FINANCES_READ)
    _receipt, stored_file = _receipt_or_404(db, user, receipt_id)
    _ensure_clean(stored_file)
    path = FileService().ensure_thumbnail(db, stored_file, settings.storage_root)
    if path is None:
        raise HTTPException(status_code=404, detail="Keine Vorschau verfügbar")
    return release_for_stream(db, revalidated_file_response(request, path, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"}))


@router.post("/finance/events/{event_id}/receipts-export")
def export_event_receipts(
    event_id: uuid.UUID,
    payload: EventSettlementReceiptsExport,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Belege der Abrechnung je Termin als AES-ZIP mit Passwort (SECURITY-RULES 4.4), dazu ein
    Verzeichnis ``belege.csv`` (Datum, Konto, Text, Betrag, Datei). Nur sichtbare, saubere Belege;
    Texte wie in der Abrechnung (Namen gebüsster Personen nur mit reports.personal)."""
    from app.api.routes.finance import settlement_accounts
    from app.services.data_export.archive import EncryptedZip, safe_name, validate_password

    require_permission(user, P.FINANCES_READ)
    event = finance_event_service.visible_event(db, user, event_id)
    # Mandant ausdrücklich (nicht nur über RLS): der Titel landet im Dateinamen
    if event is None or event.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Event not found")
    try:
        password = validate_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "password_too_short", "message": str(exc)}) from exc
    accounts = settlement_accounts(db, user, event)
    by_public = {tx.id: (account, tx) for account in accounts for tx in account.transactions}
    internal = dict(db.execute(
        select(FinanceTransaction.id, FinanceTransaction.public_id).where(FinanceTransaction.public_id.in_(list(by_public)))
    ).all()) if by_public else {}
    rows = receipts.list_for_transactions(db, user, list(internal))
    archive = EncryptedZip(password)
    count = 0
    try:
        index = ["Datum;Konto;Text;Betrag;Datei"]
        store = get_object_store()
        for transaction_id, items in rows.items():
            account, tx = by_public[internal[transaction_id]]
            for row in items:
                if row.stored_file.scan_status != "clean":
                    continue
                member = archive.add_bytes(
                    safe_name(f"{tx.transaction_date.isoformat()} {tx.description[:40]} - {row.stored_file.original_name}", "beleg", max_length=120),
                    store.get_bytes(MAIN, row.stored_file.storage_path),
                )
                index.append(";".join(_csv(value) for value in (
                    tx.transaction_date.isoformat(), account.account_name, tx.description, f"{tx.amount:.2f}", member,
                )))
                count += 1
        archive.add_bytes("belege.csv", ("﻿" + "\r\n".join(index) + "\r\n").encode("utf-8"))
        path = archive.close()
    except (StorageUnavailable, StorageWriteFenced):
        # Speicher kurz nicht erreichbar/gesperrt: durchreichen, die Handler in main.py antworten 503 mit Retry-After
        archive.discard()
        raise
    except Exception as exc:
        archive.discard()
        raise HTTPException(status_code=500, detail="Export failed") from exc
    audit.log(
        db, action="finance_receipt.exported", actor=user, entity_type="event", entity_id=event.id,
        details={"event_id": str(event.public_id), "receipts": count, "encrypted": True},
    )
    filename = f"belege-{safe_name(event.title, 'termin', max_length=60)}.zip"
    return release_for_stream(db, FileResponse(
        path, filename=filename, media_type="application/zip", background=BackgroundTask(lambda: path.unlink(missing_ok=True)),
        headers={"Cache-Control": "private, no-store"},
    ))


def _csv(value: str) -> str:
    """Feld für das Verzeichnis (Semikolon, Excel): Anführungszeichen verdoppeln, Formeln entschärfen."""
    text = str(value or "")
    if text[:1] in ("=", "+", "-", "@", "\t", "\r") and not text.lstrip("-").replace(".", "", 1).isdigit():
        text = "'" + text
    return '"' + text.replace('"', '""') + '"'
