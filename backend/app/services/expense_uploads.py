"""Belege einer Auslage hochladen (1.20 K13 FU4). Eigenes Modul, damit ``expense_service`` (über ``approval_service`` auch
von Workern und der Glocke geladen) die Upload-Pipeline nicht in deren Import-Graph zieht (test_process_kind_secrets)."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models.expense_entities import ExpenseClaim, ExpenseClaimFile, ExpenseClaimLine
from app.services.expense_service import MAX_FILES, _lock, _now, _require_editable, file_count


@dataclass
class FileOutcome:
    created: list[ExpenseClaimFile]
    rejected: list[dict]


async def add_files(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread)
    db: Session, user: CurrentUser, claim: ExpenseClaim, line: ExpenseClaimLine | None, files: list[tuple[str, bytes]],
) -> FileOutcome:
    """Belege (PDF oder Bild) an eine Auslage bzw. Position hängen: gemeinsame Upload-Pipeline wie die Belege der Kasse
    (Grösse, Magic-Bytes, ClamAV, Kontingent). Nur die anfragende Person, nur im Entwurf bzw. nach einer Rückfrage.
    Committet."""
    import asyncio

    from fastapi import HTTPException

    from app import scanner
    from app.core.config import settings
    from app.services import finance_receipt_service as receipts
    from app.services.upload_lock import acquire_upload_lock
    from app.services.upload_pipeline import MAX_UPLOAD_BYTES, ingest_file, upload_failure

    prepared = [await asyncio.to_thread(receipts._prepare, name, content) for name, content in files]
    statuses = await scanner.scan_many([content for _name, content in prepared], host=settings.clamav_host, port=settings.clamav_port)
    await acquire_upload_lock(db, claim.tenant_id)
    locked = _lock(db, claim)
    _require_editable(user, locked)
    existing = file_count(db, locked)
    outcome = FileOutcome(created=[], rejected=[])
    for (name, content), scan_status in zip(prepared, statuses):
        if existing + len(outcome.created) >= MAX_FILES:
            outcome.rejected.append({"name": name, "status": "failed", "code": "too_many", "params": {"max": MAX_FILES}})
            continue
        try:
            result = ingest_file(
                db, tenant_id=locked.tenant_id, content=content, original_filename=name or "beleg", scan_status=scan_status,
                sniff=lambda data, filename=name: (
                    mime if (mime := receipts.receipt_mime(data, filename or "")) in receipts.RECEIPT_IMAGE_MIMES | {"application/pdf"} else None
                ),
                max_bytes=MAX_UPLOAD_BYTES, storage_subdir_parts=(f"tenant-{locked.tenant_id}", "expenses"),
                enable_perceptual_dedupe=False, enable_thumbnail=(receipts.receipt_mime(content, name or "") in receipts.RECEIPT_IMAGE_MIMES),
                created_by=user.user_id,
            )
        except HTTPException as exc:
            outcome.rejected.append(upload_failure(name or "beleg", exc))
            continue
        row = ExpenseClaimFile(tenant_id=locked.tenant_id, claim_id=locked.id, line_id=line.id if line else None,
                               stored_file_id=result.stored_file.id, created_by=user.user_id)
        db.add(row)
        db.flush()
        outcome.created.append(row)
    if outcome.created:
        locked.updated_at = _now()
        locked.lock_version += 1
    db.commit()
    return outcome
