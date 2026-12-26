import uuid
from datetime import date
from typing import Annotated

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pydantic import BaseModel

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.schemas.base import MAX_QUERY_OFFSET
from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.services import finance_confirm
from app.models.entities import FinanceAccount, FinanceBook, FinanceDecision, FiscalYear, LedgerAccount, Protocol, ProtocolElement, ProtocolElementBlock
from app.repositories.finance_repository import FinanceAccountGoneError, FinanceConflictError, FinanceRepository
from app.schemas.finance import (
    BudgetWarning,
    EventSettlement,
    EventSettlementAccount,
    EventSettlementTotal,
    FinanceAccountCreate,
    FinanceAccountRead,
    FinanceAccountUpdate,
    FinanceEventOption,
    FinanceProjectOption,
    FinanceTaskPackageOption,
    FinancePeriodSummary,
    FinanceTransactionCreate,
    FinanceTransactionRead,
    FinanceTransactionReverse,
    FinanceTransactionUpdate,
)
from app.services import budget_service, finance_book_service, finance_event_service, finance_project_service, finance_receipt_service, finance_task_package_service, ledger_service, public_id_service
from app.services.access_service import AccessService
from app.services.event_service import swiss_today
from app.services.audit_service import AuditService
from app.services.fine_name_masking import hide_fine_context, hides_fine_names, mask_hidden_fine_tasks, mask_transaction_reads

router = APIRouter()
repo = FinanceRepository()
audit = AuditService()
access_service = AccessService()


def _conflict(exc: FinanceConflictError) -> HTTPException:
    """409 mit Code (Oberfläche übersetzt finances.errors.<code>) und deutscher Klartextmeldung."""
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": exc.code, "message": str(exc)})


def _category_id(db: Session, user: CurrentUser, book_id: int, public_id: uuid.UUID | None, *, current_id: int | None = None) -> int | None:
    """Kategorie aus dem Body im eigenen Mandanten und im Buch der Buchung auflösen; fremd/unbekannt =
    422 wie ein ungültiger Wert (kein Existenz-Orakel)."""
    try:
        return ledger_service.resolve_category_id(db, user.current_tenant_id, book_id, public_id, current_id=current_id)
    except ledger_service.LedgerError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _event_id(db: Session, user: CurrentUser, public_id: uuid.UUID | None, *, current_id: int | None = None) -> int | None:
    """Termin einer Buchung (1.16) auflösen: nur sichtbare Termine des eigenen Mandanten (Recht
    meetings.read und Stufe, finance_event_service.visible_events). Fremd, unbekannt oder nicht
    sichtbar = dieselbe 404 (SECURITY-RULES 1.6). Der bisherige Termin bleibt erlaubt."""
    found, internal_id = finance_event_service.resolve_event_for_booking(db, user, public_id, current_id=current_id)
    if not found:
        raise HTTPException(status_code=404, detail="Event not found")
    return internal_id


def _filter_event_id(db: Session, user: CurrentUser, public_id: uuid.UUID | None) -> int | None:
    """Filter «Termin» der Kasse: nur ein sichtbarer Termin (sonst 404 wie unbekannt)."""
    if public_id is None:
        return None
    event = finance_event_service.visible_event(db, user, public_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return event.id


def _task_package_id(db: Session, user: CurrentUser, public_id: uuid.UUID | None, *, current_id: int | None = None) -> int | None:
    """Aufgabenpaket einer Buchung (1.18, Paket 3b) auflösen: nur sichtbare Aufgabenpakete des eigenen
    Mandanten (Recht templates.manage, finance_task_package_service.visible_task_packages). Fremd,
    unbekannt oder nicht sichtbar = dieselbe 404 (SECURITY-RULES 1.6). Das bisherige Aufgabenpaket
    bleibt erlaubt. Orthogonal zum Termin."""
    found, internal_id = finance_task_package_service.resolve_task_package_for_booking(db, user, public_id, current_id=current_id)
    if not found:
        raise HTTPException(status_code=404, detail="Task package not found")
    return internal_id


def _project_id(db: Session, user: CurrentUser, public_id: uuid.UUID | None, *, current_id: int | None = None) -> int | None:
    """Projekt einer Buchung (1.19 P3) auflösen: nur sichtbare, nicht beendete Projekte des eigenen Mandanten
    (projects.read ∧ Kreis ∧ Stufe, Feature projects; finance_project_service). Fremd, unbekannt oder nicht
    sichtbar = dieselbe 404 (SECURITY-RULES 1.6). Das bisherige Projekt bleibt erlaubt. Nie aus dem Termin
    abgeleitet: gespeichert wird nur, was gesendet wurde."""
    found, internal_id = finance_project_service.resolve_project_for_booking(db, user, public_id, current_id=current_id)
    if not found:
        raise HTTPException(status_code=404, detail="Project not found")
    return internal_id


def _filter_project_id(db: Session, user: CurrentUser, public_id: uuid.UUID | None) -> int | None:
    """Filter «Projekt» der Kasse: nur ein sichtbares Projekt (sonst 404 wie unbekannt)."""
    if public_id is None:
        return None
    project = finance_project_service.visible_project(db, user, public_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project.id


def _fiscal_period(db: Session, user: CurrentUser, fiscal_year_id: uuid.UUID | None) -> tuple[date, date] | None:
    """Zeitraum eines Geschäftsjahres der eigenen Organisation (fremd/unbekannt = 404)."""
    if fiscal_year_id is None:
        return None
    year = public_id_service.get_by_public_id(db, FiscalYear, fiscal_year_id, tenant_id=user.current_tenant_id)
    if year is None:
        raise HTTPException(status_code=404, detail="Fiscal year not found")
    return year.start_date, year.end_date


# ── Accounts ──────────────────────────────────────────────────────────────────

@router.get("/finance/accounts", response_model=list[FinanceAccountRead])
def list_accounts(
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    return repo.list_accounts(db, user.current_tenant_id, book_id)


@router.post("/finance/accounts", response_model=FinanceAccountRead, status_code=status.HTTP_201_CREATED)
def create_account(
    payload: FinanceAccountCreate,
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        created = repo.create_account(db, user.current_tenant_id, book_id, payload)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Account could not be created") from exc
    audit.log(
        db, action="finance_account.created", actor=user, entity_type="finance_account",
        entity_id=public_id_service.resolve_internal_id(db, FinanceAccount, created.id, tenant_id=user.current_tenant_id),
        details={"name": created.name, "currency_label": created.currency_label},
    )
    return created


@router.patch("/finance/accounts/{account_id}", response_model=FinanceAccountRead)
def update_account(
    account_id: uuid.UUID,
    payload: FinanceAccountUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    internal_id = public_id_service.resolve_internal_id(db, FinanceAccount, account_id, tenant_id=user.current_tenant_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="Account not found")
    try:
        result = repo.update_account(db, internal_id, user.current_tenant_id, payload)
    except FinanceConflictError as exc:
        # Vor jeder Änderung geprüft (Repository): nichts zurückzurollen
        raise _conflict(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Account could not be updated") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Account not found")
    audit.log(
        db, action="finance_account.updated", actor=user, entity_type="finance_account", entity_id=internal_id,
        details={"fields": sorted(payload.model_fields_set), "name": result.name},
    )
    return result


@router.delete("/finance/accounts/{account_id}", response_model=dict[str, str])
def delete_account(
    account_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    finance_confirm.require_confirmation(user, "finance.account_delete")
    internal_id = public_id_service.resolve_internal_id(db, FinanceAccount, account_id, tenant_id=user.current_tenant_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="Account not found")
    try:
        deleted = repo.delete_account(db, internal_id, user.current_tenant_id)
    except FinanceConflictError as exc:
        raise _conflict(exc) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Account not found")
    audit.log(db, action="finance_account.deleted", actor=user, entity_type="finance_account", entity_id=internal_id)
    return {"message": "Account deleted"}


# ── Transactions ──────────────────────────────────────────────────────────────

class ProtocolFinanceView(BaseModel):
    """Finanzdaten, die ein abgeschlossenes Protokoll zeigt (Saldo-, Buchungs- und Bussenblöcke)."""

    accounts: list[FinanceAccountRead]
    transactions: dict[str, list[FinanceTransactionRead]]
    balances_at_protocol_date: dict[str, float]


@router.get("/protocols/{protocol_id}/finance-view", response_model=ProtocolFinanceView)
def get_protocol_finance_view(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Nutzerentscheid 1.12.2: Ein abgeschlossenes Protokoll sehen alle Leser vollständig, auch die
    Finanzblöcke - aber nur, was diese Blöcke zeigen (wie im PDF, documents/providers/protocol.py):
    Buchungen nach Zeitraum/Filter des Blocks, Stand wie im Block (am Protokolldatum oder aktuell).
    Keine weiteren Kontodaten. Entwürfe und nicht lesbare Protokolle: 404 wie unbekannt."""
    from app.models.entities import ElementType, FinanceTransaction
    from app.services.protocol_period_service import protocol_period, transaction_matches

    require_permission(user, P.MEETINGS_READ)
    require_feature(user, "finance", write=False)
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None or not access_service.closed_readable_protocol(db, user, protocol.id):
        raise HTTPException(status_code=404, detail="Protocol not found")
    blocks = db.execute(
        select(ElementType.code, ProtocolElementBlock.configuration_snapshot_json)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(ElementType, ElementType.id == ProtocolElementBlock.element_type_id)
        .where(ProtocolElement.protocol_id == protocol.id, ElementType.code.in_(("finance_balance", "finance_transactions")))
    ).all()

    def account_of(config: dict) -> FinanceAccount | None:
        value = (config or {}).get("finance_account_id")
        if not (isinstance(value, int) or (isinstance(value, str) and value.isdigit())):
            return None
        account = db.get(FinanceAccount, int(value))
        return account if account is not None and account.tenant_id == user.current_tenant_id else None

    period = protocol_period(db, protocol)
    accounts: dict[int, FinanceAccount] = {}
    shown_balance: dict[int, float] = {}
    at_protocol_date: dict[str, float] = {}
    tx_ids: dict[int, set[int]] = {}
    for code, config in blocks:
        account = account_of(config)
        if account is None:
            continue
        accounts[account.id] = account
        if code == "finance_balance":
            if (config or {}).get("finance_balance_date") == "protocol_date":
                at_protocol_date[str(account.public_id)] = repo.balance_as_of(db, account.id, protocol.protocol_date)
            else:
                shown_balance[account.id] = repo.balance_as_of(db, account.id, None)
            continue
        rows = list(db.execute(
            select(FinanceTransaction.id, FinanceTransaction.transaction_date)
            .where(FinanceTransaction.account_id == account.id)
            .order_by(FinanceTransaction.transaction_date.asc(), FinanceTransaction.id.asc())
        ).all())
        matching = [row.id for row in rows if transaction_matches(row.transaction_date, config, protocol_date=protocol.protocol_date, period=period)]
        if str((config or {}).get("finance_filter_type") or "all") == "last_n":
            matching = matching[-int((config or {}).get("finance_last_n") or 10):]
        tx_ids.setdefault(account.id, set()).update(matching)

    reads = [
        FinanceAccountRead(
            id=account.public_id, name=account.name, currency_label=account.currency_label, description=account.description,
            balance=shown_balance.get(account.id, 0), provisional_balance=0, transaction_count=0, created_at=account.created_at,
        )
        for account in accounts.values()
    ]
    transactions: dict[str, list[FinanceTransactionRead]] = {}
    for account_id, wanted in tx_ids.items():
        if not wanted:
            continue
        # genau die Buchungen der Blöcke, ohne Obergrenze (F-362: früher nur die neuesten 10 000)
        items = repo.list_transactions(db, account_id, skip=0, limit=None, only_ids=wanted)
        # Nur, was der Block zeigt: die Gegenseite einer Umbuchung (1.19 C2) bleibt der Kasse vorbehalten
        items = [item.model_copy(update={"transfer_counterpart_id": None, "transfer_counterpart_book_id": None,
                                         "transfer_counterpart_book_name": None}) for item in items]
        transactions[str(accounts[account_id].public_id)] = hide_fine_context(mask_hidden_fine_tasks(db, items, user), user)
    return ProtocolFinanceView(accounts=reads, transactions=transactions, balances_at_protocol_date=at_protocol_date)


@router.get("/finance/accounts/{account_id}/transactions", response_model=list[FinanceTransactionRead])
def list_transactions(
    account_id: uuid.UUID,
    skip: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    limit: int = Query(default=50, ge=1, le=200),
    year: Annotated[int | None, Query(ge=1900, le=2999)] = None,
    fiscal_year_id: uuid.UUID | None = None,
    event_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    internal_id = public_id_service.resolve_internal_id(db, FinanceAccount, account_id, tenant_id=user.current_tenant_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="Account not found")
    # Namen gebüsster Personen nur mit reports.personal (Fachentscheid 2026-11-25)
    items = repo.list_transactions(
        db, internal_id, skip=skip, limit=limit, year=year, period=_fiscal_period(db, user, fiscal_year_id),
        event_id=_filter_event_id(db, user, event_id), project_id=_filter_project_id(db, user, project_id),
    )
    # Termin-Titel nur für Termine, die die Person sieht (1.16), Anzahl sichtbarer Belege (1.16)
    items = finance_project_service.label_transactions(db, user, finance_task_package_service.label_transactions(db, user, finance_receipt_service.label_transactions(db, user, finance_event_service.label_transactions(db, user, items))))
    # Aufgabe einer Pendenzen-Busse (ältere Buchungen) nur, wenn die Pendenz sichtbar ist (1.14)
    items = hide_fine_context(mask_hidden_fine_tasks(db, items, user), user)
    if not hides_fine_names(user):
        return items
    return mask_transaction_reads(items, user, repo.fine_names_by_public_id(db, internal_id, [item.id for item in items]))


@router.get("/finance/accounts/{account_id}/summary", response_model=FinancePeriodSummary)
def get_period_summary(
    account_id: uuid.UUID,
    year: Annotated[int | None, Query(ge=1900, le=2999)] = None,
    fiscal_year_id: uuid.UUID | None = None,
    event_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Jahressicht: Einnahmen, Ausgaben, Anfangs-/Endsaldo und Jahre mit Buchungen (Kalender- und
    Geschäftsjahre); mit ``fiscal_year_id`` für ein Geschäftsjahr, mit ``event_id`` (1.16) nur
    über die Buchungen dieses Termins."""
    require_permission(user, P.FINANCES_READ)
    internal_id = public_id_service.resolve_internal_id(db, FinanceAccount, account_id, tenant_id=user.current_tenant_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return repo.period_summary(
        db, internal_id, year, period=_fiscal_period(db, user, fiscal_year_id), event_id=_filter_event_id(db, user, event_id)
    )


@router.get("/finance/accounts/{account_id}/balance", response_model=dict[str, float])
def get_balance_as_of(
    account_id: uuid.UUID,
    as_of: date | None = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Kontostand inkl. aller Buchungen bis und mit `as_of` (Kontostand-Block mit Stichtag
    Protokolldatum); ohne Datum der aktuelle Stand."""
    require_permission(user, P.FINANCES_READ)
    internal_id = public_id_service.resolve_internal_id(db, FinanceAccount, account_id, tenant_id=user.current_tenant_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return {"balance": repo.balance_as_of(db, internal_id, as_of)}


def _decision_internal_id(db: Session, user: CurrentUser, public_id: uuid.UUID | None, book_id: int | None) -> int | None:
    """Finanzbeschluss (1860) der Buchung auflösen: eigener Mandant, selbes Buch (sonst 404 wie
    unbekannt). Der DB-Trigger ``hocx_finance_tx_decision`` erzwingt dasselbe Buch zusätzlich (HX013)."""
    if public_id is None:
        return None
    decision = public_id_service.get_by_public_id(db, FinanceDecision, public_id, tenant_id=user.current_tenant_id)
    if decision is None or (book_id is not None and decision.book_id != book_id):
        raise HTTPException(status_code=404, detail="Decision not found")
    return decision.id


def _budget_warning(db: Session, book_id: int | None, category_internal_id: int | None, on_date: date) -> BudgetWarning | None:
    """Warnung beim Buchen (1860, Entscheid 18.12.: warnen, nie blockieren): Übersteigt das Ist des
    gebuchten Aufwandkontos im Geschäftsjahr das (Beschluss-)Budget, einen Hinweis liefern. Nach dem
    Commit aufgerufen, sodass das Ist die neue Buchung schon enthält. Kein Budget auf dem Konto bzw.
    kein Geschäftsjahr: keine Warnung."""
    if book_id is None or category_internal_id is None:
        return None
    book = db.get(FinanceBook, book_id)
    if book is None:
        return None
    year = db.scalar(
        select(FiscalYear)
        .where(FiscalYear.book_id == book_id, FiscalYear.start_date <= on_date, FiscalYear.end_date >= on_date)
        .order_by(FiscalYear.start_date.desc())
        .limit(1)
    )
    if year is None:
        return None
    signal = budget_service.account_signal(db, book, year, category_internal_id)
    if signal is None or not signal.over_budget:
        return None
    # Die Warnung nennt genau die budgetierte Ebene, zu der die Zahlen gehören (das gebuchte Konto oder
    # eine budgetierte Gruppe darüber) - sonst stünden fremde Zahlen am Blattkonto.
    account = db.get(LedgerAccount, signal.account_id)
    return BudgetWarning(
        account_id=account.public_id, account_number=account.number, account_name=account.name,
        currency=book.currency, budget_rappen=signal.budget_rappen, actual_rappen=signal.actual_rappen,
        remaining_rappen=signal.remaining_rappen, from_decision=signal.from_decision,
    )


@router.post("/finance/accounts/{account_id}/transactions", response_model=FinanceTransactionRead, status_code=status.HTTP_201_CREATED)
def create_transaction(
    account_id: uuid.UUID,
    payload: FinanceTransactionCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    internal_id = public_id_service.resolve_internal_id(db, FinanceAccount, account_id, tenant_id=user.current_tenant_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if payload.protocol_id is not None:
        # Wie die Bussen-Routen (fines.py::_readable_protocol_id): verknüpfen nur mit einem Protokoll,
        # das die Person lesen darf (Entwürfe nur mit meetings.read_drafts, eingeschränkte Leser nur
        # zugeordnete). Nicht lesbar = dieselbe 404 wie unbekannt (SECURITY-RULES 1.6).
        protocol_internal_id = public_id_service.resolve_internal_id(db, Protocol, payload.protocol_id, tenant_id=user.current_tenant_id)
        if protocol_internal_id is None or not AccessService().can_read_protocol(db, user, protocol_internal_id):
            raise HTTPException(status_code=404, detail="Protocol not found")
    book_id = repo._book_of_account(db, internal_id)
    category_id = _category_id(db, user, book_id, payload.category_id)
    event_internal_id = _event_id(db, user, payload.event_id)
    task_package_internal_id = _task_package_id(db, user, payload.task_package_id)
    project_internal_id = _project_id(db, user, payload.project_id)
    decision_internal_id = _decision_internal_id(db, user, payload.decision_id, book_id)
    try:
        created = repo.create_transaction(
            db, internal_id, user.current_tenant_id, payload, category_id=category_id, event_id=event_internal_id,
            task_package_id=task_package_internal_id, decision_id=decision_internal_id, project_id=project_internal_id,
        )
    except FinanceAccountGoneError as exc:
        # Gleichzeitig gelöscht: dieselbe 404 wie bei einer unbekannten ID.
        db.rollback()
        raise HTTPException(status_code=404, detail="Account not found") from exc
    except FinanceConflictError as exc:
        raise _conflict(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Transaction could not be created") from exc
    if created is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    created_internal_id = repo._get_transaction_scoped_by_public_id(db, created.id, user.current_tenant_id)
    audit.log(
        db, action="finance_transaction.created", actor=user, entity_type="finance_transaction",
        entity_id=created_internal_id.id if created_internal_id else None,
        details={
            "account_id": str(account_id), "amount": float(created.amount), "amount_rappen": created.amount_rappen,
            "description": created.description, "category_id": str(created.category_id) if created.category_id else None,
            "event_id": str(created.event_id) if created.event_id else None,
            "task_package_id": str(created.task_package_id) if created.task_package_id else None,
            "project_id": str(created.project_id) if created.project_id else None,
        },
    )
    read = finance_project_service.label_transactions(db, user, finance_task_package_service.label_transactions(db, user, finance_event_service.label_transactions(db, user, [created])))[0]
    # Budget-Warnung (nach dem Commit, sodass das Ist die neue Buchung schon enthält).
    read.budget_warning = _budget_warning(db, book_id, category_id, payload.transaction_date)
    return read


@router.patch("/finance/transactions/{tx_id}", response_model=FinanceTransactionRead)
def update_transaction(
    tx_id: uuid.UUID,
    payload: FinanceTransactionUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    finance_confirm.require_confirmation(user, "finance.transaction_update")
    existing = repo._get_transaction_scoped_by_public_id(db, tx_id, user.current_tenant_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    # Vor dem Update festhalten (danach kann das Objekt veraltet sein) - für die Budget-Warnung.
    prev_book_id, prev_category_id, prev_date = existing.book_id, existing.category_id, existing.transaction_date
    category_id = (
        _category_id(db, user, existing.book_id, payload.category_id, current_id=existing.category_id) if "category_id" in payload.model_fields_set else None
    )
    event_internal_id = (
        _event_id(db, user, payload.event_id, current_id=existing.event_id) if "event_id" in payload.model_fields_set else None
    )
    task_package_internal_id = (
        _task_package_id(db, user, payload.task_package_id, current_id=existing.task_package_id)
        if "task_package_id" in payload.model_fields_set else None
    )
    project_internal_id = (
        _project_id(db, user, payload.project_id, current_id=existing.project_id) if "project_id" in payload.model_fields_set else None
    )
    decision_set = "decision_id" in payload.model_fields_set
    decision_internal_id = _decision_internal_id(db, user, payload.decision_id, existing.book_id) if decision_set else None
    try:
        result = repo.update_transaction(
            db, existing.id, user.current_tenant_id, payload, category_id=category_id, event_id=event_internal_id,
            task_package_id=task_package_internal_id, decision_id=decision_internal_id, decision_set=decision_set,
            project_id=project_internal_id,
        )
    except FinanceConflictError as exc:
        raise _conflict(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Transaction could not be updated") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    audit.log(
        db, action="finance_transaction.updated", actor=user, entity_type="finance_transaction", entity_id=existing.id,
        details={
            "amount": float(result.amount), "amount_rappen": result.amount_rappen, "description": result.description,
            "fields": sorted(payload.model_fields_set),
            **({"event_id": str(result.event_id) if result.event_id else None} if "event_id" in payload.model_fields_set else {}),
            **({"task_package_id": str(result.task_package_id) if result.task_package_id else None} if "task_package_id" in payload.model_fields_set else {}),
            **({"project_id": str(result.project_id) if result.project_id else None} if "project_id" in payload.model_fields_set else {}),
        },
    )
    read = finance_project_service.label_transactions(db, user, finance_task_package_service.label_transactions(
        db, user,
        finance_receipt_service.label_transactions(db, user, finance_event_service.label_transactions(db, user, [result])),
    ))[0]
    effective_category = category_id if "category_id" in payload.model_fields_set else prev_category_id
    effective_date = payload.transaction_date if payload.transaction_date is not None else prev_date
    read.budget_warning = _budget_warning(db, prev_book_id, effective_category, effective_date)
    return read


@router.delete("/finance/transactions/{tx_id}", response_model=dict[str, str])
def delete_transaction(
    tx_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    finance_confirm.require_confirmation(user, "finance.transaction_delete")
    existing = repo._get_transaction_scoped_by_public_id(db, tx_id, user.current_tenant_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    # Belege (1.16): Verknüpfung fällt per Kaskade, die Dateien danach mit dem FileEraser
    receipt_file_ids = finance_receipt_service.file_ids_for_transaction(db, existing.id)
    try:
        deleted = repo.delete_transaction(db, existing.id, user.current_tenant_id)
    except FinanceConflictError as exc:
        raise _conflict(exc) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Transaction not found")
    finance_receipt_service.erase_files(db, receipt_file_ids)
    audit.log(db, action="finance_transaction.deleted", actor=user, entity_type="finance_transaction", entity_id=existing.id)
    return {"message": "Transaction deleted"}


@router.post("/finance/transactions/{tx_id}/reverse", response_model=FinanceTransactionRead, status_code=status.HTTP_201_CREATED)
def reverse_transaction(
    tx_id: uuid.UUID,
    payload: FinanceTransactionReverse,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Storno statt Löschen (1.13): Gegenbuchung mit Verweis und Pflicht-Begründung, heute gebucht.
    Funktioniert auch für Buchungen in abgeschlossenen Geschäftsjahren (die bleiben unverändert)."""
    require_permission(user, P.FINANCES_MANAGE)
    finance_confirm.require_confirmation(user, "finance.transaction_reverse")
    existing = repo._get_transaction_scoped_by_public_id(db, tx_id, user.current_tenant_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    try:
        created = repo.reverse_transaction(db, existing.id, user.current_tenant_id, reason=payload.reason, today=swiss_today())
    except FinanceConflictError as exc:
        raise _conflict(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Transaction could not be reversed") from exc
    if created is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    audit.log(
        db, action="finance_transaction.reversed", actor=user, entity_type="finance_transaction", entity_id=existing.id,
        details={"reversal_id": str(created.id), "amount_rappen": created.amount_rappen, "reason": payload.reason},
    )
    return finance_project_service.label_transactions(db, user, finance_task_package_service.label_transactions(db, user, finance_event_service.label_transactions(db, user, [created])))[0]


# ── Termine (1.16) ───────────────────────────────────────────────────────────

def _event_option(label: finance_event_service.EventLabel, projects: dict[uuid.UUID, uuid.UUID] | None = None) -> FinanceEventOption:
    return FinanceEventOption(
        id=label.public_id, title=label.title, event_date=label.event_date,
        event_end_date=label.event_end_date, is_cancelled=label.is_cancelled,
        project_id=(projects or {}).get(label.public_id),
    )


def _event_options(db: Session, user: CurrentUser, labels: list) -> list[FinanceEventOption]:
    """Termin-Optionen mit dem Projekt des Termins als Vorschlag (1.19 P3, nur sichtbare Projekte)."""
    projects = finance_project_service.event_project_public_ids(db, user, {label.public_id for label in labels})
    return [_event_option(label, projects) for label in labels]


@router.get("/finance/event-options", response_model=list[FinanceEventOption])
def list_event_options(
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: int = Query(default=finance_event_service.EVENT_OPTION_LIMIT, ge=1, le=100),
    event_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Termin-Auswahl an der Buchung und im Filter der Kasse: nur Termine, die die Person sieht
    (meetings.read und Stufe). Lesend, auch im Nur-Lesen-Abo (Filter). Mit ``event_id`` genau
    dieser Termin (Vorbelegung im Protokoll) - leer, wenn unbekannt oder nicht sichtbar."""
    require_permission(user, P.FINANCES_READ)
    if event_id is not None:
        event = finance_event_service.visible_event(db, user, event_id)
        return [] if event is None else _event_options(db, user, [finance_event_service.event_labels(db, user, {event.id})[event.id]])
    return _event_options(db, user, finance_event_service.event_options(db, user, q, limit=limit))


def _project_option(label: finance_project_service.ProjectLabel) -> FinanceProjectOption:
    return FinanceProjectOption(id=label.public_id, number=label.number, title=label.title, status=label.status)


@router.get("/finance/project-options", response_model=list[FinanceProjectOption])
def list_project_options(
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: int = Query(default=finance_project_service.PROJECT_OPTION_LIMIT, ge=1, le=100),
    project_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Projekt-Auswahl an der Buchung (Kostenstelle, 1.19 P3): nur Projekte, die die Person sieht
    (projects.read ∧ Kreis ∧ Stufe, Feature projects). Lesend. Ohne ``project_id`` nur nicht beendete
    Projekte; mit ``project_id`` genau dieses Projekt (Vorbelegung, auch beendet) - leer, wenn unbekannt
    oder nicht sichtbar."""
    require_permission(user, P.FINANCES_READ)
    if project_id is not None:
        project = finance_project_service.visible_project(db, user, project_id)
        return [] if project is None else [_project_option(finance_project_service.ProjectLabel(
            public_id=project.public_id, number=int(project.number), title=project.title, status=project.status))]
    return [_project_option(label) for label in finance_project_service.project_options(db, user, q, limit=limit)]


def _task_package_option(label: finance_task_package_service.TaskPackageLabel) -> FinanceTaskPackageOption:
    return FinanceTaskPackageOption(id=label.public_id, name=label.name, is_active=label.is_active)


@router.get("/finance/task-package-options", response_model=list[FinanceTaskPackageOption])
def list_task_package_options(
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: int = Query(default=finance_task_package_service.TASK_PACKAGE_OPTION_LIMIT, ge=1, le=100),
    task_package_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Aufgabenpaket-Auswahl an der Buchung (Kostenstelle, Paket 3b): nur Aufgabenpakete, die die
    Person sieht (templates.manage). Lesend. Mit ``task_package_id`` genau dieses Aufgabenpaket - leer,
    wenn unbekannt oder nicht sichtbar."""
    require_permission(user, P.FINANCES_READ)
    if task_package_id is not None:
        package = finance_task_package_service.visible_task_package(db, user, task_package_id)
        return [] if package is None else [_task_package_option(finance_task_package_service.TaskPackageLabel(
            public_id=package.public_id, name=package.name, is_active=bool(package.is_active)))]
    return [_task_package_option(label) for label in finance_task_package_service.task_package_options(db, user, q, limit=limit)]


@router.get("/finance/events/{event_id}/settlement", response_model=EventSettlement)
def get_event_settlement(
    event_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Abrechnung je Termin (1.16): Einnahmen, Ausgaben, Saldo und Buchungen je Konto, Summen je
    Währung. Rechte wie die Kasse (finances.read); der Termin muss sichtbar sein (sonst 404)."""
    require_permission(user, P.FINANCES_READ)
    event = finance_event_service.visible_event(db, user, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    accounts = settlement_accounts(db, user, event)
    totals: dict[str, list] = {}
    count = 0
    for account in accounts:
        count += len(account.transactions)
        bucket = totals.setdefault(account.currency_label, [0, 0])
        bucket[0] += account.income
        bucket[1] += account.expenses
    return EventSettlement(
        event=_event_option(finance_event_service.event_labels(db, user, {event.id})[event.id]),
        accounts=accounts,
        totals=[
            EventSettlementTotal(currency_label=currency, income=income, expenses=expenses, net=income + expenses)
            for currency, (income, expenses) in totals.items()
        ],
        transaction_count=count,
    )


def settlement_accounts(db: Session, user: CurrentUser, event) -> list[EventSettlementAccount]:
    """Konten der Abrechnung je Termin samt Buchungen (masked wie die Buchungsliste, älteste
    zuerst, mit Anzahl Belege) - auch für den Belege-Export (finance_receipts.py)."""
    accounts: list[EventSettlementAccount] = []
    for entry in finance_event_service.settlement_for_events(db, user.current_tenant_id, [event.id]):
        items = repo.list_transactions(db, entry.account.id, skip=0, limit=None, only_ids=set(entry.transaction_ids))
        # Laufender Kontosaldo gehört nicht in die Abrechnung; Masken wie in der Buchungsliste
        items = [item.model_copy(update={"running_balance": None}) for item in items]
        items = hide_fine_context(mask_hidden_fine_tasks(db, items, user), user)
        if hides_fine_names(user):
            items = mask_transaction_reads(items, user, repo.fine_names_by_public_id(db, entry.account.id, [item.id for item in items]))
        items = finance_project_service.label_transactions(db, user, finance_task_package_service.label_transactions(db, user, finance_receipt_service.label_transactions(db, user, finance_event_service.label_transactions(db, user, items))))
        # älteste zuerst, wie ein Kassenbuch
        items.reverse()
        accounts.append(EventSettlementAccount(
            account_id=entry.account.public_id, account_name=entry.account.name, currency_label=entry.account.currency_label,
            income=entry.income, expenses=entry.expenses, net=entry.income + entry.expenses, transactions=items,
        ))
    return accounts
