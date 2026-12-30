"""Öffentliche Seite «Auslage einreichen» (/auslage): persönlicher Auslagen-Link ohne Login (1.20 K13 FU5,
``services/expense_link_service.py``).

- Token nie in Pfad oder Query: beim Ansehen im JSON-Body, beim Einreichen im Header ``TOKEN_HEADER`` - so prüft der
  Multipart-Schutz (``main.py``) ihn, bevor der Upload gelesen wird. Alles über POST (Origin-Prüfung).
- Jede ungültige Anfrage (unbekannt, abgelaufen, widerrufen, Person ohne Recht, Organisation gesperrt) bekommt dieselbe
  404-Antwort ohne Hinweis, woran es liegt.
- Rate-Limit je IP und je Link; Einreichen strenger.
- Eingereicht wird als die Person des Links mit denselben Regeln wie in der App (``expense_service``): Beleg je
  Position durch die Upload-Pipeline, ein Geschäftsjahr, Dubletten, danach Freigabe nur durch eine andere Person.
- Datensparsam: Organisation, Vorname und Titel/Betrag/Stand der eigenen eingereichten Auslagen - keine Belege,
  Kontoangaben oder Daten anderer.
"""
from __future__ import annotations

import json
import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.client_ip import rate_limit_source
from app.core.config import settings
from app.core.db import get_db, system_scope_dependency
from app.core.error_log import record_system_error
from app.core.offload import run_coroutine_in_thread
from app.core.rate_limit import enforce_rate_limit
from app.models.expense_entities import ExpenseClaim
from app.schemas.expense import ExpenseLineWrite
from app.services import approval_kinds  # noqa: F401 - Art «expense_claim»
from app.services import approval_service, expense_link_service as link_service, expense_service, expense_uploads
from app.services.audit_service import AuditService
from app.services.upload_pipeline import MAX_UPLOAD_BYTES, _CONTROL_CHARS, stage_upload_to_disk

# Persönlicher Auslagen-Link: Token-Auflösung im Systemkontext (M8), danach bindet der Dienst den Mandanten
router = APIRouter(dependencies=[Depends(system_scope_dependency("public_link:expense_link"))])
INVALID = "Dieser Link ist nicht mehr gültig"
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}
MAX_FILES = 20
SUBMIT_PATH = "/api/public/expense-link/submit"
TOKEN_HEADER = "X-Expense-Link-Token"
MAX_SUBMIT_REQUEST_BYTES = MAX_FILES * MAX_UPLOAD_BYTES + 5 * 1024 * 1024
# Tagesgrenzen fürs Einreichen: je Link und je Organisation (ein geleakter Link flutet nicht die Kasse)
PER_LINK_DAY = 10
PER_TENANT_DAY = 100
audit = AuditService()


def submit_token_valid(token: str) -> bool:
    """Vorprüfung im Multipart-Schutz, bevor der Body gelesen wird (nur Ja/Nein)."""
    return link_service.token_active(token)


class LinkTokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=10, max_length=link_service.TOKEN_MAX_LENGTH)


class LinkClaimRead(BaseModel):
    title: str
    status: str
    total_rappen: int
    currency: str
    submitted_on: date | None
    paid: bool


class LinkViewRead(BaseModel):
    tenant_name: str
    first_name: str | None
    claims: list[LinkClaimRead]


class LinkSubmitPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    payee_iban: str | None = Field(default=None, max_length=42)
    lines: list[ExpenseLineWrite] = Field(min_length=1, max_length=50)


def _limit(request: Request, token: str, action: str, *, per_ip: int, per_link: int) -> None:
    enforce_rate_limit(f"expense-link-ip:{action}:{rate_limit_source(request)}", limit=per_ip, period_seconds=15 * 60)
    # Schlüssel nur aus dem Hash-Präfix, nie das Token selbst
    link_key = link_service.hash_token(token)[:16]
    enforce_rate_limit(f"expense-link:{action}:{link_key}", limit=per_link, period_seconds=3600)


def _invalid() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "link_invalid", "message": INVALID})


def _resolve_or_404(db: Session, token: str) -> link_service.Access:
    access = link_service.resolve(db, token)
    if access is None:
        raise _invalid()
    return access


def _view(db: Session, access: link_service.Access) -> LinkViewRead:
    claims = db.scalars(select(ExpenseClaim).where(
        ExpenseClaim.tenant_id == access.person.tenant_id, ExpenseClaim.requested_by == access.person.id, ExpenseClaim.status != "draft",
    ).order_by(ExpenseClaim.submitted_at.desc()).limit(20)).all()
    return LinkViewRead(
        tenant_name=access.tenant_name, first_name=(access.person.first_name or "").strip() or None,
        claims=[LinkClaimRead(title=c.title, status=c.status, total_rappen=int(c.total_rappen), currency=c.currency,
                              submitted_on=c.submitted_at.date() if c.submitted_at else None, paid=expense_service.paid(db, c))
                for c in claims],
    )


@router.post("/public/expense-link/view", response_model=LinkViewRead)
def view_expense_link(body: LinkTokenBody, request: Request, response: Response, db: Session = Depends(get_db)):
    """Wer ich bin (Organisation, Vorname) und der Stand meiner eingereichten Auslagen - ändert nichts."""
    _limit(request, body.token, "view", per_ip=60, per_link=120)
    response.headers.update(NO_STORE)
    access = _resolve_or_404(db, body.token)
    db.commit()
    return _view(db, access)


@router.post("/public/expense-link/submit", response_model=LinkViewRead)
async def submit_expense_link(
    request: Request, response: Response, payload: str = Form(...),
    files: list[UploadFile] = File(default_factory=list), file_positions: list[int] = Form(default_factory=list),
    token: str = Header(..., alias=TOKEN_HEADER, min_length=10, max_length=link_service.TOKEN_MAX_LENGTH),
    db: Session = Depends(get_db),
):
    """Auslage mit Positionen und Belegen in einem Schritt einreichen (Beleg je Position Pflicht)."""
    return await run_coroutine_in_thread(_submit_impl, request=request, response=response, token=token, payload=payload, files=files,
                                         file_positions=file_positions, db=db)


async def _submit_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    request: Request, response: Response, token: str, payload: str, files: list[UploadFile], file_positions: list[int], db: Session,
) -> LinkViewRead:
    if not token or len(token) > link_service.TOKEN_MAX_LENGTH:
        raise _invalid()
    _limit(request, token, "submit", per_ip=10, per_link=10)
    response.headers.update(NO_STORE)
    access = _resolve_or_404(db, token)
    enforce_rate_limit(f"expense-link-day:link:{access.token.id}", limit=PER_LINK_DAY, period_seconds=24 * 3600)
    enforce_rate_limit(f"expense-link-day:tenant:{access.person.tenant_id}", limit=PER_TENANT_DAY, period_seconds=24 * 3600)
    try:
        data = LinkSubmitPayload.model_validate(json.loads(payload))
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail={"code": "payload_invalid", "message": "payload_invalid"}) from exc
    if not files or len(files) > MAX_FILES or len(file_positions) != len(files) \
            or any(not 1 <= p <= len(data.lines) for p in file_positions):
        raise HTTPException(status_code=422, detail={"code": "receipt_missing", "message": "receipt_missing"})
    staging_dir = Path(settings.upload_root) / "_staging" / "expenses"
    staged: dict[int, list[tuple[str, bytes]]] = {}
    for file, position in zip(files, file_positions):
        name = _CONTROL_CHARS.sub("", file.filename or "").strip() or "beleg"
        path = await stage_upload_to_disk(file, target_dir=staging_dir, max_bytes=MAX_UPLOAD_BYTES, suffix=Path(name).suffix.lower() or ".bin")
        try:
            staged.setdefault(position, []).append((name, path.read_bytes()))
        finally:
            path.unlink(missing_ok=True)
    user = access.user
    claim_id: uuid.UUID | None = None
    try:
        claim = expense_service.create(db, user, expense_service.ClaimInput(
            title=data.title, project_id=None, payee_iban=data.payee_iban,
            lines=[expense_service.LineInput(id=None, spent_on=l.spent_on, description=l.description, amount_rappen=l.amount_rappen)
                   for l in data.lines],
        ))
        db.commit()
        claim_id = claim.public_id
        lines = expense_service.lines_of(db, claim)
        for position, items in staged.items():
            outcome = await expense_uploads.add_files(db, user, claim, lines[position - 1], items)
            if outcome.rejected:
                raise expense_service.ExpenseError("receipt_rejected", params={"names": [r.get("name") for r in outcome.rejected]})
        claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == claim_id))
        approval = expense_service.submit(db, user, claim, lock_version=None, via_link_id=access.token.id,
                                          link_issuer_id=access.token.created_by)
        audit.log(db, action="expense_claim.submitted_via_link", actor=user, entity_type="expense_claim", entity_id=claim.id,
                  details={"total_rappen": int(claim.total_rappen), "revision": approval.revision, "link_id": access.token.id},
                  commit=False)
        db.commit()
    except (expense_service.ExpenseError, approval_service.ApprovalError) as exc:
        db.rollback()
        _drop_draft(db, user, claim_id)
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.code,
                                                            "params": getattr(exc, "params", {}) or {}}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        _drop_draft(db, user, claim_id)
        record_system_error(db, exc=exc, tenant_id=access.person.tenant_id)
        raise HTTPException(status_code=500, detail={"code": "internal", "message": "internal"}) from exc
    except Exception:
        # unerwarteter Fehler (z. B. Speicher/Virenscan): keinen halben Entwurf zurücklassen, Fehler weiterreichen
        db.rollback()
        _drop_draft(db, user, claim_id)
        raise
    return _view(db, access)


def _drop_draft(db: Session, user, claim_id: uuid.UUID | None) -> None:
    """Nicht eingereichter Entwurf aus einem gescheiterten Versuch: wieder weg (die Person kann ihn ohne App nicht
    bearbeiten). Fehler hier nur protokollieren."""
    if claim_id is None:
        return
    try:
        claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == claim_id))
        if claim is not None and claim.status == "draft":
            file_ids = expense_service.delete_draft(db, user, claim)
            db.commit()
            from app.services import finance_receipt_service

            finance_receipt_service.erase_files(db, file_ids)
    except Exception as exc:  # noqa: BLE001 - Aufräumen nach Fehler; der ursprüngliche Fehler geht an die Person
        db.rollback()
        record_system_error(db, exc=exc, tenant_id=getattr(user, "current_tenant_id", None))
