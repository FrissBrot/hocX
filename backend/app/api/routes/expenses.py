"""Auslagen (1.20 K13 FU4): einreichen (``expenses.submit``), Aufwandkonten wählen (``expenses.decide``), auszahlen
(``finances.manage``). Freigeben, Zurückweisen und Rückfrage laufen über ``/approvals/{id}/...`` (Anfrage mit Entscheid).

Sichtbarkeit: die eigene Auslage; eingereichte zusätzlich für wer sie entscheiden darf und für die Kasse. Alles andere
404 wie fremd. Die IBAN sieht nur die anfragende Person oder wer das Kontaktdaten-Recht hat (sonst maskiert).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db, release_for_stream
from app.core.error_log import record_system_error
from app.core.features_generated import F
from app.core.http_cache import REVALIDATE
from app.core.offload import run_coroutine_in_thread
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_feature, require_permission
from app.core.storage import MAIN, object_response
from app.models import AppUser
from app.models.expense_entities import ExpenseClaim, ExpenseClaimFile
from app.models.entities import StoredFile
from app.models.project_entities import Project
from app.models.supplier_invoice_entities import SupplierInvoice
from app.schemas import expense as sch
from app.services import approval_service, business_partner_service, expense_service as svc, expense_uploads
from app.services.audit_service import AuditService
from app.services.upload_pipeline import MAX_UPLOAD_BYTES, _CONTROL_CHARS, stage_upload_to_disk

router = APIRouter()
audit = AuditService()
NOT_FOUND = "Expense not found"


def _error(exc: svc.ExpenseError | approval_service.ApprovalError) -> HTTPException:
    detail = {"code": exc.code, "message": exc.code, "field": getattr(exc, "field", None), "params": getattr(exc, "params", {}) or {}}
    return HTTPException(status_code=exc.status, detail=detail)


def _db_error(db: Session, user: CurrentUser, exc: SQLAlchemyError) -> HTTPException:
    """Trigger-Ablehnung (HX033: Auslage im falschen Zustand) als 409; alles andere ins Fehlerprotokoll."""
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    if getattr(diag, "message_hint", None) in ("HX033", "HX031"):
        return HTTPException(status_code=409, detail={"code": "conflict", "message": "conflict"})
    record_system_error(db, exc=exc, tenant_id=user.current_tenant_id, actor_user_id=user.user_id)
    return HTTPException(status_code=500, detail={"code": "internal", "message": "internal"})


def _require_submit(user: CurrentUser, *, write: bool = True) -> None:
    require_permission(user, P.EXPENSES_SUBMIT)
    require_feature(user, F.FINANCE, write=write)


def _claim_or_404(db: Session, user: CurrentUser, claim_id: uuid.UUID) -> ExpenseClaim:
    claim = svc.get(db, user.current_tenant_id, claim_id)
    if claim is None or not svc.can_view(user, claim, svc.request_of(db, claim)):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return claim


def _audit(db: Session, user: CurrentUser, action: str, claim: ExpenseClaim, details: dict | None = None) -> None:
    # Nur IDs und Beträge, keine Texte oder Konten
    audit.log(db, action=f"expense_claim.{action}", actor=user, entity_type="expense_claim", entity_id=claim.id,
              details={"total_rappen": int(claim.total_rappen), **(details or {})}, commit=False)


def _link_issuer(db: Session, claim: ExpenseClaim) -> str | None:
    """Name der Person, die den Auslagen-Link ausgestellt hat (nur im eigenen Mandanten)."""
    if claim.via_link_id is None:
        return None
    from app.models.expense_entities import ExpenseLinkToken

    link = db.get(ExpenseLinkToken, claim.via_link_id)
    issuer = db.get(AppUser, link.created_by) if link is not None and link.created_by else None
    return issuer.display_name if issuer is not None and issuer.tenant_id == claim.tenant_id else None


def _mask_iban(iban: str | None) -> str | None:
    return None if not iban else f"{iban[:4]} •••• {iban[-4:]}"


def _read(db: Session, user: CurrentUser, claim: ExpenseClaim) -> sch.ExpenseRead:
    request = svc.request_of(db, claim)
    book = svc.book_of(db, claim)
    project = db.get(Project, claim.project_id) if claim.project_id else None
    invoice = db.get(SupplierInvoice, claim.supplier_invoice_id) if claim.supplier_invoice_id else None
    owner = svc.is_owner(user, claim)
    requester = db.get(AppUser, claim.requested_by) if claim.requested_by else None
    deciding = request is not None and request.status == "open" and approval_service.can_decide(user, request)
    # IBAN voll für die Person selbst, mit Kontaktdaten-Recht und für wer über die Auszahlung entscheidet bzw. auszahlt
    # (sie gibt die Zahlung frei und muss das Zielkonto sehen, Security-Review FU4 Fund 5); sonst maskiert
    shows_iban = owner or business_partner_service.can_see_private(user) or deciding or user.can(P.FINANCES_MANAGE)
    if project is not None:
        from app.services import project_service

        if not project_service.scope_for(db, user).allows(project):
            project = None  # eingeschränktes Projekt: Titel nur, wer es auch in der App sieht (Fund 1)
    from app.services import supplier_invoice_service as invoices

    lines = svc.lines_of(db, claim)
    line_refs = {line.id: line.public_id for line in lines}
    account_refs: dict[int, uuid.UUID] = {}
    if any(line.expense_account_id for line in lines):
        from sqlalchemy import select

        from app.models import LedgerAccount

        account_refs = {row.id: row.public_id for row in db.execute(
            select(LedgerAccount.id, LedgerAccount.public_id).where(LedgerAccount.id.in_({l.expense_account_id for l in lines if l.expense_account_id}))
        )}
    return sch.ExpenseRead(
        id=claim.public_id, status=claim.status, title=claim.title, book_id=book.public_id if book else uuid.UUID(int=0),
        book_name=book.name if book else "", project_id=project.public_id if project else None,
        project_title=project.title if project else None,
        payee_iban=claim.payee_iban if shows_iban else _mask_iban(claim.payee_iban), payee_iban_masked=bool(claim.payee_iban) and not shows_iban,
        via_link=claim.via_link_id is not None, via_link_issuer=_link_issuer(db, claim),
        currency=claim.currency, total_rappen=int(claim.total_rappen),
        requester_name=requester.display_name if requester and requester.tenant_id == claim.tenant_id else None, is_mine=owner,
        approval_id=request.public_id if request else None, approval_revision=request.revision if request else None,
        approval_status=request.status if request else None, reason=request.reason if request else None,
        submitted_at=claim.submitted_at, decided_at=claim.decided_at, paid=invoice is not None and invoice.status == "paid",
        open_rappen=invoices.open_rappen(invoice) if invoice is not None else None,
        in_payment_order=invoice is not None and invoices.order_line_of(db, invoice.id) is not None,
        supplier_invoice_number=invoice.number if invoice is not None and user.can(P.FINANCES_READ) else None,
        lock_version=claim.lock_version,
        can_edit=owner and claim.status in ("draft", "changes_requested"),
        can_submit=owner and claim.status in ("draft", "changes_requested"),
        can_set_accounts=deciding and claim.status == "submitted",
        can_pay=invoice is not None and invoice.status in ("open", "partially_paid") and user.can(P.FINANCES_MANAGE),
        lines=[sch.ExpenseLineRead(id=line.public_id, position=line.position, spent_on=line.spent_on, description=line.description,
                                   amount_rappen=int(line.amount_rappen),
                                   expense_account_id=account_refs.get(line.expense_account_id) if line.expense_account_id else None)
               for line in lines],
        files=[sch.ExpenseFileRead(id=row.public_id, line_id=line_refs.get(row.line_id) if row.line_id else None, name=stored.original_name,
                                   mime_type=stored.mime_type, scan_status=stored.scan_status, size_bytes=stored.file_size_bytes)
               for row, stored in svc.files_of(db, claim)],
    )


def _input(payload: sch.ExpenseWrite) -> svc.ClaimInput:
    return svc.ClaimInput(
        title=payload.title, project_id=payload.project_id, payee_iban=payload.payee_iban,
        lines=[svc.LineInput(id=line.id, spent_on=line.spent_on, description=line.description, amount_rappen=line.amount_rappen)
               for line in payload.lines],
    )


# ── Persönliche Auslagen-Links (FU5, ohne Login; vor /expenses/{claim_id}, sonst 422) ─────────────────────────────────────────────


class ExpenseLinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person_id: uuid.UUID


class ExpenseLinkRead(BaseModel):
    id: uuid.UUID
    person_name: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None
    # nur direkt nach dem Erstellen (danach nur noch der Hash gespeichert)
    token: str | None = None
    path: str = "/auslage"


def _require_links(user: CurrentUser) -> None:
    require_permission(user, P.EXPENSES_DECIDE)
    require_feature(user, F.FINANCE)


@router.get("/expenses/links", response_model=list[ExpenseLinkRead])
def list_expense_links(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Aktive persönliche Auslagen-Links der Organisation (nur Person und Daten, nie das Token)."""
    _require_links(user)
    from app.services import expense_link_service as links

    return [ExpenseLinkRead(id=row.public_id, person_name=person.display_name or "", created_at=row.created_at, expires_at=row.expires_at,
                            last_used_at=row.last_used_at) for row, person in links.active(db, user.current_tenant_id)]


@router.post("/expenses/links", response_model=ExpenseLinkRead, status_code=201)
def create_expense_link(payload: ExpenseLinkCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Persönlichen Link für eine Person ausstellen (ein bisheriger Link dieser Person wird widerrufen)."""
    _require_links(user)
    from app.services import expense_link_service as links
    from app.services import public_id_service

    person = public_id_service.get_by_public_id(db, AppUser, payload.person_id, tenant_id=user.current_tenant_id)
    if person is None:
        raise HTTPException(status_code=404, detail={"code": "person_not_found", "message": "person_not_found"})
    try:
        row, token = links.issue(db, user, person.id)
        audit.log(db, action="expense_link.created", actor=user, entity_type="expense_link_token", entity_id=row.id,
                  details={"person_id": person.id}, commit=False)
        db.commit()
    except links.LinkError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.code}) from exc
    return ExpenseLinkRead(id=row.public_id, person_name=person.display_name or "", created_at=row.created_at, expires_at=row.expires_at,
                           token=token)


@router.delete("/expenses/links/{link_id}", status_code=204)
def revoke_expense_link(link_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _require_links(user)
    from app.services import expense_link_service as links

    if not links.revoke(db, user.current_tenant_id, link_id):
        raise HTTPException(status_code=404, detail={"code": "link_not_found", "message": "link_not_found"})
    audit.log(db, action="expense_link.revoked", actor=user, entity_type="expense_link_token", details={"link_id": str(link_id)}, commit=False)
    db.commit()


# ── Eigene Auslagen ──────────────────────────────────────────────────────────────────────────


@router.get("/expenses/mine", response_model=sch.ExpenseList)
def list_my_expenses(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _require_submit(user, write=False)
    items = []
    for claim in svc.mine(db, user):
        items.append(sch.ExpenseSummary(id=claim.public_id, status=claim.status, title=claim.title, total_rappen=int(claim.total_rappen),
                                        currency=claim.currency, paid=svc.paid(db, claim), updated_at=claim.updated_at))
    return sch.ExpenseList(items=items)


@router.post("/expenses", response_model=sch.ExpenseRead, status_code=201)
def create_expense(payload: sch.ExpenseWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _require_submit(user)
    try:
        claim = svc.create(db, user, _input(payload))
        _audit(db, user, "created", claim)
        db.commit()
    except svc.ExpenseError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    return _read(db, user, claim)


@router.get("/expenses/{claim_id}", response_model=sch.ExpenseRead)
def get_expense(claim_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene Auslage oder (eingereicht) als entscheidende Person bzw. Kasse."""
    require_any_permission(user, P.EXPENSES_SUBMIT, P.EXPENSES_DECIDE, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=False)
    return _read(db, user, _claim_or_404(db, user, claim_id))


@router.put("/expenses/{claim_id}", response_model=sch.ExpenseRead)
def update_expense(claim_id: uuid.UUID, payload: sch.ExpenseWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _require_submit(user)
    claim = _claim_or_404(db, user, claim_id)
    try:
        claim = svc.update(db, user, claim, _input(payload), lock_version=payload.lock_version)
        _audit(db, user, "updated", claim)
        db.commit()
    except svc.ExpenseError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    return _read(db, user, claim)


@router.delete("/expenses/{claim_id}", status_code=204)
def delete_expense(claim_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Nie eingereichten Entwurf löschen (samt Belegen)."""
    _require_submit(user)
    claim = _claim_or_404(db, user, claim_id)
    try:
        _audit(db, user, "deleted", claim)
        file_ids = svc.delete_draft(db, user, claim)
        db.commit()
    except svc.ExpenseError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    from app.services import finance_receipt_service

    finance_receipt_service.erase_files(db, file_ids)


@router.post("/expenses/{claim_id}/submit", response_model=sch.ExpenseRead)
def submit_expense(claim_id: uuid.UUID, payload: sch.ExpenseSubmit, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Einreichen bzw. nach einer Rückfrage als neue Fassung einreichen."""
    _require_submit(user)
    claim = _claim_or_404(db, user, claim_id)
    try:
        request = svc.submit(db, user, claim, lock_version=payload.lock_version)
        _audit(db, user, "submitted", claim, {"revision": request.revision})
        db.commit()
    except (svc.ExpenseError, approval_service.ApprovalError) as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    db.refresh(claim)
    return _read(db, user, claim)


# ── Belege ───────────────────────────────────────────────────────────────────────────────────


@router.post("/expenses/{claim_id}/files", response_model=sch.ExpenseFileUpload, status_code=status.HTTP_201_CREATED)
async def upload_expense_files(
    claim_id: uuid.UUID, files: list[UploadFile] = File(...), line_id: uuid.UUID | None = Form(default=None),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Beleg (PDF oder Bild) an eine Position hängen."""
    return await run_coroutine_in_thread(_upload_impl, claim_id=claim_id, files=files, line_id=line_id, db=db, user=user)


async def _upload_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    claim_id: uuid.UUID, files: list[UploadFile], line_id: uuid.UUID | None, db: Session, user: CurrentUser,
) -> sch.ExpenseFileUpload:
    _require_submit(user)
    claim = _claim_or_404(db, user, claim_id)
    if not svc.is_owner(user, claim) or claim.status not in ("draft", "changes_requested"):
        # vor Staging und Virenscan: nur die eigene, änderbare Auslage (unter Sperre in add_files erneut geprüft)
        raise HTTPException(status_code=409, detail={"code": "not_editable", "message": "not_editable"})
    if not files or len(files) > 10:
        raise HTTPException(status_code=422, detail={"code": "file_count", "message": "file_count"})
    try:
        line = svc.line_by_public_id(db, claim, line_id)
    except svc.ExpenseError as exc:
        raise _error(exc) from exc
    staging_dir = Path(settings.upload_root) / "_staging" / "expenses"
    staged: list[tuple[str, bytes]] = []
    for file in files:
        name = _CONTROL_CHARS.sub("", file.filename or "").strip() or "beleg"
        path = await stage_upload_to_disk(file, target_dir=staging_dir, max_bytes=MAX_UPLOAD_BYTES, suffix=Path(name).suffix.lower() or ".bin")
        try:
            staged.append((name, path.read_bytes()))
        finally:
            path.unlink(missing_ok=True)
    try:
        outcome = await expense_uploads.add_files(db, user, claim, line, staged)
    except svc.ExpenseError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    for row in outcome.created:
        audit.log(db, action="expense_claim.file_uploaded", actor=user, entity_type="expense_claim", entity_id=claim.id,
                  details={"file_id": str(row.public_id)})
    refs = {row.public_id for row in outcome.created}
    created = [file for file in _read(db, user, claim).files if file.id in refs]
    return sch.ExpenseFileUpload(created=created, rejected=outcome.rejected)


@router.delete("/expenses/{claim_id}/files/{file_id}", status_code=204)
def delete_expense_file(claim_id: uuid.UUID, file_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _require_submit(user)
    claim = _claim_or_404(db, user, claim_id)
    try:
        stored_file_id = svc.delete_file(db, user, claim, file_id)
        _audit(db, user, "file_deleted", claim)
        db.commit()
    except svc.ExpenseError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    from app.services import finance_receipt_service

    finance_receipt_service.erase_files(db, [stored_file_id])


@router.get("/expenses/{claim_id}/files/{file_id}/content")
def get_expense_file(
    claim_id: uuid.UUID, file_id: uuid.UUID, download: bool = False, request: Request = None,  # type: ignore[assignment]
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Vorschau (PDF/Bild inline, nosniff) bzw. Download eines Belegs - wer die Auslage sehen darf."""
    from sqlalchemy import select

    from app.services import file_classification, finance_receipt_service as receipts

    require_any_permission(user, P.EXPENSES_SUBMIT, P.EXPENSES_DECIDE, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=False)
    claim = _claim_or_404(db, user, claim_id)
    row = db.execute(
        select(ExpenseClaimFile, StoredFile).join(StoredFile, StoredFile.id == ExpenseClaimFile.stored_file_id)
        .where(ExpenseClaimFile.public_id == file_id, ExpenseClaimFile.claim_id == claim.id, ExpenseClaimFile.tenant_id == claim.tenant_id,
               StoredFile.tenant_id == claim.tenant_id)
    ).one_or_none()
    if row is None or not file_classification.file_allows(db, user, row.StoredFile.id):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    stored = row.StoredFile
    if stored.scan_status == "infected":
        raise HTTPException(status_code=403, detail="Datei wurde von der Virenprüfung als infiziert erkannt und ist gesperrt")
    attachment = download or stored.mime_type not in receipts.RECEIPT_IMAGE_MIMES | {"application/pdf"}
    return release_for_stream(db, object_response(
        request, MAIN, stored.storage_path, media_type=stored.mime_type, filename=stored.original_name, attachment=attachment,
        not_found_detail=NOT_FOUND, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": REVALIDATE},
    ))


# ── Entscheiden und Auszahlen ────────────────────────────────────────────────────────────────


@router.put("/expenses/{claim_id}/accounts", response_model=sch.ExpenseRead)
def set_expense_accounts(
    claim_id: uuid.UUID, payload: sch.ExpenseAccountsWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Aufwandkonto je Position (wer die Auslage entscheiden darf, vor dem Freigeben)."""
    require_permission(user, P.EXPENSES_DECIDE)
    require_feature(user, F.FINANCE)
    claim = _claim_or_404(db, user, claim_id)
    try:
        svc.set_accounts(db, user, claim, {item.line_id: item.expense_account_id for item in payload.lines}, book_id=payload.book_id)
        db.commit()
    except svc.ExpenseError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    db.refresh(claim)
    return _read(db, user, claim)


@router.post("/expenses/{claim_id}/pay", response_model=sch.ExpenseRead)
def pay_expense(claim_id: uuid.UUID, payload: sch.ExpensePay, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Bar bzw. von Hand ausbezahlt: bucht die Zahlung der Lieferantenrechnung auf das gewählte Geldkonto."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    claim = _claim_or_404(db, user, claim_id)
    try:
        svc.pay(db, user, claim, finance_account_id=payload.finance_account_id, paid_on=payload.paid_on)
        _audit(db, user, "paid", claim)
        db.commit()
    except svc.ExpenseError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    return _read(db, user, claim)


@router.post("/expenses/{claim_id}/payment-order", response_model=sch.ExpenseRead)
def order_expense(claim_id: uuid.UUID, payload: sch.ExpenseOrder, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """In einen Zahlungsauftrag (Entwurf) desselben Buchs übernehmen."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    claim = _claim_or_404(db, user, claim_id)
    try:
        total = svc.take_into_order(db, user, claim, order_id=payload.order_id)
        _audit(db, user, "ordered", claim, {"order_rappen": total})
        db.commit()
    except svc.ExpenseError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(db, user, exc) from exc
    return _read(db, user, claim)
