"""Sammeldruck F5 (Qualitätsregel Finanzen): ein PDF je Lauf, Seitenzahl = Summe der einzelnen
Rechnungsseiten (Zahlteil nie über einen Seitenumbruch getrennt, weil je Rechnung ganze Seiten
übernommen werden), «nur ohne E-Mail»-Filter, 500er-Grenze, MFA-Pflicht und QR-Rücklese-Stichprobe.

Die QR-Rücklesung braucht die optionalen Pakete zxingcpp/pypdfium2; wie ``test_invoice_pdf`` als
``skipif`` je Test (NICHT module-level ``importorskip`` - das zählt sonst in jedem Shard/Sammeljob
falsch).
"""

from __future__ import annotations

import importlib.util
import io
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.swiss_date import swiss_today
from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_invoices as inv_routes
from app.documents import invoice_pdf
from app.models.entities import (
    DuesRunItem,
    FiscalYear,
    Invoice,
    LedgerAccount,
    PersonContact,
    TenantOrganizationDetails,
)
from app.schemas import finance_invoice as inv_sch
from app.schemas.accounting import AccountingSettingsWrite
from app.services import dues_service, finance_book_service, ledger_service
from tests.factories import (
    GRANDFATHERED_FEATURES,
    assign_roles,
    make_app_user,
    make_current_user,
    make_finance_account,
    make_tenant,
    system_role,
)

pytestmark = pytest.mark.serial

_QR_READBACK = importlib.util.find_spec("zxingcpp") is not None and importlib.util.find_spec("pypdfium2") is not None
FEATURES = frozenset({"finance", "accounting", "invoicing"} | set(GRANDFATHERED_FEATURES))
QR_IBAN = "CH4431999123000889012"


def _setup(db, name: str):
    tenant = make_tenant(db, name, features=(*GRANDFATHERED_FEATURES, "finance", "accounting", "invoicing"))
    admin_user = make_app_user(db, email=f"admin-{name}@example.com", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=admin_user.id, features=FEATURES)
    bank = make_finance_account(db, tenant.id, "Bank")
    book = finance_book_service.ensure_default(db, tenant.id)
    ledger_service.ensure_chart(db, book.id)
    ledger_service.money_account_id(db, bank.id, book.id)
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
        tenant_id=tenant.id, street="Rue du Lac", house_number="1268", postal_code="2501",
        city="Biel", country="CH", iban=QR_IBAN, bank_name="Testbank",
    ))
    db.flush()
    return tenant, book, admin


def _issue_run(db, tenant, book, admin, members):
    income = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "member_fees"))
    role = system_role(db, tenant.id, "president")
    for m in members:
        assign_roles(db, m, "president")
    dt = dues_service.create_type(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, name="Jahresbeitrag",
        amount_rappen=5000, income_account_public_id=income.public_id, assign_list_public_id=None,
        assign_role_public_id=role.public_id, priority=0,
    )
    year = swiss_today().year
    fy = FiscalYear(tenant_id=tenant.id, book_id=book.id, start_date=date(year, 1, 1), end_date=date(year, 12, 31),
                    label=str(year), status="open")
    db.add(fy)
    db.flush()
    run = dues_service.create_run(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title="Jahresbeitrag",
        fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=False,
        issue_date=None, due_date=None,
    )
    dues_service.request_issue(db, run, actor_user_id=admin.user_id, preview_hash=run.preview_hash)
    db.commit()
    dues_service.run_issue_job(db)
    return run


def _member(db, tenant_id, name, *, email):
    user = make_app_user(db, email=(email or f"noemail-{name}@invalid.example"), tenant_id=tenant_id,
                         first_name=name, last_name="X", role_code="reader")
    if not email:
        user.login_enabled = False
        user.email = None
    db.add(PersonContact(tenant_id=tenant_id, user_id=user.id, street="Weg 1", zip="9000", town="St. Gallen"))
    db.flush()
    return user


def _page_count(pdf_bytes: bytes) -> int:
    from pypdf import PdfReader
    return len(PdfReader(io.BytesIO(pdf_bytes)).pages)


def test_print_run_pagecount_equals_sum_of_invoice_pages(db):
    tenant, book, admin = _setup(db, "print-pages")
    members = [_member(db, tenant.id, n, email=f"{n}@example.com") for n in ("A", "B", "C")]
    run = _issue_run(db, tenant, book, admin, members)
    invoices = list(db.scalars(select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.status != "draft").order_by(Invoice.id)))
    assert len(invoices) == 3
    expected_pages = sum(_page_count(invoice_pdf.render_invoice_pdf(db, inv)[0]) for inv in invoices)

    resp = inv_routes.print_invoices(
        inv_sch.PrintRequest(run_id=run.public_id, only_without_email=False),
        book=book.public_id, db=db, user=admin,
    )
    assert resp.media_type == "application/pdf"
    assert _page_count(resp.body) == expected_pages
    # jede Rechnung ist als gedruckt vermerkt (delivery=print)
    from app.models.entities import InvoiceDelivery
    printed = list(db.scalars(select(InvoiceDelivery).where(InvoiceDelivery.channel == "print", InvoiceDelivery.tenant_id == tenant.id)))
    assert len(printed) == 3


def test_print_only_without_email(db):
    tenant, book, admin = _setup(db, "print-noemail")
    members = [
        _member(db, tenant.id, "A", email="a@example.com"),
        _member(db, tenant.id, "B", email=None),
        _member(db, tenant.id, "C", email=None),
    ]
    run = _issue_run(db, tenant, book, admin, members)
    resp = inv_routes.print_invoices(
        inv_sch.PrintRequest(run_id=run.public_id, only_without_email=True),
        book=book.public_id, db=db, user=admin,
    )
    # genau die zwei Mitglieder ohne E-Mail (je 1 Seite -> 2 Seiten im Minimum)
    # Seitenzahl = Summe der Seiten der beiden Rechnungen ohne E-Mail
    invoices = list(db.scalars(select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.status != "draft")))
    no_email = [i for i in invoices if not (i.recipient_snapshot.get("email") or "")]
    assert len(no_email) == 2
    expected = sum(_page_count(invoice_pdf.render_invoice_pdf(db, i)[0]) for i in no_email)
    assert _page_count(resp.body) == expected


def test_print_requires_mfa(db):
    tenant, book, admin = _setup(db, "print-mfa")
    members = [_member(db, tenant.id, "A", email="a@example.com")]
    run = _issue_run(db, tenant, book, admin, members)
    no_mfa = make_current_user(
        tenant.id, permissions=frozenset({"finances.read", "finances.manage"}), max_classification=1, features=FEATURES,
        user_id=admin.user_id,
    )
    assert no_mfa.mfa_verified is False
    with pytest.raises(HTTPException) as exc:
        inv_routes.print_invoices(
            inv_sch.PrintRequest(run_id=run.public_id), book=book.public_id, db=db, user=no_mfa,
        )
    assert exc.value.status_code == 403


def test_print_request_rejects_more_than_500_ids():
    import uuid
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        inv_sch.PrintRequest(invoice_ids=[uuid.uuid4() for _ in range(501)])


@pytest.mark.skipif(not _QR_READBACK, reason="QR-Rücklesetest braucht zxingcpp und pypdfium2")
def test_print_qr_decode_sample(db):
    import pypdfium2 as pdfium
    import zxingcpp

    tenant, book, admin = _setup(db, "print-qr")
    members = [_member(db, tenant.id, "A", email="a@example.com")]
    run = _issue_run(db, tenant, book, admin, members)
    resp = inv_routes.print_invoices(
        inv_sch.PrintRequest(run_id=run.public_id), book=book.public_id, db=db, user=admin,
    )
    doc = pdfium.PdfDocument(resp.body)
    image = doc[0].render(scale=300 / 72).to_pil()
    texts = [r.text for r in zxingcpp.read_barcodes(image)]
    # ein gültiger Schweizer QR-Zahlteil beginnt mit dem SPC-Kennzeichen
    assert any(t.startswith("SPC") for t in texts), texts
