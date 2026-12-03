"""Relativer Zeitraum «Letzte 12 Monate» im Document Studio (Bug-Bounty 2026-12-03, dokumente/logik).

`documents/context.py::relative_range` begann am Ersten desselben Monats im Vorjahr. Am 31.12.2026
reichte «Letzte 12 Monate» damit vom 01.12.2025 bis 31.12.2026: dreizehn volle Monate. Buchungen
nach Monat, Bussen und Anwesenheit zeigten einen Monat zu viel, der Dezember stand doppelt da
(12/25 und 12/26), und Summen über den Zeitraum enthielten dreizehn Monatsbeiträge."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.documents.catalog import BlockSpec, StatTableParams
from app.documents.context import BuildContext, relative_range
from app.documents.providers import statistics as statistics_provider
from app.models import FinanceTransaction
from tests.factories import make_finance_account, make_tenant


@pytest.mark.parametrize(
    ("today", "start"),
    [
        (date(2026, 12, 31), date(2026, 1, 1)),
        (date(2026, 12, 3), date(2026, 1, 1)),
        (date(2026, 1, 15), date(2025, 2, 1)),
        (date(2024, 2, 29), date(2023, 3, 1)),
        (date(2026, 11, 1), date(2025, 12, 1)),
    ],
)
def test_last_12_months_covers_the_current_month_and_the_eleven_before(today, start):
    assert relative_range(today, "last_12_months") == (start, today)


def test_monthly_finance_table_has_twelve_months_not_thirteen(db):
    tenant = make_tenant(db)
    account = make_finance_account(db, tenant.id)
    # Monatsbeitrag am 1. jedes Monats von Dezember 2025 bis Dezember 2026
    months = [(2025, 12)] + [(2026, month) for month in range(1, 13)]
    for year, month in months:
        db.add(FinanceTransaction(account_id=account.id, amount=Decimal("10.00"), description="Beitrag", transaction_date=date(year, month, 1)))
    db.flush()
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", today=date(2026, 12, 31))

    block = statistics_provider.provide_table(
        ctx, BlockSpec(type="stat_table"), StatTableParams(relative="last_12_months", table="finance_by_month"),
    )[0]

    labels = [row.cells[0].v for group in block.table.groups for row in group.rows]
    assert labels == [f"{month:02d}/26" for month in range(1, 13)]
