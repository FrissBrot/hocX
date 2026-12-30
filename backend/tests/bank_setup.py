"""Gemeinsames Setup für die F6-Tests (Bankabgleich/Erinnerungen): Buch, Geldkonto, offene Rechnung."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from app.api.routes import finance_accounting as accounting_routes
from app.models.entities import Invoice, LedgerAccount, TenantOrganizationDetails
from app.schemas.accounting import AccountingSettingsWrite
from app.services import finance_book_service, invoice_service, ledger_service
from tests.factories import GRANDFATHERED_FEATURES, make_app_user, make_current_user, make_finance_account, make_tenant
from app.core.swiss_date import swiss_today

QR_IBAN = "CH4431999123000889012"
FEATURES = frozenset({"finance", "accounting", "invoicing"} | set(GRANDFATHERED_FEATURES))
PERMS = frozenset({"finances.read", "finances.manage", "settings.manage", "participants.contact_details"})


def setup_book(db, name: str, *, method: str = "double"):
    tenant = make_tenant(db, name, features=(*GRANDFATHERED_FEATURES, "finance", "accounting", "invoicing"))
    admin_user = make_app_user(db, email=f"admin-{name}@example.com", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=admin_user.id, features=FEATURES, permissions=PERMS)
    bank = make_finance_account(db, tenant.id, "Bank")
    book = finance_book_service.ensure_default(db, tenant.id)
    ledger_service.ensure_chart(db, book.id)
    ledger_service.money_account_id(db, bank.id, book.id)
    if method == "double":
        numbers = {
            item.account_id: item.suggested_number
            for item in accounting_routes.get_accounting_settings(chart="jugendverein", db=db, user=admin).money_accounts
        }
        accounting_routes.put_accounting_settings(
            AccountingSettingsWrite(enabled=True, chart="jugendverein", money_account_numbers=numbers), db=db, user=admin
        )
    book = finance_book_service.ensure_default(db, tenant.id)
    book.qr_iban = QR_IBAN
    db.add(TenantOrganizationDetails(
        tenant_id=tenant.id, street="Rue du Lac", house_number="1", postal_code="2501",
        city="Biel", country="CH", iban=QR_IBAN, bank_name="Testbank",
    ))
    db.flush()
    return tenant, bank, book, admin


def income_pid(db, book_id: int, key: str = "member_fees"):
    return db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def make_open_invoice(db, book, admin, *, amount_rappen: int = 4995, name: str = "Pia Muster", overdue_days: int = 0,
                      email: str | None = "pia@example.org") -> Invoice:
    """Stellt eine offene Rechnung aus. ``overdue_days`` > 0 legt das Fälligkeitsdatum in die
    Vergangenheit (für Erinnerungs-Tests): Ausstelldatum = heute - overdue - Zahlungsfrist."""
    invoice = invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id,
        recipient_user_public_id=None,
        third_party={"name": name, "postal_code": "9400", "town": "Rorschach", "country": "CH", "email": email},
        currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": "Mitgliederbeitrag", "quantity": 1, "unit_rappen": amount_rappen, "income_account_id": income_pid(db, book.id)}],
    )
    issue = swiss_today() - timedelta(days=overdue_days + int(book.payment_terms_days or 30))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id, issue_date=issue)
    db.flush()
    db.refresh(invoice)
    return invoice
