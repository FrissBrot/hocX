"""Pakete «Fragen je Monat» des KI-Assistenten (B2, hocX 1.17, Migration 1640).

Muster Speicherpakete: Plattform-Katalog ``assistant_credit_package`` (Code, Name, «Fragen» je Monat,
Preis je Monat/Jahr, Reihenfolge, buchbar) und Zuweisung ``tenant_assistant_credit_package`` mit
Menge. Buchen und Ändern nur durch den Plattform-Admin (Konsole oder Paket-Anfrage), laufend wie beim
Speicher (kein Übertrag, das Kontingent gilt je Kalendermonat).
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import AssistantCreditPackage, TenantAssistantCreditPackage

MAX_QUANTITY = 1000


def read(row: AssistantCreditPackage) -> dict:
    return {"code": row.code, "name": row.name, "credits": row.credits, "price_monthly_rp": row.price_monthly_rp,
            "price_yearly_rp": row.price_yearly_rp, "sort_order": row.sort_order, "is_bookable": row.is_bookable}


def catalog(db: Session, *, bookable_only: bool = False) -> list[dict]:
    query = select(AssistantCreditPackage).order_by(AssistantCreditPackage.sort_order, AssistantCreditPackage.code)
    if bookable_only:
        query = query.where(AssistantCreditPackage.is_bookable.is_(True))
    return [read(row) for row in db.scalars(query)]


def get(db: Session, code: str) -> AssistantCreditPackage | None:
    return db.get(AssistantCreditPackage, code)


def upsert(db: Session, code: str, *, name: str, credits: int, price_monthly_rp: int | None, price_yearly_rp: int | None,
           sort_order: int, is_bookable: bool) -> AssistantCreditPackage:
    row = db.get(AssistantCreditPackage, code)
    if row is None:
        row = AssistantCreditPackage(code=code)
        db.add(row)
    row.name = name
    row.credits = credits
    row.price_monthly_rp = price_monthly_rp
    row.price_yearly_rp = price_yearly_rp
    row.sort_order = sort_order
    row.is_bookable = is_bookable
    db.flush()
    return row


class PackageInUse(ValueError):
    """Paket ist noch Organisationen zugewiesen - erst «nicht buchbar» setzen oder Zuweisungen entfernen."""


def delete(db: Session, code: str) -> bool:
    row = db.get(AssistantCreditPackage, code)
    if row is None:
        return False
    if db.scalar(select(TenantAssistantCreditPackage.id).where(TenantAssistantCreditPackage.package_code == code).limit(1)) is not None:
        raise PackageInUse(code)
    # Fremdschlüssel RESTRICT: eine gleichzeitig entstandene Zuweisung verhindert das Löschen
    savepoint = db.begin_nested()
    try:
        db.delete(row)
        db.flush()
    except IntegrityError as exc:
        savepoint.rollback()
        raise PackageInUse(code) from exc
    savepoint.commit()
    return True


def set_quantity(db: Session, tenant_id: int, code: str, quantity: int, *, admin_id: int | None) -> None:
    """Menge eines Pakets für eine Organisation setzen (0 = entfernen). Ohne Commit."""
    if quantity <= 0:
        db.query(TenantAssistantCreditPackage).filter(
            TenantAssistantCreditPackage.tenant_id == tenant_id, TenantAssistantCreditPackage.package_code == code,
        ).delete(synchronize_session=False)
        return
    stmt = pg_insert(TenantAssistantCreditPackage).values(tenant_id=tenant_id, package_code=code, quantity=quantity,
                                                          added_by_admin_id=admin_id)
    db.execute(stmt.on_conflict_do_update(constraint="uq_tenant_assistant_credit_package", set_={"quantity": quantity}))


def add_quantity(db: Session, tenant_id: int, code: str, quantity: int, *, admin_id: int | None) -> int:
    """Menge eines Pakets erhöhen (Paket-Anfrage gebucht). Ohne Commit. Gibt die neue Menge zurück."""
    table = TenantAssistantCreditPackage.__table__
    stmt = pg_insert(TenantAssistantCreditPackage).values(tenant_id=tenant_id, package_code=code, quantity=quantity,
                                                          added_by_admin_id=admin_id)
    return int(db.scalar(stmt.on_conflict_do_update(
        constraint="uq_tenant_assistant_credit_package", set_={"quantity": func.least(table.c.quantity + stmt.excluded.quantity, MAX_QUANTITY)},
    ).returning(TenantAssistantCreditPackage.quantity)))
