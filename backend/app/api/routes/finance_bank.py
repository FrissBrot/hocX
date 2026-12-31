"""Bankabgleich (camt) und Erinnerungen (F6, 1.18), buch-fähig.

Lesen: ``finances.read`` + Feature ``accounting``. Schreiben: ``finances.manage`` + ``accounting``.
Der Rechnungsabgleich nutzt zusätzlich ``invoicing`` (F4), wo eingeschaltet. Alle Abrufe laufen im
aktiven Buch (``?book=``); der Import gehört zum Buch des gewählten Geldkontos. Das Umschalten auf die
Vollautomatik verlangt zusätzlich ``settings.manage`` (zweiter Faktor) und wird auditiert.

Gegenpartei-Namen/IBAN der Auszugszeilen sind mandanten-vertraulich (RLS, nie an externe Rollen).
Die hochgeladene Rohdatei wird nie gespeichert (nur ihr Hash).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.offload import run_coroutine_in_thread
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models.entities import (
    BankStatementImport,
    BankStatementLine,
    FinanceAccount,
    FinanceBook,
    Invoice,
)
from app.schemas import finance_bank as sch
from app.services import (
    bank_match,
    bank_statement_service,
    finance_book_service,
    finance_confirm,
    invoice_reminder_service,
    invoice_service,
    public_id_service,
)
from app.documents import reminder_pdf
from app.services.audit_service import AuditService
from app.services import tabular_import
from app.services.bank_import import camt, csv_statement
from app.services.event_service import swiss_today

router = APIRouter()
audit = AuditService()

IMPORT_RATE_LIMIT = 60
IMPORT_RATE_PERIOD_SECONDS = 600
_OPEN_STATUS = ("issued", "partially_paid")


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _book_or_404(db: Session, tenant_id: int, book: uuid.UUID | None) -> FinanceBook:
    resolved = finance_book_service.resolve_book(db, tenant_id, book, create_default=True)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Book not found")
    return resolved


def _error(exc: Exception, status_code: int = 409) -> HTTPException:
    code = getattr(exc, "code", "conflict")
    detail: dict = {"code": code, "message": str(exc)}
    if getattr(exc, "params", None):
        detail["params"] = exc.params  # z. B. Sperrdatum bei «MWST abgerechnet bis» (Kassenbuch, 1.19)
    return HTTPException(status_code=status_code, detail=detail)


def _db_error(exc: Exception) -> HTTPException:
    text = str(getattr(exc, "orig", exc))
    if "HX001" in text or "fiscal_year_closed" in text:
        return HTTPException(status_code=409, detail={"code": "year_closed", "message": "Geschäftsjahr geschlossen"})
    if "HX015" in text or "vat_period_settled" in text:  # Trigger hocx_vat_settled_guard (2230)
        return HTTPException(status_code=409, detail={"code": "vat_period_settled", "message": "MWST-Periode abgerechnet"})
    if "uq_bank_statement_line_ref" in text:
        return HTTPException(status_code=409, detail={"code": "duplicate_line", "message": "Zeile bereits vorhanden"})
    if "uq_bank_statement_import_sha" in text:
        return HTTPException(status_code=409, detail={"code": "duplicate_import", "message": "Auszug bereits importiert"})
    return HTTPException(status_code=409, detail={"code": "conflict", "message": "Konflikt"})


def _line_or_404(db: Session, user: CurrentUser, line_id: uuid.UUID) -> BankStatementLine:
    line = public_id_service.get_by_public_id(db, BankStatementLine, line_id, tenant_id=user.current_tenant_id)
    if line is None:
        raise HTTPException(status_code=404, detail="Line not found")
    return line


# ── Lesemodelle ────────────────────────────────────────────────────────────────────────────────


def _suggestion_read(suggestion: dict | None, books: dict[int, tuple[uuid.UUID, str]] | None = None) -> sch.BankLineSuggestion | None:
    if not suggestion:
        return None
    # Buchübergreifend (1.19 C2, Design Nr. 90): Buch der Rechnung für den Hinweis «Umbuchung automatisch · <Buch>»
    invoice_book = (books or {}).get(suggestion.get("invoice_book_id")) if suggestion.get("cross_book") else None
    return sch.BankLineSuggestion(
        invoice_book_id=invoice_book[0] if invoice_book else None,
        invoice_book_name=invoice_book[1] if invoice_book else None,
        type=suggestion.get("type", ""),
        confidence=suggestion.get("confidence", ""),
        reason=suggestion.get("reason", ""),
        cross_book=bool(suggestion.get("cross_book")),
        invoice_id=uuid.UUID(suggestion["invoice_public_id"]) if suggestion.get("invoice_public_id") else None,
        invoice_number=suggestion.get("invoice_number"),
        open_rappen=suggestion.get("open_rappen"),
        category_id=uuid.UUID(suggestion["category_public_id"]) if suggestion.get("category_public_id") else None,
        category_name=suggestion.get("category_name"),
        supplier_invoice_id=uuid.UUID(suggestion["supplier_invoice_public_id"]) if suggestion.get("supplier_invoice_public_id") else None,
        supplier_invoice_number=suggestion.get("supplier_invoice_number"),
        overpayment_default=suggestion.get("overpayment_default"),
    )


def _cross_books(db: Session, lines: list[BankStatementLine]) -> dict[int, tuple[uuid.UUID, str]]:
    """Öffentliche ID und Name der Rechnungs-Bücher buchübergreifender Vorschläge (nur Bücher des Mandanten der Zeile)."""
    wanted = {
        (line.tenant_id, int(line.suggestion["invoice_book_id"])) for line in lines
        if line.suggestion and line.suggestion.get("cross_book") and isinstance(line.suggestion.get("invoice_book_id"), int)
    }
    if not wanted:
        return {}
    rows = db.execute(
        select(FinanceBook.id, FinanceBook.tenant_id, FinanceBook.public_id, FinanceBook.name)
        .where(FinanceBook.id.in_({book_id for _tenant, book_id in wanted}))
    ).all()
    return {row[0]: (row[2], row[3]) for row in rows if (row[1], row[0]) in wanted}


def _lines_read(db: Session, lines: list[BankStatementLine]) -> list[sch.BankLineRead]:
    books = _cross_books(db, lines)
    return [_line_read(line, books) for line in lines]


def _line_read(line: BankStatementLine, books: dict[int, tuple[uuid.UUID, str]] | None = None) -> sch.BankLineRead:
    bucket = "booked" if line.status == "booked" else "ignored" if line.status == "ignored" else bank_match.confidence_bucket(line.suggestion)
    return sch.BankLineRead(
        id=line.public_id, booking_date=line.booking_date, value_date=line.value_date,
        amount_rappen=line.amount_rappen, currency=line.currency, reference=line.reference,
        remittance=line.remittance, counterparty_name=line.counterparty_name, counterparty_iban=line.counterparty_iban,
        status=line.status, bucket=bucket, auto=line.auto, suggestion=_suggestion_read(line.suggestion, books),
    )


def _import_read(db: Session, record: BankStatementImport) -> sch.BankImportRead:
    account = db.get(FinanceAccount, record.finance_account_id)
    counts = bank_statement_service.bucket_counts(db, record)
    return sch.BankImportRead(
        id=record.public_id, format=record.format, message_id=record.message_id,
        period_from=record.period_from, period_to=record.period_to, line_count=record.line_count,
        auto_booked_count=record.auto_booked_count, status=record.status, imported_at=record.imported_at,
        account_id=account.public_id if account else None, account_name=account.name if account else None,
        buckets=sch.BankBucketCounts(**counts),
    )


# ── Geldkonten (für den Import) ───────────────────────────────────────────────────────────────


@router.get("/finance/bank/accounts")
def list_money_accounts(book: Annotated[uuid.UUID | None, Query()] = None,
                        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    if not book_id:
        return {"accounts": []}
    accounts = db.scalars(
        select(FinanceAccount).where(
            FinanceAccount.tenant_id == user.current_tenant_id, FinanceAccount.book_id == book_id
        ).order_by(FinanceAccount.id)
    )
    return {
        "accounts": [
            {"id": str(a.public_id), "name": a.name,
             "open_lines": bank_statement_service.open_line_count(db, user.current_tenant_id, a.id)}
            for a in accounts
        ]
    }


# ── Einstellungen (zwei Schalter je Buch) ────────────────────────────────────────────────────


@router.get("/finance/bank/settings", response_model=sch.BankSettingsRead)
def get_settings(book: Annotated[uuid.UUID | None, Query()] = None,
                 db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    # Leseweg: kein Standard-Buch anlegen (kein Schreiben auf GET, SECURITY-RULES 3.1). Ohne Buch die
    # Werkseinstellungen zurückgeben.
    try:
        book_obj = finance_book_service.resolve_book(db, user.current_tenant_id, book, create_default=False)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc
    if book_obj is None:
        return sch.BankSettingsRead(bank_match_mode="suggest", reminder_mode="suggest", reminder_after_days=[10, 30])
    return sch.BankSettingsRead(
        bank_match_mode=book_obj.bank_match_mode, reminder_mode=book_obj.reminder_mode,
        reminder_after_days=list(book_obj.reminder_after_days or [10, 30]),
        reminder_deadline_days=int(book_obj.reminder_deadline_days or 10),
        reminder_fees_rappen=list(book_obj.reminder_fees_rappen or []),
        overpayment_threshold_rappen=int(book_obj.overpayment_threshold_rappen or 0),
    )


@router.put("/finance/bank/settings", response_model=sch.BankSettingsRead)
def put_settings(payload: sch.BankSettingsWrite, book: Annotated[uuid.UUID | None, Query()] = None,
                 db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    book_obj = _book_or_404(db, user.current_tenant_id, book)
    # Vollautomatik einschalten verlangt zusätzlich settings.manage (zweiter Faktor) und wird auditiert.
    enabling_auto = (payload.bank_match_mode == "auto" and book_obj.bank_match_mode != "auto") or (
        payload.reminder_mode == "auto" and book_obj.reminder_mode != "auto"
    )
    # Mahngebühren (1.19 M2) neu oder höher: Kunden werden belastet - wie die Vollautomatik nur mit settings.manage
    old_fees = list(book_obj.reminder_fees_rappen or [])
    raising_fees = any(int(f) > (old_fees[i] if i < len(old_fees) else 0) for i, f in enumerate(payload.reminder_fees_rappen))
    # Ü4 (1.19): Schwelle höher setzen behält mehr Geld ohne Rückfrage - ebenfalls nur mit settings.manage
    raising_threshold = payload.overpayment_threshold_rappen > int(book_obj.overpayment_threshold_rappen or 0)
    if enabling_auto or raising_fees or raising_threshold:
        require_permission(user, P.SETTINGS_MANAGE)
    book_obj.bank_match_mode = payload.bank_match_mode
    book_obj.reminder_mode = payload.reminder_mode
    days = [int(d) for d in payload.reminder_after_days]
    if days != sorted(set(days)):
        raise HTTPException(status_code=422, detail={"code": "stage_days_not_ascending",
                                                     "message": "Die Tage je Stufe müssen aufsteigen."})
    book_obj.reminder_after_days = days
    book_obj.reminder_deadline_days = payload.reminder_deadline_days
    fees = [int(f) for f in payload.reminder_fees_rappen][: len(days)]
    while fees and fees[-1] == 0:
        fees.pop()  # hinten keine Gebühr = Liste kürzen (leer = Standard «keine Gebühren»)
    book_obj.reminder_fees_rappen = fees
    book_obj.overpayment_threshold_rappen = payload.overpayment_threshold_rappen
    audit.log(db, action="finance.bank_settings_updated", actor=user, entity_type="finance_book",
              entity_id=book_obj.id, details={"bank_match_mode": payload.bank_match_mode,
                                              "reminder_mode": payload.reminder_mode,
                                              "reminder_after_days": list(book_obj.reminder_after_days),
                                              "reminder_deadline_days": payload.reminder_deadline_days,
                                              "reminder_fees_rappen": list(book_obj.reminder_fees_rappen),
                                              "overpayment_threshold_rappen": payload.overpayment_threshold_rappen}, commit=False)
    db.commit()
    return sch.BankSettingsRead(
        bank_match_mode=book_obj.bank_match_mode, reminder_mode=book_obj.reminder_mode,
        reminder_after_days=list(book_obj.reminder_after_days or []),
        reminder_deadline_days=int(book_obj.reminder_deadline_days or 10),
        reminder_fees_rappen=list(book_obj.reminder_fees_rappen or []),
        overpayment_threshold_rappen=int(book_obj.overpayment_threshold_rappen or 0),
    )


# ── Import ────────────────────────────────────────────────────────────────────────────────────


@router.get("/finance/bank/imports", response_model=sch.BankImportListRead)
def list_imports(book: Annotated[uuid.UUID | None, Query()] = None,
                 db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    if not book_id:
        return sch.BankImportListRead(imports=[])
    records = db.scalars(
        select(BankStatementImport).where(
            BankStatementImport.tenant_id == user.current_tenant_id, BankStatementImport.book_id == book_id
        ).order_by(BankStatementImport.imported_at.desc(), BankStatementImport.id.desc()).limit(100)
    )
    return sch.BankImportListRead(imports=[_import_read(db, r) for r in records])


@router.post("/finance/bank/imports", response_model=sch.BankImportDetailRead, status_code=201)
async def import_statement(
    file: UploadFile,
    account_id: Annotated[uuid.UUID, Form()],
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Lädt einen Kontoauszug (camt.053/054) für ein Geldkonto hoch, parst ihn im Kindprozess,
    gleicht ab und (bei Vollautomatik) bucht sichere Treffer. Die Rohdatei wird nie gespeichert."""
    return await run_coroutine_in_thread(
        _import_statement_impl, file=file, account_id=account_id, book=book, db=db, user=user
    )


async def _import_statement_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    *, file: UploadFile, account_id: uuid.UUID, book: uuid.UUID | None, db: Session, user: CurrentUser
) -> sch.BankImportDetailRead:
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    enforce_rate_limit(f"camt-import:{user.user_id}", limit=IMPORT_RATE_LIMIT, period_seconds=IMPORT_RATE_PERIOD_SECONDS, fail_open=True)

    account = public_id_service.get_by_public_id(db, FinanceAccount, account_id, tenant_id=user.current_tenant_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")

    data = await file.read(camt.MAX_CAMT_BYTES + 1)
    if len(data) > camt.MAX_CAMT_BYTES:
        raise HTTPException(status_code=400, detail={"code": "camt_too_large", "message": "Die Datei ist zu gross.",
                                                     "params": {"max_mb": camt.MAX_CAMT_BYTES // 1024 // 1024}})
    has_invoicing = user.has_feature(F.INVOICING, write=True)
    # DB-Verbindung freigeben, bevor der Kindprozess bis zu 20 s parst (wie beim Tabellen-Import).
    db.commit()
    try:
        record = bank_statement_service.import_statement(
            db, tenant_id=user.current_tenant_id, finance_account=account, actor_user_id=user.user_id,
            data=data, has_invoicing=has_invoicing,
        )
        db.commit()
    except camt.CamtImportError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    except bank_statement_service.BankStatementError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(record)
    return _detail(db, record)


# ── CSV-/Excel-Kontoauszug (1.19 Finanz-Reste C4): Spaltenzuordnung mit Vorschau ─────────────────────


async def _read_csv_statement(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    *, file: UploadFile, account_id: uuid.UUID, column_map: str | None, date_format: str | None, decimal: str | None,
    db: Session, user: CurrentUser, undated_year: int | None = None,
) -> tuple[FinanceAccount, bytes, csv_statement.CsvStatement, bool]:
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    account = public_id_service.get_by_public_id(db, FinanceAccount, account_id, tenant_id=user.current_tenant_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    remembered_map = dict(account.bank_csv_map or {})
    tabular_import.prepare_import(db, user)  # Rate-Limit je Konto, DB-Verbindung vor dem Lesen freigeben
    data = await tabular_import.read_upload_limited(file)
    if data is None:
        raise HTTPException(status_code=400, detail={"code": "tabular_too_large", "message": "Die Datei ist zu gross.",
                                                     "params": {"max_mb": tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024}})
    try:
        mapping = tabular_import.parse_column_map(column_map)
        headers, body, header_row = csv_statement.read_table(data, file.filename)
        remembered = False
        if mapping is None and remembered_map.get("columns"):
            saved = {k: v for k, v in dict(remembered_map["columns"]).items() if v in headers}
            if saved:
                mapping, remembered = saved, True
                if not date_format and remembered_map.get("date_format") in csv_statement.DATE_FORMATS:
                    date_format = remembered_map["date_format"]
                if not decimal and remembered_map.get("decimal") in csv_statement.DECIMALS:
                    decimal = remembered_map["decimal"]
        statement = csv_statement.build(headers, body, header_row, mapping, date_format=date_format, decimal=decimal,
                                        undated_year=undated_year)
    except tabular_import.TabularImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    except csv_statement.CsvStatementError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": str(exc)}) from exc
    return account, data, statement, remembered


@router.post("/finance/bank/csv-preview", response_model=sch.CsvPreviewRead)
async def csv_preview(
    file: UploadFile,
    account_id: Annotated[uuid.UUID, Form()],
    column_map: Annotated[str | None, Form()] = None,
    date_format: Annotated[str | None, Form()] = None,
    decimal: Annotated[str | None, Form()] = None,
    undated_year: Annotated[int | None, Form(ge=csv_statement.MIN_YEAR, le=csv_statement.MAX_YEAR)] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschau eines CSV-/Excel-Kontoauszugs: erkannte Spalten, Zuordnung (gemerkt je Konto oder Vorschlag), die
    ersten Zeilen wie hocX sie liest, Fehler je Zeile, Saldo-Kontrolle und schon importierte Zeilen. Speichert nichts."""
    return await run_coroutine_in_thread(
        _csv_preview_impl, file=file, account_id=account_id, column_map=column_map, date_format=date_format,
        decimal=decimal, undated_year=undated_year, db=db, user=user,
    )


def _preview_rows(rows: list, error_rows: list) -> list:
    """Die ersten Zeilen und dazu ALLE fehlerhaften (bis zur Obergrenze), in Datei-Reihenfolge."""
    picked = {id(r): r for r in rows[: csv_statement.PREVIEW_ROWS]}
    for r in error_rows:
        picked.setdefault(id(r), r)
    return sorted(picked.values(), key=lambda r: r.row_number)


async def _csv_preview_impl(**kwargs) -> sch.CsvPreviewRead:  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    db: Session = kwargs["db"]
    account, _data, statement, remembered = await _read_csv_statement(**kwargs)
    valid = statement.valid_rows
    lines = csv_statement.to_lines(statement, "CHF")  # Währung zählt nicht für die Zeilen-Kennung
    error_rows = [r for r in statement.rows if r.errors][: csv_statement.MAX_ERROR_ROWS]
    return sch.CsvPreviewRead(
        detected_columns=statement.headers, resolved_map=statement.column_map, samples=statement.samples,
        remembered=remembered, date_format=statement.options.date_format, decimal=statement.options.decimal,
        rows=[sch.CsvPreviewRow(
            row_number=r.row_number, booking_date=r.booking_date, value_date=r.value_date, amount_rappen=r.amount_rappen,
            balance_rappen=r.balance_rappen, text=r.text[:200], reference=r.reference, counterparty=r.counterparty[:80],
            errors=r.errors,
        ) for r in _preview_rows(statement.rows, error_rows)],
        valid_count=len(valid), error_count=len(statement.rows) - len(valid),
        known_count=bank_statement_service.known_line_count(db, account.id, lines),
        similar_count=bank_statement_service.similar_line_count(db, account.id, lines)
        + bank_statement_service.partial_group_count(db, account.id, lines),
        credits_rappen=sum(r.amount_rappen for r in valid if r.amount_rappen and r.amount_rappen > 0),
        debits_rappen=-sum(r.amount_rappen for r in valid if r.amount_rappen and r.amount_rappen < 0),
        balance_check=statement.balance_check, opening_rappen=statement.opening_rappen, closing_rappen=statement.closing_rappen,
        undated_rows=statement.undated_rows, undated_options=list(statement.undated_options),
    )


@router.post("/finance/bank/csv-imports", response_model=sch.BankImportDetailRead, status_code=201)
async def csv_import(
    file: UploadFile,
    account_id: Annotated[uuid.UUID, Form()],
    column_map: Annotated[str | None, Form()] = None,
    date_format: Annotated[str | None, Form()] = None,
    decimal: Annotated[str | None, Form()] = None,
    remember: Annotated[bool, Form()] = True,
    accept_issues: Annotated[bool, Form()] = False,
    undated_year: Annotated[int | None, Form(ge=csv_statement.MIN_YEAR, le=csv_statement.MAX_YEAR)] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """CSV-/Excel-Kontoauszug einlesen (nur gültige Zeilen) und wie camt abgleichen. Merkt die Zuordnung je Konto.
    Fehlerhafte Zeilen, eine nicht aufgehende Saldo-Kontrolle oder mögliche Doppelte verlangen ``accept_issues``."""
    return await run_coroutine_in_thread(
        _csv_import_impl, file=file, account_id=account_id, column_map=column_map, date_format=date_format,
        decimal=decimal, remember=remember, accept_issues=accept_issues, undated_year=undated_year, db=db, user=user,
    )


async def _csv_import_impl(*, remember: bool, accept_issues: bool = False, **kwargs) -> sch.BankImportDetailRead:  # loop-ok: nur über run_coroutine_in_thread
    db: Session = kwargs["db"]
    user: CurrentUser = kwargs["user"]
    enforce_rate_limit(f"camt-import:{user.user_id}", limit=IMPORT_RATE_LIMIT, period_seconds=IMPORT_RATE_PERIOD_SECONDS, fail_open=True)
    account, data, statement, _remembered = await _read_csv_statement(**kwargs)
    lines = csv_statement.to_lines(statement, "CHF")
    possible_duplicates = bank_statement_service.similar_line_count(db, account.id, lines) \
        + bank_statement_service.partial_group_count(db, account.id, lines)
    issues = statement.balance_check in ("mismatch", "incomplete") or len(statement.valid_rows) != len(statement.rows) \
        or possible_duplicates > 0
    if issues and not accept_issues:
        raise HTTPException(status_code=409, detail={"code": "issues_unconfirmed",
                                                     "message": "Hinweise der Vorschau zuerst bestätigen."})
    account = public_id_service.get_by_public_id(db, FinanceAccount, account.public_id, tenant_id=user.current_tenant_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    try:
        record = bank_statement_service.import_csv(
            db, tenant_id=user.current_tenant_id, finance_account=account, actor_user_id=user.user_id, data=data,
            statement=statement, has_invoicing=user.has_feature(F.INVOICING, write=True),
            # mögliche Duplikate nie automatisch buchen (auch mit Vollautomatik): die Kasse bestätigt jede Zeile
            auto_book=possible_duplicates == 0,
        )
        if remember:
            account.bank_csv_map = {"columns": statement.column_map, "date_format": statement.options.date_format,
                                    "decimal": statement.options.decimal}
        db.commit()
    except csv_statement.CsvStatementError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": str(exc)}) from exc
    except bank_statement_service.BankStatementError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(record)
    return _detail(db, record)


@router.get("/finance/bank/imports/{import_id}", response_model=sch.BankImportDetailRead)
def get_import(import_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    record = public_id_service.get_by_public_id(db, BankStatementImport, import_id, tenant_id=user.current_tenant_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return _detail(db, record)


def _detail(db: Session, record: BankStatementImport) -> sch.BankImportDetailRead:
    lines = db.scalars(select(BankStatementLine).where(BankStatementLine.import_id == record.id).order_by(BankStatementLine.id))
    return sch.BankImportDetailRead(import_=_import_read(db, record), lines=_lines_read(db, list(lines)))


# ── Zeilen-Aktionen ───────────────────────────────────────────────────────────────────────────


def _confirm(db: Session, user: CurrentUser, line: BankStatementLine, **kwargs) -> None:
    has_invoicing = user.has_feature(F.INVOICING, write=True)
    bank_statement_service.confirm_line(db, line, actor_user_id=user.user_id, has_invoicing=has_invoicing, **kwargs)


@router.post("/finance/bank/lines/confirm", response_model=sch.ActionResult)
def confirm_lines(payload: sch.ConfirmLinesRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Einzeln oder gesammelt bestätigen (jede Zeile nach ihrem Vorschlag)."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    result = sch.ActionResult()
    for line_id in payload.ids:
        line = public_id_service.get_by_public_id(db, BankStatementLine, line_id, tenant_id=user.current_tenant_id)
        if line is None:
            result.skipped += 1
            continue
        try:
            _confirm(db, user, line, overpayment=payload.overpayment, refund_order_public_id=payload.refund_order_id)
            db.commit()
            result.booked += 1
        except bank_statement_service.BankStatementError:
            db.rollback()
            result.skipped += 1
        except SQLAlchemyError:
            db.rollback()
            result.failed += 1
    return result


@router.post("/finance/bank/imports/{import_id}/confirm-clear", response_model=sch.ActionResult)
def confirm_clear(import_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Alle n eindeutigen bestätigen»: bucht alle sicheren (``exact``) offenen Zeilen eines Imports."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    record = public_id_service.get_by_public_id(db, BankStatementImport, import_id, tenant_id=user.current_tenant_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Import not found")
    result = sch.ActionResult()
    lines = list(db.scalars(select(BankStatementLine).where(BankStatementLine.import_id == record.id, BankStatementLine.status == "suggested")))
    for line in lines:
        if (line.suggestion or {}).get("confidence") != "exact":
            continue
        try:
            _confirm(db, user, line)
            db.commit()
            result.booked += 1
        except bank_statement_service.BankStatementError:
            db.rollback()
            result.skipped += 1
        except SQLAlchemyError:
            db.rollback()
            result.failed += 1
    return result


@router.post("/finance/bank/lines/{line_id}/assign-invoice", response_model=sch.BankLineRead)
def assign_invoice(line_id: uuid.UUID, payload: sch.AssignInvoiceRequest,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    line = _line_or_404(db, user, line_id)
    try:
        _confirm(db, user, line, override_invoice_public_id=payload.invoice_id, overpayment=payload.overpayment,
                 refund_order_public_id=payload.refund_order_id)
        db.commit()
    except bank_statement_service.BankStatementError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(line)
    return _lines_read(db, [line])[0]


@router.post("/finance/bank/lines/{line_id}/assign-supplier-invoice", response_model=sch.BankLineRead)
def assign_supplier_invoice(line_id: uuid.UUID, payload: sch.AssignInvoiceRequest,
                            db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Belastung einer Lieferantenrechnung zuordnen (1.19 GP6): bucht die Zahlung im Buch des Geldkontos."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    require_feature(user, F.BUSINESS_PARTNERS)
    line = _line_or_404(db, user, line_id)
    try:
        _confirm(db, user, line, override_supplier_invoice_public_id=payload.invoice_id)
        db.commit()
    except bank_statement_service.BankStatementError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(line)
    return _lines_read(db, [line])[0]


@router.post("/finance/bank/lines/{line_id}/book", response_model=sch.BankLineRead)
def book_simple(line_id: uuid.UUID, payload: sch.BookSimpleRequest,
                db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    line = _line_or_404(db, user, line_id)
    try:
        _confirm(db, user, line, category_public_id=payload.category_id)
        db.commit()
    except bank_statement_service.BankStatementError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(line)
    return _lines_read(db, [line])[0]


@router.post("/finance/bank/lines/{line_id}/ignore", response_model=sch.BankLineRead)
def ignore_line(line_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    line = _line_or_404(db, user, line_id)
    try:
        bank_statement_service.ignore_line(db, line, actor_user_id=user.user_id)
        db.commit()
    except bank_statement_service.BankStatementError as exc:
        db.rollback()
        raise _error(exc) from exc
    db.refresh(line)
    return _lines_read(db, [line])[0]


@router.post("/finance/bank/lines/{line_id}/undo", response_model=sch.BankLineRead)
def undo_line(line_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    finance_confirm.require_confirmation(user, "finance.bank_line_undo")
    line = _line_or_404(db, user, line_id)
    if line.supplier_invoice_payment_id is not None:
        # Lieferantenzahlung (1.19 GP6): gleiche frische Bestätigung wie «Zahlung rückgängig» an der Rechnung
        finance_confirm.require_confirmation(user, "finance.supplier_payment_reverse")
    try:
        bank_statement_service.undo_line(db, line, actor_user_id=user.user_id, today=swiss_today())
        db.commit()
    except bank_statement_service.BankStatementError as exc:
        db.rollback()
        raise _error(exc) from exc
    except invoice_service.InvoiceError as exc:
        # Neuaufteilung im Kassenbuch (1.19 MW3) ohne Geld-/Steuer-/Rundungskonto: fachlicher Fehler, kein 500
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(line)
    return _lines_read(db, [line])[0]


# ── Kandidaten-Rechnungen für «Andere Rechnung» ───────────────────────────────────────────────


@router.get("/finance/bank/invoice-candidates", response_model=sch.InvoiceCandidateList)
def invoice_candidates(q: Annotated[str, Query(max_length=120)] = "", book: Annotated[uuid.UUID | None, Query()] = None,
                       db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Offene Rechnungen zur Auswahl (Volltext über Nummer/Empfänger). Nur mit Rechnungsmodul."""
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    query = select(Invoice).where(
        Invoice.tenant_id == user.current_tenant_id, Invoice.status.in_(_OPEN_STATUS)
    ).order_by(Invoice.due_date.asc()).limit(50)
    needle = (q or "").strip().casefold()
    candidates: list[sch.InvoiceCandidate] = []
    for invoice in db.scalars(query):
        name = (invoice.recipient_snapshot or {}).get("name", "")
        if needle and needle not in (invoice.number or "").casefold() and needle not in name.casefold():
            continue
        candidates.append(sch.InvoiceCandidate(
            id=invoice.public_id, number=invoice.number, recipient_name=name,
            open_rappen=invoice_service.open_total_rappen(db, invoice),
            book_id=_book_public_id(db, invoice.book_id),
        ))
    return sch.InvoiceCandidateList(candidates=candidates[:25])


def _book_public_id(db: Session, book_id: int) -> uuid.UUID | None:
    book = db.get(FinanceBook, book_id)
    return book.public_id if book else None


# ── Erinnerungen (Reiter in /finances/invoices) ───────────────────────────────────────────────


@router.get("/finance/invoices/reminders", response_model=sch.ReminderListRead)
def list_reminders(book: Annotated[uuid.UUID | None, Query()] = None,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    rows = invoice_reminder_service.list_proposed(db, user.current_tenant_id, book_id or None)
    reminders: list[sch.ReminderRead] = []
    books: dict[int, FinanceBook | None] = {}
    today = swiss_today()
    for reminder, invoice in rows:
        name = (invoice.recipient_snapshot or {}).get("name", "")
        book_obj = books.setdefault(invoice.book_id, db.get(FinanceBook, invoice.book_id))
        upcoming = reminder_pdf.prospective_fee(db, reminder, book_obj)
        reason = invoice_reminder_service.block_reason(db, invoice, today)
        reminders.append(sch.ReminderRead(
            id=reminder.public_id, invoice_id=invoice.public_id, invoice_number=invoice.number,
            recipient_name=name, amount_rappen=invoice.total_rappen,
            open_rappen=invoice_service.open_total_rappen(db, invoice) + upcoming, fee_rappen=upcoming,
            due_date=invoice.due_date, level=reminder.level, status=reminder.status, mode=reminder.mode,
            created_at=reminder.created_at, due_on=reminder.due_on,
            kind=invoice_reminder_service.stage_kind(reminder.level, invoice_reminder_service.stage_count(
                books.setdefault(invoice.book_id, db.get(FinanceBook, invoice.book_id)))),
            blocked=reason is not None, block_reason=reason, has_email=invoice_reminder_service.has_email(invoice),
        ))
    return sch.ReminderListRead(reminders=reminders, pending=invoice_reminder_service.pending_count(db, user.current_tenant_id, book_id or None))


@router.post("/finance/invoices/reminders/send", response_model=sch.SendRemindersResult)
def send_reminders(payload: sch.SendRemindersRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    try:
        result = invoice_reminder_service.send_proposed(
            db, tenant_id=user.current_tenant_id, reminder_public_ids=payload.ids, actor_user_id=user.user_id
        )
        # Audit nur mit Zahlen (keine Empfängernamen im Protokoll)
        audit.log(db, action="finance.reminders_sent", actor=user, entity_type="finance_book",
                  entity_id=None, details={"sent": result["sent"], "skipped": result["skipped"]}, commit=False)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    return sch.SendRemindersResult(**result)


@router.post("/finance/invoices/reminders/{reminder_id}/mark-sent", status_code=204)
def mark_reminder_sent_by_post(reminder_id: uuid.UUID, db: Session = Depends(get_db),
                               user: CurrentUser = Depends(get_current_user)):
    """Erinnerung per Post versendet (Empfänger ohne E-Mail, 1.19 M-a): Versand und neue Frist festhalten."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    try:
        reminder = invoice_reminder_service.mark_sent_by_post(db, tenant_id=user.current_tenant_id,
                                                              reminder_public_id=reminder_id, actor_user_id=user.user_id)
        audit.log(db, action="finance.reminder_marked_sent", actor=user, entity_type="invoice_reminder",
                  entity_id=reminder.id, details={"level": reminder.level, "channel": "post"}, commit=False)
        db.commit()
    except invoice_reminder_service.ReminderError as exc:
        if exc.code.startswith("fee_"):
            db.rollback()  # nur die Gebühr (1.19 M2) scheitert nach dem Schreiben; alle anderen Gründe vor jedem Schreiben
        raise _error(exc, status_code=404 if exc.code == "not_found" else 409) from exc


@router.post("/finance/invoices/reminders/{reminder_id}/cancel", status_code=204)
def cancel_reminder(reminder_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    try:
        invoice_reminder_service.cancel_proposed(db, tenant_id=user.current_tenant_id, reminder_public_id=reminder_id)
        db.commit()
    except invoice_reminder_service.ReminderError as exc:
        db.rollback()
        raise _error(exc, status_code=404) from exc



# ── Mahnsperre je Rechnung (1.19 M-a, Entscheid M6) ─────────────────────────────────────────────


def _check_until(until) -> None:
    if until is not None and until < swiss_today():
        raise HTTPException(status_code=422, detail={"code": "until_past", "message": "Das Datum liegt in der Vergangenheit."})


def _invoice_or_404(db: Session, user: CurrentUser, invoice_id: uuid.UUID) -> Invoice:
    invoice = public_id_service.get_by_public_id(db, Invoice, invoice_id, tenant_id=user.current_tenant_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


@router.put("/finance/invoices/{invoice_id}/reminder-block", response_model=sch.ReminderBlockRead)
def set_invoice_reminder_block(invoice_id: uuid.UUID, payload: sch.ReminderBlockWrite,
                               db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Keine Erinnerungen/Mahnungen für diese Rechnung (z. B. Ratenzahlung) - mit Grund, optional bis und mit Datum."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    if invoice.status not in ("issued", "partially_paid"):
        raise HTTPException(status_code=409, detail={"code": "invoice_not_open", "message": "Nur offene Rechnungen."})
    _check_until(payload.until)
    invoice.reminder_block_reason = payload.reason
    invoice.reminder_block_until = payload.until
    audit.log(db, action="finance_invoice.reminder_blocked", actor=user, entity_type="invoice", entity_id=invoice.id,
              details={"until": payload.until.isoformat() if payload.until else None}, commit=False)
    db.commit()
    return sch.ReminderBlockRead(reason=invoice.reminder_block_reason, until=invoice.reminder_block_until)


@router.delete("/finance/invoices/{invoice_id}/reminder-block", response_model=sch.ReminderBlockRead)
def clear_invoice_reminder_block(invoice_id: uuid.UUID, db: Session = Depends(get_db),
                                 user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    if invoice.reminder_block_reason is None:
        return sch.ReminderBlockRead(reason=None, until=None)
    invoice.reminder_block_reason = None
    invoice.reminder_block_until = None
    audit.log(db, action="finance_invoice.reminder_unblocked", actor=user, entity_type="invoice", entity_id=invoice.id,
              details={}, commit=False)
    db.commit()
    return sch.ReminderBlockRead(reason=None, until=None)


# ── Mahnsperre je Geschäftspartner (1.19 M-a, Entscheid M6): gilt für alle Rechnungen an diesen Partner ─────


def _partner_or_404(db: Session, user: CurrentUser, partner_id: uuid.UUID):
    from app.models.partner_entities import BusinessPartner

    partner = public_id_service.get_by_public_id(db, BusinessPartner, partner_id, tenant_id=user.current_tenant_id)
    if partner is None:
        raise HTTPException(status_code=404, detail="Partner not found")
    return partner


@router.put("/finance/partners/{partner_id}/reminder-block", response_model=sch.ReminderBlockRead)
def set_partner_reminder_block(partner_id: uuid.UUID, payload: sch.ReminderBlockWrite,
                               db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Keine Erinnerungen/Mahnungen an diesen Zahler (alle seine Rechnungen), mit Grund, optional bis und mit Datum."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    require_permission(user, P.PARTNERS_MANAGE)  # ändert den Geschäftspartner: Recht wie die Partner-Routen
    require_feature(user, F.BUSINESS_PARTNERS)
    _check_until(payload.until)
    partner = _partner_or_404(db, user, partner_id)
    partner.reminder_block_reason = payload.reason
    partner.reminder_block_until = payload.until
    audit.log(db, action="business_partner.reminder_blocked", actor=user, entity_type="business_partner",
              entity_id=partner.id, details={"until": payload.until.isoformat() if payload.until else None}, commit=False)
    db.commit()
    return sch.ReminderBlockRead(reason=partner.reminder_block_reason, until=partner.reminder_block_until)


@router.delete("/finance/partners/{partner_id}/reminder-block", response_model=sch.ReminderBlockRead)
def clear_partner_reminder_block(partner_id: uuid.UUID, db: Session = Depends(get_db),
                                 user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    require_permission(user, P.PARTNERS_MANAGE)
    require_feature(user, F.BUSINESS_PARTNERS)
    partner = _partner_or_404(db, user, partner_id)
    if partner.reminder_block_reason is None:
        return sch.ReminderBlockRead(reason=None, until=None)
    partner.reminder_block_reason = None
    partner.reminder_block_until = None
    audit.log(db, action="business_partner.reminder_unblocked", actor=user, entity_type="business_partner",
              entity_id=partner.id, details={}, commit=False)
    db.commit()
    return sch.ReminderBlockRead(reason=None, until=None)
