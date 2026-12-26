"""1.19 Nutzer-Fund: Organisationen ohne Funktion «Buchhaltung» (nur Kassenbuch) konnten keine Beitragsart anlegen - die
Kontoauswahl lud den Kontenplan (``/finance/ledger-accounts``, Funktion «Buchhaltung», 403) und blieb leer. Die Oberfläche
nimmt dann die Kategorien des Buchs (``/finance/categories``, Funktion «Finanzen»); hier: diese Kategorien sind genau die
Konten, die Beitragsart und Lieferantenrechnung annehmen, und die Buchung landet auf der gewählten Kategorie (nachgerechnet
direkt auf ``finance_transaction``)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.swiss_date import swiss_today
from app.api.routes import finance_accounting, finance_dues, finance_ledger
from app.models.entities import FinanceAccount, FinanceTransaction, TenantRole
from app.schemas.finance_dues import DuesTypeWrite
from app.services import business_partner_service, invoice_service
from app.services import supplier_invoice_service as ssvc
from tests.bank_setup import PERMS, setup_book
from tests.factories import GRANDFATHERED_FEATURES, make_current_user

pytestmark = pytest.mark.serial

NO_ACCOUNTING = frozenset({"finance", "invoicing", "business_partners"} | set(GRANDFATHERED_FEATURES))
TODAY = swiss_today()


def _cashbook_user(db, name):
    tenant, bank, book, admin = setup_book(db, name, method="cashbook")
    user = make_current_user(tenant.id, role="admin", user_id=admin.user_id, features=NO_ACCOUNTING, permissions=PERMS)
    return tenant, bank, book, user


def test_without_accounting_chart_is_forbidden_but_categories_are_available(db):
    tenant, _bank, book, user = _cashbook_user(db, "Kassenbuch Konten 1")
    with pytest.raises(HTTPException) as exc:
        finance_accounting.list_accounts(fiscal_year_id=None, include_archived=False, book=None, db=db, user=user)
    assert exc.value.status_code == 403
    categories = finance_ledger.list_categories(book=None, db=db, user=user)
    kinds = {c.template_key: c.kind for c in categories}
    assert kinds.get("member_fees") == "income" and kinds.get("material") == "expense"


def test_dues_type_and_invoice_on_category_without_accounting(db):
    tenant, bank, book, user = _cashbook_user(db, "Kassenbuch Konten 2")
    income = next(c for c in finance_ledger.list_categories(book=None, db=db, user=user) if c.template_key == "member_fees")
    role = db.scalar(select(TenantRole).where(TenantRole.tenant_id == tenant.id).limit(1))
    created = finance_dues.create_dues_type(
        DuesTypeWrite(name="Jahresbeitrag", amount_rappen=5_000, income_account_id=income.id, assign_role_id=role.public_id),
        book=None, db=db, user=user,
    )
    assert created.income_account_id == income.id
    # Buchung auf die gewählte Kategorie: Rechnung (wie der Beitragslauf) ausstellen und bezahlen, Kassenbuch nachrechnen
    inv = invoice_service.create_draft(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=user.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia", "postal_code": "9400", "town": "Rorschach", "country": "CH"}, currency="CHF",
        message=None, event_public_id=None,
        line_inputs=[{"description": "Jahresbeitrag", "quantity": 1, "unit_rappen": 5_000, "income_account_id": income.id}],
    )
    invoice_service.issue_invoice(db, inv, actor_user_id=user.user_id)
    invoice_service.add_payment(db, inv, actor_user_id=user.user_id, amount_rappen=5_000, paid_on=TODAY,
                                finance_account_public_id=db.get(FinanceAccount, bank.id).public_id)
    booked = db.execute(select(FinanceTransaction.category_id, func.sum(FinanceTransaction.amount))
                        .where(FinanceTransaction.account_id == bank.id).group_by(FinanceTransaction.category_id)).all()
    from app.models.entities import LedgerAccount

    income_id = db.scalar(select(LedgerAccount.id).where(LedgerAccount.public_id == income.id))
    assert [(c, int(a * 100)) for c, a in booked] == [(income_id, 5_000)]


def test_supplier_invoice_on_expense_category_without_accounting(db):
    tenant, bank, book, user = _cashbook_user(db, "Kassenbuch Konten 3")
    expense = next(c for c in finance_ledger.list_categories(book=None, db=db, user=user) if c.template_key == "material")
    partner = business_partner_service.create(
        db, tenant_id=tenant.id, kind="organization",
        values={"name": "Druck AG", "street": "Weg", "building_number": "1", "postal_code": "8000", "town": "Zürich",
                "country": "CH", "iban": "CH9300762011623852957"},
        roles={"supplier"}, actor=None,
    )
    data = ssvc.DraftInput(
        partner_public_id=partner.public_id, supplier_reference="K-1", invoice_date=TODAY, due_date=TODAY + timedelta(days=30),
        iban="CH9300762011623852957", reference_type="NON", reference=None, message=None,
        lines=[{"description": "Flyer", "amount_rappen": 2_345, "expense_account_id": expense.id, "vat_code": None}],
    )
    inv = ssvc.create_draft(db, tenant_id=tenant.id, book_id=book.id, actor_user_id=user.user_id, data=data)
    ssvc.capture(db, inv, actor_user_id=user.user_id)
    ssvc.add_payment(db, inv, actor_user_id=user.user_id, amount_rappen=2_345, paid_on=TODAY, finance_account=db.get(FinanceAccount, bank.id))
    total = db.scalar(select(func.sum(FinanceTransaction.amount)).where(FinanceTransaction.account_id == bank.id))
    assert int(total * 100) == -2_345 and inv.status == "paid"
