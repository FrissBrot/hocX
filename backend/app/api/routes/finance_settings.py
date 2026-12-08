"""Finanz-Einstellungen eines Mandanten (Einstellungen › Finanzen, seit 1.12 eigene Seite).

- currency: Organisationswährung für Konten und Bussen (tenant.finance_currency, Migration 0180).
  Eine Änderung setzt sie bei allen Konten in der bisherigen Organisationswährung gleich mit
  (Fremdwährungskonten, 1.13, behalten ihre Währung; die Hauptbuchzeilen zieht ein Trigger nach) (finance_account.currency_label
  ist die abgeleitete Kopie, die Lesepfade, Exporte und Statistiken verwenden). Es ist nur eine
  Bezeichnung: Beträge werden nicht umgerechnet.

Lesen dürfen alle Mitglieder (die Währung steht ohnehin in der Session), ändern nur, wer die
Einstellungen verwaltet und das Feature finance voll gebucht hat (Nur-Lesen-Abo: 403
``feature_read_only``). Jede Änderung landet im audit_log. Das Finanzpaket (1.13 ff.) erweitert
diese Seite.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.features_generated import F
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models import FinanceAccount, Tenant
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()

Currency = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]


class FinanceSettingsRead(BaseModel):
    currency: str


class FinanceSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: Currency


def _tenant(db: Session, user: CurrentUser) -> Tenant:
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


@router.get("/finance-settings", response_model=FinanceSettingsRead)
def get_finance_settings(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    return FinanceSettingsRead(currency=_tenant(db, user).finance_currency)


@router.patch("/finance-settings", response_model=FinanceSettingsRead)
def update_finance_settings(body: FinanceSettingsWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    require_feature(user, F.FINANCE)
    # Mandantenzeile sperren (FOR NO KEY UPDATE), bevor die Konten umgestellt werden: «Konto anlegen»
    # liest die Währung mit FOR SHARE auf derselben Zeile. So wartet jeweils der zweite Request und
    # kein Konto bleibt auf der alten Währung zurück.
    tenant = db.execute(
        select(Tenant).where(Tenant.id == user.current_tenant_id).with_for_update(key_share=True).execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    previous = tenant.finance_currency
    if body.currency != previous and db.scalar(
        select(FinanceAccount.id).where(
            FinanceAccount.tenant_id == tenant.id, FinanceAccount.currency_label == body.currency
        ).limit(1)
    ) is not None:
        # Ein Fremdwährungskonto trägt diese Währung schon (1.13): umbenennen würde Organisations- und
        # Fremdwährung (auch in abgeschlossenen Jahren) in eine Summe zusammenlegen
        raise HTTPException(
            status_code=409,
            detail={"code": "currency_in_use", "message": "Ein Fremdwährungskonto verwendet diese Währung schon."},
        )
    if body.currency != previous:
        tenant.finance_currency = body.currency
        db.execute(
            update(FinanceAccount)
            # Nur Konten in der bisherigen Organisationswährung; Fremdwährungskonten (1.13) behalten ihre
            .where(FinanceAccount.tenant_id == tenant.id, FinanceAccount.currency_label == previous)
            .values(currency_label=body.currency)
            .execution_options(synchronize_session=False)
        )
        audit.log(
            db, action="finance_settings.updated", actor=user, entity_type="tenant", entity_id=tenant.id,
            details={"currency": body.currency, "previous_currency": previous},
        )
        db.commit()
    return FinanceSettingsRead(currency=tenant.finance_currency)
