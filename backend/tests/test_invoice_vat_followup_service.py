"""MWST-Nachgang (1.19 MW2) mit Datenbank: Leistungsdatum, Zahlbetrag auf 5 Rappen, Auswertung je Satz.

Qualitätsregel Finanzen: jede Zahl unabhängig nachgerechnet - Steuer mit ``decimal.Decimal`` aus den Positionen,
Anteile mit ``Fraction``, Buchungen direkt auf den Rohzeilen (Hauptbuch/Kassenbuch), die Auswertung zusätzlich gegen
die Sicht des Assistenten. Satzwahl an der Satzgrenze, Teilzahlungen, Gutschriften und Storno.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import pytest
from sqlalchemy import select, text

from app.core.swiss_date import swiss_today
from app.api.routes import finance_invoices as routes
from app.core.tenant_scope import bind_tenant_scope
from app.models.entities import FinanceAccount, FinanceTransaction, Invoice, InvoicePayment, LedgerAccount, LedgerLine
from app.schemas import finance_invoice as sch
from app.services import invoice_math, invoice_service, invoice_vat_service
from tests.test_invoice_vat_service import (
    FEATURES,
    _account,
    _assert_balanced,
    _balance,
    _cashbook_balance,
    _immediate,
    _line,
    _money_balance,
    _rejected,
    _setup,
)

pytestmark = pytest.mark.serial

RATES_WITH_CHANGE = [
    sch.VatRateWrite(code="normal", label="Normalsatz", rate_bp=770, valid_from=date(2018, 1, 1)),
    sch.VatRateWrite(code="normal", label="Normalsatz", rate_bp=810, valid_from=date(2024, 1, 1)),
    sch.VatRateWrite(code="reduced", label="Reduzierter Satz", rate_bp=250, valid_from=date(2018, 1, 1)),
    sch.VatRateWrite(code="reduced", label="Reduzierter Satz", rate_bp=260, valid_from=date(2024, 1, 1)),
]


def ref_vat(net: int, rate_bp: int, step: int = 1) -> int:
    """Unabhängig: Netto × Satz in Franken, kaufmännisch auf den Schritt (Decimal)."""
    chf = Decimal(net) * Decimal(rate_bp) / Decimal(1_000_000)
    q = Decimal(step) / Decimal(100)
    return int(((chf / q).quantize(Decimal(1), rounding=ROUND_HALF_UP) * q * 100).to_integral_value())


def ref_payable(gross: int) -> int:
    chf = Decimal(gross) / Decimal(100)
    return int(((chf / Decimal("0.05")).quantize(Decimal(1), rounding=ROUND_HALF_UP) * 5).to_integral_value())


def _create(db, admin, lines, *, service_date=None, draft_issue_date=None) -> Invoice:
    payload = sch.InvoiceCreate(
        third_party=sch.ThirdPartyRecipient(name="Pia Muster", street="Gasse", building_number="2", postal_code="9400",
                                            town="Rorschach", country="CH"),
        currency="CHF", lines=lines, service_date=service_date, draft_issue_date=draft_issue_date,
    )
    read = routes.create_invoice(payload, book=None, db=db, user=admin)
    assert read.service_date == service_date
    return db.scalar(select(Invoice).where(Invoice.public_id == read.id))


def _set_service_date(db, admin, invoice, value):
    invoice_service.update_draft(db, invoice, actor_user_id=admin.user_id, service_date=value, set_service_date=True)
    db.flush()


def _bank_public(db, bank):
    return db.scalar(select(FinanceAccount.public_id).where(FinanceAccount.id == bank.id))


# --- Leistungsdatum: Satzwahl an der Satzgrenze --------------------------------------------------

def test_service_date_selects_rate_at_rate_boundary(db):
    tenant, bank, book, admin = _setup(db, "MW2 Satzgrenze", rates=RATES_WITH_CHANGE)
    issue = date(2024, 2, 15)
    lines = [_line(db, book, 100_000, "normal"), _line(db, book, 20_000, "reduced", key="camp_income")]
    # Leistung am letzten Tag vor dem Wechsel: alter Satz, obwohl das Rechnungsdatum danach liegt
    invoice = _create(db, admin, lines, service_date=date(2023, 12, 31), draft_issue_date=issue)
    assert sorted(line.vat_rate_bp for line in invoice_service.lines_of(db, invoice.id)) == [250, 770]
    assert invoice.vat_rappen == ref_vat(100_000, 770) + ref_vat(20_000, 250) == 7_700 + 500
    # Am Tag des Wechsels: neuer Satz
    _set_service_date(db, admin, invoice, date(2024, 1, 1))
    assert invoice.vat_rappen == ref_vat(100_000, 810) + ref_vat(20_000, 260) == 8_100 + 520
    # Ohne Leistungsdatum: Satz am Rechnungsdatum
    _set_service_date(db, admin, invoice, None)
    assert invoice.service_date is None and invoice.vat_rappen == 8_620
    # Leistung vor dem ersten «gültig ab»: abgelehnt
    nested = db.begin_nested()
    with pytest.raises(invoice_service.InvoiceError) as exc:
        _set_service_date(db, admin, invoice, date(2017, 12, 31))
    nested.rollback()
    assert exc.value.code == "vat_rate_not_valid"
    # Ausstellen mit Leistungsdatum: Satz, Datum und Beträge eingefroren
    _set_service_date(db, admin, invoice, date(2023, 6, 30))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id, issue_date=issue)
    _immediate(db)
    assert invoice.service_date == date(2023, 6, 30) and invoice.issue_date == issue
    assert invoice.vat_breakdown == [
        {"rate_bp": 770, "net_rappen": 100_000, "vat_rappen": 7_700},
        {"rate_bp": 250, "net_rappen": 20_000, "vat_rappen": 500},
    ]
    gross = 120_000 + 8_200
    assert invoice.total_rappen == ref_payable(gross) == gross  # schon durch 5 teilbar
    with _rejected(db, "invoice_immutable"):
        db.execute(text("UPDATE invoice SET service_date = DATE '2024-01-01' WHERE id = :i"), {"i": invoice.id})
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0


def test_service_date_on_invoice_without_vat_only_printed(db):
    _tenant, _bank, book, admin = _setup(db, "MW2 ohne MWST", vat=False)
    invoice = _create(db, admin, [_line(db, book, 1_234, None)], service_date=date(2026, 3, 1))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    # Ohne MWST: seit 1.19 MW3 ebenfalls auf 5 Rappen gerundet (12.34 -> 12.35)
    assert invoice.total_rappen == 1_235 and invoice.payable_rounding_rappen == 1
    from app.documents.invoice_pdf import _build_data

    data = _build_data(db, invoice)
    assert "Leistungsdatum: 01.03.2026" in data["letter"]["dates_line"]
    assert "vat" not in data["letter"]


# --- Zahlbetrag auf 5 Rappen: Ausstellen und Buchen -----------------------------------------------

def test_rounding_up_and_down_double_entry_independent(db):
    tenant, bank, book, admin = _setup(db, "MW2 Rundung doppelt")
    # 120.00 (8.1 %) + 49.90 (2.6 %) + 245.00 (3.8 %) + 50.00 ohne -> 464.90 + 20.33 = 485.23 -> 485.25 (+0.02)
    up = _create(db, admin, [
        _line(db, book, 12_000, "normal"), _line(db, book, 4_990, "reduced", key="camp_income"),
        _line(db, book, 24_500, "accommodation", key="camp_income"), _line(db, book, 5_000, None, key="donations"),
    ])
    vat = ref_vat(12_000, 810) + ref_vat(4_990, 260) + ref_vat(24_500, 380)
    assert vat == 2_033
    assert (up.net_rappen, up.vat_rappen, up.payable_rounding_rappen, up.total_rappen) == (46_490, 2_033, 2, 48_525)
    assert up.total_rappen == ref_payable(46_490 + 2_033)
    assert up.rounding_account_id is None  # Entwurf: Konto erst beim Ausstellen
    invoice_service.issue_invoice(db, up, actor_user_id=admin.user_id)
    _immediate(db)
    _assert_balanced(db, book.id)
    rounding_account = db.get(LedgerAccount, up.rounding_account_id)
    assert (rounding_account.template_key, rounding_account.kind, rounding_account.is_system) == ("rounding_difference", "income", True)
    assert rounding_account.number == "480" and rounding_account.book_id == book.id
    assert _balance(db, _account(db, book.id, "receivables").id) == 48_525
    assert _balance(db, up.vat_account_id) == -2_033
    assert _balance(db, rounding_account.id) == -2  # Aufrundung = Ertrag (Haben)
    rounding_rows = db.execute(select(LedgerLine).where(LedgerLine.entry_id == up.ledger_entry_id,
                                                        LedgerLine.ledger_account_id == rounding_account.id)).scalars().all()
    assert len(rounding_rows) == 1 and rounding_rows[0].project_id is None and rounding_rows[0].event_id is None

    # 10.00 (8.1 %) = 10.81 -> 10.80 (−0.01): Abrundung = Soll auf demselben Konto
    down = _create(db, admin, [_line(db, book, 1_000, "normal")])
    invoice_service.issue_invoice(db, down, actor_user_id=admin.user_id)
    _immediate(db)
    assert (down.vat_rappen, down.payable_rounding_rappen, down.total_rappen) == (81, -1, 1_080)
    assert down.rounding_account_id == rounding_account.id
    assert _balance(db, rounding_account.id) == -2 + 1
    # QR-Betrag = gerundeter Zahlbetrag
    from app.documents.invoice_pdf import _build_data

    data = _build_data(db, down)
    assert data["amount"] == "10.80"
    assert {"label": "Rundung auf 5 Rappen", "amount": "-0.01"} in data["letter"]["vat"]["rows"]
    assert data["letter"]["total"] == "10.80"
    assert "10.80" in data["qr_payload"]

    # Voll bezahlt (Bank an Debitoren) -> Debitoren 0; Rundungskonto unverändert
    bank_public = _bank_public(db, bank)
    for invoice in (up, down):
        invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=invoice.total_rappen,
                                    paid_on=swiss_today(), finance_account_public_id=bank_public)
    _immediate(db)
    assert _balance(db, _account(db, book.id, "receivables").id) == 0
    assert _money_balance(db, bank.id) == 48_525 + 1_080 == _cashbook_balance(db, bank.id)
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0


def test_rounding_frozen_and_db_rejects_inconsistent_rounding(db):
    tenant, _bank, book, admin = _setup(db, "MW2 Rundung DB")
    invoice = _create(db, admin, [_line(db, book, 1_234, "normal")])  # 12.34 + 1.00 = 13.34 -> 13.35
    assert (invoice.payable_rounding_rappen, invoice.total_rappen) == (1, 1_335)
    income = _account(db, book.id, "member_fees")
    for sql, marker in (
        ("UPDATE invoice SET payable_rounding_rappen = 2, total_rappen = 1336 WHERE id = :i", "ck_invoice_vat"),  # nicht durch 5
        ("UPDATE invoice SET payable_rounding_rappen = 6, total_rappen = 1340 WHERE id = :i", "ck_invoice_vat"),  # > 2
        ("UPDATE invoice SET total_rappen = 1334 WHERE id = :i", "ck_invoice_vat"),                              # Rundung fehlt im Total
        ("UPDATE invoice SET rounding_account_id = :a WHERE id = :i", "invoice_rounding_account_invalid"),          # Passivkonto
    ):
        with _rejected(db, marker):
            db.execute(text(sql), {"i": invoice.id, "a": invoice.vat_account_id})
            _immediate(db)
    # Ausstellen ohne Rundungskonto trotz Rundung -> HX003
    with _rejected(db, "invoice_rounding_missing"):
        db.execute(text("UPDATE invoice SET status = 'issued', number = 'X-9', issue_date = (now() AT TIME ZONE 'Europe/Zurich')::date WHERE id = :i"),
                   {"i": invoice.id})
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    for sql in ("UPDATE invoice SET payable_rounding_rappen = -1 WHERE id = :i",
                "UPDATE invoice SET rounding_account_id = :a WHERE id = :i"):
        with _rejected(db, "invoice_immutable"):
            db.execute(text(sql), {"i": invoice.id, "a": income.id})
    # Rundungskonto ist Systemkonto: nicht archivier-/löschbar
    from app.services import accounting_service
    from app.services.ledger_service import LedgerError

    with pytest.raises(LedgerError):
        accounting_service.delete_account(db, db.get(LedgerAccount, invoice.rounding_account_id))
    # ... und nie Ertragskonto einer Position (sonst vermischte der Prüflauf Rundung und Ertrag)
    rounding_public = db.get(LedgerAccount, invoice.rounding_account_id).public_id
    nested = db.begin_nested()
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service._resolve_income_account(db, tenant.id, book.id, rounding_public)
    nested.rollback()
    assert exc.value.code == "income_account_invalid"


# --- Teilzahlungen im Kassenbuch ---------------------------------------------------------------

def test_cashbook_partial_payments_split_rounding_exactly(db):
    tenant, bank, book, admin = _setup(db, "MW2 Kasse Rundung", method="cashbook")
    invoice = _create(db, admin, [_line(db, book, 1_234, "normal"), _line(db, book, 700, None, key="donations")])
    # 12.34 + 7.00 + 1.00 = 20.34 -> 20.35
    assert (invoice.vat_rappen, invoice.payable_rounding_rappen, invoice.total_rappen) == (100, 1, 2_035)
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    bank_public = _bank_public(db, bank)
    paid = 0
    for amount in (667, 668, 700):
        invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=amount, paid_on=swiss_today(),
                                    finance_account_public_id=bank_public)
        _immediate(db)
        paid += amount
        tax = -_balance(db, invoice.vat_account_id)
        # unabhängig: Steueranteil kumuliert = kaufmännisch(paid × 100 / 2035)
        assert tax == int((Decimal(paid * 100) / Decimal(2_035)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    assert invoice.status == "paid"
    assert -_balance(db, invoice.vat_account_id) == 100
    assert -_balance(db, invoice.rounding_account_id) == 1
    assert -_balance(db, _account(db, book.id, "member_fees").id) == 1_234
    assert -_balance(db, _account(db, book.id, "donations").id) == 700
    assert _money_balance(db, bank.id) == 2_035 == _cashbook_balance(db, bank.id)
    rounding_tx = db.scalars(select(FinanceTransaction).where(FinanceTransaction.category_id == invoice.rounding_account_id)).all()
    assert rounding_tx and all(tx.project_id is None and tx.event_id is None for tx in rounding_tx)


# --- Gutschrift, Storno und Auswertung je Satz ---------------------------------------------------

def _ref_report(db, book_id: int, start: date, end: date) -> dict:
    """Unabhängige Referenz direkt aus Positionen und Zahlungen: Steuer je Satz mit Decimal aus den Positionen,
    Gutschriften je Satz aus der gespeicherten Aufteilung (deren Summen separat gegen Fraction geprüft), Storno = volle
    Aufstellung aus den Positionen."""
    out: dict = {}

    def add(rate, net, vat):
        cur = out.setdefault(rate, [0, 0])
        cur[0] += net
        cur[1] += vat

    def from_lines(invoice, sign):
        per_rate: dict = {}
        for line in invoice_service.lines_of(db, invoice.id):
            per_rate[line.vat_rate_bp] = per_rate.get(line.vat_rate_bp, 0) + int(line.amount_rappen)
        for rate, net in per_rate.items():
            add(rate, sign * net, sign * (0 if rate is None else ref_vat(net, rate, int(invoice.vat_rounding_rappen))))

    for invoice in db.scalars(select(Invoice).where(Invoice.book_id == book_id, Invoice.vat_number.is_not(None))):
        if invoice.status != "draft" and start <= invoice.issue_date <= end:
            from_lines(invoice, 1)
        if invoice.status == "cancelled" and start <= invoice.cancelled_on <= end:
            from_lines(invoice, -1)
        for pay in db.scalars(select(InvoicePayment).where(InvoicePayment.invoice_id == invoice.id,
                                                            InvoicePayment.source == "credit")):
            if start <= pay.paid_on <= end:
                for g in pay.vat_breakdown:
                    add(g["rate_bp"], -int(g["net_rappen"]), -int(g["vat_rappen"]))
    return {rate: tuple(v) for rate, v in out.items()}


def _view_rows(db, tenant_id: int, start: date, end: date) -> dict:
    bind_tenant_scope(db, tenant_id)
    try:
        rows = db.execute(text(
            "SELECT rate_bp, sum(invoiced_net_rappen - credited_net_rappen) AS net, "
            "sum(invoiced_vat_rappen - credited_vat_rappen) AS vat FROM public.v_assistant_finance_vat "
            "WHERE month >= date_trunc('month', CAST(:s AS date)) AND month <= CAST(:e AS date) GROUP BY rate_bp"
        ), {"s": start, "e": end}).mappings().all()
    finally:
        bind_tenant_scope(db, None)
    return {r["rate_bp"]: (int(r["net"]), int(r["vat"])) for r in rows}


def test_credits_cancel_and_report_by_period_independent(db):
    tenant, bank, book, admin = _setup(db, "MW2 Auswertung", method="cashbook")
    q1, q2 = (date(2026, 1, 1), date(2026, 3, 31)), (date(2026, 4, 1), date(2026, 6, 30))
    lines_a = [_line(db, book, 12_000, "normal"), _line(db, book, 4_990, "reduced", key="events_income"),
               _line(db, book, 5_000, None, key="donations")]
    a = _create(db, admin, lines_a)
    invoice_service.issue_invoice(db, a, actor_user_id=admin.user_id, issue_date=date(2026, 2, 10))
    b = _create(db, admin, [_line(db, book, 9_990, "normal")])
    invoice_service.issue_invoice(db, b, actor_user_id=admin.user_id, issue_date=date(2026, 3, 31))  # letzter Tag Q1
    c = _create(db, admin, [_line(db, book, 1_234, "accommodation")])
    invoice_service.issue_invoice(db, c, actor_user_id=admin.user_id, issue_date=date(2026, 4, 1))   # erster Tag Q2
    _immediate(db)
    assert a.total_rappen == 23_090 and a.payable_rounding_rappen == -2
    # Teilgutschrift + Restgutschrift auf a im Q2, Storno von b im Q2, Zahlung auf c (keine Minderung)
    invoice_service.credit_invoice(db, a, actor_user_id=admin.user_id, amount_rappen=10_000, reason="Rabatt",
                                   credit_date=date(2026, 4, 15))
    invoice_service.credit_invoice(db, a, actor_user_id=admin.user_id, amount_rappen=13_090, reason="Erlass",
                                   credit_date=date(2026, 5, 2))
    invoice_service.cancel_invoice(db, b, actor_user_id=admin.user_id, reason="Falsch", cancel_date=date(2026, 6, 30))
    invoice_service.add_payment(db, c, actor_user_id=admin.user_id, amount_rappen=c.total_rappen, paid_on=date(2026, 4, 3),
                                finance_account_public_id=_bank_public(db, bank))
    _immediate(db)
    assert a.status == "credited" and b.status == "cancelled" and b.cancelled_on == date(2026, 6, 30)

    # Gutschriften: je Teil exakt summiert, erste Teilgutschrift Steuer = kaufmännisch(10000 × 1102 / 23090) = 477
    credits = db.scalars(select(InvoicePayment).where(InvoicePayment.invoice_id == a.id).order_by(InvoicePayment.id)).all()
    first = credits[0]
    assert sum(g["vat_rappen"] for g in first.vat_breakdown) == 477 == round(Fraction(10_000 * 1_102, 23_090))
    for credit in credits:
        assert sum(g["net_rappen"] + g["vat_rappen"] for g in credit.vat_breakdown) + credit.payable_rounding_rappen == credit.amount_rappen
    total_credited = {}
    for credit in credits:
        for g in credit.vat_breakdown:
            cur = total_credited.setdefault(g["rate_bp"], [0, 0])
            cur[0] += g["net_rappen"]
            cur[1] += g["vat_rappen"]
    assert total_credited == {g["rate_bp"]: [g["net_rappen"], g["vat_rappen"]] for g in a.vat_breakdown}  # voll = exakt
    assert sum(c_.payable_rounding_rappen for c_ in credits) == -2

    for start, end in (q1, q2, (date(2026, 1, 1), date(2026, 6, 30)), (date(2026, 3, 31), date(2026, 4, 1))):
        report = invoice_vat_service.vat_report(db, db.get(type(book), book.id), start, end)
        got = {r.rate_bp: (r.net_rappen, r.vat_rappen) for r in report.rows}
        ref = _ref_report(db, book.id, start, end)
        assert got == ref, (start, end)
        assert report.total_rappen == sum(n + v for n, v in ref.values())
    # Q1: a + b (Satzgrenze 31.3. noch Q1)
    q1_report = invoice_vat_service.vat_report(db, db.get(type(book), book.id), *q1)
    assert {r.rate_bp: (r.net_rappen, r.vat_rappen) for r in q1_report.rows} == {
        810: (12_000 + 9_990, 972 + ref_vat(9_990, 810)), 260: (4_990, 130), None: (5_000, 0)}
    assert q1_report.invoice_count == 2 and q1_report.credit_count == 0
    # Q2: c neu, a ganz gutgeschrieben, b storniert -> nur c bleibt übrig
    q2_report = invoice_vat_service.vat_report(db, db.get(type(book), book.id), *q2)
    assert {r.rate_bp: (r.net_rappen, r.vat_rappen) for r in q2_report.rows} == {
        810: (-(12_000 + 9_990), -(972 + 809)), 260: (-4_990, -130), 380: (1_234, ref_vat(1_234, 380)), None: (-5_000, 0)}
    assert q2_report.credit_count == 3
    # Sicht des Assistenten (Monatsraster) = Dienst für Quartale
    for start, end in (q1, q2):
        report = invoice_vat_service.vat_report(db, db.get(type(book), book.id), start, end)
        assert _view_rows(db, tenant.id, start, end) == {r.rate_bp: (r.net_rappen, r.vat_rappen) for r in report.rows}
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0


def test_report_route_rights_range_and_tenant(db):
    from fastapi import HTTPException

    from tests.factories import make_current_user

    tenant, _bank, book, admin = _setup(db, "MW2 Route")
    other_tenant, _b2, other_book, _other_admin = _setup(db, "MW2 Fremd")
    inv = _create(db, admin, [_line(db, book, 10_000, "normal")])
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id, issue_date=date(2026, 5, 5))
    _immediate(db)
    read = routes.get_vat_report(date_from=date(2026, 4, 1), date_to=date(2026, 6, 30), book=None, db=db, user=admin)
    assert (read.net_rappen, read.vat_rappen, read.total_rappen) == (10_000, 810, 10_810)
    # Fremdes Buch -> 404 (kein Orakel)
    with pytest.raises(HTTPException) as exc:
        routes.get_vat_report(date_from=date(2026, 4, 1), date_to=date(2026, 6, 30), book=other_book.public_id, db=db, user=admin)
    assert exc.value.status_code == 404
    # Ende vor Beginn / zu lang -> 422
    for start, end in ((date(2026, 6, 30), date(2026, 4, 1)), (date(2020, 1, 1), date(2026, 1, 1))):
        with pytest.raises(HTTPException) as exc:
            routes.get_vat_report(date_from=start, date_to=end, book=None, db=db, user=admin)
        assert exc.value.status_code == 422
    # Ohne Leserecht Finanzen -> 403
    reader = make_current_user(tenant.id, role="member", permissions=frozenset(), features=FEATURES)
    with pytest.raises(HTTPException) as exc:
        routes.get_vat_report(date_from=date(2026, 4, 1), date_to=date(2026, 6, 30), book=None, db=db, user=reader)
    assert exc.value.status_code == 403
    # Liste meldet die Auswertung nur für MWST-Bücher
    listing = routes.list_invoices(status_filter=None, overdue=False, closed=False, book=None, db=db, user=admin)
    assert listing.summary.vat_report_available is True
    assert other_tenant.id != tenant.id


def test_integrity_detects_tampered_credit_breakdown(db):
    tenant, _bank, book, admin = _setup(db, "MW2 Pruefung")
    invoice = _create(db, admin, [_line(db, book, 12_000, "normal"), _line(db, book, 4_990, "reduced", key="camp_income")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    invoice_service.credit_invoice(db, invoice, actor_user_id=admin.user_id, amount_rappen=5_000, reason="Rabatt")
    _immediate(db)
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    credit = db.scalar(select(InvoicePayment).where(InvoicePayment.invoice_id == invoice.id))
    # Die Aufteilung ist fest (HX006) und muss sich zum Betrag summieren (HX003)
    with _rejected(db, "invoice_payment_vat_immutable"):
        db.execute(text("UPDATE invoice_payment SET payable_rounding_rappen = 0 WHERE id = :i"), {"i": credit.id})
    with _rejected(db, "invoice_payment_vat_invalid"):
        db.execute(text(
            "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source, vat_breakdown, payable_rounding_rappen) "
            "VALUES (:t, :i, 100, (now() AT TIME ZONE 'Europe/Zurich')::date, 'credit', CAST(:b AS jsonb), 0)"),
            {"t": tenant.id, "i": invoice.id, "b": '[{"rate_bp": 810, "net_rappen": 90, "vat_rappen": 9}]'})
    with _rejected(db, "invoice_payment_vat_invalid"):
        db.execute(text(
            "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source, vat_breakdown, payable_rounding_rappen) "
            "VALUES (:t, :i, 100, (now() AT TIME ZONE 'Europe/Zurich')::date, 'credit', CAST(:b AS jsonb), 0)"),
            {"t": tenant.id, "i": invoice.id, "b": '[{"rate_bp": 380, "net_rappen": 96, "vat_rappen": 4}]'})  # fremder Satz
    # Eine stimmige, aber falsch verteilte Aufteilung erkennt der Tageslauf (nie still korrigiert)
    db.execute(text("SAVEPOINT tamper"))
    try:
        db.execute(text("ALTER TABLE invoice_payment DISABLE TRIGGER trg_invoice_payment_vat_check"))
        db.execute(text(
            "UPDATE invoice_payment SET vat_breakdown = jsonb_build_array("
            "jsonb_set(vat_breakdown -> 0, '{net_rappen}', to_jsonb((vat_breakdown -> 0 ->> 'net_rappen')::int + 1)), "
            "jsonb_set(vat_breakdown -> 1, '{net_rappen}', to_jsonb((vat_breakdown -> 1 ->> 'net_rappen')::int - 1))) WHERE id = :i"),
            {"i": credit.id})
        db.execute(text("ALTER TABLE invoice_payment ENABLE TRIGGER trg_invoice_payment_vat_check"))
        db.expire_all()
        assert invoice_vat_service.check_tenant(db, tenant.id) == 1
    finally:
        db.execute(text("ROLLBACK TO SAVEPOINT tamper"))


def test_payable_rounding_math_matches_reference_for_many_totals():
    """Golden über einen Bereich: jede Netto-Summe 0.00…20.00 zu 8.1 % - Zahlbetrag = Decimal-Referenz."""
    for net in range(0, 2_001):
        gross = net + invoice_math.vat_amount_rappen(net, 810, 1)
        assert gross + invoice_math.payable_rounding_rappen(gross) == ref_payable(gross)
