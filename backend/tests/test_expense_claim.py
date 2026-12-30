"""Auslagen (1.20 K13 FU4): Einreichen mit Belegen, Vier-Augen, Fassung, Buchen über die Lieferantenrechnung, Auszahlen.

Finanz-Nullfehler-Regel: jede Buchung wird unabhängig nachgerechnet - direkt auf den Rohbuchungen (Soll = Haben je
Buchung, Aufwand je Konto = Summe der Positionen, Kreditoren = offener Betrag, Geldkonto = Auszahlung) mit festen
Rappen-Werten, für doppelte Buchhaltung und Kassenbuch.
"""
from __future__ import annotations

import asyncio
import io
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from starlette.datastructures import Headers

from app import scanner
from app.api.routes import approvals as approval_routes
from app.api.routes import expenses as routes
from app.core.permissions import P
from app.core.swiss_date import swiss_today
from app.events import dispatch
from app.models import ApprovalRequest, FinanceReceipt, LedgerAccount, LedgerLine, Notification, StoredFile
from app.models.entities import FinanceAccount, FinanceTransaction
from app.models.expense_entities import ExpenseClaim, ExpenseClaimLine
from app.models.supplier_invoice_entities import SupplierInvoice
from app.schemas import expense as sch
from app.schemas.approval import ApprovalDecision
from app.services import approval_service, expense_service as svc
from tests.bank_setup import FEATURES, setup_book
from tests.factories import make_app_user, make_current_user

pytestmark = pytest.mark.serial

PDF = b"%PDF-1.7\n%Quittung\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
IBAN = "CH9300762011623852957"
TODAY = swiss_today()
SUBMIT = frozenset({P.EXPENSES_SUBMIT.value})
DECIDE = frozenset({P.EXPENSES_DECIDE.value, P.FINANCES_READ.value, P.FINANCES_MANAGE.value, P.EXPENSES_SUBMIT.value})


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))

    async def clean(contents, **_kwargs):
        return ["clean" for _ in contents]

    monkeypatch.setattr(scanner, "scan_many", clean)


def _org(db, name: str, *, method: str = "double"):
    tenant, bank, book, admin = setup_book(db, name, method=method)
    leader = make_app_user(db, email=f"leiterin-{name}@example.test", tenant_id=tenant.id, role_code="reader")
    cashier = make_app_user(db, email=f"kasse-{name}@example.test", tenant_id=tenant.id, role_code="kassier")
    return {
        "tenant": tenant, "bank": bank, "book": book, "leader": leader, "cashier": cashier,
        "u_leader": make_current_user(tenant.id, role="reader", user_id=leader.id, features=FEATURES, permissions=SUBMIT),
        "u_cashier": make_current_user(tenant.id, role="kassier", user_id=cashier.id, features=FEATURES, permissions=DECIDE),
    }


def _account(db, book_id, key):
    return db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _file(name: str = "quittung.pdf") -> UploadFile:
    return UploadFile(file=io.BytesIO(PDF + name.encode()), filename=name, headers=Headers({"content-type": "application/pdf"}))


def _draft(db, org, lines=((8_430, "Material Sommerlager"), (1_570, "Batterien"))):
    payload = sch.ExpenseWrite(title="Einkauf Sommerlager", payee_iban=IBAN, lines=[
        sch.ExpenseLineWrite(spent_on=TODAY - timedelta(days=2), description=text_, amount_rappen=amount) for amount, text_ in lines
    ])
    claim = routes.create_expense(payload, db=db, user=org["u_leader"])
    for line in claim.lines:
        asyncio.run(routes.upload_expense_files(claim.id, files=[_file(f"beleg-{line.position}.pdf")], line_id=line.id, db=db, user=org["u_leader"]))
    return routes.get_expense(claim.id, db=db, user=org["u_leader"])


def _submit(db, org, claim):
    return routes.submit_expense(claim.id, sch.ExpenseSubmit(lock_version=claim.lock_version), db=db, user=org["u_leader"])


def _set_accounts(db, org, claim, keys=("material", "material")):
    choices = [sch.ExpenseAccountChoice(line_id=line.id, expense_account_id=_account(db, org["book"].id, key).public_id)
               for line, key in zip(claim.lines, keys)]
    return routes.set_expense_accounts(claim.id, sch.ExpenseAccountsWrite(lines=choices), db=db, user=org["u_cashier"])


def _request(db, claim) -> ApprovalRequest:
    model = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == claim.id))
    return svc.request_of(db, model)


def _ledger(db, book_id):
    rows = db.execute(
        select(LedgerAccount.template_key, func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen))
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(LedgerLine.book_id == book_id).group_by(LedgerAccount.template_key)
    ).all()
    return {k: int(v) for k, v in rows}


def _balanced(db, book_id):
    rows = db.execute(select(LedgerLine.entry_id, func.sum(LedgerLine.debit_rappen), func.sum(LedgerLine.credit_rappen))
                      .where(LedgerLine.book_id == book_id).group_by(LedgerLine.entry_id)).all()
    assert rows and all(int(d) == int(c) for _e, d, c in rows)


def _cash(db, account_id):
    return int(db.scalar(select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0))
                         .where(FinanceTransaction.account_id == account_id)) or 0)


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


# ── Einreichen ───────────────────────────────────────────────────────────────────────────────


def test_submit_needs_a_receipt_per_line_and_freezes_the_content(db):
    org = _org(db, "Auslage Belege")
    payload = sch.ExpenseWrite(title="Ohne Beleg", lines=[sch.ExpenseLineWrite(spent_on=TODAY, description="Seil", amount_rappen=2_500)])
    bare = routes.create_expense(payload, db=db, user=org["u_leader"])
    bare_model = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == bare.id))
    with pytest.raises(svc.ExpenseError) as exc:  # Dienst direkt: die Route rollt zurück (verträgt die Test-Fixture nicht)
        svc.submit(db, org["u_leader"], bare_model, lock_version=None)
    assert exc.value.code == "receipt_missing" and exc.value.params == {"positions": [1]}
    claim = _draft(db, org)
    assert claim.total_rappen == 10_000 and len(claim.files) == 2 and claim.can_submit
    stored = db.scalars(select(StoredFile).where(StoredFile.original_name.like("beleg-%"))).all()
    assert {f.context_type for f in stored} == {"finanzen"}  # nie über die allgemeinen Dateiwege
    submitted = _submit(db, org, claim)
    assert submitted.status == "submitted" and submitted.approval_status == "open" and not submitted.can_edit
    model = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == claim.id))
    with pytest.raises(svc.ExpenseError) as exc:
        svc.update(db, org["u_leader"], model, svc.ClaimInput(title="nachträglich", project_id=None, payee_iban=None,
                   lines=[svc.LineInput(id=None, spent_on=TODAY, description="mehr", amount_rappen=99_999)]), lock_version=None)
    assert exc.value.code == "not_editable"
    line = db.scalar(select(ExpenseClaimLine).where(ExpenseClaimLine.public_id == claim.lines[0].id))
    savepoint = db.begin_nested()
    with pytest.raises(DBAPIError, match="fest"):
        db.execute(text("UPDATE expense_claim_line SET amount_rappen = 1 WHERE id = :i"), {"i": line.id})
    savepoint.rollback()


def test_visibility_owner_decider_and_others(db):
    org = _org(db, "Auslage Sicht")
    other = make_app_user(db, email="andere-sicht@example.test", tenant_id=org["tenant"].id, role_code="reader")
    u_other = make_current_user(org["tenant"].id, role="reader", user_id=other.id, features=FEATURES, permissions=SUBMIT)
    claim = _draft(db, org)
    for user in (u_other, org["u_cashier"]):  # Entwurf: nur die Person selbst
        with pytest.raises(HTTPException) as exc:
            routes.get_expense(claim.id, db=db, user=user)
        assert exc.value.status_code == 404
    _submit(db, org, claim)
    seen = routes.get_expense(claim.id, db=db, user=org["u_cashier"])
    assert seen.can_set_accounts and not seen.is_mine
    with pytest.raises(HTTPException) as exc:
        routes.get_expense(claim.id, db=db, user=u_other)
    assert exc.value.status_code == 404
    assert routes.get_expense(claim.id, db=db, user=org["u_leader"]).payee_iban == IBAN


# ── Entscheiden und Buchen (doppelte Buchhaltung) ────────────────────────────────────────────


def test_approve_books_supplier_invoice_and_cash_payout_double(db):
    org = _org(db, "Auslage Doppisch")
    claim = _submit(db, org, _draft(db, org))
    request = _request(db, claim)
    # Ohne Aufwandkonto keine Freigabe; nie durch die anfragende Person
    with pytest.raises(approval_service.ApprovalError) as exc:
        approval_service.decide(db, org["u_cashier"], request, approve=True, reason=None, expected_revision=1)
    assert exc.value.code == "accounts_missing"
    claim = _set_accounts(db, org, claim, keys=("material", "camp_house"))
    request = _request(db, claim)
    leader_as_decider = make_current_user(org["tenant"].id, role="kassier", user_id=org["leader"].id, features=FEATURES, permissions=DECIDE)
    with pytest.raises(approval_service.ApprovalError) as exc:
        approval_service.decide(db, leader_as_decider, request, approve=True, reason=None, expected_revision=1)
    assert exc.value.code == "self_decision"
    approval_service.decide(db, org["u_cashier"], request, approve=True, reason=None, expected_revision=1)
    _immediate(db)
    model = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == claim.id))
    invoice = db.get(SupplierInvoice, model.supplier_invoice_id)
    assert model.status == "approved" and invoice.status == "open" and invoice.approved_by == org["cashier"].id
    assert invoice.total_rappen == 10_000 and invoice.created_by == org["leader"].id and invoice.creditor_iban == IBAN
    # unabhängig nachgerechnet: Aufwand je Konto = Positionen, Kreditoren = −Summe, jede Buchung ausgeglichen
    ledger = _ledger(db, org["book"].id)
    assert ledger["material"] == 8_430 and ledger["camp_house"] == 1_570 and ledger["payables"] == -10_000
    _balanced(db, org["book"].id)
    receipts = db.scalars(select(FinanceReceipt).where(FinanceReceipt.supplier_invoice_id == invoice.id)).all()
    assert len(receipts) == 2  # Belege hängen auch an der Rechnung
    # Auszahlen bar
    paid = routes.pay_expense(claim.id, sch.ExpensePay(finance_account_id=db.get(FinanceAccount, org["bank"].id).public_id, paid_on=TODAY),
                              db=db, user=org["u_cashier"])
    _immediate(db)
    assert paid.paid and paid.open_rappen == 0
    ledger = _ledger(db, org["book"].id)
    assert ledger["payables"] == 0 and ledger["material"] == 8_430 and ledger["camp_house"] == 1_570
    assert _cash(db, org["bank"].id) == -10_000
    _balanced(db, org["book"].id)
    with pytest.raises(HTTPException):  # doppelt auszahlen geht nicht
        routes.pay_expense(claim.id, sch.ExpensePay(finance_account_id=db.get(FinanceAccount, org["bank"].id).public_id, paid_on=TODAY),
                           db=db, user=org["u_cashier"])


def test_cashbook_open_item_then_payout(db):
    org = _org(db, "Auslage Kassenbuch", method="cashbook")
    claim = _set_accounts(db, org, _submit(db, org, _draft(db, org)), keys=("material", "material"))
    approval_service.decide(db, org["u_cashier"], _request(db, claim), approve=True, reason=None, expected_revision=1)
    _immediate(db)
    model = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == claim.id))
    invoice = db.get(SupplierInvoice, model.supplier_invoice_id)
    assert invoice.status == "open" and invoice.total_rappen == 10_000
    assert _cash(db, org["bank"].id) == 0  # Kassenbuch: offener Posten, noch keine Ausgabe
    routes.pay_expense(claim.id, sch.ExpensePay(finance_account_id=db.get(FinanceAccount, org["bank"].id).public_id, paid_on=TODAY),
                       db=db, user=org["u_cashier"])
    _immediate(db)
    assert _cash(db, org["bank"].id) == -10_000
    material = _account(db, org["book"].id, "material")
    booked = int(db.scalar(select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0))
                           .where(FinanceTransaction.account_id == org["bank"].id, FinanceTransaction.category_id == material.id)) or 0)
    assert booked == -10_000  # Ausgabe auf dem gewählten Aufwandkonto


# ── Rückfrage, neue Fassung, Zurückweisen ────────────────────────────────────────────────────


def test_changes_requested_then_new_revision_and_reject(db):
    org = _org(db, "Auslage Rückfrage")
    claim = _submit(db, org, _draft(db, org))
    approval_service.request_changes(db, org["u_cashier"], _request(db, claim), reason="Beleg 2 unleserlich", expected_revision=1)
    again = routes.get_expense(claim.id, db=db, user=org["u_leader"])
    assert again.status == "changes_requested" and again.can_edit and again.reason == "Beleg 2 unleserlich"
    changed = routes.update_expense(claim.id, sch.ExpenseWrite(title="Einkauf korrigiert", payee_iban=IBAN, lock_version=again.lock_version, lines=[
        sch.ExpenseLineWrite(id=again.lines[0].id, spent_on=again.lines[0].spent_on, description="Material", amount_rappen=8_430),
        sch.ExpenseLineWrite(id=again.lines[1].id, spent_on=again.lines[1].spent_on, description="Batterien", amount_rappen=1_270),
    ]), db=db, user=org["u_leader"])
    assert changed.total_rappen == 9_700 and len(changed.files) == 2  # Belege bleiben an ihren Positionen
    resubmitted = _submit(db, org, changed)
    assert resubmitted.approval_revision == 2
    request = _request(db, resubmitted)
    with pytest.raises(approval_service.ApprovalError) as exc:
        approval_service.decide(db, org["u_cashier"], request, approve=False, reason="zu spät", expected_revision=1)
    assert exc.value.code == "stale"
    approval_service.decide(db, org["u_cashier"], request, approve=False, reason="Nicht budgetiert", expected_revision=2)
    final = routes.get_expense(claim.id, db=db, user=org["u_leader"])
    assert final.status == "rejected" and final.approval_status == "rejected" and final.reason == "Nicht budgetiert"
    assert db.scalar(select(func.count()).select_from(SupplierInvoice).where(SupplierInvoice.tenant_id == org["tenant"].id)) == 0


def test_decide_route_requires_second_factor(db):
    org = _org(db, "Auslage Faktor")
    from dataclasses import replace

    claim = _set_accounts(db, org, _submit(db, org, _draft(db, org)))
    stale_login = replace(org["u_cashier"], auth_time=datetime.now(UTC) - timedelta(days=1))
    with pytest.raises(HTTPException) as exc:
        approval_routes.decide_approval(claim.approval_id, ApprovalDecision(approve=True, revision=1), db=db, user=stale_login)
    assert exc.value.status_code == 403 and "step_up" in str(exc.value.detail)


def test_paid_notifies_requester_through_outbox(db):
    org = _org(db, "Auslage Meldung")
    claim = _set_accounts(db, org, _submit(db, org, _draft(db, org)))
    approval_service.decide(db, org["u_cashier"], _request(db, claim), approve=True, reason=None, expected_revision=1)
    routes.pay_expense(claim.id, sch.ExpensePay(finance_account_id=db.get(FinanceAccount, org["bank"].id).public_id, paid_on=TODAY),
                       db=db, user=org["u_cashier"])
    db.commit()
    dispatch.run(db, now=datetime.now(UTC) + timedelta(minutes=1))
    kinds = {n.kind for n in db.scalars(select(Notification).where(Notification.recipient_id == org["leader"].id)).all()}
    assert {"approval.decided", "expense.paid"} <= kinds


def test_assistant_tool_counts_without_names(db):
    from app.claude_access.tools import finance as tools
    from app.schemas import expense as _  # noqa: F401

    org = _org(db, "Auslage Assistent")
    _submit(db, org, _draft(db, org))

    class _Masker:
        def amount(self, value, currency):
            return "[Betrag 1]"

    class _Principal:
        user = org["u_leader"]

        def masker(self, db):
            return _Masker()

    from app.core.tenant_scope import tenant_scope

    func_ = getattr(tools.finance_expenses, "__wrapped__", tools.finance_expenses)
    with tenant_scope(db, org["tenant"].id):
        out = func_(db, _Principal(), tools.FinanceExpensesInput())
    data = out.data
    assert data["zahlen"]["offen"] == 1 and data["offen_summe"] == "[Betrag 1]"
    assert "Einkauf" not in str(data) and IBAN not in str(data)


# ── Finanz-Review FU4: unabhängig nachgerechnete Zusatzfälle ─────────────────────────────────

from datetime import date  # noqa: E402

from app.models import LedgerEntry  # noqa: E402
from app.models.entities import FiscalYear, PersonContact  # noqa: E402
from app.services import fiscal_year_service, payment_order_service  # noqa: E402
from app.services import supplier_invoice_service as invoices  # noqa: E402


def _second_key(db, org):
    keys = set(db.scalars(select(LedgerAccount.template_key).where(LedgerAccount.book_id == org["book"].id)))
    return next(k for k in ("camp_house", "food", "events_expense", "admin_expense", "other_expense") if k in keys)


def _approve(db, org, claim, keys=None):
    keys = keys or ("material", _second_key(db, org))
    claim = _set_accounts(db, org, claim, keys=keys)
    approval_service.decide(db, org["u_cashier"], _request(db, claim), approve=True, reason=None,
                            expected_revision=claim.approval_revision or 1, subject_version=claim.lock_version)
    _immediate(db)
    model = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == claim.id))
    return model, db.get(SupplierInvoice, model.supplier_invoice_id)


def _pay(db, org, claim_id, on=TODAY):
    return routes.pay_expense(claim_id, sch.ExpensePay(finance_account_id=db.get(FinanceAccount, org["bank"].id).public_id, paid_on=on),
                              db=db, user=org["u_cashier"])


def _cat(db, org, key):
    account = _account(db, org["book"].id, key)
    return int(db.scalar(select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0))
                         .where(FinanceTransaction.account_id == org["bank"].id, FinanceTransaction.category_id == account.id)) or 0)


def _draft_dates(db, org, items, title="Jahreswechsel"):
    payload = sch.ExpenseWrite(title=title, payee_iban=IBAN, lines=[
        sch.ExpenseLineWrite(spent_on=d, description=t, amount_rappen=a) for d, a, t in items])
    claim = routes.create_expense(payload, db=db, user=org["u_leader"])
    for line in claim.lines:
        asyncio.run(routes.upload_expense_files(claim.id, files=[_file(f"{title}-{line.position}.pdf")], line_id=line.id, db=db,
                                                user=org["u_leader"]))
    return routes.get_expense(claim.id, db=db, user=org["u_leader"])


def test_cashbook_two_expense_accounts_split(db):
    org = _org(db, "R1 Kassenbuch", method="cashbook")
    claim = _submit(db, org, _draft(db, org))
    second = _second_key(db, org)
    _approve(db, org, claim)
    _pay(db, org, claim.id)
    _immediate(db)
    assert _cat(db, org, "material") == -8_430 and _cat(db, org, second) == -1_570 and _cash(db, org["bank"].id) == -10_000


def test_partial_bank_payment_then_rest(db):
    for method in ("double", "cashbook"):
        org = _org(db, f"R2 Teil {method}", method=method)
        claim = _submit(db, org, _draft(db, org))
        second = _second_key(db, org)
        _model, invoice = _approve(db, org, claim)
        invoices.add_payment(db, invoice, actor_user_id=org["cashier"].id, amount_rappen=3_001, paid_on=TODAY,
                             finance_account=db.get(FinanceAccount, org["bank"].id), source="bank")
        _immediate(db)
        read = routes.get_expense(claim.id, db=db, user=org["u_cashier"])
        assert not read.paid and read.open_rappen == 6_999
        if method == "cashbook":
            assert _cat(db, org, "material") == -2_530 and _cat(db, org, second) == -471  # fortlaufend aufgeteilt
        _pay(db, org, claim.id)
        _immediate(db)
        assert _cash(db, org["bank"].id) == -10_000
        if method == "double":
            assert _ledger(db, org["book"].id)["payables"] == 0
            _balanced(db, org["book"].id)
        else:
            assert _cat(db, org, "material") == -8_430 and _cat(db, org, second) == -1_570


def test_reverse_payout_and_pay_again(db):
    for method in ("double", "cashbook"):
        org = _org(db, f"R3 Rückgängig {method}", method=method)
        claim = _submit(db, org, _draft(db, org))
        second = _second_key(db, org)
        _model, invoice = _approve(db, org, claim)
        _pay(db, org, claim.id)
        _immediate(db)
        invoices.reverse_payment(db, invoices.payments_of(db, invoice.id)[0], actor_user_id=org["cashier"].id, today=TODAY, note="falsch")
        _immediate(db)
        read = routes.get_expense(claim.id, db=db, user=org["u_cashier"])
        assert not read.paid and read.open_rappen == 10_000 and read.can_pay and _cash(db, org["bank"].id) == 0
        if method == "double":
            assert _ledger(db, org["book"].id)["payables"] == -10_000
            _balanced(db, org["book"].id)
        else:
            assert _cat(db, org, "material") == 0 and _cat(db, org, second) == 0
        _pay(db, org, claim.id)
        _immediate(db)
        assert _cash(db, org["bank"].id) == -10_000


def test_closed_year_books_on_first_open_day(db):
    org = _org(db, "R4 Abschluss")
    old = date(TODAY.year - 1, 12, 20)
    claim = _submit(db, org, _draft_dates(db, org, [(old, 8_430, "Material"), (old, 1_570, "Batterien")]))
    fiscal_year_service.ensure_years(db, org["tenant"].id, org["book"].id, upto=old, since=old)
    db.flush()
    year = db.scalar(select(FiscalYear).where(FiscalYear.book_id == org["book"].id, FiscalYear.start_date <= old, FiscalYear.end_date >= old))
    fiscal_year_service.close_year(db, org["tenant"].id, org["book"].id, year.public_id, actor_user_id=org["cashier"].id, today=TODAY)
    db.flush()
    _model, invoice = _approve(db, org, claim)
    entry = db.get(LedgerEntry, invoice.ledger_entry_id)
    assert entry.entry_date > year.end_date and invoice.vat_date == entry.entry_date
    _balanced(db, org["book"].id)


def test_lines_across_fiscal_years_are_refused(db):
    org = _org(db, "R5 Jahreswechsel")
    claim = _draft_dates(db, org, [(date(TODAY.year - 1, 12, 20), 8_430, "alt"), (date(TODAY.year, 1, 3), 1_570, "neu")])
    model = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == claim.id))
    with pytest.raises(svc.ExpenseError) as exc:
        svc.submit(db, org["u_leader"], model, lock_version=None)
    assert exc.value.code == "line_dates_span_years"


def test_four_eyes_book_needs_finance_right_of_decider(db):
    org = _org(db, "R6 Vieraugen")
    org["book"].supplier_four_eyes = True
    db.flush()
    _model, invoice = _approve(db, org, _submit(db, org, _draft(db, org)))
    assert invoice.approved_by == org["cashier"].id and invoice.created_by == org["leader"].id  # Kasse: freigegeben
    other = _org(db, "R6b Vieraugen")
    other["book"].supplier_four_eyes = True
    decider = make_app_user(db, email="nur-entscheiden@example.test", tenant_id=other["tenant"].id, role_code="reader")
    other["u_cashier"] = make_current_user(other["tenant"].id, role="reader", user_id=decider.id, features=FEATURES, permissions=DECIDE)
    db.flush()
    _model, invoice = _approve(db, other, _submit(db, other, _draft(db, other)))
    assert invoice.approved_at is None  # ohne «Finanzen verwalten» bleibt die Rechnung zur Freigabe


def test_cancel_of_expense_invoice_is_refused(db):
    org = _org(db, "R8 Storno Rechnung")
    _model, invoice = _approve(db, org, _submit(db, org, _draft(db, org)))
    with pytest.raises(invoices.SupplierInvoiceError) as exc:
        invoices.cancel(db, invoice, actor_user_id=org["cashier"].id, reason="Doppelt", today=TODAY)
    assert exc.value.code == "expense_invoice"
    assert _ledger(db, org["book"].id)["payables"] == -10_000


def test_same_receipt_cannot_be_reimbursed_twice(db):
    org = _org(db, "R10 Dublette")
    _submit(db, org, _draft(db, org))
    again = _draft(db, org)  # gleiche Beleg-Inhalte (gleiche Dateinamen -> gleiche Bytes)
    model = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == again.id))
    with pytest.raises(svc.ExpenseError) as exc:
        svc.submit(db, org["u_leader"], model, lock_version=None)
    assert exc.value.code == "receipt_duplicate"


def test_payment_order_line_then_no_cash_payout(db):
    from app.schemas.payment_order import PaymentOrderCreate

    from dataclasses import replace

    org = _org(db, "R11 Zahlungsauftrag")
    # Zahlungsauftrag mit Privatadresse: Kontaktdaten-Recht und zweiter Faktor (wie bei Lieferantenrechnungen)
    org["u_cashier"] = replace(org["u_cashier"], permissions=org["u_cashier"].permissions | {P.PARTICIPANTS_CONTACT_DETAILS.value},
                               mfa_verified=True)
    db.add(PersonContact(user_id=org["leader"].id, tenant_id=org["tenant"].id, street="Bahnhofstrasse 1", zip="8000", town="Zürich"))
    db.flush()
    claim = _submit(db, org, _draft(db, org))
    _model, invoice = _approve(db, org, claim)
    order = payment_order_service.create_order(db, org["tenant"].id, org["book"].id, PaymentOrderCreate(
        title="Auslagen", debtor_name="Organisation Muster", debtor_iban=IBAN, lines=[]), actor_user_id=org["cashier"].id)
    ordered = routes.order_expense(claim.id, sch.ExpenseOrder(order_id=order.public_id), db=db, user=org["u_cashier"])
    _immediate(db)
    line = invoices.order_line_of(db, invoice.id)[0]
    assert ordered.in_payment_order and line.amount_rappen == 10_000 and line.creditor_iban == IBAN
    model = db.scalar(select(ExpenseClaim).where(ExpenseClaim.public_id == claim.id))
    with pytest.raises(svc.ExpenseError) as exc:
        svc.pay(db, org["u_cashier"], model, finance_account_id=db.get(FinanceAccount, org["bank"].id).public_id, paid_on=TODAY)
    assert exc.value.code == "in_payment_order"
    assert _cash(db, org["bank"].id) == 0 and _ledger(db, org["book"].id)["payables"] == -10_000


def test_decider_moves_claim_to_other_book_and_stale_accounts(db):
    from app.services import finance_book_service, ledger_service

    org = _org(db, "R12 Mehr-Buch")
    camp = finance_book_service.create_book(db, org["tenant"].id, name="Lagerkasse", method="cashbook", chart=None, currency="CHF",
                                            actor_user_id=org["cashier"].id)
    ledger_service.ensure_chart(db, camp.id)
    db.flush()
    claim = _set_accounts(db, org, _submit(db, org, _draft(db, org)))
    moved = routes.set_expense_accounts(claim.id, sch.ExpenseAccountsWrite(book_id=camp.public_id), db=db, user=org["u_cashier"])
    assert moved.book_id == camp.public_id and all(line.expense_account_id is None for line in moved.lines)
    # Freigabe mit dem alten Stand (vor dem Buchwechsel) gilt nicht
    with pytest.raises(approval_service.ApprovalError) as exc:
        approval_service.decide(db, org["u_cashier"], _request(db, moved), approve=True, reason=None, expected_revision=1,
                                subject_version=claim.lock_version)
    assert exc.value.code == "stale"
