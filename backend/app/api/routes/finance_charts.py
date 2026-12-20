"""Finanz-Diagramme (FD, hocX 1.18): Datenreihen für die Statistikseite, Bereich Finanzen.

``GET /statistics/finance-charts``: fünf Diagramm-Datensätze (Jahresvergleich je Gruppe,
Monatsverlauf laufendes vs. Vorjahr, Hochrechnung, offene/überfällige Posten im Zeitverlauf, Saldo je
Geldkonto). **Eine Datenquelle** (``services/finance_charts``) für alle drei Darstellungen (Seite,
Protokoll-Block, PDF-Baustein).

Nur mit Recht ``finances.read`` und wirksamem Feature ``finance`` (lesend) - dieselbe Bedingung wie die
übrige Finanzseite. Buch-fähig (FB/1730): ``?book=`` wählt ein Buch, ``?consolidated=1`` summiert über
alle ``double``-Bücher der Währung (wie die F3-Konsolidierung). Nur Aggregate, nie Personendaten.
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.schemas.finance_charts import (
    AccountBalancePointRead,
    BookRefRead,
    FinanceChartsRead,
    GroupPointRead,
    GroupRefRead,
    GroupYearRead,
    MonthTrendPointRead,
    OpenItemsPointRead,
    ProjectionRead,
)
from app.services import finance_book_service, finance_charts, public_id_service
from app.services.event_service import swiss_today
from app.models.entities import LedgerAccount, Tenant
from sqlalchemy import select

router = APIRouter()


def _group_point(point: finance_charts.GroupPoint) -> GroupPointRead:
    return GroupPointRead(name=point.name, number=point.number, current_rappen=point.current_rappen, prior_rappen=point.prior_rappen)


def _to_read(data: finance_charts.FinanceChartData) -> FinanceChartsRead:
    proj = data.projection
    return FinanceChartsRead(
        currency=data.currency,
        consolidated=data.consolidated,
        book_id=data.book_id,
        book_name=data.book_name,
        books=[BookRefRead(id=b.public_id, name=b.name, method=b.method, is_default=b.is_default) for b in data.books],
        group_year=GroupYearRead(
            current_label=data.group_year.current_label,
            prior_label=data.group_year.prior_label,
            income=[_group_point(p) for p in data.group_year.income],
            expense=[_group_point(p) for p in data.group_year.expense],
        ),
        month_trend=[
            MonthTrendPointRead(month=p.month, current_net_rappen=p.current_net_rappen, prior_net_rappen=p.prior_net_rappen)
            for p in data.month_trend
        ],
        projection=ProjectionRead(
            fiscal_year_label=proj.fiscal_year_label,
            income_to_date_rappen=proj.income_to_date_rappen,
            expense_to_date_rappen=proj.expense_to_date_rappen,
            result_to_date_rappen=proj.result_to_date_rappen,
            income_projected_rappen=proj.income_projected_rappen,
            expense_projected_rappen=proj.expense_projected_rappen,
            result_projected_rappen=proj.result_projected_rappen,
            elapsed_days=proj.elapsed_days,
            total_days=proj.total_days,
        ) if proj is not None else None,
        open_items=[OpenItemsPointRead(month=p.month, overdue_rappen=p.overdue_rappen, open_rappen=p.open_rappen) for p in data.open_items],
        account_balances=[
            AccountBalancePointRead(account_name=p.account_name, book_name=p.book_name, balance_rappen=p.balance_rappen)
            for p in data.account_balances
        ],
        groups=[GroupRefRead(id=g.public_id, number=g.number, name=g.name, kind=g.kind, depth=g.depth) for g in data.groups],
        group_id=data.group_id,
        period=data.period,
    )


@router.get("/statistics/finance-charts", response_model=FinanceChartsRead)
def get_finance_charts(
    book: Annotated[uuid.UUID | None, Query()] = None,
    consolidated: Annotated[bool, Query()] = False,
    # Gruppen-/Zeitraum-Filter (nur im Einzelbuch, siehe services/finance_charts.compute).
    group: Annotated[uuid.UUID | None, Query()] = None,
    period: Annotated[str, Query(pattern="^(full|q[1-4])$")] = "full",
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.FINANCE, write=False)
    tenant_id = user.current_tenant_id
    today = swiss_today()
    currency = db.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id)) or "CHF"
    all_books = finance_book_service.list_books(db, tenant_id)

    if consolidated:
        # In der Übersicht ist «Quartal/Gruppe» über Bücher mit verschiedenen Geschäftsjahren nicht
        # eindeutig definiert; das Frontend blendet die Filter dort aus.
        if group is not None or period != "full":
            raise HTTPException(status_code=400, detail="Filter not supported in consolidated view")
        target = [b for b in all_books if b.method == "double" and b.currency == currency]
    else:
        try:
            book_obj = finance_book_service.resolve_book(db, tenant_id, book)
        except finance_book_service.BookError as exc:
            raise HTTPException(status_code=404, detail="Book not found") from exc
        if book_obj is None:
            # Kein Buch (Organisation nutzt die Finanzen noch nicht): leere Datensätze.
            return _to_read(
                finance_charts.compute(db, tenant_id, books=[], consolidated=False, all_books=all_books, currency=currency, today=today)
            )
        currency = book_obj.currency
        target = [book_obj]

    group_account = None
    if group is not None and not consolidated:
        # Tenant- und buch-gescoped auflösen; fremde/unbekannte Gruppe ⇒ 404 (kein Existenz-Orakel).
        group_account = public_id_service.get_by_public_id(db, LedgerAccount, group, tenant_id=tenant_id)
        if (
            group_account is None
            or group_account.book_id != target[0].id
            or group_account.kind not in ("income", "expense")
            or not group_account.is_group
        ):
            raise HTTPException(status_code=404, detail="Group not found")

    data = finance_charts.compute(
        db, tenant_id, books=target, consolidated=consolidated, all_books=all_books, currency=currency,
        today=today, group=group_account, period=period,
    )
    return _to_read(data)
