"""Buchhaltung F1 (hocX 1.18): Schalter und Kontenplan.

- ``GET/PUT /finance/accounting/settings``: Buchhaltung ein-/ausschalten, Vorlage, Nummern der
  Geldkonten. Lesen mit ``finances.read``; ändern mit ``settings.manage``, Feature ``finance`` voll
  und ``accounting`` voll gebucht (geprüft am Buchungsstand, die wirksamen Features blenden
  ``accounting`` bei ausgeschaltetem Schalter gerade aus; Muster Bussen-Schalter). Auditiert.
- ``GET /finance/ledger-accounts``: Kontenplan (alle Arten, Gruppen, Saldo im Geschäftsjahr). ``finances.read``
  und Feature ``accounting`` (lesend genügt; Schalter aus ⇒ 403 ``accounting_disabled``).
- ``POST/PATCH/DELETE /finance/ledger-accounts…``, ``POST /finance/ledger-accounts/apply-template``:
  ``finances.manage`` und ``accounting`` voll. Löschen nur ohne Buchungen, sonst archivieren.

``/finance/categories`` (einfaches Kassenbuch, nur Ertrag/Aufwand/Umbuchung) bleibt unverändert.
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core import accounting_switch
from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models.entities import FiscalYear
from app.schemas.accounting import (
    ChartKey,
    AccountBalanceRead,
    AccountChartRead,
    AccountCreate,
    AccountingSettingsRead,
    AccountingSettingsWrite,
    AccountRead,
    AccountTemplateApply,
    AccountUpdate,
    MoneyAccountSuggestion,
    NumberHintRead,
    TemplateConflict,
    TemplateRenumber,
)
from app.services import accounting_service, finance_book_service, ledger_service, public_id_service
from app.services.audit_service import AuditService
from app.services.event_service import swiss_today
from app.services.ledger_service import LedgerError
from app.services.ledger_templates import ACCOUNTING_CHARTS

router = APIRouter()
audit = AuditService()


def _error(exc: LedgerError, status_code: int = 409) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


# Ablehnungen der Datenbank (Rennen zwischen Prüfung im Dienst und Schreiben) als fachliche 409
_DB_CODES = {
    "uq_ledger_account_number": "number_taken",
    "ledger_group_depth": "group_depth",
    "ledger_group_kind_mismatch": "parent_kind_mismatch",
    "ledger_parent_not_group": "parent_not_group",
    "ledger_group_has_children": "group_not_empty",
    "ledger_group_has_bookings": "account_in_use",
    "ledger_account_in_use": "account_in_use",
    "ledger_account_number_format": "invalid_number",
}


def _db_error(exc: SQLAlchemyError, fallback: str) -> HTTPException:
    text_ = str(getattr(exc, "orig", exc))
    if isinstance(exc, (IntegrityError, DBAPIError)):
        for marker, code in _DB_CODES.items():
            if marker in text_:
                return HTTPException(status_code=409, detail={"code": code, "message": code})
    return HTTPException(status_code=400, detail=fallback)


# ── Schalter ──────────────────────────────────────────────────────────────────


def _settings_read(db: Session, tenant_id: int, preview_chart: str | None = None) -> AccountingSettingsRead:
    settings = accounting_service.get_settings(db, tenant_id)
    # Leseweg: Standard-Buch NICHT lazy anlegen (kein Schreiben auf GET); 0 → leere Vorschau.
    book_id = finance_book_service.resolve_book_id(db, tenant_id, None)
    chart = settings.accounting_chart if settings else None
    preview = preview_chart or chart or ACCOUNTING_CHARTS[0]
    plan = ledger_service.template_plan(db, book_id, preview)
    return AccountingSettingsRead(
        preview_chart=preview,
        renumber_preview=[
            TemplateRenumber(account_id=account.public_id, template_key=account.template_key or "", old_number=old, new_number=new)
            for account, old, new in plan.renumber
        ],
        conflict_preview=[TemplateConflict(template_key=key, number=number) for key, number in plan.conflicts],
        enabled=bool(settings and settings.accounting_enabled),
        chart=chart,
        enabled_at=settings.accounting_enabled_at if settings else None,
        feature=accounting_switch.booked_access(db, tenant_id),
        charts=list(ACCOUNTING_CHARTS),
        money_accounts=[
            MoneyAccountSuggestion(
                account_id=item.account.public_id, finance_account_name=item.finance_account_name,
                number=item.account.number, suggested_number=item.suggested_number,
            )
            for item in accounting_service.money_suggestions(db, book_id, preview)
        ],
    )


@router.get("/finance/accounting/settings", response_model=AccountingSettingsRead)
def get_accounting_settings(
    chart: ChartKey | None = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Schalter und Vorschau für den Einschalten-Dialog (``chart``: Vorlage, für die die Vorschau gilt)."""
    require_permission(user, P.FINANCES_READ)
    return _settings_read(db, user.current_tenant_id, chart)


@router.put("/finance/accounting/settings", response_model=AccountingSettingsRead)
def put_accounting_settings(
    body: AccountingSettingsWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    """Buchhaltung ein- oder ausschalten. Einschalten wendet die Vorlage an (fehlende Konten ergänzen,
    Konten ohne Gruppe in die Hauptgruppe ihrer Art) und vergibt die bestätigten Nummern der
    Geldkonten. Ausschalten ändert keine Daten; das Kassenbuch läuft in beiden Fällen unverändert."""
    require_permission(user, P.SETTINGS_MANAGE)
    require_feature(user, F.FINANCE)
    tenant_id = user.current_tenant_id
    if body.enabled:
        # Einschalten schreibt Konten (Vorlage, Gruppen, Nummern): auch Finanzen verwalten
        require_permission(user, P.FINANCES_MANAGE)
    else:
        current = accounting_service.get_settings(db, tenant_id)
        if current is not None and current.accounting_enabled and not user.can(P.FINANCES_CLOSE):
            # Sonst liesse sich finances.close umgehen: ausschalten, mit finances.manage abschliessen,
            # wieder einschalten (Security-Review F1)
            require_permission(user, P.FINANCES_CLOSE)
    access = accounting_switch.booked_access(db, tenant_id)
    if access != "full" and (body.enabled or access is None):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "feature_read_only" if access == "read_only" else "feature_not_booked",
                "message": "Feature 'accounting' nicht voll gebucht", "params": {"feature": F.ACCOUNTING.value},
            },
        )
    try:
        book_id = finance_book_service.default_book_id(db, tenant_id)
        settings, result = accounting_service.update_settings(
            db, tenant_id, book_id, actor_user_id=user.user_id, enabled=body.enabled, chart=body.chart,
            money_numbers=body.money_account_numbers,
        )
    except LedgerError as exc:
        # Kuratiert und vor jeder fachlichen Änderung geprüft: die Session endet ohne Commit
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, "Accounting settings could not be saved") from exc
    if result.changed or result.added or result.grouped or result.numbered or result.renumbered or result.opened:
        audit.log(
            db, action="finance_accounting.switched", actor=user, entity_type="tenant", entity_id=tenant_id,
            details={
                "enabled": settings.accounting_enabled, "chart": settings.accounting_chart,
                "accounts_added": result.added, "accounts_grouped": result.grouped, "money_numbered": result.numbered,
                "renumbered": [{"template_key": key, "old": old, "new": new} for key, old, new in result.renumbered],
                "conflicts": [{"template_key": key, "number": number} for key, number in result.conflicts],
                **({"opened": result.opened} if result.opened else {}),
            },
            commit=False,
        )
    db.commit()
    return _settings_read(db, tenant_id)


# ── Kontenplan ────────────────────────────────────────────────────────────────


def _account_read(node: accounting_service.AccountNode) -> AccountRead:
    account = node.account
    return AccountRead(
        id=account.public_id, parent_id=node.parent_public_id, kind=account.kind, number=account.number, name=account.name,
        template_key=account.template_key, description=account.description, is_group=account.is_group,
        is_system=accounting_service._is_system(account), is_archived=account.is_archived,
        is_money_account=account.finance_account_id is not None, finance_account_name=node.finance_account_name,
        sort_index=account.sort_index, usage_count=node.usage_count,
        balances=[AccountBalanceRead(**vars(item)) for item in node.balances],
    )


def _single(db: Session, book_id: int, account_id: int) -> AccountRead:
    for node in accounting_service.chart(db, book_id, start=None, end=None, include_archived=True):
        if node.account.id == account_id:
            return _account_read(node)
    raise HTTPException(status_code=404, detail="Account not found")


@router.get("/finance/ledger-accounts", response_model=AccountChartRead)
def list_accounts(
    fiscal_year_id: uuid.UUID | None = Query(default=None),
    include_archived: bool = Query(default=False),
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Kontenplan als flache Liste mit ``parent_id`` (die Oberfläche baut den Baum). Saldo im
    gewählten bzw. im laufenden Geschäftsjahr; ohne Geschäftsjahr über die ganze Historie. ``book``:
    aktives Buch (ohne Angabe das Standard-Buch)."""
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    tenant_id = user.current_tenant_id
    try:
        book_id = finance_book_service.resolve_book_id(db, tenant_id, book)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc
    year: FiscalYear | None = None
    if fiscal_year_id is not None:
        year = public_id_service.get_by_public_id(db, FiscalYear, fiscal_year_id, tenant_id=tenant_id)
        if year is None or year.book_id != book_id:
            raise HTTPException(status_code=404, detail="Fiscal year not found")
    else:
        today = swiss_today()
        year = db.scalar(
            select(FiscalYear).where(FiscalYear.book_id == book_id, FiscalYear.start_date <= today, FiscalYear.end_date >= today)
            .order_by(FiscalYear.start_date.desc()).limit(1)
        )
    nodes = accounting_service.chart(
        db, book_id, start=year.start_date if year else None, end=year.end_date if year else None,
        include_archived=include_archived,
    )
    return AccountChartRead(
        fiscal_year_id=year.public_id if year else None, start_date=year.start_date if year else None,
        end_date=year.end_date if year else None, accounts=[_account_read(node) for node in nodes],
        number_hints=[
            NumberHintRead(account_id=hint.account.public_id, lost_number=hint.lost_number)
            for hint in accounting_service.number_hints(db, tenant_id)
        ],
    )


def _manage(user: CurrentUser, db: Session) -> None:
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    # Kontenplan-Änderungen je Organisation nacheinander (Einstellungszeile sperren): zwei gleichzeitige
    # Gruppenwechsel könnten sonst einen Zyklus bilden, den keiner allein sieht (Security-Review F1)
    accounting_service.get_settings(db, user.current_tenant_id, lock=True)


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


@router.post("/finance/ledger-accounts", response_model=AccountRead, status_code=status.HTTP_201_CREATED)
def create_account(
    payload: AccountCreate, book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _manage(user, db)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        account = accounting_service.create_account(
            db, user.current_tenant_id, book_id, kind=payload.kind, name=payload.name, number=payload.number,
            parent_id=payload.parent_id, is_group=payload.is_group, description=payload.description,
        )
    except LedgerError as exc:
        # Kuratiert und vor jeder fachlichen Änderung geprüft: die Session endet ohne Commit
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, "Account could not be created") from exc
    audit.log(
        db, action="finance_account.created", actor=user, entity_type="ledger_account", entity_id=account.id,
        details={"kind": account.kind, "number": account.number, "is_group": account.is_group}, commit=False,
    )
    db.commit()
    return _single(db, book_id, account.id)


def _account_or_404(db: Session, user: CurrentUser, book_id: int, account_id: uuid.UUID):
    account = accounting_service.get_account(db, user.current_tenant_id, book_id, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return account


@router.patch("/finance/ledger-accounts/{account_id}", response_model=AccountRead)
def update_account(
    account_id: uuid.UUID, payload: AccountUpdate, book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _manage(user, db)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    account = _account_or_404(db, user, book_id, account_id)
    fields = set(payload.model_fields_set)
    try:
        accounting_service.update_account(
            db, account, fields=fields, name=payload.name, number=payload.number, parent_id=payload.parent_id,
            description=payload.description, is_archived=payload.is_archived,
        )
    except LedgerError as exc:
        # Kuratiert und vor jeder fachlichen Änderung geprüft: die Session endet ohne Commit
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, "Account could not be updated") from exc
    audit.log(
        db, action="finance_account.updated", actor=user, entity_type="ledger_account", entity_id=account.id,
        details={"fields": sorted(fields)}, commit=False,
    )
    db.commit()
    return _single(db, book_id, account.id)


@router.delete("/finance/ledger-accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    account_id: uuid.UUID, book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _manage(user, db)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    account = _account_or_404(db, user, book_id, account_id)
    internal_id = account.id
    try:
        accounting_service.delete_account(db, account)
    except LedgerError as exc:
        # Kuratiert und vor jeder fachlichen Änderung geprüft: die Session endet ohne Commit
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, "Account could not be deleted") from exc
    audit.log(db, action="finance_account.deleted", actor=user, entity_type="ledger_account", entity_id=internal_id, commit=False)
    db.commit()


@router.post("/finance/ledger-accounts/apply-template", response_model=AccountChartRead)
def apply_account_template(
    payload: AccountTemplateApply, book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Ergänzt die Konten einer Kontenrahmen-Vorlage, die noch fehlen (bestehende bleiben unverändert)."""
    _manage(user, db)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        added = ledger_service.apply_template(db, book_id, payload.template)
    except LedgerError as exc:
        # Kuratiert und vor jeder fachlichen Änderung geprüft: die Session endet ohne Commit
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, "Template could not be applied") from exc
    audit.log(
        db, action="finance_account.template_applied", actor=user, entity_type="tenant", entity_id=user.current_tenant_id,
        details={"template": payload.template, "added": added}, commit=False,
    )
    db.commit()
    nodes = accounting_service.chart(db, book_id, start=None, end=None, include_archived=False)
    return AccountChartRead(fiscal_year_id=None, start_date=None, end_date=None, accounts=[_account_read(node) for node in nodes])
