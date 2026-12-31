"""Journal (Buchhaltung F2, 1.18): freie Soll/Haben-Buchungen, Storno, Buchungsvorlagen, Belege.

- ``GET /finance/journal``: Buchungen (Filter Jahr, Konto, Termin, Text, Quelle; Seiten zu 100).
- ``POST /finance/journal``: neue Buchung (``source`` journal|opening). Zeilen ≥ 2, Soll = Haben.
- ``POST /finance/journal/{id}/reverse``: Storno (Gegenbuchung mit vertauschten Seiten, Pflichtgrund).
- ``GET/POST/PATCH/DELETE /finance/journal-templates``: Buchungsvorlagen.
- ``GET/POST /finance/journal/{id}/receipts``: Belege einer Journalbuchung (Inhalt/Löschen über die
  bestehenden ``/finance/receipts/{id}``-Wege).

Lesen mit ``finances.read``, ändern mit ``finances.manage`` - immer Feature ``accounting`` (voll;
bei ausgeschaltetem Buchhaltungs-Schalter blendet ``accounting_switch`` das Feature aus → 403).
"""
from __future__ import annotations

import re
import uuid
from typing import Annotated
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db
from app.core.features_generated import F
from app.core.offload import run_coroutine_in_thread
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models.entities import AppUser, Event, FinanceBook, FinanceTransaction, TaskPackage, FiscalYear, LedgerAccount, LedgerEntry, LedgerLine
from app.models.project_entities import Project
from app.schemas.finance import FinanceReceiptRead, FinanceReceiptRejected, FinanceReceiptUploadResult
from app.schemas.journal import (
    JournalCreate,
    JournalEntryRead,
    JournalLineRead,
    JournalListRead,
    JournalReverse,
    JournalTemplateLineRead,
    JournalTemplateRead,
    JournalTemplateWrite,
)
from app.services import finance_book_service, finance_confirm, finance_event_service, finance_project_service, finance_receipt_service, finance_task_package_service, fiscal_year_service, journal_service, public_id_service
from app.services.audit_service import AuditService
from app.services.ledger_service import LedgerError
from app.services.upload_pipeline import MAX_UPLOAD_BYTES, stage_upload_to_disk

router = APIRouter()
audit = AuditService()


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

_DB_CODES = {
    "ledger_entry_unbalanced": "unbalanced",
    "ledger_account_is_group": "account_is_group",
    "fiscal_year_closed": "fiscal_year_closed",
    "uq_ledger_entry_reversal": "already_reversed",
    "ledger_line_tenant_mismatch": "account_not_found",
    # Rückweg doppelt -> Kassenbuch (1.19): ab cashbook_since keine Journalbuchung (Trigger hocx_ledger_entry_cashbook_guard)
    "HX030": "cashbook_period",
}


def _error(exc: LedgerError, status_code: int = 409) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _db_error(exc: SQLAlchemyError, fallback: str) -> HTTPException:
    text_ = str(getattr(exc, "orig", exc))
    if isinstance(exc, (IntegrityError, DBAPIError)):
        for marker, code in _DB_CODES.items():
            if marker in text_:
                return HTTPException(status_code=409, detail={"code": code, "message": code})
    return HTTPException(status_code=400, detail=fallback)


# ── Lese-Zusammenbau ────────────────────────────────────────────────────────────


def _assemble(db: Session, user: CurrentUser, entries: list[LedgerEntry]) -> list[JournalEntryRead]:
    if not entries:
        return []
    tenant_id = user.current_tenant_id
    entry_ids = [entry.id for entry in entries]
    lines = db.execute(
        select(LedgerLine, LedgerAccount)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(LedgerLine.entry_id.in_(entry_ids))
        .order_by(LedgerLine.entry_id, LedgerLine.id)
    ).all()
    lines_by_entry: dict[int, list] = {}
    event_ids: set[int] = set()
    task_package_ids: set[int] = set()
    project_ids: set[int] = set()
    for line, account in lines:
        lines_by_entry.setdefault(line.entry_id, []).append((line, account))
        if line.event_id is not None:
            event_ids.add(line.event_id)
        if line.task_package_id is not None:
            task_package_ids.add(line.task_package_id)
        if line.project_id is not None:
            project_ids.add(line.project_id)
    # Termin-Titel nur für sichtbare Termine (Sichtregel in finance_event_service, EventReadScope);
    # unsichtbare behalten nur die ID («Termin nicht sichtbar»).
    event_labels = finance_event_service.event_labels(db, user, event_ids) if event_ids else {}
    event_titles = {eid: label.title for eid, label in event_labels.items()}
    event_public = public_id_service.resolve_public_ids(db, Event, list(event_ids)) if event_ids else {}
    # Aufgabenpaket-Name nur für sichtbare Aufgabenpakete (Sichtregel finance_task_package_service,
    # Modulrecht templates.manage); unsichtbare behalten nur die ID («Aufgabenpaket nicht sichtbar»).
    tp_labels = finance_task_package_service.task_package_labels(db, user, task_package_ids) if task_package_ids else {}
    tp_names = {tid: label.name for tid, label in tp_labels.items()}
    tp_public = public_id_service.resolve_public_ids(db, TaskPackage, list(task_package_ids)) if task_package_ids else {}
    # Projekt-Titel nur für sichtbare Projekte (finance_project_service); unsichtbare behalten nur die ID
    project_titles = {pid: label.title for pid, label in finance_project_service.project_labels(db, user, project_ids).items()}
    project_public = public_id_service.resolve_public_ids(db, Project, list(project_ids)) if project_ids else {}
    # Storno-Verweise
    original_ids = {e.reversal_of_entry_id for e in entries if e.reversal_of_entry_id is not None}
    originals = {
        row.id: (row.public_id, row.entry_number)
        for row in db.execute(select(LedgerEntry.id, LedgerEntry.public_id, LedgerEntry.entry_number).where(LedgerEntry.id.in_(original_ids)))
    } if original_ids else {}
    reversed_by = dict(
        db.execute(select(LedgerEntry.reversal_of_entry_id, LedgerEntry.public_id).where(LedgerEntry.reversal_of_entry_id.in_(entry_ids))).all()
    )
    cashbook = set(
        db.scalars(select(FinanceTransaction.journal_entry_id).where(FinanceTransaction.journal_entry_id.in_(entry_ids)))
    )
    counterparts = _transfer_counterparts(db, tenant_id, entries)
    creator_ids = {e.created_by for e in entries if e.created_by}
    creators = dict(db.execute(select(AppUser.id, AppUser.display_name).where(AppUser.id.in_(creator_ids))).all()) if creator_ids else {}
    counts = finance_receipt_service.counts_for_entries(db, user, entry_ids)
    # Jahressperre je Buch (FB/1730): die Einträge können aus verschiedenen Büchern stammen.
    _closed_cache: dict[int, object] = {}

    def _closed_until(book_id: int):
        if book_id not in _closed_cache:
            _closed_cache[book_id] = fiscal_year_service.closed_until(db, book_id)
        return _closed_cache[book_id]

    result: list[JournalEntryRead] = []
    for entry in entries:
        until = _closed_until(entry.book_id)
        rows = lines_by_entry.get(entry.id, [])
        currency = rows[0][0].currency if rows else ""
        total = sum(line.debit_rappen for line, _account in rows)
        line_reads = [
            JournalLineRead(
                account_id=account.public_id, account_number=account.number, account_name=account.name,
                is_group=account.is_group, debit_rappen=line.debit_rappen, credit_rappen=line.credit_rappen,
                currency=line.currency, text=line.text,
                event_id=event_public.get(line.event_id) if line.event_id else None,
                event_title=event_titles.get(line.event_id) if line.event_id else None,
                task_package_id=tp_public.get(line.task_package_id) if line.task_package_id else None,
                task_package_name=tp_names.get(line.task_package_id) if line.task_package_id else None,
                project_id=project_public.get(line.project_id) if line.project_id else None,
                project_title=project_titles.get(line.project_id) if line.project_id else None,
            )
            for line, account in rows
        ]
        original = originals.get(entry.reversal_of_entry_id) if entry.reversal_of_entry_id else None
        result.append(
            JournalEntryRead(
                id=entry.public_id, entry_number=entry.entry_number, entry_date=entry.entry_date,
                description=entry.description, source=entry.source, currency=currency or "", total_rappen=int(total),
                reversal_of_id=original[0] if original else None, reversal_of_number=original[1] if original else None,
                reversed_by_id=reversed_by.get(entry.id), reversal_reason=entry.reversal_reason,
                is_reversal=entry.reversal_of_entry_id is not None, is_reversed=entry.id in reversed_by,
                fiscal_year_closed=until is not None and entry.entry_date <= until,
                affects_cashbook=entry.id in cashbook, created_at=entry.created_at,
                created_by_name=creators.get(entry.created_by) if entry.created_by else None,
                receipt_count=counts.get(entry.id, 0), lines=line_reads,
                transfer_counterpart_book_id=counterparts.get(entry.id, (None, None))[0],
                transfer_counterpart_book_name=counterparts.get(entry.id, (None, None))[1],
            )
        )
    return result


def _transfer_counterparts(db: Session, tenant_id: int, entries: list[LedgerEntry]) -> dict[int, tuple[uuid.UUID, str]]:
    """Buch der Gegenseite je Journalbuchung eines Innentransfers (1.19, Design Nr. 90): die Buchung gehört zu einem
    Umbuchungs-Bein (``FinanceTransaction.transfer_group``); die Gegenseite ist das Original-Bein derselben Gruppe im
    anderen Buch. Nur Bücher des eigenen Mandanten (zusätzlich zu RLS)."""
    tx_ids = {e.finance_transaction_id for e in entries if e.finance_transaction_id is not None}
    if not tx_ids:
        return {}
    legs = {
        tx_id: (group, book_id)
        for tx_id, group, book_id in db.execute(
            select(FinanceTransaction.id, FinanceTransaction.transfer_group, FinanceTransaction.book_id)
            .where(FinanceTransaction.id.in_(tx_ids), FinanceTransaction.transfer_group.is_not(None))
        ).all()
    }
    if not legs:
        return {}
    rows = db.execute(
        select(FinanceTransaction.transfer_group, FinanceTransaction.book_id, FinanceBook.public_id, FinanceBook.name)
        .join(FinanceBook, FinanceBook.id == FinanceTransaction.book_id)
        .where(
            FinanceTransaction.transfer_group.in_({group for group, _book in legs.values()}),
            FinanceTransaction.reversal_of_id.is_(None),
            FinanceBook.tenant_id == tenant_id,
        )
    ).all()
    out: dict[int, tuple[uuid.UUID, str]] = {}
    for entry in entries:
        leg = legs.get(entry.finance_transaction_id) if entry.finance_transaction_id is not None else None
        if leg is None:
            continue
        other = next((r for r in rows if r[0] == leg[0] and r[1] != leg[1]), None)
        if other is not None:
            out[entry.id] = (other[2], other[3])
    return out


def _entry_or_404(db: Session, user: CurrentUser, entry_id: uuid.UUID) -> LedgerEntry:
    entry = db.scalar(
        select(LedgerEntry).where(LedgerEntry.public_id == entry_id, LedgerEntry.tenant_id == user.current_tenant_id)
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="Entry not found")
    return entry


# ── Buchungen ───────────────────────────────────────────────────────────────────


@router.get("/finance/journal", response_model=JournalListRead)
def list_journal(
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    account_id: uuid.UUID | None = Query(default=None),
    event_id: uuid.UUID | None = Query(default=None),
    source: str | None = Query(default=None, max_length=20),
    text: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0, le=100000),
    limit: int = Query(default=100, ge=1, le=100),
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)
    year_range = None
    if fiscal_year_id is not None:
        year = public_id_service.get_by_public_id(db, FiscalYear, fiscal_year_id, tenant_id=tenant_id)
        if year is None or year.book_id != book_id:
            raise HTTPException(status_code=404, detail="Fiscal year not found")
        year_range = (year.start_date, year.end_date)
    account_internal = public_id_service.resolve_internal_id(db, LedgerAccount, account_id, tenant_id=tenant_id) if account_id else None
    event_internal = public_id_service.resolve_internal_id(db, Event, event_id, tenant_id=tenant_id) if event_id else None
    # Ein angefragter, aber fremder/unbekannter Filter darf nicht still wegfallen (sonst käme ALLES
    # statt nichts): leere Liste statt gedropptem Prädikat.
    if (account_id is not None and account_internal is None) or (event_id is not None and event_internal is None):
        return JournalListRead(items=[], has_more=False)
    flt = journal_service.JournalFilter(
        fiscal_year_range=year_range,
        account_id=account_internal,
        event_id=event_internal,
        source=source if source in ("journal", "opening", "reversal", "simple", "invoice", "payment", "bank") else None,
        text=text,
    )
    entries, has_more = journal_service.list_entries(db, book_id, flt=flt, offset=offset, limit=limit)
    return JournalListRead(items=_assemble(db, user, entries), has_more=has_more)


@router.post("/finance/journal", response_model=JournalEntryRead, status_code=status.HTTP_201_CREATED)
def create_journal(
    payload: JournalCreate, book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    # Projekt (1.19 P3): nur sichtbare, nicht beendete Projekte (Sichtregel finance_project_service); fremd,
    # unbekannt oder nicht sichtbar = dieselbe 422 wie ein ungültiger Wert
    for project_public_id in {line.project_id for line in payload.lines if line.project_id is not None}:
        found, _internal = finance_project_service.resolve_project_for_booking(db, user, project_public_id)
        if not found:
            raise _error(LedgerError("Projekt nicht gefunden", code="project_not_found"), 422)
    try:
        entry = journal_service.create_journal(
            db, user.current_tenant_id, book_id, actor_user_id=user.user_id, entry_date=payload.entry_date,
            description=payload.description, source=payload.source, lines=payload.lines,
        )
    except LedgerError as exc:
        # Kuratiert und vor jeder fachlichen Änderung geprüft: die Session endet ohne Commit
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, "Journal entry could not be created") from exc
    audit.log(
        db, action="finance_journal.created", actor=user, entity_type="ledger_entry", entity_id=entry.id,
        details={"source": entry.source, "entry_number": entry.entry_number, "lines": len(payload.lines),
                 "project_ids": sorted({str(line.project_id) for line in payload.lines if line.project_id is not None})},
        commit=False,
    )
    db.commit()
    return _assemble(db, user, [_entry_or_404(db, user, entry.public_id)])[0]


@router.post("/finance/journal/{entry_id}/reverse", response_model=JournalEntryRead, status_code=status.HTTP_201_CREATED)
def reverse_journal(
    entry_id: uuid.UUID, payload: JournalReverse, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    finance_confirm.require_confirmation(user, "finance.journal_reverse")
    original = _entry_or_404(db, user, entry_id)
    try:
        entry = journal_service.reverse_journal(
            db, user.current_tenant_id, original.book_id, actor_user_id=user.user_id, entry_public_id=entry_id, reason=payload.reason
        )
    except LedgerError as exc:
        status_code = 404 if exc.code == "entry_not_found" else 409
        raise _error(exc, status_code) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, "Journal entry could not be reversed") from exc
    audit.log(
        db, action="finance_journal.reversed", actor=user, entity_type="ledger_entry", entity_id=entry.id,
        details={"reversal_of": str(entry_id), "entry_number": entry.entry_number, "reason": payload.reason}, commit=False,
    )
    db.commit()
    return _assemble(db, user, [_entry_or_404(db, user, entry.public_id)])[0]


# ── Buchungsvorlagen ──────────────────────────────────────────────────────────────


def _template_read(db: Session, tenant_id: int, template) -> JournalTemplateRead:
    account_ids = []
    for line in template.lines or []:
        try:
            account_ids.append(uuid.UUID(line.get("account")))
        except (ValueError, TypeError):
            continue
    accounts = {
        account.public_id: account
        for account in db.scalars(
            select(LedgerAccount).where(LedgerAccount.tenant_id == tenant_id, LedgerAccount.public_id.in_(account_ids))
        )
    } if account_ids else {}
    line_reads: list[JournalTemplateLineRead] = []
    for line in template.lines or []:
        try:
            account_uuid = uuid.UUID(line.get("account"))
        except (ValueError, TypeError):
            continue
        account = accounts.get(account_uuid)
        line_reads.append(
            JournalTemplateLineRead(
                account_id=account_uuid, account_number=account.number if account else None,
                account_name=account.name if account else None, side=line.get("side", "debit"),
                amount_rappen=line.get("amount_rappen"), text=line.get("text"),
            )
        )
    return JournalTemplateRead(id=template.public_id, name=template.name, sort_index=template.sort_index, lines=line_reads)


@router.get("/finance/journal-templates", response_model=list[JournalTemplateRead])
def list_templates(
    book: Annotated[uuid.UUID | None, Query()] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    return [_template_read(db, user.current_tenant_id, template) for template in journal_service.list_templates(db, book_id)]


@router.post("/finance/journal-templates", response_model=JournalTemplateRead, status_code=status.HTTP_201_CREATED)
def create_template(
    payload: JournalTemplateWrite, book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        template = journal_service.create_template(
            db, user.current_tenant_id, book_id, actor_user_id=user.user_id, name=payload.name, lines=payload.lines
        )
    except LedgerError as exc:
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, "Template could not be created") from exc
    audit.log(
        db, action="finance_journal.template_created", actor=user, entity_type="ledger_entry_template", entity_id=template.id,
        details={"name": template.name}, commit=False,
    )
    db.commit()
    return _template_read(db, user.current_tenant_id, template)


@router.patch("/finance/journal-templates/{template_id}", response_model=JournalTemplateRead)
def update_template(
    template_id: uuid.UUID, payload: JournalTemplateWrite, book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    template = journal_service.get_template(db, user.current_tenant_id, book_id, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    try:
        journal_service.update_template(db, template, fields={"name", "lines"}, name=payload.name, lines=payload.lines)
    except LedgerError as exc:
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, "Template could not be updated") from exc
    audit.log(
        db, action="finance_journal.template_updated", actor=user, entity_type="ledger_entry_template", entity_id=template.id,
        commit=False,
    )
    db.commit()
    return _template_read(db, user.current_tenant_id, template)


@router.delete("/finance/journal-templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_template(
    template_id: uuid.UUID, book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    template = journal_service.get_template(db, user.current_tenant_id, book_id, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    internal_id = template.id
    journal_service.delete_template(db, template)
    audit.log(db, action="finance_journal.template_deleted", actor=user, entity_type="ledger_entry_template", entity_id=internal_id, commit=False)
    db.commit()


# ── Belege ────────────────────────────────────────────────────────────────────────


@router.get("/finance/journal/{entry_id}/receipts", response_model=list[FinanceReceiptRead])
def list_entry_receipts(entry_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    entry = _entry_or_404(db, user, entry_id)
    frozen = finance_receipt_service.entry_is_frozen(db, entry)
    rows = finance_receipt_service.list_for_entries(db, user, [entry.id]).get(entry.id, [])
    return [finance_receipt_service.read_model(row, entry_public_id=entry.public_id, frozen=frozen) for row in rows]


@router.post("/finance/journal/{entry_id}/receipts", response_model=FinanceReceiptUploadResult, status_code=status.HTTP_201_CREATED)
async def upload_entry_receipts(
    entry_id: uuid.UUID,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Belege (PDF oder Bild) an eine Journalbuchung hängen - auch in abgeschlossenen Jahren (ergänzen)."""
    return await run_coroutine_in_thread(_upload_entry_receipts_impl, entry_id=entry_id, files=files, db=db, user=user)


async def _upload_entry_receipts_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    entry_id: uuid.UUID, files: list[UploadFile], db: Session, user: CurrentUser,
) -> FinanceReceiptUploadResult:
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    entry = _entry_or_404(db, user, entry_id)
    if not files or len(files) > finance_receipt_service.MAX_FILES_PER_UPLOAD:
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
        outcome = await finance_receipt_service.add_journal_receipts(db, user, entry, staged)
    except finance_receipt_service.ReceiptError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.code}) from exc
    for receipt in outcome.created:
        audit.log(
            db, action="finance_receipt.uploaded", actor=user, entity_type="ledger_entry", entity_id=entry.id,
            details={"receipt_id": str(receipt.public_id), "entry_id": str(entry.public_id)},
        )
    frozen = finance_receipt_service.entry_is_frozen(db, entry)
    created_ids = {receipt.id for receipt in outcome.created}
    rows = [row for row in finance_receipt_service.list_for_entries(db, user, [entry.id]).get(entry.id, []) if row.receipt.id in created_ids]
    return FinanceReceiptUploadResult(
        created=[finance_receipt_service.read_model(row, entry_public_id=entry.public_id, frozen=frozen) for row in rows],
        rejected=[FinanceReceiptRejected(name=item["name"], code=item.get("code"), params=item.get("params") or {}) for item in outcome.rejected],
    )
