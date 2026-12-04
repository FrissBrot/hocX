"""Eine Währung je Verein (tenant.finance_currency): unter Einstellungen › Finanzen gesetzt, gilt
für alle Konten und Bussen. Konten nehmen sie beim Anlegen, eine Änderung zieht alle Konten mit."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes import finance as finance_routes
from app.api.routes import finance_settings as routes
from app.models import FinanceAccount
from app.schemas.finance import FinanceAccountCreate, FinanceAccountUpdate
from tests.factories import make_current_user, make_tenant


def test_currency_is_set_per_tenant_and_applies_to_all_accounts(db):
    tenant = make_tenant(db, "Währung A")
    other = make_tenant(db, "Währung B")
    admin = make_current_user(tenant.id, role="admin")
    other_admin = make_current_user(other.id, role="admin")

    assert routes.get_finance_settings(db=db, user=admin).currency == "CHF"
    first = finance_routes.create_account(FinanceAccountCreate(name="Kasse"), db=db, user=admin)
    assert first.currency_label == "CHF"
    foreign = finance_routes.create_account(FinanceAccountCreate(name="Fremd"), db=db, user=other_admin)

    assert routes.update_finance_settings(routes.FinanceSettingsWrite(currency=" EUR "), db=db, user=admin).currency == "EUR"
    db.expire_all()
    labels = {account.name: account.currency_label for account in db.query(FinanceAccount).filter(FinanceAccount.tenant_id.in_([tenant.id, other.id]))}
    assert labels == {"Kasse": "EUR", "Fremd": "CHF"}  # fremder Mandant bleibt unverändert
    assert foreign.currency_label == "CHF"

    # Ohne Angabe die Organisationswährung; eine eigene Währung macht seit 1.13 ein Fremdwährungskonto
    plain = finance_routes.create_account(FinanceAccountCreate(name="Bussen"), db=db, user=admin)
    assert plain.currency_label == "EUR"
    second = finance_routes.create_account(FinanceAccountCreate(name="Lager", currency_label="USD"), db=db, user=admin)
    assert second.currency_label == "USD"
    # ohne Buchungen änderbar
    updated = finance_routes.update_account(second.id, FinanceAccountUpdate(currency_label="GBP"), db=db, user=admin)
    assert updated.currency_label == "GBP"
    # Organisationswährung umbenennen: Fremdwährungskonto bleibt; auf eine schon verwendete Fremdwährung nicht
    assert routes.update_finance_settings(routes.FinanceSettingsWrite(currency="Fr."), db=db, user=admin).currency == "Fr."
    db.expire_all()
    assert db.get(FinanceAccount, db.query(FinanceAccount.id).filter(FinanceAccount.name == "Lager", FinanceAccount.tenant_id == tenant.id).scalar()).currency_label == "GBP"
    with pytest.raises(HTTPException) as in_use:
        routes.update_finance_settings(routes.FinanceSettingsWrite(currency="GBP"), db=db, user=admin)
    assert in_use.value.status_code == 409 and in_use.value.detail["code"] == "currency_in_use"


def test_only_settings_managers_change_the_currency(db):
    tenant = make_tenant(db, "Währung Rechte")
    kassier = make_current_user(tenant.id, role="kassier")
    reader = make_current_user(tenant.id, role="reader")
    assert routes.get_finance_settings(db=db, user=reader).currency == "CHF"
    for user in (kassier, reader):
        with pytest.raises(HTTPException) as excinfo:
            routes.update_finance_settings(routes.FinanceSettingsWrite(currency="EUR"), db=db, user=user)
        assert excinfo.value.status_code == 403
    with pytest.raises(ValidationError):
        routes.FinanceSettingsWrite(currency="   ")
    with pytest.raises(ValidationError):
        routes.FinanceSettingsWrite(currency="X" * 21)


@pytest.mark.parametrize("state", ["none", "read_only"])
def test_currency_change_needs_the_finance_feature(db, state):
    """Einstellungen › Finanzen (1.12): ändern nur mit voll gebuchtem Feature finance; im
    Nur-Lesen-Abo bleibt das Lesen erlaubt (die Währung steht in der Session)."""
    import dataclasses

    tenant = make_tenant(db, f"Währung Abo {state}")
    admin = make_current_user(tenant.id, role="admin")
    admin = dataclasses.replace(
        admin,
        current_tenant_features=admin.current_tenant_features - {"finance"},
        current_tenant_read_only_features=frozenset({"finance"}) if state == "read_only" else frozenset(),
    )
    assert routes.get_finance_settings(db=db, user=admin).currency == "CHF"
    with pytest.raises(HTTPException) as excinfo:
        routes.update_finance_settings(routes.FinanceSettingsWrite(currency="EUR"), db=db, user=admin)
    assert excinfo.value.status_code == 403
    assert excinfo.value.detail["code"] == ("feature_read_only" if state == "read_only" else "feature_not_booked")
    db.refresh(tenant)
    assert tenant.finance_currency == "CHF"
