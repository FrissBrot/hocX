"""Übersicht eines Geschäftspartners für die Detailseite (1.19 GP2-UI): nur lesen, nur Zähler und Listen.

Keine Finanzlogik: Beträge kommen aus den gepflegten Spalten (``invoice_service.open_from_columns``),
Guthaben aus ``finance_credit_balance`` - genau wie in den Finanzlisten. Welche Teile die Antwort
enthält, entscheidet die Route nach Recht und Feature (Rechnungen nur mit Finanzrecht, Projekte nur
mit Projekt-Feature). Rechnungen über alle Bücher, weil der Partner mandantenweit gilt.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entities import FinanceBook, FinanceCreditBalance, Invoice
from app.models.partner_entities import BusinessPartner
from app.services import credit_balance_service, invoice_service

INVOICE_LIMIT = 100
OPEN_INVOICE_STATUSES = ("issued", "partially_paid")


@dataclass
class FinanceOverview:
    invoices: list[tuple[Invoice, FinanceBook | None]] = field(default_factory=list)
    invoice_total: int = 0
    open_count: int = 0
    open_rappen: int = 0
    credits: list[tuple[FinanceCreditBalance, FinanceBook | None]] = field(default_factory=list)


def finance_overview(db: Session, partner: BusinessPartner) -> FinanceOverview:
    """Rechnungen an diesen Partner (neueste zuerst, auch Entwürfe) und seine offenen Guthaben."""
    tenant_id = partner.tenant_id
    books = {b.id: b for b in db.scalars(select(FinanceBook).where(FinanceBook.tenant_id == tenant_id))}
    base = select(Invoice).where(Invoice.tenant_id == tenant_id, Invoice.partner_id == partner.id)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    rows = list(db.scalars(base.order_by(Invoice.id.desc()).limit(INVOICE_LIMIT)))
    open_rows = list(db.scalars(base.where(Invoice.status.in_(OPEN_INVOICE_STATUSES))))
    credits = list(db.scalars(
        select(FinanceCreditBalance).where(
            FinanceCreditBalance.tenant_id == tenant_id, FinanceCreditBalance.partner_id == partner.id,
            FinanceCreditBalance.status.in_(credit_balance_service.OPEN_STATUSES),
        ).order_by(FinanceCreditBalance.id.desc())
    ))
    return FinanceOverview(
        invoices=[(inv, books.get(inv.book_id)) for inv in rows],
        invoice_total=total,
        open_count=len(open_rows),
        open_rappen=sum(invoice_service.open_from_columns(inv) for inv in open_rows),
        credits=[(credit, books.get(credit.book_id)) for credit in credits],
    )


def open_invoice_counts(db: Session, tenant_id: int, partner_ids: list[int]) -> dict[int, int]:
    """Offene Rechnungen je Partner (Liste, nur mit Finanzrecht)."""
    if not partner_ids:
        return {}
    return {
        int(pid): int(count)
        for pid, count in db.execute(
            select(Invoice.partner_id, func.count()).where(
                Invoice.tenant_id == tenant_id, Invoice.partner_id.in_(partner_ids), Invoice.status.in_(OPEN_INVOICE_STATUSES),
            ).group_by(Invoice.partner_id)
        )
    }


def supplier_invoice_counts(db: Session, partner: BusinessPartner) -> tuple[int, int]:
    """(offene, alle) Lieferantenrechnungen dieses Partners - nur Zähler, die Liste führt die Kasse."""
    from app.models.supplier_invoice_entities import OPEN_STATUSES, SupplierInvoice

    base = select(func.count()).select_from(SupplierInvoice).where(
        SupplierInvoice.tenant_id == partner.tenant_id, SupplierInvoice.partner_id == partner.id)
    open_count = int(db.scalar(base.where(SupplierInvoice.status.in_(OPEN_STATUSES))) or 0)
    all_count = int(db.scalar(base) or 0)
    return open_count, all_count
