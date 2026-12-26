"""Methode umstellen Kassenbuch -> doppelt mit Vorschau der Eröffnungsbuchungen (1.19 Finanz-Reste C3).

Qualitätsregel Finanzen: die Vorschau schreibt nichts (Zählung vorher = nachher, Methode unverändert) und zeigt genau
die Buchungen, die die Umstellung danach schreibt (Datum, Text, Konten, Soll/Haben). Von Hand nachgerechnet: offene
Rechnung 100.00 -> Debitoren 100.00 an Ertrag; Rechnung 80.00 mit Kassenbuch-Zahlung 30.00 -> nur der offene Teil 50.00
auf Debitoren. Hypothesis: beliebige Rechnungs-/Zahlbeträge, Summe Debitoren der Eröffnung = Summe offen.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from fastapi import HTTPException
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text

from app.api.routes import finance_book as routes
from app.core.swiss_date import swiss_today
from app.models.entities import FinanceBook, Invoice, LedgerAccount, LedgerEntry, LedgerLine
from app.schemas.finance_book import BookMethodSwitch
from app.services import finance_book_service, finance_method_service, invoice_ledger, ledger_service
from tests.bank_setup import make_open_invoice, setup_book
from tests.factories import make_current_user, make_finance_account

pytestmark = pytest.mark.serial

TODAY = swiss_today()


def _flush(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _cash_book(db, name: str):
    """Organisation mit doppischem Standard-Buch (Buchhaltung an) und zweitem Buch «Lager» als Kassenbuch."""
    tenant, _bank, _default, admin = setup_book(db, name)
    book = finance_book_service.create_book(db, tenant.id, name="Lager", method="cashbook", chart=None, currency="CHF",
                                            actor_user_id=admin.user_id)
    ledger_service.ensure_chart(db, book.id)
    book.qr_iban = "CH4431999123000889012"
    cash = make_finance_account(db, tenant.id, "Lagerkasse", book_id=book.id)
    ledger_service.money_account_id(db, cash.id, book.id)
    db.flush()
    return tenant, admin, book, cash


def _entry_count(db, book_id: int) -> int:
    return int(db.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.book_id == book_id)) or 0)


def _receivables_balance(db, book_id: int) -> int:
    rid = invoice_ledger.receivables_id(db, book_id)
    return int(db.scalar(select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0))
                         .where(LedgerLine.ledger_account_id == rid)) or 0)


def _shape(entries) -> list[tuple]:
    return [(e.entry_date, e.description, e.kind, e.document_number,
             tuple((ln.account_number, ln.debit_rappen, ln.credit_rappen) for ln in e.lines)) for e in entries]


def _entries_of(db, book: FinanceBook) -> list[finance_method_service.PreviewEntry]:
    from app.models.supplier_invoice_entities import SupplierInvoice

    ids = list(db.scalars(select(Invoice.id).where(Invoice.book_id == book.id)))
    supplier_ids = list(db.scalars(select(SupplierInvoice.id).where(SupplierInvoice.book_id == book.id)))
    return finance_method_service._entries(db, book, ids, supplier_ids)


def _state(db, book_id: int) -> tuple:
    """Alles, was eine verworfene Vorschau unverändert lassen muss."""
    from app.models.entities import FiscalYear

    return (
        _entry_count(db, book_id),
        int(db.scalar(select(func.count()).select_from(LedgerAccount).where(LedgerAccount.book_id == book_id)) or 0),
        int(db.scalar(select(func.count()).select_from(FiscalYear).where(FiscalYear.book_id == book_id)) or 0),
        tuple(db.execute(select(Invoice.id, Invoice.ledger_entry_id, Invoice.opening_entry_id)
                         .where(Invoice.book_id == book_id).order_by(Invoice.id)).all()),
    )


def test_preview_writes_nothing_and_matches_switch_by_hand(db):
    tenant, admin, book, cash = _cash_book(db, "C3 Hand")
    open_full = make_open_invoice(db, book, admin, amount_rappen=10_000, name="Anna")
    partial = make_open_invoice(db, book, admin, amount_rappen=8_000, name="Beat")
    from app.services import invoice_service

    invoice_service.add_payment(db, partial, actor_user_id=admin.user_id, amount_rappen=3_000, paid_on=TODAY,
                                finance_account_public_id=cash.public_id)
    _flush(db)
    before = _state(db, book.id)

    preview = finance_method_service.preview(db, book, chart="jugendverein", actor_user_id=admin.user_id)
    db.refresh(book)
    assert book.method == "cashbook" and book.chart is None
    assert _state(db, book.id) == before  # Vorschau speichert nichts (Buchungen, Konten, Jahre, Verweise)
    assert (preview.receivables, preview.receivables_rappen) == (2, 10_000 + 5_000)
    assert len(preview.entries) == 2
    by_number = {e.document_number: e for e in preview.entries}
    full_entry = by_number[open_full.number]
    assert sum(ln.debit_rappen for ln in full_entry.lines) == 10_000 == sum(ln.credit_rappen for ln in full_entry.lines)
    assert full_entry.entry_date == open_full.issue_date  # Rechnungsdatum, Jahr offen
    assert by_number[partial.number].entry_date == partial.issue_date
    partial_entry = by_number[partial.number]
    # Konto der Debitoren: die Soll-Seite der Ausstellungsbuchung (das Konto entsteht erst mit der Umstellung)
    receivables_number = next(ln.account_number for ln in full_entry.lines if ln.debit_rappen > 0)
    # Debitoren-Seite der Eröffnung = nur der offene Teil 50.00
    assert sum(ln.debit_rappen - ln.credit_rappen for ln in partial_entry.lines if ln.account_number == receivables_number) == 5_000

    result = finance_method_service.switch(db, book, chart="jugendverein", actor_user_id=admin.user_id)
    _flush(db)
    db.refresh(book)
    assert book.method == "double" and book.chart == "jugendverein"
    assert result.opened["receivables"] == 2 and result.opened["receivables_rappen"] == 15_000
    assert _receivables_balance(db, book.id) == 15_000
    assert _shape(_entries_of(db, book)) == _shape(preview.entries)  # Vorschau = tatsächliche Buchungen
    assert ledger_service.verify(db, tenant.id).ok


def test_switch_refusals(db):
    tenant, admin, book, _cash = _cash_book(db, "C3 Refuse")
    finance_method_service.switch(db, book, chart="verein", actor_user_id=admin.user_id)
    with pytest.raises(finance_method_service.MethodSwitchError) as exc:
        finance_method_service.preview(db, book, chart="verein", actor_user_id=admin.user_id)
    assert exc.value.code == "already_double"

    other = finance_book_service.create_book(db, tenant.id, name="Alt", method="cashbook", chart=None, currency="CHF",
                                             actor_user_id=admin.user_id)
    finance_book_service.set_archived(db, tenant.id, other, archived=True, actor_user_id=admin.user_id)
    with pytest.raises(finance_method_service.MethodSwitchError) as exc:
        finance_method_service.switch(db, other, chart="verein", actor_user_id=admin.user_id)
    assert exc.value.code == "book_archived"

    third = finance_book_service.create_book(db, tenant.id, name="Dritt", method="cashbook", chart=None, currency="CHF",
                                             actor_user_id=admin.user_id)
    db.execute(text("UPDATE tenant_finance_settings SET accounting_enabled = false WHERE tenant_id = :t"), {"t": tenant.id})
    with pytest.raises(finance_method_service.MethodSwitchError) as exc:
        finance_method_service.switch(db, third, chart="verein", actor_user_id=admin.user_id)
    assert exc.value.code == "accounting_disabled"
    db.execute(text("UPDATE tenant_finance_settings SET accounting_enabled = true WHERE tenant_id = :t"), {"t": tenant.id})
    with pytest.raises(finance_method_service.MethodSwitchError) as exc:
        finance_method_service.switch(db, third, chart=None, actor_user_id=admin.user_id)
    assert exc.value.code == "chart_required"


def test_routes_require_settings_and_finance_manage_and_tenant_scope(db):
    tenant, admin, book, _cash = _cash_book(db, "C3 Route")
    data = routes.preview_method_switch(book.public_id, BookMethodSwitch(chart="verein"), db=db, user=admin)
    assert data.book_id == book.public_id and data.receivables == 0
    reader = make_current_user(tenant.id, role="kassier", permissions=frozenset({"finances.read", "finances.manage"}),
                               features=frozenset({"finance", "accounting", "invoicing"}))
    with pytest.raises(HTTPException) as exc:
        routes.switch_method(book.public_id, BookMethodSwitch(chart="verein"), db=db, user=reader)
    assert exc.value.status_code == 403
    other_tenant, other_admin, _other_book, _c = _cash_book(db, "C3 Fremd")
    with pytest.raises(HTTPException) as exc:
        routes.switch_method(book.public_id, BookMethodSwitch(chart="verein"), db=db, user=other_admin)
    assert exc.value.status_code == 404  # fremdes Buch = unbekannt
    read = routes.switch_method(book.public_id, BookMethodSwitch(chart="verein"), db=db, user=admin)
    assert read.method == "double"


@settings(max_examples=15, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(items=st.lists(st.tuples(st.integers(1, 2_000_000).map(lambda v: v * 5), st.integers(0, 100)), min_size=1, max_size=4))
def test_property_preview_equals_switch_and_opens_open_part(db, items):
    """Beliebige Rechnungen mit Teilzahlungen (0-100 % in Kassenbuch-Zeit): Vorschau = Umstellung, Debitoren nach der
    Umstellung = Summe der offenen Beträge (ganz bezahlte Rechnungen bleiben unberührt)."""
    from app.services import invoice_service

    tenant, admin, book, cash = _cash_book(db, f"C3 Prop {uuid.uuid4().hex[:8]}")
    expected_open = 0
    for index, (total, percent) in enumerate(items):
        invoice = make_open_invoice(db, book, admin, amount_rappen=total, name=f"P{index}")
        paid = (invoice.total_rappen * percent) // 100
        if paid:
            invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=paid, paid_on=TODAY,
                                        finance_account_public_id=cash.public_id)
        expected_open += invoice.total_rappen - paid
    _flush(db)
    preview = finance_method_service.preview(db, book, chart="jugendverein", actor_user_id=admin.user_id)
    assert preview.receivables_rappen == expected_open
    finance_method_service.switch(db, book, chart="jugendverein", actor_user_id=admin.user_id)
    _flush(db)
    assert _receivables_balance(db, book.id) == expected_open
    assert _shape(_entries_of(db, book)) == _shape(preview.entries)
    assert ledger_service.verify(db, tenant.id).ok


def test_preview_uses_switch_date_when_invoice_year_closed(db):
    """Rechnungsdatum im abgeschlossenen Vorjahr: Eröffnung am ersten offenen Tag (Regel aus 1.19 #697), Vorschau zeigt
    dasselbe Datum wie die Umstellung."""
    from app.models.entities import FiscalYear
    from app.services import fiscal_year_service, invoice_service

    tenant, admin, book, _cash = _cash_book(db, "C3 Jahr")
    last_year = date(TODAY.year - 1, 6, 1)
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=last_year)
    invoice = invoice_service.create_draft(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Alt", "postal_code": "9400", "town": "Rorschach", "country": "CH"}, currency="CHF",
        message=None, event_public_id=None,
        line_inputs=[{"description": "Beitrag", "quantity": 1, "unit_rappen": 4_000,
                      "income_account_id": db.scalar(select(LedgerAccount.public_id).where(
                          LedgerAccount.book_id == book.id, LedgerAccount.template_key == "member_fees"))}],
    )
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id, issue_date=last_year)
    fy = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= last_year,
                                            FiscalYear.end_date >= last_year))
    fiscal_year_service.close_year(db, tenant.id, book.id, fy.public_id, actor_user_id=admin.user_id, today=TODAY)
    _flush(db)
    preview = finance_method_service.preview(db, book, chart="jugendverein", actor_user_id=admin.user_id)
    assert len(preview.entries) == 1
    assert preview.entries[0].entry_date == fiscal_year_service.booking_date_after_lock(db, tenant.id, book.id, TODAY)
    finance_method_service.switch(db, book, chart="jugendverein", actor_user_id=admin.user_id)
    _flush(db)
    assert _shape(_entries_of(db, book)) == _shape(preview.entries)


def test_supplier_invoices_and_special_states_preview_equals_switch(db):
    """Kreditoren: offen 80.00 -> 80.00, 100.00 mit Zahlung 25.00 -> 75.00; Kundenrechnungen: ganz bezahlt, gutgeschrieben,
    storniert, Entwurf -> keine Eröffnung bzw. nur der offene Teil. Vorschau = Umstellung, Saldo Kreditoren von Hand."""
    from app.models.entities import FinanceAccount
    from app.services import invoice_service
    from app.services import supplier_invoice_service as ssvc
    from tests.test_finance_open_items import _supplier_invoice

    tenant, admin, book, cash = _cash_book(db, "C3 Kreditoren")
    open_sup = _supplier_invoice(db, book, admin, tenant, [("material", 8_000)])
    part_sup = _supplier_invoice(db, book, admin, tenant, [("material", 10_000)])
    ssvc.add_payment(db, part_sup, actor_user_id=admin.user_id, amount_rappen=2_500, paid_on=TODAY,
                     finance_account=db.get(FinanceAccount, cash.id))
    paid = make_open_invoice(db, book, admin, amount_rappen=3_000, name="Bezahlt")
    invoice_service.add_payment(db, paid, actor_user_id=admin.user_id, amount_rappen=3_000, paid_on=TODAY,
                                finance_account_public_id=cash.public_id)
    cancelled = make_open_invoice(db, book, admin, amount_rappen=2_000, name="Storno")
    invoice_service.cancel_invoice(db, cancelled, actor_user_id=admin.user_id, reason="falsch")
    _flush(db)
    preview = finance_method_service.preview(db, book, chart="jugendverein", actor_user_id=admin.user_id)
    assert (preview.payables, preview.payables_rappen) == (2, 8_000 + 7_500)
    assert preview.receivables == 0
    assert {e.document_number for e in preview.entries} == {open_sup.number, part_sup.number}
    assert all(e.kind == "payable" for e in preview.entries)
    finance_method_service.switch(db, book, chart="jugendverein", actor_user_id=admin.user_id)
    _flush(db)
    pid = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "payables"))
    payables = int(db.scalar(select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0))
                             .where(LedgerLine.ledger_account_id == pid)) or 0)
    assert payables == -(8_000 + 7_500)
    assert _shape(_entries_of(db, book)) == _shape(preview.entries)
    assert ledger_service.verify(db, tenant.id).ok


def test_default_book_preview_equals_switch_and_turns_accounting_on(db):
    """Standard-Buch als Kassenbuch, Buchhaltung aus: Vorschau und Umstellung lösen den Kontenrahmen gleich auf."""
    from tests.bank_setup import setup_book as _setup

    tenant, bank, book, admin = _setup(db, "C3 Standard", method="cashbook")
    invoice = make_open_invoice(db, book, admin, amount_rappen=4_500, name="Erika")
    _flush(db)
    preview = finance_method_service.preview(db, book, chart="verein", actor_user_id=admin.user_id)
    assert preview.receivables_rappen == 4_500
    finance_method_service.switch(db, book, chart="verein", actor_user_id=admin.user_id)
    _flush(db)
    from app.core import accounting_switch

    assert accounting_switch.switch_on(db, tenant.id)
    assert _shape(_entries_of(db, book)) == _shape(preview.entries)
    assert invoice.number in {e.document_number for e in preview.entries}
