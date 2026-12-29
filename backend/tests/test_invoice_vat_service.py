"""MWST-Ausweis auf Kundenrechnungen (1.19 MW): Buchungen mit unabhängiger Nachrechnung, Einfrieren, Mandantentrennung.

Qualitätsregel Finanzen 2/3/4: Invarianten (Soll = Haben, Debitoren = offener Betrag, Steuerkonto = Steuer,
Kassenbuch-Saldo = Hauptbuch-Saldo, Projekt-Ist = Netto) direkt auf den Rohbuchungen nachgerechnet; Datenbank-
Trigger (HX003/HX006) lehnen widersprüchliche MWST-Angaben ab; Eigenschaftstest über zufällige Rechnungen mit
gemischten Sätzen, Teilzahlungen, Gutschriften und Storno in beiden Buchführungsarten.
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from fractions import Fraction

import pytest
from fastapi import HTTPException
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.swiss_date import swiss_today
from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_invoices as routes
from app.models.entities import (
    FinanceAccount,
    FinanceBook,
    FinanceTransaction,
    FinanceVatRate,
    Invoice,
    LedgerAccount,
    LedgerLine,
    TenantOrganizationDetails,
)
from app.schemas import finance_invoice as sch
from app.schemas.accounting import AccountingSettingsWrite
from app.services import finance_book_service, invoice_math, invoice_service, invoice_vat_service, ledger_service
from tests.factories import GRANDFATHERED_FEATURES, make_app_user, make_current_user, make_finance_account, make_tenant

pytestmark = pytest.mark.serial

FEATURES = frozenset({"finance", "accounting", "invoicing"} | set(GRANDFATHERED_FEATURES))
QR_IBAN = "CH4431999123000889012"
VAT_NUMBER = "CHE-123.456.788 MWST"
TODAY = swiss_today()
CH_RATES = [
    sch.VatRateWrite(code="normal", label="Normalsatz", rate_bp=810, valid_from=date(2024, 1, 1)),
    sch.VatRateWrite(code="reduced", label="Reduzierter Satz", rate_bp=260, valid_from=date(2024, 1, 1)),
    sch.VatRateWrite(code="accommodation", label="Beherbergung", rate_bp=380, valid_from=date(2024, 1, 1)),
]


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


@contextmanager
def _rejected(db, marker: str | None = None):
    db.execute(text("SAVEPOINT rejected"))
    with pytest.raises(DBAPIError) as exc:
        yield
    db.execute(text("ROLLBACK TO SAVEPOINT rejected"))
    if marker:
        assert marker in str(exc.value)


def _setup(db, name: str, *, method: str = "double", vat: bool = True, rounding: int = 1, rates=None):
    tenant = make_tenant(db, name, features=(*GRANDFATHERED_FEATURES, "finance", "accounting", "invoicing"))
    admin_user = make_app_user(db, email=f"admin-{name.replace(' ', '').lower()}@example.com", tenant_id=tenant.id, role_code="admin")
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
    if vat:
        routes.put_invoice_settings(
            sch.InvoiceSettingsWrite(qr_iban=QR_IBAN, vat=sch.VatSettingsWrite(
                enabled=True, vat_number=VAT_NUMBER, rounding_rappen=rounding, rates=rates if rates is not None else CH_RATES,
            )), book=None, db=db, user=admin,
        )
    return tenant, bank, book, admin


def _account(db, book_id: int, key: str) -> LedgerAccount:
    return db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _balance(db, account_id: int) -> int:
    """Soll − Haben eines Kontos direkt aus den Hauptbuch-Zeilen."""
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0)).where(LedgerLine.ledger_account_id == account_id)
    ) or 0)


def _money_balance(db, finance_account_id: int) -> int:
    la = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == finance_account_id))
    return _balance(db, la)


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
        assert int(debit) == int(credit), f"Soll≠Haben in Eintrag {entry_id}"


def _line(db, book, unit_rappen: int, vat_code: str | None, *, key: str = "member_fees", quantity: float = 1, description="Position"):
    return sch.InvoiceLineWrite(
        description=description, quantity=quantity, unit_rappen=unit_rappen,
        income_account_id=_account(db, book.id, key).public_id, vat_code=vat_code,
    )


def _draft(db, admin, lines, *, project_id=None, draft_issue_date=None):
    payload = sch.InvoiceCreate(
        third_party=sch.ThirdPartyRecipient(
            name="Pia Muster", street="Grosse Marktgasse", building_number="28", postal_code="9400", town="Rorschach",
            country="CH", email="pia@example.org",
        ),
        currency="CHF", message="Leistungen", lines=lines, draft_issue_date=draft_issue_date,
    )
    read = routes.create_invoice(payload, book=None, db=db, user=admin)
    invoice = db.scalar(select(Invoice).where(Invoice.public_id == read.id))
    if project_id is not None:
        invoice.project_id = project_id
        db.flush()
    return invoice


def _save_vat(db, book, admin, **kwargs):
    """Dienst direkt (die Route macht bei Fehlern db.rollback(), das beendet die Test-Transaktion)."""
    params = {"enabled": True, "vat_number": VAT_NUMBER, "vat_account_public_id": None, "rounding_rappen": 1,
              "rates": [r.model_dump() for r in CH_RATES], "actor_user_id": admin.user_id}
    params.update(kwargs)
    nested = db.begin_nested()
    try:
        result = invoice_vat_service.save_settings(db, db.get(FinanceBook, book.id), **params)
    except Exception:
        nested.rollback()
        raise
    nested.commit()
    return result


def _draft_error(db, admin, book, lines, *, draft_issue_date=None) -> str:
    """Entwurf über den Dienst anlegen und den Fehlercode zurückgeben (Savepoint, kein Rollback der Testdaten)."""
    nested = db.begin_nested()
    try:
        invoice_service.create_draft(
            db, tenant_id=admin.current_tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
            third_party={"name": "X", "postal_code": "9400", "town": "Rorschach"}, currency="CHF", message=None,
            event_public_id=None, draft_issue_date=draft_issue_date,
            line_inputs=[{"description": l.description, "quantity": l.quantity, "unit_rappen": l.unit_rappen,
                          "income_account_id": l.income_account_id, "event_id": None, "vat_code": l.vat_code} for l in lines],
        )
    except invoice_service.InvoiceError as exc:
        nested.rollback()
        return exc.code
    nested.rollback()
    raise AssertionError("kein Fehler")


def _ref_issue(lines: list[tuple[int, int | None]], step: int) -> tuple[int, int]:
    """Unabhängige Nachrechnung (Fraction): Netto und Steuer je Satz auf das Netto-Total."""
    net = sum(n for n, _ in lines)
    vat = 0
    for rate in {r for _, r in lines if r is not None}:
        exact = Fraction(sum(n for n, r in lines if r == rate) * rate, 10_000) / step
        vat += int(exact + Fraction(1, 2)) * step  # alle Werte >= 0: Hälfte aufwärts
    return net, vat


# --- Einstellungen -----------------------------------------------------------------------------

def test_settings_validate_and_create_vat_account(db):
    tenant, bank, book, admin = _setup(db, "MW Settings", vat=False)
    for bad in ("CHE-123.456.789 MWST", "123.456.788", "CHE-12.345.678 MWST"):
        with pytest.raises(invoice_vat_service.VatError) as exc:
            _save_vat(db, book, admin, vat_number=bad)
        assert exc.value.code == "vat_number_invalid"
    with pytest.raises(invoice_vat_service.VatError) as exc:
        _save_vat(db, book, admin, rates=[])
    assert exc.value.code == "vat_rates_required"
    with pytest.raises(invoice_vat_service.VatError) as exc:
        _save_vat(db, book, admin, vat_number=None)
    assert exc.value.code == "vat_number_required"
    assert db.get(FinanceBook, book.id).vat_enabled is False
    read = routes.put_invoice_settings(sch.InvoiceSettingsWrite(qr_iban=QR_IBAN, vat=sch.VatSettingsWrite(
        enabled=True, vat_number="che 123 456 788 tva", rates=CH_RATES)), book=None, db=db, user=admin)
    assert read.vat.enabled and read.vat.vat_number == VAT_NUMBER and read.vat.rounding_rappen == 1
    account = db.get(LedgerAccount, db.get(FinanceBook, book.id).vat_account_id)
    assert account.kind == "liability" and account.template_key == "vat_payable" and account.book_id == book.id
    assert {r.code for r in read.vat.current_rates} == {"normal", "reduced", "accommodation"}
    assert [s.rate_bp for s in read.vat.suggestions] == [810, 260, 380]
    # Ohne vat-Block bleibt alles, wie es ist (ältere Clients)
    again = routes.put_invoice_settings(sch.InvoiceSettingsWrite(qr_iban=QR_IBAN), book=None, db=db, user=admin)
    assert again.vat.enabled and len(again.vat.rates) == 3


def test_settings_reject_foreign_and_wrong_kind_vat_account(db):
    _, _, book_a, admin_a = _setup(db, "MW Konto A", vat=False)
    _, _, book_b, _ = _setup(db, "MW Konto B")
    foreign = db.get(LedgerAccount, db.get(FinanceBook, book_b.id).vat_account_id)
    income = _account(db, book_a.id, "member_fees")
    for account in (foreign, income):
        with pytest.raises(invoice_vat_service.VatError) as exc:
            _save_vat(db, book_a, admin_a, vat_account_public_id=account.public_id)
        assert exc.value.code == "vat_account_invalid"
    # DB-Trigger als zweite Linie: fremdes Konto direkt gesetzt -> HX003
    with _rejected(db, "finance_book_vat_account_invalid"):
        db.execute(text("UPDATE finance_book SET vat_account_id = :a WHERE id = :b"), {"a": foreign.id, "b": book_a.id})


def test_vat_account_cannot_be_deleted_or_archived(db):
    from app.services import accounting_service
    from app.services.ledger_service import LedgerError

    _, _, book, _ = _setup(db, "MW Kontoschutz")
    account = db.get(LedgerAccount, db.get(FinanceBook, book.id).vat_account_id)
    with pytest.raises(LedgerError) as exc:
        accounting_service.delete_account(db, account)
    assert exc.value.code == "vat_account_in_use"
    with pytest.raises(LedgerError) as exc:
        accounting_service.update_account(db, account, fields={"is_archived"}, name=None, number=None, parent_id=None,
                                          description=None, is_archived=True)
    assert exc.value.code == "vat_account_in_use"


# --- Doppelte Buchhaltung ----------------------------------------------------------------------

def test_double_issue_payment_credit_mixed_rates_independent_recalc(db):
    tenant, bank, book, admin = _setup(db, "MW Doppelt")
    lines = [
        _line(db, book, 12_000, "normal", key="member_fees"),
        _line(db, book, 4_990, "reduced", key="camp_income"),
        _line(db, book, 24_500, "accommodation", key="camp_income"),
        _line(db, book, 5_000, None, key="donations"),
    ]
    invoice = _draft(db, admin, lines)
    # Entwurf zeigt schon die Aufstellung (Vorschau)
    # Zahlbetrag 485.23 -> 485.25 (Rundung auf 5 Rappen, 1.19 MW2)
    assert invoice.net_rappen == 46_490 and invoice.vat_rappen == 972 + 931 + 130 and invoice.total_rappen == 48_525
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    _assert_balanced(db, book.id)
    pairs = [(12_000, 810), (4_990, 260), (24_500, 380), (5_000, None)]
    net, vat = _ref_issue(pairs, 1)
    assert (invoice.net_rappen, invoice.vat_rappen, invoice.total_rappen) == (net, vat, net + vat + 2) == (46_490, 2_033, 48_525)
    assert invoice.vat_number == VAT_NUMBER and invoice.vat_rounding_rappen == 1
    vat_account = invoice.vat_account_id
    assert _balance(db, _account(db, book.id, "receivables").id) == 48_525
    assert _balance(db, vat_account) == -2_033
    assert _balance(db, invoice.rounding_account_id) == -2
    assert _balance(db, _account(db, book.id, "member_fees").id) == -12_000
    assert _balance(db, _account(db, book.id, "camp_income").id) == -(4_990 + 24_500)
    assert _balance(db, _account(db, book.id, "donations").id) == -5_000

    # Teilzahlung (Bank an Debitoren brutto): Steuerkonto unverändert
    bank_public = db.scalar(select(FinanceAccount.public_id).where(FinanceAccount.id == bank.id))
    invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=20_000, paid_on=TODAY, finance_account_public_id=bank_public)
    _immediate(db)
    assert _balance(db, vat_account) == -2_033 and _money_balance(db, bank.id) == 20_000 == _cashbook_balance(db, bank.id)

    # Gutschrift 10 000 brutto: Ertrag und Steuer im Verhältnis zurück
    invoice_service.credit_invoice(db, invoice, actor_user_id=admin.user_id, amount_rappen=10_000, reason="Rabatt")
    _immediate(db)
    _assert_balanced(db, book.id)
    expected_vat_back = round(Fraction(10_000 * 2_033, 48_525))  # 418.95… -> 419
    expected_rounding_back = round(Fraction(10_000 * 2, 48_525))  # 0.41 -> 0
    assert _balance(db, vat_account) == -2_033 + expected_vat_back
    assert _balance(db, invoice.rounding_account_id) == -2 + expected_rounding_back
    assert _balance(db, _account(db, book.id, "receivables").id) == 48_525 - 20_000 - 10_000
    income_total = sum(_balance(db, _account(db, book.id, k).id) for k in ("member_fees", "camp_income", "donations"))
    assert income_total == -(46_490 - (10_000 - expected_vat_back - expected_rounding_back))

    # Rest gutschreiben: Steuer genau 0, Ertrag genau 0, Debitoren 0
    invoice_service.credit_invoice(db, invoice, actor_user_id=admin.user_id, amount_rappen=48_525 - 30_000, reason="Erlass")
    _immediate(db)
    _assert_balanced(db, book.id)
    assert _balance(db, _account(db, book.id, "receivables").id) == 0
    # Netto-Effekt: bezahlt 200.00 brutto, davon Steuer = 2033 - Gutschrift-Steueranteile
    remaining_vat = -_balance(db, vat_account)
    remaining_income = -sum(_balance(db, _account(db, book.id, k).id) for k in ("member_fees", "camp_income", "donations"))
    remaining_rounding = -_balance(db, invoice.rounding_account_id)
    assert remaining_vat + remaining_income + remaining_rounding == 20_000
    assert abs(Fraction(remaining_vat) - Fraction(20_000 * 2_033, 48_525)) < 2


def test_double_cancel_reverses_exactly(db):
    tenant, bank, book, admin = _setup(db, "MW Storno")
    invoice = _draft(db, admin, [_line(db, book, 9_990, "normal"), _line(db, book, 1_234, "reduced", key="camp_income")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    invoice_service.cancel_invoice(db, invoice, actor_user_id=admin.user_id, reason="Falsch")
    _immediate(db)
    _assert_balanced(db, book.id)
    for key in ("receivables", "member_fees", "camp_income"):
        assert _balance(db, _account(db, book.id, key).id) == 0, key
    assert _balance(db, invoice.vat_account_id) == 0


def test_rounding_five_rappen_book(db):
    tenant, bank, book, admin = _setup(db, "MW Fuenfer", rounding=5)
    invoice = _draft(db, admin, [_line(db, book, 500, "normal")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    assert invoice.vat_rounding_rappen == 5 and invoice.vat_rappen == 40 and invoice.total_rappen == 540
    assert invoice.vat_breakdown == [{"rate_bp": 810, "net_rappen": 500, "vat_rappen": 40}]


def test_project_actual_counts_net_revenue_only(db):
    """P3: das Projekt-Ist zählt den Netto-Erlös; die Steuerzeile trägt weder Projekt noch Termin."""
    from app.models.project_entities import Project, ProjectType

    tenant, bank, book, admin = _setup(db, "MW Projekt")
    project_type = db.scalar(select(ProjectType).where(ProjectType.tenant_id == tenant.id).limit(1))
    project = Project(tenant_id=tenant.id, title="Auftrag", project_type_id=project_type.id, status="active")
    db.add(project)
    db.flush()
    invoice = _draft(db, admin, [_line(db, book, 100_000, "normal")], project_id=project.id)
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    rows = db.execute(select(LedgerLine.ledger_account_id, LedgerLine.credit_rappen, LedgerLine.project_id, LedgerLine.event_id)
                      .where(LedgerLine.entry_id == invoice.ledger_entry_id)).all()
    project_credit = sum(int(r.credit_rappen) for r in rows if r.project_id == project.id)
    assert project_credit == 100_000  # netto, ohne 8 100 Steuer
    tax_rows = [r for r in rows if r.ledger_account_id == invoice.vat_account_id]
    assert len(tax_rows) == 1 and int(tax_rows[0].credit_rappen) == 8_100
    assert tax_rows[0].project_id is None and tax_rows[0].event_id is None


# --- Kassenbuch --------------------------------------------------------------------------------

def test_cashbook_payment_splits_net_and_tax(db):
    tenant, bank, book, admin = _setup(db, "MW Kasse", method="cashbook")
    invoice = _draft(db, admin, [_line(db, book, 100_000, "normal"), _line(db, book, 2_000, None, key="donations")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    assert invoice.total_rappen == 110_100 and invoice.ledger_entry_id is None
    bank_public = db.scalar(select(FinanceAccount.public_id).where(FinanceAccount.id == bank.id))
    _payment, tx_ids = invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=55_050,
                                                   paid_on=TODAY, finance_account_public_id=bank_public)
    _immediate(db)
    assert len(tx_ids) == 3
    assert _balance(db, invoice.vat_account_id) == -4_050  # 55 050 / 110 100 × 8 100
    assert _balance(db, _account(db, book.id, "member_fees").id) == -50_000
    assert _balance(db, _account(db, book.id, "donations").id) == -1_000
    invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=55_050, paid_on=TODAY,
                                finance_account_public_id=bank_public)
    _immediate(db)
    assert invoice.status == "paid"
    assert _balance(db, invoice.vat_account_id) == -8_100
    assert _money_balance(db, bank.id) == 110_100 == _cashbook_balance(db, bank.id)
    tax_tx = db.scalars(select(FinanceTransaction).where(FinanceTransaction.category_id == invoice.vat_account_id)).all()
    assert all(tx.project_id is None and tx.event_id is None for tx in tax_tx)


# --- Einfrieren, Datenbank-Invarianten ---------------------------------------------------------

def test_vat_fields_frozen_after_issue(db):
    tenant, bank, book, admin = _setup(db, "MW Frost")
    invoice = _draft(db, admin, [_line(db, book, 10_000, "normal")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    for sql in (
        "UPDATE invoice SET vat_number = 'CHE-111.111.113 MWST' WHERE id = :i",
        "UPDATE invoice SET vat_breakdown = '[{\"rate_bp\": 810, \"net_rappen\": 10000, \"vat_rappen\": 810}]'::jsonb || '[]'::jsonb, vat_rounding_rappen = 5 WHERE id = :i",
        "UPDATE invoice_line SET vat_rate_bp = 260 WHERE invoice_id = :i",
        "UPDATE invoice_line SET vat_code = NULL, vat_rate_bp = NULL WHERE invoice_id = :i",
    ):
        with _rejected(db):
            db.execute(text(sql), {"i": invoice.id})
            _immediate(db)


def test_db_rejects_inconsistent_vat_header(db):
    tenant, bank, book, admin = _setup(db, "MW Trigger")
    invoice = _draft(db, admin, [_line(db, book, 10_000, "normal")])
    good = invoice.vat_breakdown
    cases = [
        ("UPDATE invoice SET vat_rappen = 811, total_rappen = 10811 WHERE id = :i", "invoice_vat_breakdown_invalid"),
        ("UPDATE invoice SET total_rappen = 10000 WHERE id = :i", "ck_invoice_vat"),
        ("UPDATE invoice SET vat_breakdown = CAST(:b AS jsonb) WHERE id = :i", "invoice_vat_breakdown_invalid"),
        ("UPDATE invoice SET vat_number = NULL WHERE id = :i", "ck_invoice_vat"),
    ]
    bad_breakdown = json.dumps([{"rate_bp": 810, "net_rappen": 5_000, "vat_rappen": 405}, {"rate_bp": 810, "net_rappen": 5_000, "vat_rappen": 405}])
    for sql, marker in cases:
        with _rejected(db, marker):
            db.execute(text(sql), {"i": invoice.id, "b": bad_breakdown})
    assert invoice.vat_breakdown == good
    # Ausstellen mit Positionen, die nicht zur Aufstellung passen -> HX003
    db.execute(text("UPDATE invoice_line SET amount_rappen = 9000 WHERE invoice_id = :i"), {"i": invoice.id})
    with _rejected(db, "invoice_vat_lines_mismatch"):
        db.execute(text("UPDATE invoice SET status = 'issued', number = 'X-1', issue_date = (now() AT TIME ZONE 'Europe/Zurich')::date WHERE id = :i"), {"i": invoice.id})


def test_rate_valid_from_snapshot_at_issue_date(db):
    rates = [
        sch.VatRateWrite(code="normal", label="Normalsatz", rate_bp=770, valid_from=date(2018, 1, 1)),
        sch.VatRateWrite(code="normal", label="Normalsatz", rate_bp=810, valid_from=date(2024, 1, 1)),
    ]
    tenant, bank, book, admin = _setup(db, "MW Satzwechsel", rates=rates)
    invoice = _draft(db, admin, [_line(db, book, 10_000, "normal")], draft_issue_date=date(2023, 12, 31))
    assert invoice.vat_rappen == 770
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id, issue_date=date(2024, 1, 1))
    _immediate(db)
    assert invoice.vat_rappen == 810 and invoice.total_rappen == 10_810
    # Spätere Satzänderung im Buch ändert die ausgestellte Rechnung nicht
    routes.put_invoice_settings(sch.InvoiceSettingsWrite(qr_iban=QR_IBAN, vat=sch.VatSettingsWrite(
        enabled=True, vat_number=VAT_NUMBER, rates=[sch.VatRateWrite(code="normal", label="N", rate_bp=900, valid_from=date(2000, 1, 1))],
    )), book=None, db=db, user=admin)
    db.refresh(invoice)
    assert invoice.vat_rappen == 810
    assert [line.vat_rate_bp for line in invoice_service.lines_of(db, invoice.id)] == [810]
    # Code ohne am Datum gültigen Satz
    assert _draft_error(db, admin, book, [_line(db, book, 1_000, "normal")], draft_issue_date=date(1999, 1, 1)) == "vat_rate_not_valid"


def test_unknown_or_disabled_vat_code_rejected(db):
    _, _, book, admin = _setup(db, "MW Unbekannt")
    assert _draft_error(db, admin, book, [_line(db, book, 1_000, "luxus")]) == "vat_rate_not_found"
    _, _, book_off, admin_off = _setup(db, "MW Aus", vat=False)
    assert _draft_error(db, admin_off, book_off, [_line(db, book_off, 1_000, "normal")]) == "vat_not_enabled"


def test_cross_tenant_rate_codes_not_visible(db):
    _, _, book_a, admin_a = _setup(db, "MW RLS A", rates=[sch.VatRateWrite(code="spezial", label="S", rate_bp=500, valid_from=date(2024, 1, 1))])
    _, _, book_b, admin_b = _setup(db, "MW RLS B")
    # Code «spezial» gibt es nur in A; B kann ihn nicht verwenden
    assert _draft_error(db, admin_b, book_b, [_line(db, book_b, 1_000, "spezial")]) == "vat_rate_not_found"
    # Steuersatz-Zeile mit fremdem Buch -> HX003
    with _rejected(db, "finance_vat_rate_book_tenant"):
        db.execute(text("INSERT INTO finance_vat_rate (tenant_id, book_id, code, label, rate_bp, valid_from) "
                        "VALUES (:t, :b, 'x', 'x', 1, (now() AT TIME ZONE 'Europe/Zurich')::date)"), {"t": admin_b.current_tenant_id, "b": book_a.id})
    # Fremde Rechnung bleibt 404
    invoice_a = _draft(db, admin_a, [_line(db, book_a, 1_000, "spezial")])
    with pytest.raises(HTTPException) as exc:
        routes.get_invoice(invoice_a.public_id, db=db, user=admin_b)
    assert exc.value.status_code == 404


def test_disable_vat_drops_codes_on_draft(db):
    tenant, bank, book, admin = _setup(db, "MW Abschalten")
    invoice = _draft(db, admin, [_line(db, book, 10_000, "normal")])
    assert invoice.vat_rappen == 810
    routes.put_invoice_settings(sch.InvoiceSettingsWrite(qr_iban=QR_IBAN, vat=sch.VatSettingsWrite(enabled=False)),
                                book=None, db=db, user=admin)
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    assert invoice.vat_number is None and invoice.vat_rappen is None and invoice.total_rappen == 10_000
    assert [line.vat_code for line in invoice_service.lines_of(db, invoice.id)] == [None]


def test_non_vat_book_unchanged_behaviour(db):
    """Nicht MWST-pflichtig: Beträge, Buchungen und Lesemodell wie vor 1.19 (keine MWST-Felder, Total = Summe)."""
    tenant, bank, book, admin = _setup(db, "MW Ohne", vat=False)
    invoice = _draft(db, admin, [_line(db, book, 194_975, None)])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    assert invoice.total_rappen == 194_975
    assert (invoice.vat_number, invoice.net_rappen, invoice.vat_rappen, invoice.vat_breakdown, invoice.vat_account_id) == (None,) * 5
    rows = db.execute(select(LedgerLine.debit_rappen, LedgerLine.credit_rappen).where(LedgerLine.entry_id == invoice.ledger_entry_id)).all()
    assert sorted((int(d), int(c)) for d, c in rows) == [(0, 194_975), (194_975, 0)]
    read = routes.get_invoice(invoice.public_id, db=db, user=admin)
    assert read.vat is None and read.lines[0].vat_code is None
    from app.documents import invoice_pdf

    data = invoice_pdf._build_data(db, invoice)
    assert "vat" not in data["letter"] and all("rate" not in line for line in data["letter"]["lines"])


def test_read_model_and_pdf_data(db):
    tenant, bank, book, admin = _setup(db, "MW PDF")
    invoice = _draft(db, admin, [_line(db, book, 12_000, "normal"), _line(db, book, 4_990, "reduced", key="camp_income"),
                                 _line(db, book, 5_000, None, key="donations")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    read = routes.get_invoice(invoice.public_id, db=db, user=admin)
    assert read.vat.vat_number == VAT_NUMBER and read.vat.net_rappen == 21_990 and read.vat.vat_rappen == 972 + 130
    assert [g.rate_bp for g in read.vat.groups] == [810, 260, None]
    assert [line.vat_rate_bp for line in read.lines] == [810, 260, None]
    from app.documents import invoice_pdf

    data = invoice_pdf._build_data(db, invoice)
    golden = json.loads((__import__("pathlib").Path(__file__).parent / "golden" / "invoice_vat_pdf_letter.json").read_text(encoding="utf-8"))
    assert data["letter"]["vat"] == golden["vat"]
    assert [line["rate"] for line in data["letter"]["lines"]] == golden["rates"]
    # Zahlbetrag 230.92 -> 230.90 (Rundung auf 5 Rappen, 1.19 MW2); QR-Betrag = gerundetes Total
    assert data["letter"]["total"] == "230.90"
    assert "\r\n230.90\r\nCHF\r\n" in data["qr_payload"]


# --- Integritätsjob ----------------------------------------------------------------------------

def test_integrity_check_clean_and_detects_tampering(db):
    tenant, bank, book, admin = _setup(db, "MW Integritaet")
    invoice = _draft(db, admin, [_line(db, book, 12_345, "normal"), _line(db, book, 6_789, "reduced", key="camp_income")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    # Steuerzeile der Ausstellung manipuliert (am Guard vorbei, nur für den Test): der Job findet es
    db.execute(text("ALTER TABLE ledger_line DISABLE TRIGGER USER"))
    try:
        db.execute(text("UPDATE ledger_line SET credit_rappen = credit_rappen + 1 WHERE entry_id = :e AND ledger_account_id = :a"),
                   {"e": invoice.ledger_entry_id, "a": invoice.vat_account_id})
        db.execute(text("UPDATE ledger_line SET debit_rappen = debit_rappen + 1 WHERE entry_id = :e AND debit_rappen > 0"),
                   {"e": invoice.ledger_entry_id})
        assert invoice_vat_service.check_tenant(db, tenant.id) == 1
    finally:
        db.execute(text("ALTER TABLE ledger_line ENABLE TRIGGER USER"))


# --- Eigenschaftstest über die Datenbank -------------------------------------------------------

_PROP_COUNTER = [0]
_CODES = st.sampled_from([None, "normal", "reduced", "accommodation"])
_RATE = {None: None, "normal": 810, "reduced": 260, "accommodation": 380}


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(
    method=st.sampled_from(["double", "cashbook"]),
    rounding=st.sampled_from([1, 5]),
    lines=st.lists(st.tuples(st.integers(min_value=1, max_value=500_000), _CODES, st.sampled_from(["member_fees", "donations"])), min_size=1, max_size=5),
    actions=st.lists(st.tuples(st.sampled_from(["pay", "credit"]), st.integers(min_value=1, max_value=99)), max_size=4),
    cancel=st.booleans(),
)
def test_property_invariants_random_invoices(db, method, rounding, lines, actions, cancel):
    # Je Beispiel eine eigene Organisation (die Routen committen = Savepoint der Test-Transaktion; kein eigener Savepoint)
    _PROP_COUNTER[0] += 1
    # eindeutiger Name auch bei Wiederholungen durch Hypothesis (Replay nach einem Fund)
    tenant, bank, book, admin = _setup(db, f"MW Prop {_PROP_COUNTER[0]} {uuid.uuid4().hex[:8]}", method=method, rounding=rounding)
    if method == "cashbook":
        actions = [a for a in actions if a[0] == "pay"]
    net_ref, vat_ref = _ref_issue([(unit, _RATE[code]) for unit, code, _ in lines], rounding)
    assume(net_ref + vat_ref >= 3)  # Zahlbetrag 0.00 (0.01/0.02 abgerundet) ist keine Rechnung
    invoice = _draft(db, admin, [_line(db, book, unit, code, key=key) for unit, code, key in lines])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    net, vat = _ref_issue([(unit, _RATE[code]) for unit, code, _ in lines], rounding)
    payable = int(Fraction(net + vat, 5) + Fraction(1, 2)) * 5  # unabhängig: auf 5 Rappen, Hälfte auf
    assert (invoice.net_rappen, invoice.vat_rappen, invoice.total_rappen) == (net, vat, payable)
    bank_public = db.scalar(select(FinanceAccount.public_id).where(FinanceAccount.id == bank.id))
    if cancel and not actions and method == "double":
        invoice_service.cancel_invoice(db, invoice, actor_user_id=admin.user_id, reason="Test")
    settled = 0
    for kind, percent in actions:
        open_amount = invoice.total_rappen - settled
        amount = max(1, open_amount * percent // 100)
        if open_amount <= 0:
            break
        amount = min(amount, open_amount)
        if kind == "pay":
            invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=amount, paid_on=TODAY,
                                        finance_account_public_id=bank_public)
        else:
            invoice_service.credit_invoice(db, invoice, actor_user_id=admin.user_id, amount_rappen=amount, reason="Test")
        settled += amount
    _immediate(db)
    _assert_balanced(db, book.id)
    assert _money_balance(db, bank.id) == _cashbook_balance(db, bank.id)
    tax = -_balance(db, invoice.vat_account_id)
    income = -sum(_balance(db, _account(db, book.id, k).id) for k in ("member_fees", "donations"))
    # Rundung des Zahlbetrags (1.19 MW2) auf «Rundungsdifferenzen»
    rnd = -_balance(db, invoice.rounding_account_id) if invoice.rounding_account_id else 0
    income += rnd
    if method == "double":
        receivables = _balance(db, _account(db, book.id, "receivables").id)
        assert receivables == (0 if invoice.status == "cancelled" else invoice.total_rappen - settled)
        # Ertrag + Steuer = gebuchter Bruttoumsatz (Total − Gutschriften; Storno = 0)
        assert tax + income == receivables + _money_balance(db, bank.id)
        assert 0 <= tax <= invoice.vat_rappen
    else:
        paid = _money_balance(db, bank.id)
        assert tax + income == paid
        if paid == invoice.total_rappen:
            assert tax == invoice.vat_rappen and income - rnd == invoice.net_rappen
            assert rnd == invoice.payable_rounding_rappen
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0


def test_pdf_renders_vat_block_and_gross_qr_amount(db):
    """Typst-Vorlage mit MWST-Block: Pflichtangaben im Text des PDF (Art. 26 Abs. 2 MWSTG), QR-Betrag brutto."""
    import io

    from pypdf import PdfReader

    from app.documents import invoice_pdf

    tenant, bank, book, admin = _setup(db, "MW PDF Render")
    invoice = _draft(db, admin, [_line(db, book, 12_000, "normal"), _line(db, book, 4_990, "reduced", key="camp_income")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    pdf, sha = invoice_pdf.render_invoice_pdf(db, invoice)
    assert pdf[:4] == b"%PDF" and len(sha) == 64
    content = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    flat = " ".join(content.split())
    for expected in ("MWST-Nr. CHE-123.456.788 MWST", "Total exkl. MWST", "MWST 8.1 % auf CHF 120.00", "MWST 2.6 % auf CHF 49.90",
                     "Rundung auf 5 Rappen", "-0.02", "Total inkl. MWST", "180.90"):
        assert expected in flat, expected
    # 180.92 -> 180.90 (1.19 MW2): QR-Betrag = gerundetes Total
    assert "\r\n180.90\r\nCHF\r\n" in invoice_pdf.build_payload(invoice)


def test_second_book_without_vat_unaffected(db):
    """Mehrere Bücher: MWST gilt je Buch. Ein zweites Buch ohne MWST rechnet wie bisher; Steuerkonto/Sätze des
    ersten Buchs sind dort nicht verwendbar."""
    tenant, bank, book, admin = _setup(db, "MW Zwei Buecher")
    second = finance_book_service.create_book(db, tenant.id, name="Lagerkasse", method="cashbook", chart=None, currency="CHF",
                                              actor_user_id=admin.user_id)
    ledger_service.ensure_chart(db, second.id)
    second.qr_iban = QR_IBAN
    db.flush()
    assert _draft_error(db, admin, second, [_line(db, second, 1_000, "normal")]) == "vat_not_enabled"
    invoice = invoice_service.create_draft(
        db, tenant_id=tenant.id, book_id=second.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "X", "postal_code": "9400", "town": "Rorschach"}, currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": "Lager", "quantity": 1, "unit_rappen": 12_345, "event_id": None, "vat_code": None,
                      "income_account_id": _account(db, second.id, "member_fees").public_id}],
    )
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    assert invoice.total_rappen == 12_345 and invoice.vat_number is None
    # Steuerkonto des ersten Buchs ist im zweiten kein gültiges Steuerkonto
    first_vat = db.get(FinanceBook, book.id).vat_account_id
    with _rejected(db, "finance_book_vat_account_invalid"):
        db.execute(text("UPDATE finance_book SET vat_account_id = :a WHERE id = :b"), {"a": first_vat, "b": second.id})


def test_partial_credits_and_payments_sum_exactly(db):
    """Befund der unabhängigen Prüfung: Teilbeträge werden kumuliert aufgeteilt - drei Gutschriften (doppelt) bzw.
    drei Zahlungen (Kassenbuch) 18.09 + 18.08 + 18.08 auf 54.25 (netto 50.20, MWST 4.07, Rundung −0.02) ergeben genau
    4.07 Steuer, 50.20 Ertrag und −0.02 Rundung."""
    for method in ("double", "cashbook"):
        tenant, bank, book, admin = _setup(db, f"MW Kumuliert {method}", method=method)
        invoice = _draft(db, admin, [_line(db, book, 5_020, "normal")])
        invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
        _immediate(db)
        assert (invoice.vat_rappen, invoice.payable_rounding_rappen, invoice.total_rappen) == (407, -2, 5_425)
        bank_public = db.scalar(select(FinanceAccount.public_id).where(FinanceAccount.id == bank.id))
        for amount in (1_809, 1_808, 1_808):
            if method == "double":
                invoice_service.credit_invoice(db, invoice, actor_user_id=admin.user_id, amount_rappen=amount, reason="Teil")
            else:
                invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=amount, paid_on=TODAY,
                                            finance_account_public_id=bank_public)
        _immediate(db)
        _assert_balanced(db, book.id)
        tax = _balance(db, invoice.vat_account_id)
        income = _balance(db, _account(db, book.id, "member_fees").id)
        if method == "double":
            assert (tax, income) == (0, 0)  # vollständig gutgeschrieben
            assert _balance(db, invoice.rounding_account_id) == 0
        else:
            assert (tax, income) == (-407, -5_020)
            assert _balance(db, invoice.rounding_account_id) == 2  # Abrundung = Soll


def test_hidden_project_of_draft_cannot_be_cleared_or_replaced(db):
    """Security-Review PR #777: ein Projekt, das die Person nicht sieht, löst oder ersetzt sie am Entwurf nicht
    (dieselbe 404 wie bei einem unbekannten Projekt); wer es sieht, darf es lösen."""
    from app.models.project_entities import Project, ProjectType

    tenant, bank, book, admin = _setup(db, "MW Projekt verborgen", vat=False)
    project_type = db.scalar(select(ProjectType).where(ProjectType.tenant_id == tenant.id).limit(1))
    project = Project(tenant_id=tenant.id, title="Geheim", project_type_id=project_type.id, status="active")
    db.add(project)
    db.flush()
    invoice = _draft(db, admin, [_line(db, book, 10_000, None)], project_id=project.id)
    # admin ohne Feature «projects»: sieht das Projekt nicht
    with pytest.raises(HTTPException) as hidden:
        routes.update_invoice(invoice.public_id, sch.InvoiceUpdate(clear_project=True), db=db, user=admin)
    assert hidden.value.status_code == 404
    assert db.get(Invoice, invoice.id).project_id == project.id
    seeing = make_current_user(tenant.id, role="admin", user_id=admin.user_id, features=FEATURES | {"projects"})
    read = routes.update_invoice(invoice.public_id, sch.InvoiceUpdate(clear_project=True), db=db, user=seeing)
    assert read.project_id is None
