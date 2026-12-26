"""Rechnungen F4: Buchungslogik mit unabhängiger Nachrechnung, Mandantentrennung, Unveränderlichkeit.

Qualitätsregel Finanzen 2/3: Invarianten (Soll=Haben, Debitoren-Saldo = offener Betrag,
Kassenbuch-Saldo = Hauptbuch-Saldo je Geldkonto) als unabhängige Nachrechnung direkt auf den
Rohbuchungen - mit konkreten Rappen-Werten.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.swiss_date import swiss_today
from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_invoices as routes
from app.models.entities import (
    FinanceAccount,
    Invoice,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
    FinanceTransaction,
    TenantOrganizationDetails,
)
from app.schemas import finance_invoice as sch
from app.schemas.accounting import AccountingSettingsWrite
from app.services import finance_book_service, invoice_service, ledger_service
from tests.factories import GRANDFATHERED_FEATURES, make_app_user, make_current_user, make_finance_account, make_tenant

pytestmark = pytest.mark.serial

FEATURES = frozenset({"finance", "accounting", "invoicing"} | set(GRANDFATHERED_FEATURES))
QR_IBAN = "CH4431999123000889012"
TODAY = swiss_today()


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


@contextmanager
def _rejected(db):
    db.execute(text("SAVEPOINT rejected"))
    with pytest.raises(DBAPIError):
        yield
    db.execute(text("ROLLBACK TO SAVEPOINT rejected"))


def _setup(db, name: str, *, method: str = "double"):
    tenant = make_tenant(db, name, features=(*GRANDFATHERED_FEATURES, "finance", "accounting", "invoicing"))
    admin_user = make_app_user(db, email=f"admin-{name}@example.com", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=admin_user.id, features=FEATURES)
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
        tenant_id=tenant.id, street="Rue du Lac", house_number="1268/2/22", postal_code="2501",
        city="Biel", country="CH", iban=QR_IBAN, bank_name="Testbank",
    ))
    db.flush()
    return tenant, bank, book, admin


def _income_pid(db, book_id: int, key: str = "member_fees"):
    return db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _bank_public(db, finance_account_id: int):
    return db.scalar(select(FinanceAccount.public_id).where(FinanceAccount.id == finance_account_id))


def _ledger_balance(db, book_id: int, template_key: str) -> int:
    account_id = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == template_key))
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0)).where(LedgerLine.ledger_account_id == account_id)
    ) or 0)


def _money_balance(db, finance_account_id: int) -> int:
    la = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == finance_account_id))
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0)).where(LedgerLine.ledger_account_id == la)
    ) or 0)


def _cashbook_balance(db, finance_account_id: int) -> int:
    return int(db.scalar(
        select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(FinanceTransaction.account_id == finance_account_id)
    ) or 0)


def _assert_balanced(db, book_id: int):
    rows = db.execute(
        select(LedgerLine.entry_id, func.sum(LedgerLine.debit_rappen), func.sum(LedgerLine.credit_rappen))
        .where(LedgerLine.book_id == book_id).group_by(LedgerLine.entry_id)
    ).all()
    for entry_id, debit, credit in rows:
        assert int(debit) == int(credit), f"Soll≠Haben in Eintrag {entry_id}: {debit} vs {credit}"


def _draft(db, book, admin, *, amount_rappen=194975, recipient=None):
    income = _income_pid(db, book.id)
    payload = sch.InvoiceCreate(
        third_party=None if recipient else sch.ThirdPartyRecipient(
            name="Pia Muster", street="Grosse Marktgasse", building_number="28",
            postal_code="9400", town="Rorschach", country="CH", email="pia@example.org",
        ),
        recipient_user_id=recipient,
        currency="CHF", message="Mitgliederbeitrag 2027",
        lines=[sch.InvoiceLineWrite(description="Mitgliederbeitrag", quantity=1, unit_rappen=amount_rappen, income_account_id=income)],
    )
    return routes.create_invoice(payload, book=None, db=db, user=admin)


def _invoice(db, read):
    return db.scalar(select(Invoice).where(Invoice.public_id == read.id))


# --- Buchhaltung an: Debitoren an Ertrag / Bank an Debitoren -----------------------------------

def test_double_booking_cycle_independent_recalc(db):
    tenant, bank, book, admin = _setup(db, "Pfadi A")
    invoice = _invoice(db, _draft(db, book, admin, amount_rappen=194975))

    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    _assert_balanced(db, book.id)
    assert invoice.status == "issued"
    assert invoice.number and invoice.number.endswith("-0001")
    assert invoice.reference_type == "QRR"
    assert _ledger_balance(db, book.id, "receivables") == 194975
    assert _ledger_balance(db, book.id, "member_fees") == -194975

    bank_public = _bank_public(db, bank.id)
    invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=5000, paid_on=TODAY, finance_account_public_id=bank_public)
    _immediate(db)
    _assert_balanced(db, book.id)
    assert invoice.status == "partially_paid"
    assert invoice.paid_rappen == 5000
    assert _ledger_balance(db, book.id, "receivables") == 189975
    assert _money_balance(db, bank.id) == 5000
    assert _cashbook_balance(db, bank.id) == _money_balance(db, bank.id)

    invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=189975, paid_on=TODAY, finance_account_public_id=bank_public)
    _immediate(db)
    _assert_balanced(db, book.id)
    assert invoice.status == "paid"
    assert invoice.paid_rappen == 194975
    assert _ledger_balance(db, book.id, "receivables") == 0
    assert _money_balance(db, bank.id) == 194975
    assert _cashbook_balance(db, bank.id) == 194975


def test_double_credit_spiegelbild(db):
    tenant, bank, book, admin = _setup(db, "Pfadi B")
    invoice = _invoice(db, _draft(db, book, admin, amount_rappen=10000))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    assert _ledger_balance(db, book.id, "receivables") == 10000
    invoice_service.credit_invoice(db, invoice, actor_user_id=admin.user_id, amount_rappen=4000, reason="Rabatt")
    _immediate(db)
    _assert_balanced(db, book.id)
    assert _ledger_balance(db, book.id, "receivables") == 6000
    assert invoice.paid_rappen == 4000
    assert invoice.status == "partially_paid"


def test_double_cancel_unpaid(db):
    tenant, bank, book, admin = _setup(db, "Pfadi C")
    invoice = _invoice(db, _draft(db, book, admin, amount_rappen=8000))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    invoice_service.cancel_invoice(db, invoice, actor_user_id=admin.user_id, reason="Fehler")
    _immediate(db)
    _assert_balanced(db, book.id)
    assert invoice.status == "cancelled"
    assert _ledger_balance(db, book.id, "receivables") == 0


# --- Buchhaltung aus (cashbook): Kassenprinzip -------------------------------------------------

def test_cashbook_payment_books_bank_an_ertrag(db):
    tenant, bank, book, admin = _setup(db, "Pfadi D", method="cashbook")
    invoice = _invoice(db, _draft(db, book, admin, amount_rappen=12000))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    assert db.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.book_id == book.id, LedgerEntry.source == "invoice")) == 0
    bank_public = _bank_public(db, bank.id)
    invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=12000, paid_on=TODAY, finance_account_public_id=bank_public)
    _immediate(db)
    assert invoice.status == "paid"
    assert _money_balance(db, bank.id) == 12000
    assert _ledger_balance(db, book.id, "member_fees") == -12000
    assert _cashbook_balance(db, bank.id) == 12000


# --- Unveränderlichkeit, Mandantentrennung -----------------------------------------------------

def test_immutable_after_issue(db):
    tenant, bank, book, admin = _setup(db, "Pfadi E")
    invoice = _invoice(db, _draft(db, book, admin, amount_rappen=5000))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    invoice_id = invoice.id
    with _rejected(db):
        db.execute(text("UPDATE invoice SET total_rappen = 1 WHERE id = :i"), {"i": invoice_id})
        _immediate(db)
    with _rejected(db):
        db.execute(text("UPDATE invoice_line SET amount_rappen = 1 WHERE invoice_id = :i"), {"i": invoice_id})
        _immediate(db)


def test_tenant_isolation_foreign_invoice_404(db):
    _, _, _, admin_a = _setup(db, "Pfadi F")
    tenant_b, bank_b, book_b, admin_b = _setup(db, "Pfadi G")
    read_b = _draft(db, book_b, admin_b, amount_rappen=3000)
    with pytest.raises(HTTPException) as exc:
        routes.get_invoice(read_b.id, db=db, user=admin_a)
    assert exc.value.status_code == 404


def test_settings_effective_iban_falls_back_to_organization(db):
    """Org-IBAN gesetzt, Buch leer: wirksame IBAN aus der Organisation, qr_iban bleibt leer, Ausstellen geht."""
    tenant, bank, book, admin = _setup(db, "Pfadi Org")
    book.qr_iban = None
    db.flush()
    settings = routes.get_invoice_settings(book=None, db=db, user=admin)
    assert settings.qr_iban is None
    assert settings.effective_iban == QR_IBAN
    assert settings.effective_iban_source == "organization"
    assert settings.effective_iban_type == "qr_iban"
    issued = routes.issue_invoice(_draft(db, book, admin, amount_rappen=5000).id, sch.IssueRequest(), db=db, user=admin)
    _immediate(db)
    assert issued.status == "issued"
    assert issued.account.replace(" ", "") == QR_IBAN


def test_settings_effective_iban_book_wins_none_and_invalid(db):
    tenant, bank, book, admin = _setup(db, "Pfadi Eff")
    assert routes.get_invoice_settings(book=None, db=db, user=admin).effective_iban_source == "book"
    # weder Buch noch Organisation
    book.qr_iban = None
    org = db.scalar(select(TenantOrganizationDetails).where(TenantOrganizationDetails.tenant_id == tenant.id))
    org.iban = ""
    db.flush()
    none = routes.get_invoice_settings(book=None, db=db, user=admin)
    assert (none.effective_iban, none.effective_iban_source, none.effective_iban_type) == (None, "none", "none")
    # ungültige Organisations-IBAN: klare Meldung statt «fehlt»
    org.iban = "CH0000000000000000000"
    db.flush()
    bad = routes.get_invoice_settings(book=None, db=db, user=admin)
    assert bad.effective_iban_type == "invalid"
    assert bad.effective_iban_source == "organization"
    assert bad.effective_iban_error


def test_issue_via_route_renders_pdf_and_settings_and_send(db):
    tenant, bank, book, admin = _setup(db, "Pfadi I")
    # Einstellungen je Buch
    routes.put_invoice_settings(sch.InvoiceSettingsWrite(qr_iban=QR_IBAN, invoice_prefix="JW-", payment_terms_days=20), book=None, db=db, user=admin)
    settings = routes.get_invoice_settings(book=None, db=db, user=admin)
    assert settings.qr_iban_type == "qr_iban"
    assert settings.payment_terms_days == 20

    read = _draft(db, book, admin, amount_rappen=5000)
    issued = routes.issue_invoice(read.id, sch.IssueRequest(), db=db, user=admin)
    _immediate(db)
    assert issued.status == "issued"
    assert issued.number.startswith("JW-")
    # PDF über die Route
    resp = routes.invoice_pdf_route(read.id, db=db, user=admin)
    assert resp.media_type == "application/pdf"
    assert resp.body[:4] == b"%PDF"
    # Versand einreihen
    sent = routes.send_invoice(read.id, sch.SendRequest(), db=db, user=admin)
    assert any(d.channel == "email" and d.status == "queued" and d.to_address == "pia@example.org" for d in sent.deliveries)


def test_member_invoice_pdf_requires_contact_details_right(db):
    # Rechnung an ein Mitglied: das PDF enthält dessen geschützte Adresse. Eine Kassier-Rolle ohne
    # participants.contact_details darf das PDF nicht ziehen (Security-Review F4, Blocker 1).
    tenant, bank, book, admin = _setup(db, "Pfadi J")
    member = make_app_user(db, email="member-j@example.com", tenant_id=tenant.id, role_code="reader")
    invoice = _invoice(db, _draft(db, book, admin, amount_rappen=5000, recipient=member.public_id))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    # Seit 2030 hat die Standardrolle Kassier das Recht; geprüft wird eine Kassier-Rolle ohne es
    from app.core.permissions import SYSTEM_ROLE_PERMISSIONS

    without = frozenset(key.value for key in SYSTEM_ROLE_PERMISSIONS["kassier"]) - {"participants.contact_details"}
    kassier = make_current_user(tenant.id, permissions=without, features=FEATURES, max_classification=2)
    assert not kassier.can("participants.contact_details")
    with pytest.raises(HTTPException) as exc:
        routes.invoice_pdf_route(invoice.public_id, db=db, user=kassier)
    assert exc.value.status_code == 403
    # Das Lesemodell redigiert die Adresse für dieselbe Rolle (nur Name, Flag «Adresse vorhanden»).
    detail = routes.get_invoice(invoice.public_id, db=db, user=kassier)
    assert detail.recipient_address_visible is False
    assert detail.recipient.street == ""
    assert detail.recipient_has_address is False  # Mitglied ohne erfasste Adresse


def test_issue_without_creditor_address_rejected(db):
    # Buch mit QR-IBAN, aber ohne Organisationsadresse -> QR nicht baubar -> 422 qr_invalid
    tenant = make_tenant(db, "Pfadi NoAddr", features=(*GRANDFATHERED_FEATURES, "finance", "accounting", "invoicing"))
    admin_user = make_app_user(db, email="admin-noaddr@example.com", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=admin_user.id, features=FEATURES)
    bank = make_finance_account(db, tenant.id, "Bank")
    book = finance_book_service.ensure_default(db, tenant.id)
    ledger_service.ensure_chart(db, book.id)
    book.qr_iban = QR_IBAN
    db.flush()
    read = _draft(db, book, admin, amount_rappen=5000)
    with pytest.raises(HTTPException) as exc:
        routes.issue_invoice(read.id, sch.IssueRequest(), db=db, user=admin)
    assert exc.value.status_code == 422
    assert exc.value.detail["code"] == "qr_invalid"


def test_my_invoices_foreign_pdf_404(db):
    tenant, bank, book, admin = _setup(db, "Pfadi H")
    member = make_app_user(db, email="member-h@example.com", tenant_id=tenant.id, role_code="reader")
    invoice = _invoice(db, _draft(db, book, admin, amount_rappen=3000))  # Dritt-Adresse, kein recipient_user_id
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    member_user = make_current_user(tenant.id, role="reader", features=FEATURES, user_id=member.id)
    with pytest.raises(HTTPException) as exc:
        routes.my_invoice_pdf(invoice.public_id, db=db, user=member_user)
    assert exc.value.status_code == 404
