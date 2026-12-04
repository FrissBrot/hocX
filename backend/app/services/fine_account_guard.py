"""Bussen nur auf Konten in der Organisationswährung (hocX 1.13, Nutzer-Entscheid).

Bussen-Beträge (Tarife, Regeln) gelten in der Organisationswährung (``tenant.finance_currency``).
Ein Fremdwährungskonto (eigene ``currency_label``) darf deshalb weder Bussen-Standardkonto
(Mandanten-Tarif, Vorlagen-Tarif, Pendenzen-Regel) noch Konto einer neuen oder einzuziehenden Busse
sein. Die Oberfläche bietet solche Konten gar nicht an (``FinanceAccountRead.is_foreign_currency``);
diese Prüfung ist die Absicherung der API.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import FinanceAccount, Tenant

CODE = "foreign_currency_account"


class ForeignCurrencyAccountError(ValueError):
    """Erwartete Ablehnung; Route: 409 bzw. 422 mit ``code`` (Oberfläche übersetzt
    ``finances.errors.foreign_currency_account``)."""

    code = CODE

    def __init__(self) -> None:
        super().__init__("Bussen laufen nur über Konten in der Organisationswährung.")


def is_foreign(db: Session, tenant_id: int, account_id: int | None) -> bool:
    if account_id is None:
        return False
    row = db.execute(
        select(FinanceAccount.currency_label, Tenant.finance_currency)
        .join(Tenant, Tenant.id == FinanceAccount.tenant_id)
        .where(FinanceAccount.id == account_id, FinanceAccount.tenant_id == tenant_id)
        # FOR SHARE auf dem Konto: ein gleichzeitiger Währungswechsel (update_account, FOR UPDATE)
        # wartet bzw. wird abgewartet - sonst entstünde ein Bussen-Konto in Fremdwährung
        .with_for_update(read=True, of=FinanceAccount)
    ).one_or_none()
    return row is not None and row[0] != row[1]


def ensure_org_currency(db: Session, tenant_id: int, account_id: int | None) -> None:
    if is_foreign(db, tenant_id, account_id):
        raise ForeignCurrencyAccountError()
