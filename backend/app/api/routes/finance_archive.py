"""Finanz-Archiv (1.19 B0, Mockups Nr. 88/89): alte Buchhaltung aus Excel/CSV als read-only Archiv.

- ``GET /finance/archive``: Importe des Buchs (``?book=``) mit Zeilen, Auffälligen und Summen.
- ``POST /finance/archive/preview``: Datei lesen (nichts speichern): Zuordnung, alle Zeilen mit Auffälligkeiten, Jahre
  (mit vorhandenem Import und Hinweis auf echte Buchungen), Kategorien mit Kontovorschlag.
- ``POST /finance/archive/imports``: als Archiv ablegen (je Geschäftsjahr ein Stapel; vorhandene Jahre nur mit
  ``replace``). Audit ``finance.archive_imported`` je Stapel (nur Jahr und Anzahlen).
- ``GET /finance/archive/{id}``: ein Archivjahr mit allen Zeilen und Summen je Kategorie.
- ``DELETE /finance/archive/{id}``: Archivjahr löschen. Audit ``finance.archive_deleted``.
- ``GET /statistics/finance-years``: Ertrag/Aufwand je Geschäftsjahr aus der Buchhaltung, mit ``archive=true`` dazu die
  Archivjahre - jede Reihe gekennzeichnet (``source``), nie verschmolzen.

Rechte wie die Buchhaltung, kein neues Recht (Entscheid 27.12.): lesen ``finances.read`` (auch Revisor), importieren und
löschen ``finances.manage``; Feature ``finance`` (das Archiv gibt es auch für das reine Kassenbuch). Jede ID wird auf
den Mandanten aufgelöst; fremde und unbekannte IDs ergeben 404. Datei nie gespeichert (``tabular_import``: Grösse,
Zeilen, Spalten, XLSX im Sandbox-Kindprozess, Rate-Limit).
"""
from __future__ import annotations

import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.offload import run_coroutine_in_thread
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models.entities import FinanceBook, LedgerAccount
from app.schemas import finance_archive as sch
from app.services import finance_archive_service as svc
from app.services import finance_book_service, finance_charts, tabular_import
from app.services.audit_service import AuditService
from app.services.bank_import.csv_statement import CsvStatementError
from app.services.event_service import swiss_today
from app.services.finance_archive_import import DATE_FORMATS, DECIMALS

router = APIRouter()
audit = AuditService()
PREVIEW_ROW_LIMIT = 2000  # = MAX_CSV_IMPORT_ROWS: die Vorschau zeigt alle Zeilen (Filter «Nur Auffällige» im Browser)


def _read(user: CurrentUser) -> None:
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.FINANCE, write=False)


def _manage(user: CurrentUser) -> None:
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)


def _book(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> FinanceBook:
    try:
        found = finance_book_service.resolve_book(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc
    if found is None:
        raise HTTPException(status_code=404, detail="Book not found")
    return found


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, tabular_import.TabularImportError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail())
    code = getattr(exc, "code", "import_failed")
    status = 409 if code == "replace_required" else 400
    return HTTPException(status_code=status, detail={"code": code, "message": str(exc)})


def _options(date_format: str | None, decimal: str | None) -> tuple[str | None, str | None]:
    if date_format and date_format not in DATE_FORMATS or decimal and decimal not in DECIMALS:
        raise HTTPException(status_code=400, detail={"code": "options_invalid", "message": "Datumsformat oder Dezimalzeichen unbekannt."})
    return date_format or None, decimal or None


async def _table(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    *, file: UploadFile, column_map: str | None, date_format: str | None, decimal: str | None, year,
    db: Session, user: CurrentUser, book: uuid.UUID | None, undated_year=None,
):
    date_format, decimal = _options(date_format, decimal)
    tenant_id = user.current_tenant_id
    book_id = _book(db, tenant_id, book, create=True).id
    tabular_import.prepare_import(db, user)  # Rate-Limit je Konto, Verbindung vor dem Lesen freigeben
    data = await tabular_import.read_upload_limited(file)
    if data is None:
        raise HTTPException(status_code=400, detail={"code": "tabular_too_large", "message": "Die Datei ist zu gross.",
                                                     "params": {"max_mb": tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024}})
    book = db.get(FinanceBook, book_id)
    if book is None or book.tenant_id != tenant_id:  # pragma: no cover - zwischen den Transaktionen gelöscht
        raise HTTPException(status_code=404, detail="Book not found")
    try:
        mapping = tabular_import.parse_column_map(column_map)
        table = svc.read_table(db, tenant_id, book, data, file.filename, mapping, date_format=date_format, decimal=decimal,
                               forced_year=year, undated_year=undated_year)
    except (tabular_import.TabularImportError, CsvStatementError, svc.ArchiveError) as exc:
        raise _error(exc) from exc
    return book, table


def _row(row) -> sch.ArchiveRowRead:
    return sch.ArchiveRowRead(
        row_number=row.row_number, entry_date=row.entry_date, date_raw=row.date_raw, text=row.text, category=row.category,
        amount_rappen=row.amount_rappen, amount_raw=row.amount_raw, balance_rappen=row.balance_rappen,
        balance_raw=row.balance_raw, receipt=row.receipt, kind=row.kind, warnings=row.warnings, year_start=row.year_start,
    )


# ── Liste ──────────────────────────────────────────────────────────────────────────


def _batch_read(summary: svc.BatchSummary, book: FinanceBook) -> sch.ArchiveBatchRead:
    b = summary.batch
    return sch.ArchiveBatchRead(
        id=b.public_id, book_id=book.public_id, book_name=book.name, year_label=b.year_label, year_start=b.year_start,
        year_end=b.year_end, source_filename=b.source_filename, source_format=b.source_format, imported_at=b.imported_at,
        imported_by_name=summary.imported_by_name, rows=summary.rows, warning_count=summary.warnings,
        income_rappen=summary.income_rappen, expense_rappen=summary.expense_rappen, currency=book.currency,
    )


@router.get("/finance/archive", response_model=list[sch.ArchiveBatchRead])
def list_archive(book: Annotated[uuid.UUID | None, Query()] = None, db: Session = Depends(get_db),
                 user: CurrentUser = Depends(get_current_user)):
    _read(user)
    try:
        book_obj = finance_book_service.resolve_book(db, user.current_tenant_id, book)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc
    if book_obj is None:
        return []
    return [_batch_read(s, book_obj) for s in svc.summaries(db, user.current_tenant_id, book_obj.id)]


# ── Vorschau ───────────────────────────────────────────────────────────────────────


@router.post("/finance/archive/preview", response_model=sch.ArchivePreviewRead)
async def preview_archive(
    file: UploadFile,
    column_map: Annotated[str | None, Form()] = None,
    date_format: Annotated[str | None, Form()] = None,
    decimal: Annotated[str | None, Form()] = None,
    year: Annotated[str | None, Form()] = None,
    undated_year: Annotated[str | None, Form()] = None,
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Liest die Datei und zeigt, was hocX daraus ablegen würde. Speichert keine Archivdaten (fehlt das Standard-Buch,
    legt es wie jeder Schreibweg der Kasse an)."""
    _manage(user)
    forced = _year(year)
    return await run_coroutine_in_thread(_preview_impl, file=file, column_map=column_map, date_format=date_format,
                                         decimal=decimal, year=forced, undated_year=_year(undated_year), db=db,
                                         user=user, book=book)


def _year(raw: str | None):
    if not raw:
        return None
    from datetime import date

    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "year_invalid", "message": "Geschäftsjahr unbekannt."}) from exc


async def _preview_impl(**kwargs) -> sch.ArchivePreviewRead:  # loop-ok: nur über run_coroutine_in_thread
    db: Session = kwargs["db"]
    user: CurrentUser = kwargs["user"]
    book, table = await _table(**kwargs)
    tenant_id = user.current_tenant_id
    existing = svc.existing_batches(db, tenant_id, book.id)
    counts = svc.row_counts(db, tenant_id, [b.id for b in existing.values()])
    live = svc.live_booking_years(db, tenant_id, book.id, [(g.start, g.end) for g in table.years])
    options = svc.accounts(db, tenant_id, book.id)
    from app.services.finance_archive_import import categories as category_list

    cats = []
    keys = svc.account_keys(options)
    for entry in category_list(table.rows):
        suggestion = svc.suggest_account(entry["category"], entry["income_rappen"], entry["expense_rappen"], keys)
        cats.append(sch.ArchiveCategoryRead(
            category=entry["category"], rows=entry["rows"], income_rappen=entry["income_rappen"],
            expense_rappen=entry["expense_rappen"], suggested_account_id=suggestion.public_id if suggestion else None,
        ))
    years = []
    for group in table.years:
        old = existing.get(group.start)
        years.append(sch.ArchiveYearPreviewRead(
            label=group.label, start=group.start, end=group.end, rows=len(group.rows), warning_count=group.warning_count,
            income_rappen=group.income_rappen, expense_rappen=group.expense_rappen,
            existing_imported_at=old.imported_at if old else None, existing_rows=counts.get(old.id, (0, 0))[0] if old else None,
            has_live_bookings=group.start in live,
        ))
    return sch.ArchivePreviewRead(
        detected_columns=table.headers, resolved_map=table.column_map, samples=table.samples,
        date_format=table.options.date_format, decimal=table.options.decimal, source_format=table.source_format,
        row_count=len(table.rows), warning_count=table.warning_count,
        rows=[_row(r) for r in table.rows[:PREVIEW_ROW_LIMIT]], years=years, categories=cats,
        accounts=[sch.ArchiveAccountRead(id=a.public_id, number=a.number, name=a.name, template_key=a.template_key, kind=a.kind)
                  for a in options],
        undated_rows=table.undated_rows,
        undated_options=[sch.ArchiveYearOptionRead(start=start, end=end, label=label)
                         for start, end, label in svc.undated_year_options(db, tenant_id, book, swiss_today())]
        if table.undated_rows else [],
    )


# ── Importieren ────────────────────────────────────────────────────────────────────


@router.post("/finance/archive/imports", response_model=sch.ArchiveImportResult, status_code=201)
async def import_archive(
    file: UploadFile,
    payload: Annotated[str, Form(max_length=200_000)],
    column_map: Annotated[str | None, Form()] = None,
    date_format: Annotated[str | None, Form()] = None,
    decimal: Annotated[str | None, Form()] = None,
    year: Annotated[str | None, Form()] = None,
    undated_year: Annotated[str | None, Form()] = None,
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    _manage(user)
    try:
        extra = sch.ArchiveImportPayload.model_validate(json.loads(payload))
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail={"code": "payload_invalid", "message": "Ungültige Angaben."}) from exc
    forced = _year(year)
    return await run_coroutine_in_thread(_import_impl, file=file, column_map=column_map, date_format=date_format,
                                         decimal=decimal, year=forced, undated_year=_year(undated_year), db=db,
                                         user=user, book=book, extra=extra)


async def _import_impl(*, extra: sch.ArchiveImportPayload, **kwargs) -> sch.ArchiveImportResult:  # loop-ok: nur über run_coroutine_in_thread
    db: Session = kwargs["db"]
    user: CurrentUser = kwargs["user"]
    book, table = await _table(**kwargs)
    try:
        saved = svc.save(db, user.current_tenant_id, book, table, filename=kwargs["file"].filename or "",
                         category_accounts=extra.category_accounts, replace=extra.replace, actor_user_id=user.user_id)
    except (CsvStatementError, svc.ArchiveError) as exc:
        # Alle erwarteten Ablehnungen fallen vor dem ersten Schreiben (save prüft zuerst): kein Rollback nötig
        raise _error(exc) from exc
    except IntegrityError as exc:
        db.rollback()
        if "uq_finance_archive_batch_year" in str(exc.orig):
            # Gleichzeitiger Import desselben Jahres (die Sperre je Buch verhindert das im Normalfall)
            raise HTTPException(status_code=409, detail={"code": "replace_required", "message": "Gleichzeitiger Import."}) from exc
        raise HTTPException(status_code=400, detail={"code": "import_failed", "message": "Import fehlgeschlagen."}) from exc
    for item in saved:
        audit.log(
            db, action="finance.archive_imported", actor=user, entity_type="finance_archive_batch", entity_id=item.batch.id,
            details={"year": item.batch.year_label, "rows": item.rows, "warnings": item.warnings,
                     "format": item.batch.source_format, "replaced": item.replaced_imported_at is not None},
            commit=False,
        )
    db.commit()
    return sch.ArchiveImportResult(batches=[
        sch.ArchiveImportedBatchRead(id=i.batch.public_id, year_label=i.batch.year_label, rows=i.rows, warning_count=i.warnings,
                                     replaced=i.replaced_imported_at is not None)
        for i in saved
    ])


# ── Ein Archivjahr ─────────────────────────────────────────────────────────────────


def _batch_or_404(db: Session, user: CurrentUser, batch_id: uuid.UUID):
    batch = svc.get_batch(db, user.current_tenant_id, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Archive not found")
    return batch


@router.get("/finance/archive/{batch_id}", response_model=sch.ArchiveBatchDetailRead)
def get_archive(batch_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _read(user)
    batch = _batch_or_404(db, user, batch_id)
    book = db.get(FinanceBook, batch.book_id)
    summary = next((s for s in svc.summaries(db, user.current_tenant_id, batch.book_id) if s.batch.id == batch.id), None)
    if summary is None or book is None:
        raise HTTPException(status_code=404, detail="Archive not found")
    rows = svc.entries(db, user.current_tenant_id, batch.id)
    account_ids = {r.account_id for r in rows if r.account_id}
    found: dict[int, LedgerAccount] = {}
    if account_ids:
        found = {a.id: a for a in db.scalars(select(LedgerAccount).where(LedgerAccount.id.in_(account_ids),
                                                                         LedgerAccount.tenant_id == user.current_tenant_id))}

    def account_fields(account_id: int | None) -> dict:
        account = found.get(account_id) if account_id else None
        if account is None:
            return {}
        return {"account_number": account.number, "account_name": account.name, "account_template_key": account.template_key}

    return sch.ArchiveBatchDetailRead(
        batch=_batch_read(summary, book),
        entries=[sch.ArchiveEntryRead(
            row_number=r.row_number, entry_date=r.entry_date, date_raw=r.date_raw, text=r.description, category=r.category,
            account_id=found[r.account_id].public_id if r.account_id in found else None, **account_fields(r.account_id),
            amount_rappen=r.amount_rappen,
            amount_raw=r.amount_raw, balance_rappen=r.balance_rappen, balance_raw=r.balance_raw, receipt=r.receipt,
            kind=r.kind, warnings=list(r.warnings or []),
        ) for r in rows],
        categories=[sch.ArchiveCategoryTotalRead(
            category=c["category"], **account_fields(c["account_id"]), rows=c["rows"],
            income_rappen=c["income_rappen"], expense_rappen=c["expense_rappen"],
        ) for c in svc.category_totals(rows)],
    )


@router.delete("/finance/archive/{batch_id}", status_code=204)
def delete_archive(batch_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _manage(user)
    batch = _batch_or_404(db, user, batch_id)
    label, internal = batch.year_label, batch.id
    rows = svc.delete_batch(db, user.current_tenant_id, internal)
    audit.log(db, action="finance.archive_deleted", actor=user, entity_type="finance_archive_batch", entity_id=internal,
              details={"year": label, "rows": rows}, commit=False)
    db.commit()
    return Response(status_code=204)


# ── Jahresvergleich (Statistik, markierter Archiv-Pfad) ───────────────────────────


@router.get("/statistics/finance-years", response_model=sch.FinanceYearsRead)
def finance_years(
    book: Annotated[uuid.UUID | None, Query()] = None,
    archive: Annotated[bool, Query()] = False,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Ertrag/Aufwand je Geschäftsjahr des Buchs. ``archive=true`` fügt die Archivjahre hinzu (``source=archive``,
    ungeprüft) - als eigene Punkte, nie in ein echtes Jahr eingerechnet."""
    _read(user)
    try:
        book_obj = finance_book_service.resolve_book(db, user.current_tenant_id, book)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc
    if book_obj is None:
        return sch.FinanceYearsRead(currency="CHF", book_id=None, has_archive=False, years=[])
    archive_years = svc.archive_years(db, user.current_tenant_id, book_obj.id)
    points = [
        sch.FinanceYearPointRead(label=y.label, start=y.start, end=y.end, income_rappen=y.income_rappen,
                                 expense_rappen=y.expense_rappen, source=y.source)
        for y in finance_charts.ledger_years(db, book_obj, currency=book_obj.currency, today=swiss_today())
    ]
    if archive:
        points += [sch.FinanceYearPointRead(label=y.label, start=y.start, end=y.end, income_rappen=y.income_rappen,
                                            expense_rappen=y.expense_rappen, source="archive") for y in archive_years]
    points.sort(key=lambda p: (p.start, p.source != "archive"))
    return sch.FinanceYearsRead(currency=book_obj.currency, book_id=book_obj.public_id, has_archive=bool(archive_years),
                                years=points)
